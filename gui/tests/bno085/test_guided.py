# SPDX-License-Identifier: MIT
"""The guided calibration on the page, over a fake command surface."""

import pytest
from nicegui import ui
from nicegui.testing import User

from pico_gui.commands import CommandError
from pico_gui.session import State, Status
from pico_gui_bno085 import panel
from pico_gui_bno085.commands import DeviceCommand, savedcd
from pico_gui_bno085.controller import ControllerState, Phase
from pico_gui_bno085.monitor import Monitor
from pico_gui_bno085.panel import NO_BOARD, CommandSurface, Sources
from tests.bno085.test_ui import (
    FakeClock,
    every,
    inside,
    only,
    open_page,
    replay_sources,
    replayed,
)

# The lines the bench would answer `cal` and `savedcd` with (LP-7).
_CAL_RESPONSE = "# cal status=0 accel={} gyro={} mag={} planar=0 table=0"
_DCD_RESPONSE = "# dcd status=0"


class GuidedBench:
    """A command surface that answers as a bench whose hub accepts all.

    Each `cfg` enables its sensor at once, each `cal` prints the hub's
    calibration response with the routines asked for, and `savedcd` its
    Save DCD response. `refuse` names a line the bench refuses instead,
    and `raises` a line the controller refuses on the host. `silent` names
    a line the bench takes without a response, and `waiting` a line the
    controller holds until the hub is ready.
    """

    def __init__(self, monitor: Monitor) -> None:
        self.monitor = monitor
        self.submitted: list[str] = []
        self.enabled: set[int] = set()
        self.commanded: dict[int, int] = {}
        self.detail = ""
        self.refuse = ""
        self.raises = ""
        self.silent = ""
        self.waiting = ""

    def submit(self, command: DeviceCommand) -> None:
        if command.line == self.raises:
            raise CommandError("the bus never came up, so the bench takes no command")
        self.submitted.append(command.line)
        if command.line in {self.waiting, self.silent}:
            return
        if command.line == self.refuse:
            self.detail = f"'{command.line}' was refused: # err not_ready"
            return
        if command.sensor is not None and command.interval_us is not None:
            self.enabled.add(command.sensor)
            self.commanded[command.sensor] = command.interval_us
        words = command.line.split()
        if words[0] == "cal":
            self.monitor.on_line(_CAL_RESPONSE.format(*words[1:]), 0.0)
        if command.line == savedcd().line:
            self.monitor.on_line(_DCD_RESPONSE, 0.0)

    def state(self) -> ControllerState:
        held = bool(self.waiting) and self.waiting in self.submitted
        return ControllerState(
            Phase.LIVE,
            not held,
            True,
            frozenset(self.enabled),
            dict(self.commanded),
            f"waiting for the hub to be ready for '{self.waiting}'"
            if held
            else self.detail,
            None,
            int(held),
        )

    def surface(self) -> CommandSurface:
        return CommandSurface(submit=self.submit, state=self.state, retry=lambda: None)


def board(monitor: Monitor, bench: GuidedBench) -> Sources:
    return Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=bench.surface(),
        replay=None,
        recording=None,
    )


async def guided_page(user: User) -> tuple[panel.Page, GuidedBench, Monitor]:
    monitor = Monitor()
    bench = GuidedBench(monitor)
    page = await open_page(user, board(monitor, bench))
    return page, bench, monitor


def prepare(page: panel.Page) -> None:
    """Refresh until the flow has sent its four commands."""
    for _ in range(5):
        page.refresh()


def status(user: User) -> str:
    return str(only(user, ui.label, "guided-status").text)


def is_current(user: User, name: str) -> bool:
    return "deck-current" in only(user, ui.element, f"step-{name}").classes


def say(monitor: Monitor, sensor: int, time_us: int, accuracy: int) -> None:
    """Feed one calibrated sample of `sensor` at `time_us`."""
    monitor.on_line(f"V,{sensor},0,{time_us},{accuracy},0.00000,0.00000,0.00000", 0.0)


async def test_start_sends_the_reports_then_the_routines_one_at_a_time(
    user: User,
) -> None:
    page, bench, _ = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    assert bench.submitted == ["cfg 01 10000"]
    assert status(user) == "Preparing the hub, 1 of 4: sending 'cfg 01 10000'"
    prepare(page)
    assert bench.submitted == [
        "cfg 01 10000",
        "cfg 02 10000",
        "cfg 03 10000",
        "cal 1 0 1",
    ]
    assert status(user).startswith("Step 1 of 2: accelerometer.")
    assert is_current(user, "accelerometer")
    assert not is_current(user, "magnetometer")
    # The current step is outlined in the theme's magenta.
    assert user.client is not None
    css = user.client.head_html
    rule = css[css.index(".deck-panel.deck-current {") :]
    assert "border-color: #f472d0;" in rule[: rule.index("}")]


