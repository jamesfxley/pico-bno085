# SPDX-License-Identifier: MIT
"""The guided calibration's flow logic, without the page."""

from dataclasses import replace
from pathlib import Path

from pico_gui_bno085._guide import (
    ACCELEROMETER,
    GYROSCOPE,
    HOLD_US,
    MAGNETOMETER,
    MAX_GAP_US,
    REPORT_INTERVAL_US,
    Guide,
    Result,
    Save,
    Stage,
)
from pico_gui_bno085.commands import MAX_RATE_HZ, cal, cfg, savedcd
from pico_gui_bno085.controller import Controller, ControllerState, Phase
from pico_gui_bno085.monitor import Monitor
from pico_gui_bno085.protocol import CalibrationStatus, Kind, Telemetry

DATA = Path(__file__).resolve().parent.parent / "data"


def routines(accel: bool, gyro: bool, mag: bool) -> CalibrationStatus:
    """Return the hub's calibration response with these routines on."""
    return CalibrationStatus(0, int(accel), int(gyro), int(mag), 0, 0)


# The hub's response to `cal 1 0 1`.
ACCEL_MAG = routines(True, False, True)


def idle(
    *,
    detail: str = "",
    enabled: frozenset[int] = frozenset({1, 2, 3}),
    phase: Phase = Phase.LIVE,
    in_flight: str | None = None,
    queued: int = 0,
) -> ControllerState:
    """Return a controller state with every flow sensor enabled at 100 Hz."""
    return ControllerState(
        phase,
        True,
        True,
        enabled,
        dict.fromkeys(enabled, REPORT_INTERVAL_US),
        detail,
        in_flight,
        queued,
    )


def prepared(accel: bool = True, gyro: bool = False, mag: bool = True) -> Guide:
    """Return a guide whose preparation every command passed."""
    guide = Guide()
    guide.start(accel, gyro, mag)
    while guide.poll(idle(), routines(accel, gyro, mag)) is not None:
        pass
    assert stage_of(guide) is Stage.STEP
    return guide


def stage_of(guide: Guide) -> Stage:
    """Return the guide's stage, read afresh after each call that moves it."""
    return guide.stage


def silent_of(guide: Guide) -> bool:
    """Return whether the guide reads its sensor as silent, read afresh."""
    return guide.silent


def locked_of(guide: Guide) -> bool:
    """Return whether the guide locks the bench, read afresh."""
    return guide.locked


def preparing_of(guide: Guide) -> bool:
    """Return whether the guide is preparing the hub, read afresh."""
    return guide.preparing


def save_of(guide: Guide) -> Save:
    """Return where the guide's save stands, read afresh."""
    return guide.save


def sample(sensor: int, time_us: int, accuracy: int, seq: int = 0) -> Telemetry:
    return Telemetry(Kind.V, sensor, seq, time_us, accuracy, (0.0, 0.0, 0.0))


def samples(sensor: int, accuracy: int, start_us: int, stop_us: int) -> list[Telemetry]:
    """Return one sample every 10 ms from `start_us` to `stop_us` inclusive."""
    return [
        sample(sensor, time_us, accuracy, seq)
        for seq, time_us in enumerate(range(start_us, stop_us + 1, 10_000))
    ]


def watch(guide: Guide, history: list[Telemetry], fresh: list[Telemetry]) -> None:
    """Show the guide the history, then the history with `fresh` added."""
    guide.observe(history)
    history.extend(fresh)
    guide.observe(history)


def steps_for(accel: bool, gyro: bool, mag: bool) -> tuple[int, ...]:
    guide = Guide()
    guide.start(accel, gyro, mag)
    return guide.steps


def test_the_steps_follow_the_switches_in_the_order_of_the_procedure() -> None:
    assert steps_for(True, False, True) == (ACCELEROMETER, MAGNETOMETER)
    assert steps_for(True, True, True) == (ACCELEROMETER, GYROSCOPE, MAGNETOMETER)
    assert steps_for(False, True, False) == (GYROSCOPE,)
    assert steps_for(False, False, True) == (MAGNETOMETER,)


