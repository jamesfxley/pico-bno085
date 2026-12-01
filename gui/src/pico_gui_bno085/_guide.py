# SPDX-License-Identifier: MIT
"""The guided calibration: its steps, its holds and the commands it sends.

The flow has no clock, no thread and no widget. The page gives it the
controller's state, through `poll`, and the current step's retained
samples, through `observe`, at each refresh, and sends each command `poll`
returns. Start prepares the hub with one command at a time: `cfg` for the
accelerometer, the gyroscope and the magnetometer, then `cal` with the
chosen routines on. The next command goes only once the controller has
finished the previous one, and a refusal, a missing reply or a failed send
stops the flow with the controller's reason. The steps begin once the
hub's calibration response reports the chosen routines on. One step per
chosen sensor, in the order of the procedure of 1000-3927 §3.2, then waits
for the hub to report high accuracy for that sensor continuously for two
seconds. At the end a summary offers to save the calibration data to the
hub's flash, which the flow sends only once the user has confirmed it.

While a step is current the flow also watches the controller. It stops
with its reason when the step's sensor leaves the enabled set, when the
command path is no longer live, and when the hub's calibration response
is gone or reports other routines than the ones chosen, which is what a
hub reset leaves (1000-3927 §3.1.1: the calibration settings do not
persist across a reset).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from pico_gui_bno085.commands import DeviceCommand, cal, cfg, savedcd
from pico_gui_bno085.controller import ControllerState, Phase
from pico_gui_bno085.protocol import (
    CalibrationStatus,
    Kind,
    SaveDcdStatus,
    Telemetry,
    parse_line,
)

_NAMES = {0x01: "accelerometer", 0x02: "gyroscope", 0x03: "magnetometer"}
ACCELEROMETER = 0x01
GYROSCOPE = 0x02
MAGNETOMETER = 0x03
# The order of the procedure of 1000-3927 §3.2 (Figure 3-2).
_ORDER = (ACCELEROMETER, GYROSCOPE, MAGNETOMETER)
# LP-4: accuracy 3 is high.
HIGH = 3
# How long the hub must report high, on the sensor's event times, before
# the flow moves on.
HOLD_US = 2_000_000
# The longest gap between two consecutive samples of the step's sensor that
# a hold bridges: ten report intervals. A chosen value, not one the
# specification gives; a longer gap ends the hold, so the two seconds are
# of a stream that kept reporting.
MAX_GAP_US = 100_000
# 100 Hz: the magnetometer's maximum rate in the LP-8 table, and below the
# accelerometer's 500 Hz and the gyroscope's 400 Hz. Each report then
# carries a fresh accuracy every 10 ms, two hundred within one hold.
REPORT_INTERVAL_US = 10_000


class Stage(Enum):
    """Where the flow stands."""

    IDLE = "idle"
    PREPARING = "preparing"
    STEP = "step"
    SUMMARY = "summary"
    STOPPED = "stopped"


class Result(Enum):
    """How a step ended."""

    HELD = "reached high and held"
    SKIPPED = "skipped"


class Save(Enum):
    """Where the optional save to flash stands."""

    NONE = "none"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"


@dataclass(frozen=True)
class _Pending:
    """A command sent and not yet finished, with the detail before it."""

    command: DeviceCommand
    detail_before: str
    calibration_before: CalibrationStatus | None


def _failure_forms(line: str) -> tuple[str, ...]:
    """Return the beginnings of the controller details that fail `line`.

    They are the refusal, the missing reply, the unknown outcome and the
    failed send that `Controller` writes into its detail.
    """
    return (
        f"'{line}' was refused: ",
        f"no reply to '{line}' within",
        f"the outcome of '{line}' is unknown",
        f"cannot send '{line}': ",
    )


def _calibration_words(calibration: CalibrationStatus) -> str:
    """Return a calibration response in the fields of its `# cal` line."""
    return (
        f"status={calibration.status} accel={calibration.accel} "
        f"gyro={calibration.gyro} mag={calibration.mag}"
    )


def _outcome(
    pending: _Pending,
    state: ControllerState,
    calibration: CalibrationStatus | None,
    routines: tuple[bool, bool, bool],
) -> str | None:
    """Return why a command the controller has finished failed.

    The result is empty when it succeeded and none while the flow still
    waits for the hub. A detail that names the command as failed counts
    only when it is new since the command was sent: the controller writes
    no detail on success, so an older refusal of the same line stays until
    replaced, and a refusal identical to the older one cannot be told from
    it. A later detail can also replace the one that named a failure
    before the page reads it, so a `cfg` succeeds only when the controller
    holds its sensor enabled at its interval, and a `cal` only when the
    hub's calibration response (LP-7) reports status 0 and the routines
    asked for. For `savedcd` an unchanged refusal is therefore either an
    accepted retry or a second refusal in the same words; the result is
    empty, the save stays sent, and `_unsettled` names the doubt for
    `Guide.save_text`, because only the hub's `# dcd` line, which LP-7
    prints for an accepted command alone, or a new detail settles it.
    """
    command = pending.command
    detail = state.detail
    if detail != pending.detail_before and detail.startswith(
        _failure_forms(command.line),
    ):
        return detail
    if command.sensor is not None and (
        command.sensor not in state.enabled
        or state.commanded.get(command.sensor) != command.interval_us
    ):
        return f"the bench did not confirm '{command.line}'"
    if command.line != cal(*routines).line:
        return ""
    return _calibration_outcome(pending, calibration, routines)


def _unsettled(pending: _Pending, state: ControllerState) -> str:
    """Return the earlier refusal a finished `savedcd` cannot be told from.

    It is the controller's detail when that is unchanged since the send and
    already names `savedcd` as failed, and empty otherwise.
    """
    line = pending.command.line
    if (
        line == savedcd().line
        and state.detail == pending.detail_before
        and state.detail.startswith(_failure_forms(line))
    ):
        return state.detail
    return ""


def _calibration_outcome(
    pending: _Pending,
    calibration: CalibrationStatus | None,
    routines: tuple[bool, bool, bool],
) -> str | None:
    """Return why the hub's calibration response fails a finished `cal`.

    The result is empty when the response reports status 0 and the
    routines asked for, and none while there is no response or only the
    one from before the command, which the hub has not yet replaced.
    """
    if calibration is None:
        return None
    reported = (calibration.accel, calibration.gyro, calibration.mag)
    if calibration.status == 0 and reported == tuple(int(on) for on in routines):
        return ""
    if calibration == pending.calibration_before:
        return None
    return (
        "the hub's calibration response does not match "
        f"'{pending.command.line}': {_calibration_words(calibration)}"
    )


def _step_fault(
    sensor: int,
    state: ControllerState,
    calibration: CalibrationStatus | None,
    routines: tuple[bool, bool, bool],
) -> str:
    """Return why the current step cannot go on, or empty if it can."""
    name = _NAMES[sensor]
    if state.phase is Phase.REFUSED:
        return state.detail or "the command path was refused"
    if state.phase is not Phase.LIVE:
        return "the command path is no longer live"
    if sensor not in state.enabled:
        return f"the {name} was switched off"
    if calibration is None:
        return (
            "the bench printed '# ready', and the calibration settings do not "
            "persist across a hub reset (1000-3927 §3.1.1), so the routines "
            "are unconfirmed"
        )
    if (calibration.accel, calibration.gyro, calibration.mag) != tuple(
        int(on) for on in routines
    ):
        return (
            "the hub's calibration response no longer reports the routines "
            f"chosen: {_calibration_words(calibration)}"
        )
    return ""


def _after(history: Sequence[Telemetry], last: Telemetry) -> Sequence[Telemetry] | None:
    """Return the samples of `history` after `last`, or none if it is gone."""
    for index in range(len(history) - 1, -1, -1):
        if history[index] == last:
            return history[index + 1 :]
    return None


class Guide:
    """The state of one guided calibration on one page."""

    def __init__(self, hold_us: int = HOLD_US) -> None:
        self._hold_us = hold_us
        self.stage = Stage.IDLE
        self.steps: tuple[int, ...] = ()
        self.index = 0
        self.results: dict[int, Result] = {}
        self.reason = ""
        self.save = Save.NONE
        self.save_reason = ""
        self.prepared = 0
        self.awaiting_response = False
        self.awaiting_ready = False
        self.silent = False
        self._queue: list[DeviceCommand] = []
        self._pending: _Pending | None = None
        self._last: Telemetry | None = None
        self._hold_from: int | None = None
        self._held_us = 0
        self._response_before = ""
        self._unsettled_refusal = ""
        self._routines = (False, False, False)

    @property
    def sending(self) -> str | None:
        """Return the line of the command awaiting its outcome, if any."""
        return None if self._pending is None else self._pending.command.line

    @property
    def preparation(self) -> int:
        """Return how many commands Start sends."""
        return len(_ORDER) + 1

    @property
    def current(self) -> int | None:
        """Return the sensor of the current step, if a step is current."""
        if self.stage is not Stage.STEP:
            return None
        return self.steps[self.index]

    @property
    def held_us(self) -> int:
        """Return how long the current step has held high, in microseconds."""
        return self._held_us

    @property
    def hold_us(self) -> int:
        """Return how long a step must hold high to pass, in microseconds."""
        return self._hold_us

    @property
    def running(self) -> bool:
        """Whether the flow has started and not ended."""
        return self.stage in {Stage.PREPARING, Stage.STEP, Stage.SUMMARY}

    @property
    def locked(self) -> bool:
        """Whether the flow needs the bench's command path to itself.

        It does while it prepares the hub, during a step and while the save
        is being sent, so a command from elsewhere on the page could change
        what the flow reads.
        """
        return self.stage in {Stage.PREPARING, Stage.STEP} or (
            self.stage is Stage.SUMMARY and self.save is Save.SENDING
        )

    @property
    def preparing(self) -> bool:
        """Whether the flow is preparing the hub."""
        return self.stage is Stage.PREPARING

    def start(self, accel: bool, gyro: bool, mag: bool) -> None:
        """Begin: one step per routine switched on, in the order of §3.2.

        The gyroscope step is there only when its routine is on. With no
        routine on there is nothing to guide, and the flow stops at once.
        """
        self.cancel()
        chosen = {ACCELEROMETER: accel, GYROSCOPE: gyro, MAGNETOMETER: mag}
        self.steps = tuple(sensor for sensor in _ORDER if chosen[sensor])
        if not self.steps:
            self.stage = Stage.STOPPED
            self.reason = "switch on at least one calibration routine first"
            return
        self.stage = Stage.PREPARING
        self._routines = (accel, gyro, mag)
        self._queue = [cfg(sensor, REPORT_INTERVAL_US) for sensor in _ORDER]
        self._queue.append(cal(accel, gyro, mag))

    def poll(
        self,
        state: ControllerState,
        calibration: CalibrationStatus | None = None,
    ) -> DeviceCommand | None:
        """Follow the command in progress and return the next one to send.

        `calibration` is the hub's last calibration response. A command is
        in progress while it is in flight or anything is queued ahead of
        the controller's next send; once neither holds, the controller has
        finished it, and the detail, the enabled set and, for `cal`, the
        calibration response give its outcome. A refused command path
        fails it at once.
        """
        if self.stage is Stage.STEP and self._stopped_by_fault(state, calibration):
            return None
        pending = self._pending
        self.awaiting_ready = (
            pending is not None
            and not state.ready
            and not state.in_flight
            and state.detail
            == f"waiting for the hub to be ready for '{pending.command.line}'"
        )
        if pending is not None and self._waits_for(pending, state, calibration):
            return None
        if not self._queue:
            return None
        command = self._queue.pop(0)
        self._pending = _Pending(command, state.detail, calibration)
        return command

    def _waits_for(
        self,
        pending: _Pending,
        state: ControllerState,
        calibration: CalibrationStatus | None,
    ) -> bool:
        """Settle the command in progress; say whether poll has nothing to send.

        That is so while the command is still in progress and when it has
        failed. A command that succeeded leaves the next one to send.
        """
        if state.phase is Phase.REFUSED:
            self._pending = None
            refusal = state.detail or "the command path was refused"
            self._failed(pending.command, refusal)
            return True
        if state.in_flight == pending.command.line or state.queued:
            return True
        reason = _outcome(pending, state, calibration, self._routines)
        self.awaiting_response = reason is None
        if reason is None:
            return True
        self._pending = None
        if reason:
            self._failed(pending.command, reason)
            return True
        self._succeeded(pending.command, _unsettled(pending, state))
        return False

    def _stopped_by_fault(
        self,
        state: ControllerState,
        calibration: CalibrationStatus | None,
    ) -> bool:
        """Stop the flow if the current step cannot go on; say whether it did."""
        fault = _step_fault(self.steps[self.index], state, calibration, self._routines)
        if not fault:
            return False
        self.stage = Stage.STOPPED
        self.reason = fault
        self.silent = False
        return True

    def refused(self, reason: str) -> None:
        """Fail the command just returned by `poll`, which was not sent."""
        pending = self._pending
        if pending is None:
            return
        self._pending = None
        self._failed(pending.command, reason)

    def observe(self, history: Sequence[Telemetry], reporting: bool = True) -> None:
        """Take the current step's sensor's retained samples, oldest first.

        `reporting` is false when the page sees the sensor's stream silent;
        the hold then ends and `silent` is set, so the page shows that the
        sensor is not reporting instead of a hold it no longer has.

        Only samples after the last one seen count, and on entering a step
        the newest retained sample is only marked, so the hold measures
        reports that arrived while the step was current. The hold runs from
        the first high sample's event time; a sample below high, one whose
        event time steps back, which is a clock restart, or one more than
        `MAX_GAP_US` after the one before ends it. The step passes on the
        first high sample at least the hold time later.
        """
        if self.stage is not Stage.STEP:
            return
        self.silent = not reporting
        if self.silent:
            self._end_hold()
            return
        if not history:
            return
        if self._last is None:
            self._last = history[-1]
            return
        new = _after(history, self._last)
        if new is None:
            # The last sample seen has left the history, so what came
            # between it and the oldest retained one is unknown: the hold
            # starts again from the newest.
            self._end_hold()
            self._last = history[-1]
            return
        for sample in new:
            if self._take(sample):
                return

    def _take(self, sample: Telemetry) -> bool:
        """Count one new sample into the hold; say whether the step passed."""
        last = self._last
        self._last = sample
        if last is not None and not 0 <= sample.time_us - last.time_us <= MAX_GAP_US:
            self._end_hold()
        if sample.kind is Kind.G or sample.accuracy != HIGH:
            self._end_hold()
            return False
        if self._hold_from is None:
            self._hold_from = sample.time_us
        self._held_us = sample.time_us - self._hold_from
        if self._held_us < self._hold_us:
            return False
        self._advance(Result.HELD)
        return True

    def back(self) -> None:
        """Return to the previous step, from a step or from the summary.

        While a save is being sent the summary stays, so its outcome has a
        place to show.
        """
        if self.save is Save.SENDING:
            return
        if self.stage is Stage.SUMMARY:
            self.index = len(self.steps)
        elif self.stage is not Stage.STEP or self.index == 0:
            return
        self.index -= 1
        self.results.pop(self.steps[self.index], None)
        self.stage = Stage.STEP
        self.save = Save.NONE
        self.save_reason = ""
        self._enter_step()

    def skip(self) -> None:
        """Leave the current step unpassed and go to the next."""
        if self.stage is Stage.STEP:
            self._advance(Result.SKIPPED)

    def cancel(self) -> None:
        """End the flow; a command already sent stays with the controller."""
        self.stage = Stage.IDLE
        self.steps = ()
        self.index = 0
        self.results = {}
        self.reason = ""
        self.save = Save.NONE
        self.save_reason = ""
        self.prepared = 0
        self.awaiting_response = False
        self.awaiting_ready = False
        self._queue = []
        self._pending = None
        self._enter_step()

    def can_save(self) -> bool:
        """Whether the save to flash may be offered: at the summary, idle."""
        return self.stage is Stage.SUMMARY and self.save is not Save.SENDING

    def confirm_save(self, response_line: str) -> None:
        """Queue `savedcd`, once the user has confirmed the save.

        `response_line` is the last command response before the save, so
        the Save DCD response is shown only once a new one arrives.
        """
        if not self.can_save():
            return
        self.save = Save.SENDING
        self.save_reason = ""
        self._response_before = response_line
        self._queue.append(savedcd())

    def save_text(self, response_line: str) -> str:
        """Return the outcome of the save as the page shows it.

        The bench answers `savedcd` with `# ok` or `# err <name>` (LP-3),
        but only the hub's Save DCD response, which prints as
        `# dcd status=<r0>` with 0 for success (LP-7, 1000-3625 §6.4.5.2),
        shows that the command was accepted, so the text claims no more
        than the send until that line arrives. The line is new when it
        differs from the last response line before the save; the model
        keeps one response line, so a second identical `# dcd` line, or
        one replaced by a later `# cal` or `# resp` line, is not seen.

        A retry after a refusal leaves the controller's detail unchanged
        whether the bench accepted it or refused it again in the same
        words, so the text then quotes the earlier refusal and says the
        two cannot be told apart; a refusal in other words reads as failed.
        """
        if self.save is Save.NONE:
            return ""
        if response_line != self._response_before and response_line.startswith(
            "# dcd",
        ):
            response = parse_line(response_line)
            if isinstance(response, SaveDcdStatus):
                verdict = "success" if response.status == 0 else "the save failed"
                return f"Save DCD response status {response.status}, {verdict}"
        if self.save is Save.SENDING:
            return "saving: sent 'savedcd', waiting for the bench to answer"
        if self.save is Save.FAILED:
            return f"the save failed: {self.save_reason}"
        if self._unsettled_refusal:
            return (
                "sent 'savedcd'; the bench's answer cannot be told from its "
                f"earlier refusal (“{self._unsettled_refusal}”), and the Save "
                "DCD response has not arrived"
            )
        return "sent 'savedcd'; the Save DCD response has not arrived"

    def _failed(self, command: DeviceCommand, reason: str) -> None:
        if command.line == savedcd().line:
            self.save = Save.FAILED
            self.save_reason = reason
            return
        self.stage = Stage.STOPPED
        self.reason = reason
        self._queue = []

    def _succeeded(self, command: DeviceCommand, unsettled: str) -> None:
        if command.line == savedcd().line:
            self.save = Save.SENT
            self._unsettled_refusal = unsettled
            return
        self.prepared += 1
        if self.stage is Stage.PREPARING and not self._queue:
            self.stage = Stage.STEP
            self.index = 0
            self._enter_step()

    def _advance(self, result: Result) -> None:
        self.results[self.steps[self.index]] = result
        self.index += 1
        if self.index == len(self.steps):
            self.stage = Stage.SUMMARY
        self._enter_step()

    def _enter_step(self) -> None:
        self._last = None
        self.silent = False
        self._end_hold()

    def _end_hold(self) -> None:
        self._hold_from = None
        self._held_us = 0