async def test_the_gyroscope_step_is_there_only_with_its_routine_on(
    user: User,
) -> None:
    page, bench, _ = await guided_page(user)
    gyroscope = only(user, ui.element, "step-gyroscope")
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    assert not gyroscope.visible
    numeral = only(user, ui.label, "step-number-magnetometer")
    assert numeral.text == "02"
    user.find(kind=ui.button, marker="guided-cancel").click()
    assert gyroscope.visible
    assert numeral.text == "03"
    user.find(kind=ui.switch, marker="gyro").click()
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    assert bench.submitted[-1] == "cal 1 1 1"
    assert gyroscope.visible
    assert status(user).startswith("Step 1 of 3")


async def test_a_refusal_stops_the_flow_with_its_reason(user: User) -> None:
    page, bench, _ = await guided_page(user)
    bench.refuse = "cal 1 0 1"
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    assert bench.submitted == [
        "cfg 01 10000",
        "cfg 02 10000",
        "cfg 03 10000",
        "cal 1 0 1",
    ]
    assert status(user) == "Stopped: 'cal 1 0 1' was refused: # err not_ready"
    assert not is_current(user, "accelerometer")
    assert only(user, ui.button, "guided-start").visible
    assert not only(user, ui.button, "guided-skip").visible


async def test_a_command_the_host_refuses_stops_the_flow(user: User) -> None:
    page, bench, _ = await guided_page(user)
    bench.raises = "cfg 02 10000"
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    assert bench.submitted == ["cfg 01 10000"]
    assert status(user) == (
        "Stopped: the bus never came up, so the bench takes no command"
    )


async def test_a_step_moves_on_once_high_has_held_for_two_seconds(
    user: User,
) -> None:
    page, _, monitor = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    say(monitor, 1, 1_000_000, 2)
    page.refresh()
    for time_us in range(1_010_000, 3_000_000, 10_000):
        say(monitor, 1, time_us, 3)
    page.refresh()
    bar = only(user, ui.linear_progress, "step-hold-accelerometer")
    state = only(user, ui.label, "step-state-accelerometer")
    assert state.text == "current step: high held 2.0 s of 2 s"
    assert bar.value == 0.99
    assert is_current(user, "accelerometer")
    say(monitor, 1, 2_200_000, 1)
    page.refresh()
    assert state.text == "current step: waiting for high accuracy"
    assert bar.value == 0.0
    for time_us in range(2_210_000, 4_220_000, 10_000):
        say(monitor, 1, time_us, 3)
    page.refresh()
    assert state.text == "reached high and held"
    assert bar.value == 1.0
    assert is_current(user, "magnetometer")
    assert status(user).startswith("Step 2 of 2: magnetometer.")


async def test_back_skip_and_cancel_move_through_the_steps(user: User) -> None:
    page, _, _ = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    back = only(user, ui.button, "guided-back")
    assert not back.enabled
    user.find(kind=ui.button, marker="guided-skip").click()
    assert is_current(user, "magnetometer")
    assert only(user, ui.label, "step-state-accelerometer").text == "skipped"
    assert back.enabled
    user.find(kind=ui.button, marker="guided-back").click()
    assert is_current(user, "accelerometer")
    user.find(kind=ui.button, marker="guided-cancel").click()
    assert not is_current(user, "accelerometer")
    assert status(user).startswith("Start enables the accelerometer")
    assert not only(user, ui.column, "step-progress-accelerometer").visible


async def test_the_summary_shows_each_result_and_the_current_level(
    user: User,
) -> None:
    page, _, monitor = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    say(monitor, 1, 1_000_000, 3)
    say(monitor, 3, 1_000_000, 2)
    user.find(kind=ui.button, marker="guided-skip").click()
    user.find(kind=ui.button, marker="guided-skip").click()
    assert status(user) == "Summary"
    assert only(user, ui.column, "guided-summary").visible
    assert only(user, ui.label, "guided-result-accelerometer").text == "skipped"
    assert only(user, ui.label, "guided-level-accelerometer").text == "now high"
    assert only(user, ui.label, "guided-level-magnetometer").text == "now medium"
    assert not only(user, ui.row, "guided-row-gyroscope").visible
    guided = only(user, ui.column, "guided")
    texts = [label.text for label in every(user, ui.label) if inside(label, guided)]
    assert texts
    assert not any("calibrated" in text or "done" in text.split() for text in texts)
    assert only(user, ui.button, "guided-cancel").text == "Close"