def test_no_routine_switched_on_stops_with_nothing_sent() -> None:
    guide = Guide()
    guide.start(False, False, False)
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "switch on at least one calibration routine first"
    assert guide.poll(idle()) is None


def test_start_sends_the_three_reports_then_the_chosen_routines() -> None:
    guide = Guide()
    guide.start(True, False, True)
    sent = []
    while (command := guide.poll(idle(), ACCEL_MAG)) is not None:
        sent.append(command)
    assert sent == [
        cfg(0x01, REPORT_INTERVAL_US),
        cfg(0x02, REPORT_INTERVAL_US),
        cfg(0x03, REPORT_INTERVAL_US),
        cal(True, False, True),
    ]
    assert stage_of(guide) is Stage.STEP
    assert guide.current == ACCELEROMETER


def test_the_report_interval_is_within_each_sensors_maximum_rate() -> None:
    for sensor in (ACCELEROMETER, GYROSCOPE, MAGNETOMETER):
        assert MAX_RATE_HZ[sensor] >= 1_000_000 / REPORT_INTERVAL_US


def test_the_next_command_waits_while_the_last_is_in_flight_or_queued() -> None:
    guide = Guide()
    guide.start(True, False, True)
    first = guide.poll(idle())
    assert first == cfg(0x01, REPORT_INTERVAL_US)
    assert guide.poll(idle(in_flight=first.line)) is None
    assert guide.poll(idle(queued=1)) is None
    assert guide.sending == first.line
    assert guide.poll(idle()) == cfg(0x02, REPORT_INTERVAL_US)


def test_a_refused_command_stops_the_flow_with_its_reason() -> None:
    guide = Guide()
    guide.start(True, False, True)
    for _ in range(4):
        guide.poll(idle())
    refusal = "'cal 1 0 1' was refused: # err not_ready"
    assert guide.poll(idle(detail=refusal)) is None
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == refusal
    assert guide.poll(idle()) is None


def test_an_unconfirmed_cfg_stops_the_flow() -> None:
    guide = Guide()
    guide.start(True, False, True)
    guide.poll(idle(enabled=frozenset()))
    assert guide.poll(idle(enabled=frozenset())) is None
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "the bench did not confirm 'cfg 01 10000'"


def test_a_refused_command_path_stops_the_flow() -> None:
    guide = Guide()
    guide.start(True, False, True)
    guide.poll(idle())
    guide.poll(idle(phase=Phase.REFUSED, detail="cannot send 'cfg 01 10000': gone"))
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "cannot send 'cfg 01 10000': gone"


def test_a_command_the_host_refuses_stops_the_flow() -> None:
    guide = Guide()
    guide.start(True, False, True)
    guide.poll(idle())
    guide.refused("the bus never came up, so the bench takes no command")
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "the bus never came up, so the bench takes no command"
    assert guide.poll(idle()) is None


def test_an_older_refusal_of_the_same_line_is_not_this_ones() -> None:
    older = "'cal 1 0 1' was refused: # err not_ready"
    guide = Guide()
    guide.start(True, False, True)
    while guide.poll(idle(detail=older), ACCEL_MAG) is not None:
        pass
    assert stage_of(guide) is Stage.STEP