async def test_the_save_is_sent_only_after_it_is_confirmed(user: User) -> None:
    page, bench, _ = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    dialog = only(user, ui.dialog, "guided-save-dialog")
    user.find(kind=ui.button, marker="guided-skip").click()
    user.find(kind=ui.button, marker="guided-skip").click()
    sent = len(bench.submitted)
    user.find(kind=ui.button, marker="guided-save").click()
    assert dialog.value
    assert len(bench.submitted) == sent
    await user.should_see("flash record system")
    user.find(kind=ui.button, marker="guided-save-cancel").click()
    assert not dialog.value
    assert len(bench.submitted) == sent
    user.find(kind=ui.button, marker="guided-save").click()
    user.find(kind=ui.button, marker="guided-save-confirm").click()
    assert not dialog.value
    assert bench.submitted[sent:] == ["savedcd"]
    page.refresh()
    assert only(user, ui.label, "guided-save-result").text == (
        "Save DCD response status 0, success"
    )


async def test_the_summary_quotes_what_the_hub_stores_itself(user: User) -> None:
    await guided_page(user)
    note = only(user, ui.label, "guided-dcd-note").text
    assert "The hub keeps the data in RAM itself" in note
    assert "every 5 seconds" in note
    assert note.endswith("(1000-3927 §3.4)")


async def test_without_a_board_start_is_disabled_and_no_command_shows(
    user: User,
) -> None:
    page = await open_page(user, replay_sources(replayed()))
    start = only(user, ui.button, "guided-start")
    assert not start.enabled
    tips = [child for child in start if isinstance(child, ui.tooltip)]
    assert [tip.text for tip in tips] == [NO_BOARD]
    user.find(kind=ui.button, marker="guided-start").click()
    page.refresh()
    assert status(user).startswith("Start enables the accelerometer")
    assert not every(user, ui.dialog, marker="guided-save-dialog")
    texts = [label.text for label in every(user, ui.label)]
    for word in ("cfg", "cal ", "savedcd"):
        assert not any(word in text for text in texts), word


async def test_the_guided_widgets_are_sent_once_while_unchanged(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page, _, monitor = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    say(monitor, 1, 1_000_000, 2)
    page.refresh()
    spied: list[ui.element] = [
        only(user, ui.label, "guided-status"),
        only(user, ui.linear_progress, "step-hold-accelerometer"),
        only(user, ui.label, "step-state-accelerometer"),
        only(user, ui.element, "step-accelerometer"),
        only(user, ui.button, "guided-back"),
        only(user, ui.button, "guided-cancel"),
        only(user, ui.button, "calibrate"),
        only(user, ui.button, "tare"),
        *[
            child
            for marker in ("calibrate", "tare", "enable", "disable")
            for child in only(user, ui.button, marker)
            if isinstance(child, ui.tooltip)
        ],
    ]
    sent: list[ui.element] = []
    for element in spied:
        monkeypatch.setattr(element, "update", lambda e=element: sent.append(e))
    page.refresh()
    page.refresh()
    assert sent == []


LOCKED_WHILE_RUNNING = ("calibrate", "enable", "disable")


def enabled(user: User, marker: str) -> bool:
    return bool(only(user, ui.button, marker).enabled)


def tip_on(user: User, marker: str) -> bool:
    """Whether the button's flow tooltip is armed to show."""
    (tip,) = [
        child
        for child in only(user, ui.button, marker)
        if isinstance(child, ui.tooltip)
    ]
    assert "guided calibration" in tip.text
    return "no-parent-event" not in tip.props


async def test_the_controls_the_flow_would_disturb_are_off_while_it_runs(
    user: User,
) -> None:
    page, _, _ = await guided_page(user)
    for marker in (*LOCKED_WHILE_RUNNING, "tare"):
        assert enabled(user, marker), marker
        assert not tip_on(user, marker), marker
    assert enabled(user, "calget")
    bench_started = user.find(kind=ui.button, marker="guided-start")
    bench_started.click()
    # Preparing: the first command is out and the rest wait.
    assert status(user).startswith("Preparing the hub")
    for marker in (*LOCKED_WHILE_RUNNING, "tare"):
        assert not enabled(user, marker), marker
        assert tip_on(user, marker), marker
    assert enabled(user, "calget")
    prepare(page)
    # A step: the tare does not touch the calibration, so it is back.
    assert is_current(user, "accelerometer")
    for marker in LOCKED_WHILE_RUNNING:
        assert not enabled(user, marker), marker
    assert enabled(user, "tare")
    assert not tip_on(user, "tare")
    user.find(kind=ui.button, marker="guided-cancel").click()
    for marker in (*LOCKED_WHILE_RUNNING, "tare"):
        assert enabled(user, marker), marker
        assert not tip_on(user, marker), marker


async def test_the_controls_return_at_the_summary_and_lock_while_the_save_sends(
    user: User,
) -> None:
    page, bench, _ = await guided_page(user)
    bench.silent = "savedcd"
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    user.find(kind=ui.button, marker="guided-skip").click()
    user.find(kind=ui.button, marker="guided-skip").click()
    for marker in LOCKED_WHILE_RUNNING:
        assert enabled(user, marker), marker
    assert enabled(user, "guided-save")
    user.find(kind=ui.button, marker="guided-save").click()
    user.find(kind=ui.button, marker="guided-save-confirm").click()
    assert not enabled(user, "guided-save")
    assert only(user, ui.label, "guided-save-result").text == (
        "saving: sent 'savedcd', waiting for the bench to answer"
    )
    for marker in LOCKED_WHILE_RUNNING:
        assert not enabled(user, marker), marker
    page.refresh()
    assert enabled(user, "guided-save")
    assert only(user, ui.label, "guided-save-result").text == (
        "sent 'savedcd'; the Save DCD response has not arrived"
    )
    for marker in LOCKED_WHILE_RUNNING:
        assert enabled(user, marker), marker


async def test_a_step_stops_when_its_sensor_is_switched_off(user: User) -> None:
    page, bench, _ = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    bench.enabled.discard(1)
    page.refresh()
    assert status(user) == "Stopped: the accelerometer was switched off"
    assert enabled(user, "calibrate")


async def test_a_step_stops_when_the_hub_resets(user: User) -> None:
    page, _, monitor = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    monitor.on_line("# ready", 0.0)
    page.refresh()
    assert status(user) == (
        "Stopped: the bench printed '# ready', and the calibration settings do "
        "not persist across a hub reset (1000-3927 §3.1.1), so the routines "
        "are unconfirmed"
    )


async def test_the_wait_for_the_calibration_response_names_its_ways_out(
    user: User,
) -> None:
    page, bench, _ = await guided_page(user)
    bench.silent = "cal 1 0 1"
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    text = status(user)
    assert text.startswith("Preparing the hub: waiting for its calibration response")
    assert "no time limit" in text
    assert "Cancel" in text
    assert "Read calibration state" in text
    assert "matching response ends the wait" in text


async def test_the_wait_for_ready_is_not_shown_as_sending(user: User) -> None:
    page, bench, _ = await guided_page(user)
    bench.waiting = "cal 1 0 1"
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    assert status(user) == (
        "Preparing the hub, 4 of 4: waiting for the hub's '# ready' before 'cal 1 0 1'"
    )


async def test_a_silent_sensor_shows_that_it_is_not_reporting(user: User) -> None:
    page, _, monitor = await guided_page(user)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    state = only(user, ui.label, "step-state-accelerometer")
    assert state.text == "current step: the sensor is not reporting"
    say(monitor, 1, 1_000_000, 3)
    page.refresh()
    for time_us in (1_010_000, 1_020_000):
        say(monitor, 1, time_us, 3)
    page.refresh()
    assert state.text == "current step: high held 0.0 s of 2 s"


async def test_a_stalled_stream_reads_as_not_reporting_in_a_step(user: User) -> None:
    monitor = Monitor()
    bench = GuidedBench(monitor)
    clock = FakeClock()
    page = await open_page(user, board(monitor, bench), clock)
    user.find(kind=ui.button, marker="guided-start").click()
    prepare(page)
    say(monitor, 1, 1_000_000, 3)
    page.refresh()
    for time_us in (1_010_000, 1_020_000):
        say(monitor, 1, time_us, 3)
    page.refresh()
    state = only(user, ui.label, "step-state-accelerometer")
    assert state.text == "current step: high held 0.0 s of 2 s"
    clock.now += 6.0
    page.refresh()
    assert page.stall.text
    assert state.text == "current step: the sensor is not reporting"