class Bench:
    """A real controller and monitor fed the lines a bench would print."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.monitor = Monitor()
        self.controller = Controller(self._send, "spi", reply_timeout=2.0)
        self.controller.start(0.0)
        for line in ("# bus spi", "# payload 1", "# ready"):
            self.say(line, 0.1)

    def _send(self, data: bytes) -> None:
        self.sent.append(data.decode("ascii").rstrip("\n"))

    def say(self, line: str, now: float) -> None:
        self.monitor.on_line(line, now)
        self.controller.on_line(line, now)

    def drive(self, guide: Guide, now: float) -> None:
        state = self.controller.state()
        command = guide.poll(state, self.monitor.snapshot().calibration)
        if command is not None:
            self.controller.submit(command, now)

    def enable_all(self, guide: Guide) -> None:
        """Answer the three `cfg` lines and the runs they start."""
        for index, sensor in enumerate((1, 2, 3)):
            self.drive(guide, 1.0 + index)
            assert self.sent[-1] == f"cfg 0{sensor} 10000"
            self.say("# ok", 1.1 + index)
            self.say("# run 1000", 1.2 + index)
            self.say("# done events=0", 1.3 + index)
            self.say("# run 1000", 1.4 + index)


def test_a_bench_refusal_through_the_controller_stops_the_flow() -> None:
    bench = Bench()
    guide = Guide()
    guide.start(True, False, True)
    bench.drive(guide, 0.2)
    bench.say("# err", 0.3)
    bench.drive(guide, 0.4)
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "'cfg 01 10000' was refused: # err"
    assert bench.sent[-1] == "cfg 01 10000"


def test_a_missing_reply_through_the_controller_stops_the_flow() -> None:
    bench = Bench()
    guide = Guide()
    guide.start(True, False, True)
    bench.enable_all(guide)
    bench.drive(guide, 5.0)
    assert bench.sent[-1] == "cal 1 0 1"
    bench.say("# done events=0", 5.5)
    bench.controller.tick(7.1)
    bench.drive(guide, 7.2)
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "no reply to 'cal 1 0 1' within 2 s"


def test_the_steps_wait_for_the_hubs_calibration_response() -> None:
    bench = Bench()
    guide = Guide()
    guide.start(True, False, True)
    bench.enable_all(guide)
    bench.drive(guide, 5.0)
    bench.say("# ok", 5.1)
    bench.drive(guide, 5.2)
    assert stage_of(guide) is Stage.PREPARING
    assert guide.awaiting_response
    bench.say("# cal status=0 accel=1 gyro=0 mag=1 planar=0 table=0", 5.3)
    bench.drive(guide, 5.4)
    assert stage_of(guide) is Stage.STEP
    assert not guide.awaiting_response


def test_a_calibration_response_that_differs_stops_the_flow() -> None:
    bench = Bench()
    guide = Guide()
    guide.start(True, False, True)
    bench.enable_all(guide)
    bench.drive(guide, 5.0)
    bench.say("# ok", 5.1)
    bench.say("# cal status=1 accel=0 gyro=0 mag=0 planar=0 table=0", 5.2)
    bench.drive(guide, 5.3)
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == (
        "the hub's calibration response does not match 'cal 1 0 1': "
        "status=1 accel=0 gyro=0 mag=0"
    )


def test_an_older_differing_calibration_response_is_waited_past() -> None:
    guide = Guide()
    guide.start(True, False, True)
    older = routines(False, False, False)
    for _ in range(4):
        guide.poll(idle(), older)
    assert guide.poll(idle(), older) is None
    assert stage_of(guide) is Stage.PREPARING
    guide.poll(idle(), ACCEL_MAG)
    assert stage_of(guide) is Stage.STEP


def test_a_step_passes_after_high_holds_for_two_seconds() -> None:
    guide = prepared()
    history = samples(1, 1, 0, 100_000)
    watch(guide, history, samples(1, 3, 110_000, 110_000 + HOLD_US - 10_000))
    assert guide.current == ACCELEROMETER
    assert guide.held_us == HOLD_US - 10_000
    history.append(sample(1, 110_000 + HOLD_US, 3))
    guide.observe(history)
    assert guide.current == MAGNETOMETER
    assert guide.results == {ACCELEROMETER: Result.HELD}


def test_a_drop_below_high_restarts_the_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 100_000)
    watch(guide, history, samples(1, 3, 110_000, 1_900_000))
    history.append(sample(1, 1_910_000, 2))
    guide.observe(history)
    assert guide.held_us == 0
    history.extend(samples(1, 3, 1_920_000, 1_920_000 + HOLD_US - 10_000))
    guide.observe(history)
    assert guide.current == ACCELEROMETER
    history.append(sample(1, 1_920_000 + HOLD_US, 3))
    guide.observe(history)
    assert guide.current == MAGNETOMETER


def test_a_drop_between_two_observations_restarts_the_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 0)
    fresh = samples(1, 3, 10_000, 2_500_000)
    fresh[100] = sample(1, fresh[100].time_us, 0)
    watch(guide, history, fresh)
    assert guide.current == ACCELEROMETER


def test_samples_from_before_the_step_do_not_count() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 3_000_000)
    guide.observe(history)
    assert guide.current == ACCELEROMETER
    assert guide.held_us == 0


def test_a_clock_restart_restarts_the_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 5_000_000, 5_000_000)
    watch(guide, history, samples(1, 3, 5_010_000, 6_500_000))
    history.extend(samples(1, 3, 0, 1_000_000))
    guide.observe(history)
    assert guide.current == ACCELEROMETER
    assert guide.held_us == 1_000_000


def test_back_skip_and_cancel() -> None:
    guide = prepared(gyro=True)
    guide.back()
    assert guide.current == ACCELEROMETER
    guide.skip()
    assert guide.current == GYROSCOPE
    assert guide.results == {ACCELEROMETER: Result.SKIPPED}
    guide.back()
    assert guide.current == ACCELEROMETER
    assert guide.results == {}
    guide.skip()
    guide.skip()
    guide.skip()
    assert stage_of(guide) is Stage.SUMMARY
    guide.back()
    assert guide.current == MAGNETOMETER
    assert MAGNETOMETER not in guide.results
    guide.cancel()
    assert stage_of(guide) is Stage.IDLE
    assert guide.steps == ()
    assert guide.poll(idle()) is None


def test_back_restarts_the_hold_of_the_step_it_returns_to() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 0)
    watch(guide, history, samples(1, 3, 10_000, 1_000_000))
    guide.skip()
    guide.back()
    assert guide.held_us == 0
    history.extend(samples(1, 3, 1_010_000, 2_500_000))
    guide.observe(history)
    assert guide.current == ACCELEROMETER


def test_the_summary_holds_each_steps_result() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 0)
    watch(guide, history, samples(1, 3, 10_000, 10_000 + HOLD_US))
    guide.skip()
    assert stage_of(guide) is Stage.SUMMARY
    assert guide.results == {
        ACCELEROMETER: Result.HELD,
        MAGNETOMETER: Result.SKIPPED,
    }
    assert Result.HELD.value == "reached high and held"


def test_the_save_is_offered_only_at_the_summary_and_sent_only_on_request() -> None:
    guide = prepared()
    assert not guide.can_save()
    guide.confirm_save("")
    assert guide.poll(idle(), ACCEL_MAG) is None
    guide.skip()
    guide.skip()
    assert guide.can_save()
    assert guide.poll(idle()) is None
    guide.confirm_save("")
    assert save_of(guide) is Save.SENDING
    assert guide.poll(idle()) == savedcd()
    assert guide.save_text("") == (
        "saving: sent 'savedcd', waiting for the bench to answer"
    )
    assert guide.poll(idle()) is None
    assert save_of(guide) is Save.SENT
    sent_only = "sent 'savedcd'; the Save DCD response has not arrived"
    assert guide.save_text("") == sent_only
    assert "# ok" not in sent_only
    assert guide.save_text("# dcd status=0") == ("Save DCD response status 0, success")
    assert guide.save_text("# dcd status=4") == (
        "Save DCD response status 4, the save failed"
    )


def test_an_earlier_save_response_is_not_this_ones() -> None:
    guide = prepared()
    guide.skip()
    guide.skip()
    guide.confirm_save("# dcd status=0")
    guide.poll(idle())
    guide.poll(idle())
    assert guide.save_text("# dcd status=0") == (
        "sent 'savedcd'; the Save DCD response has not arrived"
    )


def test_a_refused_save_shows_the_reply_and_keeps_the_summary() -> None:
    guide = prepared()
    guide.skip()
    guide.skip()
    guide.confirm_save("")
    guide.poll(idle())
    guide.poll(idle(detail="'savedcd' was refused: # err busy"))
    assert stage_of(guide) is Stage.SUMMARY
    assert save_of(guide) is Save.FAILED
    assert guide.save_text("") == ("the save failed: 'savedcd' was refused: # err busy")
    assert guide.can_save()


def test_back_waits_while_the_save_is_sent() -> None:
    guide = prepared()
    guide.skip()
    guide.skip()
    guide.confirm_save("")
    guide.back()
    assert stage_of(guide) is Stage.SUMMARY


def test_a_recording_that_never_reaches_high_holds_no_step() -> None:
    # The hub-reset excerpt is the recording whose magnetometer accuracy
    # changes, from unreliable to medium; no recording in the test data
    # reaches high.
    monitor = Monitor()
    guide = prepared(accel=False, gyro=False, mag=True)
    for line in (DATA / "hub-reset-excerpt.txt").read_text("ascii").splitlines():
        monitor.on_line(line, 0.0)
        guide.observe(monitor.history(MAGNETOMETER))
        assert guide.held_us == 0
    assert {sample.accuracy for sample in monitor.history(MAGNETOMETER)} == {0, 2}
    assert guide.current == MAGNETOMETER


REFUSED_SAVE = "'savedcd' was refused: # err busy"


def summary_guide() -> Guide:
    """Return a guide at the summary with every step skipped."""
    guide = prepared()
    guide.skip()
    guide.skip()
    return guide


DOUBT = (
    "sent 'savedcd'; the bench's answer cannot be told from its earlier "
    f"refusal (“{REFUSED_SAVE}”), and the Save DCD response has not arrived"
)


def refuse_first_save(guide: Guide) -> None:
    """Send the save once and have the controller refuse it."""
    guide.confirm_save("")
    assert guide.poll(idle()) == savedcd()
    assert guide.poll(idle(detail=REFUSED_SAVE)) is None
    assert save_of(guide) is Save.FAILED


def test_a_first_save_refusal_reads_as_failed() -> None:
    guide = summary_guide()
    refuse_first_save(guide)
    assert guide.save_text("") == f"the save failed: {REFUSED_SAVE}"
    assert guide.can_save()


def test_a_retry_that_leaves_the_refusal_unchanged_reads_as_unsettled() -> None:
    guide = summary_guide()
    refuse_first_save(guide)
    guide.confirm_save("")
    assert guide.poll(idle(detail=REFUSED_SAVE)) == savedcd()
    assert guide.poll(idle(detail=REFUSED_SAVE)) is None
    assert save_of(guide) is Save.SENT
    assert guide.save_text("") == DOUBT
    assert guide.can_save()


def test_a_retry_refused_in_other_words_reads_as_failed() -> None:
    guide = summary_guide()
    refuse_first_save(guide)
    guide.confirm_save("")
    assert guide.poll(idle(detail=REFUSED_SAVE)) == savedcd()
    other = "'savedcd' was refused: # err not_ready"
    assert guide.poll(idle(detail=other)) is None
    assert save_of(guide) is Save.FAILED
    assert guide.save_text("") == f"the save failed: {other}"


def test_a_save_response_after_a_refusal_shows_the_response() -> None:
    guide = summary_guide()
    refuse_first_save(guide)
    guide.confirm_save("")
    guide.poll(idle(detail=REFUSED_SAVE))
    guide.poll(idle(in_flight="savedcd", detail=REFUSED_SAVE))
    assert guide.save_text("# dcd status=0") == "Save DCD response status 0, success"


def test_an_unchanged_detail_that_is_no_refusal_leaves_no_doubt() -> None:
    guide = summary_guide()
    note = "waiting for the hub to be ready for 'cal 1 0 1'"
    guide.confirm_save("")
    assert guide.poll(idle(detail=note)) == savedcd()
    assert guide.poll(idle(detail=note)) is None
    assert save_of(guide) is Save.SENT
    assert guide.save_text("") == (
        "sent 'savedcd'; the Save DCD response has not arrived"
    )


def test_a_new_attempt_forgets_the_earlier_doubt() -> None:
    guide = summary_guide()
    refuse_first_save(guide)
    guide.confirm_save("")
    guide.poll(idle(detail=REFUSED_SAVE))
    guide.poll(idle(detail=REFUSED_SAVE))
    assert guide.save_text("") == DOUBT
    guide.confirm_save("")
    assert (
        guide.save_text("") == "saving: sent 'savedcd', waiting for the bench to answer"
    )
    guide.poll(idle())
    guide.poll(idle(detail=""))
    assert (
        guide.save_text("") == "sent 'savedcd'; the Save DCD response has not arrived"
    )


def saving_bench() -> tuple[Bench, Guide]:
    """Return a bench and a guide at the summary, with a calibration response."""
    bench = Bench()
    guide = Guide()
    guide.start(True, False, True)
    bench.enable_all(guide)
    bench.drive(guide, 5.0)
    bench.say("# ok", 5.1)
    bench.say("# cal status=0 accel=1 gyro=0 mag=1 planar=0 table=0", 5.2)
    bench.drive(guide, 5.3)
    guide.skip()
    guide.skip()
    return bench, guide


def attempt_save(bench: Bench, guide: Guide, answer: str, at: float) -> None:
    """Confirm the save, let the bench print `answer` and let the guide read it."""
    guide.confirm_save(bench.monitor.snapshot().response_line)
    bench.drive(guide, at)
    assert bench.sent[-1] == "savedcd"
    bench.say(answer, at + 0.1)
    bench.drive(guide, at + 0.2)


def test_a_save_refused_then_accepted_through_the_controller_is_not_a_failure() -> None:
    bench, guide = saving_bench()
    attempt_save(bench, guide, "# err busy", 6.0)
    assert save_of(guide) is Save.FAILED
    assert guide.save_text("") == f"the save failed: {REFUSED_SAVE}"
    attempt_save(bench, guide, "# ok", 7.0)
    assert save_of(guide) is Save.SENT
    text = guide.save_text(bench.monitor.snapshot().response_line)
    assert text == DOUBT
    assert "failed" not in text
    assert guide.can_save()
    bench.say("# dcd status=0", 7.5)
    shown = guide.save_text(bench.monitor.snapshot().response_line)
    assert shown == "Save DCD response status 0, success"


def test_a_save_refused_twice_through_the_controller_claims_no_acceptance() -> None:
    bench, guide = saving_bench()
    attempt_save(bench, guide, "# err busy", 6.0)
    attempt_save(bench, guide, "# err busy", 7.0)
    text = guide.save_text(bench.monitor.snapshot().response_line)
    assert text == DOUBT
    assert "success" not in text
    assert "# ok" not in text
    assert guide.can_save()


def test_a_save_refused_twice_in_other_words_reads_as_failed() -> None:
    bench, guide = saving_bench()
    attempt_save(bench, guide, "# err busy", 6.0)
    attempt_save(bench, guide, "# err not_ready", 7.0)
    assert save_of(guide) is Save.FAILED
    assert guide.save_text("") == (
        "the save failed: 'savedcd' was refused: # err not_ready"
    )


def test_a_calibration_response_with_a_failed_status_fails_the_step() -> None:
    guide = Guide()
    guide.start(True, False, True)
    for _ in range(4):
        guide.poll(idle())
    assert guide.poll(idle(), CalibrationStatus(1, 1, 0, 1, 0, 0)) is None
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == (
        "the hub's calibration response does not match 'cal 1 0 1': "
        "status=1 accel=1 gyro=0 mag=1"
    )


def test_a_refused_path_stops_with_its_detail_or_a_default() -> None:
    for detail, reason in (
        ("the bus did not answer", "the bus did not answer"),
        ("", "the command path was refused"),
    ):
        guide = Guide()
        guide.start(True, False, True)
        guide.poll(idle())
        guide.poll(idle(phase=Phase.REFUSED, detail=detail))
        assert stage_of(guide) is Stage.STOPPED
        assert guide.reason == reason


def test_a_gap_longer_than_the_limit_ends_the_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 0)
    guide.observe(history)
    history.extend([sample(1, 10_000, 3), sample(1, 10_010_000, 3)])
    guide.observe(history)
    assert guide.current == ACCELEROMETER
    assert guide.held_us == 0


def test_a_gap_at_the_limit_does_not_end_the_hold() -> None:
    guide = prepared()
    history = [sample(1, 0, 3)]
    guide.observe(history)
    history.extend(
        sample(1, step * MAX_GAP_US, 3) for step in range(1, HOLD_US // MAX_GAP_US)
    )
    guide.observe(history)
    assert guide.held_us == HOLD_US - 2 * MAX_GAP_US
    history.extend([sample(1, HOLD_US, 3), sample(1, HOLD_US + MAX_GAP_US, 3)])
    guide.observe(history)
    assert guide.current == MAGNETOMETER


def test_a_gap_one_microsecond_over_the_limit_ends_the_hold() -> None:
    guide = prepared()
    history = [sample(1, 0, 3)]
    guide.observe(history)
    history.append(sample(1, MAX_GAP_US, 3))
    guide.observe(history)
    assert guide.held_us == 0
    history.append(sample(1, 2 * MAX_GAP_US + 1, 3))
    guide.observe(history)
    assert guide.held_us == 0


def test_a_history_that_lost_the_last_sample_ends_the_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 0)
    watch(guide, history, samples(1, 3, 10_000, 1_500_000))
    assert guide.held_us == 1_490_000
    gone = samples(1, 3, 1_600_000, 1_700_000)
    guide.observe(gone)
    assert guide.held_us == 0
    gone.extend(samples(1, 3, 1_710_000, 2_600_000))
    guide.observe(gone)
    assert guide.current == ACCELEROMETER


def test_a_backward_step_ends_the_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 1_000_000, 1_000_000)
    watch(guide, history, samples(1, 3, 1_010_000, 2_000_000))
    assert guide.held_us == 990_000
    history.append(sample(1, 1_990_000, 3))
    guide.observe(history)
    assert guide.held_us == 0
    history.append(sample(1, 2_000_000, 3))
    guide.observe(history)
    assert guide.held_us == 10_000


def test_a_sensor_that_is_not_reporting_shows_no_hold() -> None:
    guide = prepared()
    history = samples(1, 3, 0, 0)
    watch(guide, history, samples(1, 3, 10_000, 1_000_000))
    assert guide.held_us == 990_000
    assert not silent_of(guide)
    guide.observe(history, reporting=False)
    assert silent_of(guide)
    assert guide.held_us == 0
    guide.observe(history, reporting=True)
    assert not silent_of(guide)
    assert guide.held_us == 0


def test_a_step_stops_when_its_sensor_is_switched_off() -> None:
    guide = prepared()
    assert guide.poll(idle(enabled=frozenset({2, 3})), ACCEL_MAG) is None
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "the accelerometer was switched off"
    assert not locked_of(guide)


def test_a_step_stops_when_the_hub_was_reset() -> None:
    guide = prepared()
    assert guide.poll(idle(), None) is None
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == (
        "the bench printed '# ready', and the calibration settings do not "
        "persist across a hub reset (1000-3927 §3.1.1), so the routines are "
        "unconfirmed"
    )


def test_a_step_stops_when_the_hub_reports_other_routines() -> None:
    guide = prepared()
    guide.poll(idle(), routines(False, False, True))
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == (
        "the hub's calibration response no longer reports the routines "
        "chosen: status=0 accel=0 gyro=0 mag=1"
    )


def test_a_step_stops_when_the_command_path_is_no_longer_live() -> None:
    guide = prepared()
    guide.poll(idle(phase=Phase.CONNECTING), ACCEL_MAG)
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == "the command path is no longer live"


def test_a_later_step_watches_its_own_sensor() -> None:
    guide = prepared()
    guide.skip()
    assert guide.current == MAGNETOMETER
    assert guide.poll(idle(enabled=frozenset({3})), ACCEL_MAG) is None
    assert stage_of(guide) is Stage.STEP
    guide.poll(idle(enabled=frozenset({1})), ACCEL_MAG)
    assert guide.reason == "the magnetometer was switched off"


def test_the_flow_locks_the_bench_while_it_runs_and_the_save_sends() -> None:
    guide = Guide()
    assert not locked_of(guide)
    guide.start(True, False, True)
    assert locked_of(guide)
    assert preparing_of(guide)
    while guide.poll(idle(), ACCEL_MAG) is not None:
        pass
    assert locked_of(guide)
    assert not preparing_of(guide)
    guide.skip()
    guide.skip()
    assert not locked_of(guide)
    guide.confirm_save("")
    assert locked_of(guide)
    guide.poll(idle(), ACCEL_MAG)
    guide.poll(idle(), ACCEL_MAG)
    assert not locked_of(guide)
    guide.cancel()
    assert not locked_of(guide)


def test_the_wait_for_ready_is_told_from_a_send() -> None:
    guide = Guide()
    guide.start(True, False, True)
    for _ in range(3):
        guide.poll(idle())
    assert guide.poll(idle()) == cal(True, False, True)
    waiting = replace(
        idle(
            queued=1,
            detail="waiting for the hub to be ready for 'cal 1 0 1'",
        ),
        ready=False,
    )
    assert guide.poll(waiting) is None
    assert guide.awaiting_ready
    assert guide.poll(idle(queued=1, detail=waiting.detail)) is None
    assert not guide.awaiting_ready


def test_the_gap_limit_is_ten_report_intervals_of_100_ms() -> None:
    assert MAX_GAP_US == 100_000
    assert MAX_GAP_US == 10 * REPORT_INTERVAL_US


def test_a_refused_command_path_stops_a_step_with_the_controllers_detail() -> None:
    guide = prepared()
    detail = "'cal 1 0 1' was refused: # err not_ready"
    guide.poll(idle(phase=Phase.REFUSED, detail=detail), ACCEL_MAG)
    assert stage_of(guide) is Stage.STOPPED
    assert guide.reason == detail


def test_a_refused_command_path_without_a_detail_stops_a_step_with_a_reason() -> None:
    guide = prepared()
    guide.poll(idle(phase=Phase.REFUSED), ACCEL_MAG)
    assert guide.reason == "the command path was refused"


def test_a_command_in_flight_is_not_a_wait_for_ready() -> None:
    guide = Guide()
    guide.start(True, False, True)
    for _ in range(3):
        guide.poll(idle())
    assert guide.poll(idle()) == cal(True, False, True)
    held = replace(
        idle(
            in_flight="cal 1 0 1",
            detail="waiting for the hub to be ready for 'cal 1 0 1'",
        ),
        ready=False,
    )
    assert guide.poll(held) is None
    assert not guide.awaiting_ready
