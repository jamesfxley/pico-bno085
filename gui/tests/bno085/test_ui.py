# SPDX-License-Identifier: MIT
"""The page under NiceGUI's headless user simulation."""

import re
from collections.abc import Iterable
from pathlib import Path
from typing import TypeVar, cast

import pytest
from nicegui import ElementFilter, ui
from nicegui.testing import User

from pico_gui._bar import STATE_ICONS
from pico_gui.session import State, Status
from pico_gui.shell import REFRESH_INTERVAL_SECONDS
from pico_gui.theme import STATE_COLOURS
from pico_gui_bno085 import panel
from pico_gui_bno085._look import (
    ACCURACY_TONES,
    AXIS_ALPHAS,
    MUTED_TONE,
    NO_READING,
    euler_readouts,
    sensor_colour,
)
from pico_gui_bno085.commands import DeviceCommand, cal, calget, cfg, off, tare
from pico_gui_bno085.controller import ControllerState, Phase
from pico_gui_bno085.monitor import Monitor
from pico_gui_bno085.orientation import orientation_of
from pico_gui_bno085.panel import (
    ACCURACY_NAMES,
    NO_BOARD,
    CommandSurface,
    RecordingSurface,
    ReplaySurface,
    Sources,
    convention_text,
    missing_rotation_text,
    motion_options,
    motion_window_text,
    no_motion_text,
    reference_text,
    rotation_options,
    summary,
)

DATA = Path(__file__).resolve().parent.parent / "data"

T = TypeVar("T", bound=ui.element)

# One sample of each rotation kind (LP-6), as a board prints them.
ROTATION_LINES = (
    "# run 3000",
    "Q,5,0,1000000,3,0.24121,-0.03625,0.03137,-0.96930,3.14160",
    "R,8,0,1010000,3,0.99884,-0.03918,-0.02765,0.00110",
    "G,42,0,1020000,0,0.99884,-0.03918,-0.02765,0.00110,0.00879,-0.00293,-0.00488",
)


def replayed() -> Monitor:
    """Return a monitor that has read the recording."""
    monitor = Monitor()
    for line in (DATA / "session.txt").read_text(encoding="ascii").splitlines():
        monitor.on_line(line, 0.0)
    return monitor


def fed(lines: Iterable[str]) -> Monitor:
    """Return a monitor that has read `lines`."""
    monitor = Monitor()
    for line in lines:
        monitor.on_line(line, 0.0)
    return monitor


class FakeCommands:
    """A command surface that records what the page submits and retries."""

    def __init__(self) -> None:
        self.submitted: list[DeviceCommand] = []
        self.retries = 0
        self.phase = Phase.LIVE
        self.enabled = frozenset({0x05})
        self.commanded = {0x05: 10_000}

    def submit(self, command: DeviceCommand) -> None:
        self.submitted.append(command)

    def retry(self) -> None:
        self.retries += 1

    def state(self) -> ControllerState:
        return ControllerState(
            self.phase,
            True,
            False,
            self.enabled,
            self.commanded,
            "",
            None,
            0,
        )

    def surface(self) -> CommandSurface:
        return CommandSurface(
            submit=self.submit,
            state=self.state,
            retry=self.retry,
        )


class FakeReplay:
    """A replay surface that records the holds and restarts."""

    def __init__(self) -> None:
        self._held = False
        self.restarts = 0

    def held(self) -> bool:
        return self._held

    def surface(self) -> ReplaySurface:
        return ReplaySurface(
            pause=self.pause,
            resume=self.resume,
            restart=self.restart,
            progress=lambda: 0.5,
            paused=self.held,
        )

    def pause(self) -> None:
        self._held = True

    def resume(self) -> None:
        self._held = False

    def restart(self) -> None:
        self.restarts += 1


class FakeRecording:
    """A recording surface that records the starts and stops."""

    def __init__(self) -> None:
        self.active = False
        self.calls: list[str] = []
        self.message = ""

    def surface(self) -> RecordingSurface:
        return RecordingSurface(
            start=self.start,
            stop=self.stop,
            active=lambda: self.active,
            name=lambda: "session-20261125-160000.txt",
            failure=lambda: self.message,
        )

    def start(self) -> None:
        self.active = True
        self.message = ""
        self.calls.append("start")

    def stop(self) -> None:
        self.active = False
        self.message = "recording saved to session-20261125-160000.txt: 12 lines"
        self.calls.append("stop")


class FakeClock:
    """A clock a test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def open_page(
    user: User,
    sources: Sources,
    clock: FakeClock | None = None,
) -> panel.Page:
    """Build the page over `sources`, open it and return its handle."""
    pages: list[panel.Page] = []

    @ui.page("/")
    def build() -> None:
        if clock is None:
            pages.append(panel.build_page(sources))
        else:
            pages.append(panel.Page(sources, clock))

    await user.open("/")
    page = pages[0]
    page.refresh()
    return page


async def test_the_page_renders_the_replayed_stream(user: User) -> None:
    monitor = replayed()
    replay = FakeReplay()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED, "", 100, 0),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=replay.surface(),
        recording=None,
    )
    page = await open_page(user, sources)
    await user.should_see("replay session.txt")
    await user.should_see(NO_BOARD)
    await user.should_see("replay at 50%")
    # The recording carries a `# cal` response, so the panel decodes it.
    await user.should_see("status 0 (0 is success); accelerometer on")
    await user.should_see("last command response: # dcd status=0")
    await user.should_see(summary(monitor.snapshot()))
    assert [row["sensor"] for row in page.sensors.rows] == [
        "Accelerometer (0x01)",
        "Gyroscope (0x02)",
        "Magnetometer (0x03)",
        "Linear acceleration (0x04)",
        "Rotation vector (0x05)",
        "Gravity (0x06)",
        "Uncalibrated gyroscope (0x07)",
        "Game rotation vector (0x08)",
        "Geomagnetic rotation vector (0x09)",
        "Uncalibrated magnetometer (0x0F)",
        "ARVR-stabilised rotation vector (0x28)",
        "ARVR-stabilised game rotation vector (0x29)",
        "Gyro-integrated rotation vector (0x2A)",
    ]
    health = {row["sensor"]: row for row in page.health.rows}
    assert health["Gyro-integrated rotation vector (0x2A)"]["nominal"].endswith(
        "(observed)",
    )


async def test_every_command_control_is_disabled_in_a_replay(user: User) -> None:
    monitor = replayed()
    commands = FakeCommands()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=None,
    )
    await open_page(user, sources)
    for marker in ("enable", "disable", "tare", "calibrate", "calget"):
        found = user.find(kind=ui.button, marker=marker)
        assert found.elements, marker
        for element in found.elements:
            assert not element.enabled, marker
    user.find(kind=ui.button, marker="tare").click()
    assert commands.submitted == []


async def test_the_tare_control_sends_the_selected_axes_and_basis(user: User) -> None:
    monitor = replayed()
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    await user.should_see("commands: live")
    page.axes.value = 0x4
    page.basis.value = 2
    user.find(kind=ui.button, marker="tare").click()
    assert commands.submitted == [tare(0x4, 2)]


async def test_the_enable_control_sends_the_sensor_and_interval(user: User) -> None:
    monitor = replayed()
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    page.sensor_choice.value = 0x05
    page.interval.value = 5_000.0
    user.find(kind=ui.button, marker="enable").click()
    assert commands.submitted == [cfg(0x05, 5_000)]
    user.find(kind=ui.button, marker="disable").click()
    assert commands.submitted == [cfg(0x05, 5_000), off(0x05)]


async def test_a_refused_interval_is_a_note_and_nothing_is_sent(user: User) -> None:
    monitor = replayed()
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    page.interval.value = 2.5
    user.find(kind=ui.button, marker="enable").click()
    assert commands.submitted == []
    await user.should_see("whole number of microseconds")


async def test_the_calibration_controls_send_the_switches(user: User) -> None:
    monitor = replayed()
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    await open_page(user, sources)
    user.find(kind=ui.switch, marker="mag").click()
    user.find(kind=ui.button, marker="calibrate").click()
    assert commands.submitted == [cal(True, False, False)]
    user.find(kind=ui.switch, marker="gyro").click()
    user.find(kind=ui.button, marker="calibrate").click()
    assert commands.submitted[-1] == cal(True, True, False)
    user.find(kind=ui.button, marker="calget").click()
    assert commands.submitted[-1] == calget()


async def test_the_replay_controls_hold_and_restart(user: User) -> None:
    monitor = replayed()
    replay = FakeReplay()
    recording = FakeRecording()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=replay.surface(),
        recording=recording.surface(),
    )
    page = await open_page(user, sources)
    user.find(kind=ui.button, marker="hold").click()
    assert replay.held()
    page.refresh()
    await user.should_see("replay at 50%, held")
    user.find(kind=ui.button, marker="hold").click()
    assert not replay.held()
    user.find(kind=ui.button, marker="restart").click()
    assert replay.restarts == 1


async def test_the_recording_controls_start_and_stop(user: User) -> None:
    monitor = replayed()
    recording = FakeRecording()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=recording.surface(),
    )
    page = await open_page(user, sources)
    user.find(kind=ui.button, marker="record-start").click()
    assert recording.calls == ["start"]
    page.refresh()
    await user.should_see("recording to session-20261125-160000.txt")
    # A recording that runs has its Start control disabled, so a second
    # recording cannot be started over it.
    start = next(iter(user.find(kind=ui.button, marker="record-start").elements))
    assert not start.enabled
    user.find(kind=ui.button, marker="record-stop").click()
    assert recording.calls == ["start", "stop"]
    page.refresh()
    assert start.enabled
    # After Stop the tab names the file written and its line count, until
    # the next recording starts.
    await user.should_see(
        "recording saved to session-20261125-160000.txt: 12 lines",
    )
    user.find(kind=ui.button, marker="record-start").click()
    page.refresh()
    await user.should_see("recording to session-20261125-160000.txt")
    await user.should_not_see("12 lines")


async def test_the_retry_control_is_offered_only_while_refused(user: User) -> None:
    monitor = replayed()
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    retry = next(iter(user.find(kind=ui.button, marker="retry").elements))
    # A live session offers no retry, and the control is not even built for
    # a replay.
    assert not retry.enabled
    user.find(kind=ui.button, marker="retry").click()
    assert commands.retries == 0
    commands.phase = Phase.REFUSED
    page.refresh()
    await user.should_see("commands: refused")
    assert retry.enabled
    user.find(kind=ui.button, marker="retry").click()
    assert commands.retries == 1


async def test_the_orientation_panel_renders_and_the_scene_follows_the_maths(
    user: User,
) -> None:
    monitor = fed(ROTATION_LINES)
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=None,
    )
    page = await open_page(user, sources)
    await user.should_see("Attitude")
    await user.should_see(reference_text(0x05))
    # The scene object carries the rotation matrix of the known sample,
    # written out here: the quaternion (0.24121, -0.03625, 0.03137,
    # -0.96930), normalised, turned into the matrix rotate_R takes.
    turn = (
        (-0.8810100708959423, 0.4653247280883376, 0.08540581016208505),
        (-0.4698732739562027, -0.8816700269872375, -0.04332516513533198),
        (0.055139472264491715, -0.07829981444319806, 0.9954038264224998),
    )
    assert [list(row) for row in turn] == page.board.R
    await user.should_see("yaw -151.93°, pitch -3.16°, roll -4.50°")
    # The device axes are drawn and labelled as part of the board group.
    labels = [
        obj.args[0] for obj in page.board.children if isinstance(obj.args[0], str)
    ]
    assert labels == ["X", "Y", "Z"]


async def test_switching_the_rotation_source_turns_the_board(user: User) -> None:
    monitor = fed(ROTATION_LINES)
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    page.rotation_choice.value = 0x08
    page.refresh()
    await user.should_see(reference_text(0x08))
    # The written-out rotation of the known game sample, (0.99884,
    # -0.03918, -0.02765, 0.00110): a small turn about X and Y.
    turned = (
        (0.9984685076636275, -3.079454966731449e-05, -0.05532303548852197),
        (0.004364179898429098, 0.9969273803552756, 0.07820966840347618),
        (0.05515064041135604, -0.07833133057508512, 0.9954007281052963),
    )
    assert [list(row) for row in turned] == page.board.R
    # Choosing a source asks the board for nothing.
    assert commands.submitted == []
    assert set(rotation_options()) == {0x05, 0x08, 0x2A}


async def test_a_replay_source_without_samples_waits_for_the_recording(
    user: User,
) -> None:
    monitor = fed(ROTATION_LINES[:2])
    page = await open_page(user, replay_sources(monitor))
    page.rotation_choice.value = 0x2A
    page.refresh()
    # A replay has no board to command, so nothing asks to enable a sensor.
    assert page.orientation_state.text == (
        "no samples of Gyro-integrated rotation vector (0x2A) in the recording so far"
    )
    await user.should_see("no samples of Gyro-integrated rotation vector (0x2A) yet")


async def test_a_board_source_without_samples_names_the_sensor_to_enable(
    user: User,
) -> None:
    commands = FakeCommands()
    page = await open_page(user, live_sources(fed(ROTATION_LINES[:2]), commands))
    page.rotation_choice.value = 0x2A
    page.refresh()
    assert page.orientation_state.text == missing_rotation_text(0x2A)
    # A source this session already enabled is only waiting for a sample.
    commands.enabled = frozenset({0x2A})
    page.refresh()
    assert page.orientation_state.text == (
        "no samples of Gyro-integrated rotation vector (0x2A) yet; it is enabled"
    )


async def test_the_motion_plots_follow_the_fed_samples(user: User) -> None:
    monitor = fed(
        f"V,1,{index},{4_000_000 + index * 250_000},2,0.10000,-0.20000,9.80000"
        for index in range(4)
    )
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=None,
    )
    clock = FakeClock()
    page = await open_page(user, sources, clock)
    chart = page.motion[0x01]
    series = cast("list[dict[str, object]]", chart.options["series"])
    assert [entry["name"] for entry in series] == ["x", "y", "z"]
    for axis, value in enumerate((0.1, -0.2, 9.8)):
        data = cast("list[list[float]]", series[axis]["data"])
        assert data == [
            [pytest.approx(4.0 + index * 0.25), pytest.approx(value)]
            for index in range(4)
        ]
    # A refresh without a new sample leaves the chart alone.
    chart.options["series"][0]["name"] = "sentinel"
    page.refresh()
    assert chart.options["series"][0]["name"] == "sentinel"
    # A new sample redraws it.
    monitor.on_line("V,1,4,5000000,2,0.10000,-0.20000,9.80000", 0.0)
    clock.now += panel.CHART_INTERVAL_SECONDS
    page.refresh()
    assert chart.options["series"][0]["name"] == "x"
    data = cast("list[list[float]]", chart.options["series"][0]["data"])
    assert data[-1] == [pytest.approx(5.0), pytest.approx(0.1)]


async def test_a_plot_without_samples_says_so_with_its_sensor(user: User) -> None:
    monitor = fed(
        (
            "Q,5,0,1000000,3,0.24121,-0.03625,0.03137,-0.96930,3.14160",
            "V,1,0,1000000,2,0.10000,-0.20000,9.80000",
        ),
    )
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=None,
    )
    page = await open_page(user, sources)
    await user.should_see(motion_window_text(0x01))
    assert page.motion_notes[0x01].text == motion_window_text(0x01)
    await user.should_see(no_motion_text(0x02))
    await user.should_see(no_motion_text(0x03))


async def test_nothing_on_the_new_panels_sends_a_command(user: User) -> None:
    monitor = fed(ROTATION_LINES)
    commands = FakeCommands()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    for sensor in (0x05, 0x08, 0x2A):
        page.rotation_choice.value = sensor
        page.refresh()
    assert commands.submitted == []


async def test_a_legacy_e_line_does_not_stop_the_page_refresh(user: User) -> None:
    """An E line in a plotted sensor's history leaves the page alive.

    The plots draw only payload lines (LP-6), so the legacy lines are
    skipped and every section `refresh` updates after them — the
    calibration, the response, the recording, the replay and the status
    line — still moves.
    """
    monitor = fed(
        (
            "# run 3000",
            "V,1,0,1000000,2,0.10000,-0.20000,9.80000",
            "E,1,1,1002000,3",
            "E,2,0,1003000,0",
            "E,3,0,1004000,0",
            "# cal status=0 accel=1 gyro=1 mag=1 planar=0 table=0",
            "# dcd status=0",
        ),
    )
    recording = FakeRecording()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=recording.surface(),
    )
    page = await open_page(user, sources)
    chart = page.motion[0x01]
    data = cast("list[list[float]]", chart.options["series"][0]["data"])
    assert data == [[pytest.approx(1.0), pytest.approx(0.1)]]
    await user.should_see(no_motion_text(0x02))
    await user.should_see(no_motion_text(0x03))
    await user.should_see("status 0 (0 is success); accelerometer on")
    await user.should_see("last command response: # dcd status=0")
    await user.should_see("replay at 50%")
    await user.should_see("not recording")
    await user.should_see(summary(monitor.snapshot()))
    recording.start()
    page.refresh()
    await user.should_see("recording to session-20261125-160000.txt")


async def test_a_rotation_source_whose_latest_line_is_legacy_reads_no_orientation(
    user: User,
) -> None:
    """The latest sample can be an E line with no quaternion (LP-4).

    The readouts say the sample carries no orientation rather than
    raising, and the board keeps the turn of the payload line before it.
    """
    monitor = fed(
        ("Q,5,0,1000000,3,0.24121,-0.03625,0.03137,-0.96930,3.14160",),
    )
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=None,
    )
    page = await open_page(user, sources)
    turn = (
        (-0.8810100708959423, 0.4653247280883376, 0.08540581016208505),
        (-0.4698732739562027, -0.8816700269872375, -0.04332516513533198),
        (0.055139472264491715, -0.07829981444319806, 0.9954038264224998),
    )
    assert [list(row) for row in turn] == page.board.R
    monitor.on_line("E,5,1,1002000,0", 0.0)
    page.refresh()
    await user.should_see("the latest sample carries no orientation")
    assert [list(row) for row in turn] == page.board.R


async def test_the_page_timer_runs_at_the_refresh_interval(user: User) -> None:
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=Monitor().snapshot,
        history=Monitor().history,
        tick=lambda: None,
        commands=None,
        replay=None,
        recording=None,
    )
    await open_page(user, sources)
    assert user.client is not None
    timers = [
        element
        for element in user.client.elements.values()
        if isinstance(element, ui.timer)
    ]
    assert [timer.interval for timer in timers] == [REFRESH_INTERVAL_SECONDS]
    assert REFRESH_INTERVAL_SECONDS >= 1 / 30


async def test_a_refresh_lets_the_sources_check_their_timeouts(user: User) -> None:
    ticks: list[None] = []
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=Monitor().snapshot,
        history=Monitor().history,
        tick=lambda: ticks.append(None),
        commands=None,
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    before = len(ticks)
    page.refresh()
    assert len(ticks) == before + 1


async def test_a_chart_is_redrawn_at_most_ten_times_a_second(user: User) -> None:
    monitor = fed(("V,1,0,1000000,2,0.10000,-0.20000,9.80000",))
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=None,
        recording=None,
    )
    clock = FakeClock()
    page = await open_page(user, sources, clock)
    chart = page.motion[0x01]
    drawn = len(chart.options["series"][0]["data"])
    assert drawn == 1
    monitor.on_line("V,1,1,1002000,2,0.10000,-0.20000,9.80000", 0.0)
    clock.now += panel.CHART_INTERVAL_SECONDS / 2
    page.refresh()
    # The sample is new but the chart was drawn a moment ago.
    assert len(chart.options["series"][0]["data"]) == 1
    clock.now += panel.CHART_INTERVAL_SECONDS
    page.refresh()
    assert len(chart.options["series"][0]["data"]) == 2


async def test_a_table_is_sent_only_when_its_rows_changed(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = fed(("V,1,0,1000000,2,0.10000,-0.20000,9.80000",))
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    sent: list[str] = []
    monkeypatch.setattr(page.sensors, "update", lambda: sent.append("sensors"))
    monkeypatch.setattr(page.health, "update", lambda: sent.append("health"))
    page.refresh()
    page.refresh()
    assert sent == []
    monitor.on_line("V,1,1,1002000,2,0.10000,-0.20000,9.80000", 0.0)
    page.refresh()
    assert sent == ["sensors", "health"]


def inside(element: ui.element, container: ui.element) -> bool:
    """Return whether `element` is `container` or one of its descendants."""
    current: ui.element | None = element
    while current is not None:
        if current is container:
            return True
        current = current.parent_slot.parent if current.parent_slot else None
    return False


def tab_panel_of(user: User, element: ui.element) -> str | None:
    """Return the name of the tab panel that holds `element`, if any."""
    for panel_element in user.find(kind=ui.tab_panel).elements:
        if inside(element, panel_element):
            return str(panel_element.props["name"])
    return None


def tab_names(user: User) -> list[str]:
    """Return the names of the page's tabs, in order."""
    tabs = sorted(user.find(kind=ui.tab).elements, key=lambda tab: tab.id)
    return [str(tab.props["name"]) for tab in tabs]


def board_sources(
    replay: bool,
    recording: bool,
    board: bool = True,
) -> Sources:
    """Return sources with a board, a replay and a recording, as asked."""
    monitor = replayed()
    return Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=FakeCommands().surface() if board else None,
        replay=FakeReplay().surface() if replay else None,
        recording=FakeRecording().surface() if recording else None,
    )


async def test_the_strip_and_the_alerts_stay_outside_the_views(user: User) -> None:
    page = await open_page(user, board_sources(replay=True, recording=True))
    (views,) = user.find(kind=ui.tab_panels).elements
    outside: list[ui.element] = [
        page.controller,
        page.retry,
        only(user, ui.row, "stall-alert"),
        only(user, ui.row, "high-banner"),
        only(user, ui.chip, "stream-lamp"),
        only(user, ui.chip, "command-lamp"),
        only(user, ui.chip, "recording-lamp"),
        only(user, ui.linear_progress, "replay-lamp-bar"),
        *user.find(kind=ui.tab).elements,
    ]
    for element in outside:
        assert not inside(element, views)


async def test_no_view_repeats_its_name_as_a_heading(user: User) -> None:
    await open_page(user, board_sources(replay=True, recording=True))
    (views,) = user.find(kind=ui.tab_panels).elements
    repeated = {"Live", "Calibrate", "Sensors", "Health", "Session"}
    texts = [
        label.text
        for label in user.find(kind=ui.label).elements
        if inside(label, views)
    ]
    assert not repeated.intersection(texts)


async def test_each_control_group_sits_in_its_own_view(user: User) -> None:
    page = await open_page(user, board_sources(replay=True, recording=True))
    assert tab_names(user) == ["live", "calibrate", "sensors", "health", "session"]
    expected: dict[str, list[ui.element]] = {
        "live": [
            page.rotation_choice,
            page.euler,
            page.orientation_state,
            *user.find(kind=ui.scene).elements,
            *page.motion.values(),
        ],
        "calibrate": [
            page.tare,
            page.calibrate,
            page.calget,
            page.calibration,
            page.response,
            page.accel,
            page.gyro,
            page.mag,
            only(user, ui.row, "guided-placeholder"),
        ],
        "sensors": [page.sensors, page.sensor_choice, page.enable, page.disable],
        "health": [page.health],
        "session": [page.record_start, page.record_stop, page.hold, page.restart],
    }
    for name, elements in expected.items():
        for element in elements:
            assert tab_panel_of(user, element) == name


@pytest.mark.parametrize(
    ("replay", "recording", "views"),
    [
        (False, False, ["live", "calibrate", "sensors", "health"]),
        (False, True, ["live", "calibrate", "sensors", "health", "session"]),
        (True, False, ["live", "calibrate", "sensors", "health", "session"]),
    ],
)
async def test_the_session_view_needs_a_replay_or_a_recording(
    user: User,
    replay: bool,
    recording: bool,
    views: list[str],
) -> None:
    await open_page(user, board_sources(replay=replay, recording=recording))
    assert tab_names(user) == views


@pytest.mark.parametrize(
    ("board", "replay", "recording"),
    [
        (True, False, False),
        (True, False, True),
        (True, True, True),
        (False, True, False),
        (False, True, True),
    ],
)
async def test_the_page_opens_on_the_live_view(
    user: User,
    board: bool,
    replay: bool,
    recording: bool,
) -> None:
    sources = board_sources(replay=replay, recording=recording, board=board)
    await open_page(user, sources)
    (views,) = user.find(kind=ui.tab_panels).elements
    assert views.value == "live"


async def test_selecting_a_view_reaches_its_controls(user: User) -> None:
    commands = FakeCommands()
    monitor = replayed()
    sources = Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )
    page = await open_page(user, sources)
    (views,) = user.find(kind=ui.tab_panels).elements
    user.find(kind=ui.tab, marker="tab-calibrate").click()
    assert views.value == "calibrate"
    user.find(kind=ui.button, marker="tare").click()
    assert commands.submitted == [tare(0x7, 0)]
    user.find(kind=ui.tab, marker="tab-sensors").click()
    assert views.value == "sensors"
    page.sensor_choice.value = 0x05
    user.find(kind=ui.button, marker="enable").click()
    assert commands.submitted[-1] == cfg(0x05, 10_000)


async def test_the_live_accuracy_leads_into_the_calibrate_view(user: User) -> None:
    await open_page(user, replay_sources(replayed()))
    (views,) = user.find(kind=ui.tab_panels).elements
    button = only(user, ui.button, "open-calibrate")
    assert tab_panel_of(user, button) == "live"
    user.find(kind=ui.button, marker="open-calibrate").click()
    assert views.value == "calibrate"


async def test_an_empty_board_view_leads_into_the_sensors_view(user: User) -> None:
    commands = FakeCommands()
    commands.enabled = frozenset()
    await open_page(user, live_sources(fed(()), commands))
    (views,) = user.find(kind=ui.tab_panels).elements
    user.find(kind=ui.button, marker="open-sensors").click()
    assert views.value == "sensors"


async def test_a_replay_offers_no_way_to_the_sensors_from_the_board_view(
    user: User,
) -> None:
    await open_page(user, replay_sources(fed(())))
    assert every(user, ui.button, marker="open-sensors") == []


def every(
    user: User,
    kind: type[T],
    *,
    marker: str | None = None,
    content: str | None = None,
) -> list[T]:
    """Return the elements of `kind` that match, hidden ones included.

    `user.find` sees only visible elements, and a hidden banner is one of
    the states under test.
    """
    assert user.client is not None
    with user.client:
        return list(
            ElementFilter(kind=kind, marker=marker, content=content, local_scope=False),
        )


def only(user: User, kind: type[T], marker: str) -> T:
    """Return the one element of `kind` that carries `marker`."""
    (element,) = every(user, kind, marker=marker)
    return element


def accuracy_texts(user: User) -> list[str]:
    """Return the accelerometer, gyroscope and magnetometer accuracy chips."""
    return [
        only(user, ui.chip, f"accuracy-{name}").text
        for name in ("accelerometer", "gyroscope", "magnetometer")
    ]


def replay_sources(monitor: Monitor) -> Sources:
    return Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED, "", 100, 0),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=FakeReplay().surface(),
        recording=None,
    )


async def test_the_calibration_tab_gives_the_procedure_and_the_accuracy(
    user: User,
) -> None:
    # The first 44 lines of `session.txt` hold the accelerometer, gyroscope
    # and magnetometer together, with accuracies 2, 0 and 0.
    lines = (DATA / "session.txt").read_text(encoding="ascii").splitlines()
    monitor = fed(lines[:44])
    await open_page(user, replay_sources(monitor))
    await user.should_see("four to six different orientations")
    await user.should_see("stationary surface for about 2 to 3 s")
    await user.should_see("180 degrees and back on each of roll, pitch and yaw")
    await user.should_see("it can fall again")
    assert accuracy_texts(user) == ["medium", "unreliable", "unreliable"]


async def test_a_sensor_out_of_the_window_reads_not_reporting_after_a_replay(
    user: User,
) -> None:
    # At the end of the recording only sensor 5 is in the window.
    await open_page(user, replay_sources(replayed()))
    assert accuracy_texts(user) == ["not reporting"] * 3


async def test_the_calibration_accuracy_says_when_a_sensor_is_not_reporting(
    user: User,
) -> None:
    monitor = fed(("Q,5,0,1000000,3,0.24121,-0.03625,0.03137,-0.96930,3.14160",))
    await open_page(user, replay_sources(monitor))
    assert accuracy_texts(user) == ["not reporting"] * 3


async def test_a_hub_restart_clears_the_calibration_state_on_the_page(
    user: User,
) -> None:
    monitor = fed(
        (
            "# cal status=0 accel=1 gyro=1 mag=1 planar=0 table=0",
            "# ready",
        ),
    )
    await open_page(user, replay_sources(monitor))
    await user.should_see("no calibration response since the hub last became ready")
    await user.should_not_see("accelerometer on")


async def test_the_drawn_board_is_long_along_x(user: User) -> None:
    monitor = fed(())
    await open_page(user, replay_sources(monitor))
    scene = next(iter(user.find(kind=ui.scene).elements))
    assert isinstance(scene, ui.scene)
    boxes = [obj.args for obj in scene.objects.values() if obj.type == "box"]
    assert boxes == [[3.0, 2.0, 0.3]]


async def test_the_gyroscope_switch_starts_off_with_the_caution(user: User) -> None:
    page = await open_page(user, replay_sources(replayed()))
    assert page.gyro.value is False
    assert page.accel.value is True
    assert page.mag.value is True
    await user.should_see("needs the tremor of a hand and can cause drift")
    await user.should_see("a board on a bench should leave it off")


HIGH_LINE = "the hub reports high accuracy"


def calibrated(accuracies: tuple[int, int, int]) -> Monitor:
    accel, gyro, mag = accuracies
    return fed(
        (
            f"V,1,0,1000,{accel},0.50000,-0.80000,9.70000",
            f"V,2,0,1000,{gyro},0.00000,0.00000,0.00000",
            f"V,3,0,1000,{mag},-26.00000,-39.00000,-50.00000",
        ),
    )


async def test_the_page_says_when_the_switched_on_sensors_report_high(
    user: User,
) -> None:
    # The gyroscope switch starts off, so the line covers the other two.
    await open_page(user, replay_sources(calibrated((3, 0, 3))))
    await user.should_see(
        "the hub reports high accuracy for the accelerometer and magnetometer",
    )


async def test_the_high_line_names_all_three_with_the_gyroscope_on(
    user: User,
) -> None:
    page = await open_page(user, replay_sources(calibrated((3, 3, 3))))
    page.gyro.value = True
    page.refresh()
    await user.should_see(
        "the hub reports high accuracy for the accelerometer, gyroscope "
        "and magnetometer",
    )


async def test_the_high_line_goes_when_a_switched_on_sensor_is_below_high(
    user: User,
) -> None:
    page = await open_page(user, replay_sources(calibrated((3, 0, 3))))
    page.gyro.value = True
    page.refresh()
    await user.should_not_see(HIGH_LINE)
    page.gyro.value = False
    page.mag.value = False
    page.refresh()
    await user.should_see("the hub reports high accuracy for the accelerometer")
    await user.should_not_see("accelerometer and magnetometer")


async def test_the_high_line_goes_when_a_switched_on_sensor_is_not_high(
    user: User,
) -> None:
    await open_page(user, replay_sources(calibrated((3, 3, 2))))
    await user.should_not_see(HIGH_LINE)


async def test_the_high_line_needs_a_switch_on(user: User) -> None:
    page = await open_page(user, replay_sources(calibrated((3, 3, 3))))
    for switch in (page.accel, page.gyro, page.mag):
        switch.value = False
    page.refresh()
    await user.should_not_see(HIGH_LINE)


async def test_the_high_line_does_not_show_for_a_sensor_that_never_reported(
    user: User,
) -> None:
    monitor = fed(
        (
            "V,1,0,1000,3,0.50000,-0.80000,9.70000",
            "V,2,0,1000,3,0.00000,0.00000,0.00000",
        ),
    )
    await open_page(user, replay_sources(monitor))
    await user.should_not_see("the hub reports high accuracy")


STALL_LINES = (
    "V,1,0,1000,3,0.50000,-0.80000,9.70000",
    "V,2,0,1000,3,0.00000,0.00000,0.00000",
    "V,3,0,1000,3,-26.00000,-39.00000,-50.00000",
)


async def test_the_high_line_goes_when_a_sensor_stops_reporting(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    sources = replay_sources(monitor)
    page = await open_page(user, sources)
    page.gyro.value = True
    page.refresh()
    await user.should_see(HIGH_LINE)
    for time_us in (1_000_000, 2_000_000, 3_500_000):
        for line in (STALL_LINES[0], STALL_LINES[2]):
            fields = line.split(",")
            fields[3] = str(time_us)
            monitor.on_line(",".join(fields), 0.0)
    await user.should_not_see(HIGH_LINE)
    assert accuracy_texts(user) == ["high", "not reporting", "high"]


async def test_the_high_line_ignores_a_g_line_as_the_latest_sample(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    monitor.on_line(
        "G,1,0,1500,3,0.99884,-0.03918,-0.02765,0.00110,0.00879,-0.00293,-0.00488",
        0.0,
    )
    await open_page(user, replay_sources(monitor))
    await user.should_not_see(HIGH_LINE)


SILENCE_LINES = (
    "# stats bus=spi ready=1 state=2 fault=0 cargoes_in=24275 events_decoded=24267",
    "# done events=0",
    "# run 1000",
)
SILENCE = "No sensor data for"


def live_sources(monitor: Monitor, commands: FakeCommands) -> Sources:
    return Sources(
        label="board EXAMPLE-SERIAL",
        status=lambda: Status(State.CONNECTED),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=commands.surface(),
        replay=None,
        recording=None,
    )


async def test_the_page_warns_when_a_live_bench_sends_no_sensor_data(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    clock.now += 1.9
    page.refresh()
    await user.should_not_see(SILENCE)
    clock.now += 0.2
    page.refresh()
    await user.should_see(f"{SILENCE} 2 s")
    await user.should_not_see("connection")


async def test_the_silence_warning_clears_when_telemetry_resumes(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    clock.now += 5.0
    page.refresh()
    await user.should_see(SILENCE)
    monitor.on_line("V,1,1,2000,3,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    await user.should_not_see(SILENCE)
    clock.now += 1.9
    page.refresh()
    await user.should_not_see(SILENCE)


async def test_the_silence_warning_clears_when_only_another_sensor_resumes(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    clock.now += 5.0
    page.refresh()
    await user.should_see("No sensor data for 5 s")
    monitor.on_line("V,3,1,2000,3,-26.00000,-39.00000,-50.00000", 0.0)
    page.refresh()
    await user.should_not_see(SILENCE)


async def test_the_silence_warning_clears_on_a_sample_that_steps_back(
    user: User,
) -> None:
    # After a hub restart a sensor's event time and sequence start again.
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    clock.now += 5.0
    page.refresh()
    await user.should_see(SILENCE)
    monitor.on_line("V,1,0,500,3,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    await user.should_not_see(SILENCE)


async def test_the_silence_warning_clears_on_a_new_sequence_at_the_same_time(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    clock.now += 5.0
    page.refresh()
    await user.should_see(SILENCE)
    monitor.on_line("V,1,1,1000,3,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    await user.should_not_see(SILENCE)


async def test_the_silence_warning_counts_from_the_enable_without_telemetry(
    user: User,
) -> None:
    # The bench's replies continue and no sensor line ever arrives.
    monitor = fed(SILENCE_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    clock.now += 1.9
    page.refresh()
    await user.should_not_see(SILENCE)
    monitor.on_line(SILENCE_LINES[0], 0.0)
    clock.now += 0.2
    page.refresh()
    await user.should_see(SILENCE)


async def test_the_silence_warning_needs_an_enabled_sensor(user: User) -> None:
    commands = FakeCommands()
    commands.enabled = frozenset()
    clock = FakeClock()
    page = await open_page(user, live_sources(fed(SILENCE_LINES), commands), clock)
    clock.now += 60.0
    page.refresh()
    await user.should_not_see(SILENCE)
    commands.enabled = frozenset({0x05})
    page.refresh()
    await user.should_not_see(SILENCE)
    clock.now += 2.5
    page.refresh()
    await user.should_see(SILENCE)


async def test_the_silence_warning_needs_a_live_command_path(user: User) -> None:
    commands = FakeCommands()
    commands.phase = Phase.CONNECTING
    clock = FakeClock()
    page = await open_page(user, live_sources(fed(STALL_LINES), commands), clock)
    clock.now += 60.0
    page.refresh()
    await user.should_not_see(SILENCE)


async def test_a_slow_commanded_interval_raises_the_silence_limit(
    user: User,
) -> None:
    commands = FakeCommands()
    commands.commanded = {0x05: 5_000_000}
    clock = FakeClock()
    page = await open_page(user, live_sources(fed(STALL_LINES), commands), clock)
    clock.now += 9.5
    page.refresh()
    await user.should_not_see(SILENCE)
    clock.now += 1.0
    page.refresh()
    await user.should_see(SILENCE)


async def test_a_replay_never_shows_the_silence_warning(user: User) -> None:
    clock = FakeClock()
    page = await open_page(user, replay_sources(fed(STALL_LINES)), clock)
    clock.now += 600.0
    page.refresh()
    await user.should_not_see(SILENCE)


@pytest.mark.parametrize("level", range(len(ACCURACY_NAMES)))
async def test_each_accuracy_level_has_its_chip_colour(user: User, level: int) -> None:
    await open_page(user, replay_sources(calibrated((level, level, level))))
    tone = ACCURACY_TONES[level]
    for name in ("accelerometer", "gyroscope", "magnetometer"):
        chip = only(user, ui.chip, f"accuracy-{name}")
        assert chip.text == ACCURACY_NAMES[level]
        assert chip.props["color"] == tone.colour
        assert chip.props["text-color"] == tone.text_colour


async def test_a_sensor_without_an_accuracy_has_a_muted_chip(user: User) -> None:
    # The gyroscope is out of the window and the magnetometer's latest line
    # is a G line, whose accuracy is a placeholder.
    monitor = fed(
        (
            "V,1,0,1000,3,0.50000,-0.80000,9.70000",
            "G,3,0,1000,3,0.99884,-0.03918,-0.02765,0.00110,0.00879,-0.00293,-0.00488",
        ),
    )
    await open_page(user, replay_sources(monitor))
    assert accuracy_texts(user) == ["high", "not reporting", "not reported"]
    for name in ("gyroscope", "magnetometer"):
        chip = only(user, ui.chip, f"accuracy-{name}")
        assert chip.props["color"] == MUTED_TONE.colour
    accel = only(user, ui.chip, "accuracy-accelerometer")
    assert accel.props["color"] == ACCURACY_TONES[3].colour


async def test_a_chip_follows_its_sensor_to_a_new_level(user: User) -> None:
    monitor = calibrated((1, 0, 0))
    page = await open_page(user, replay_sources(monitor))
    chip = only(user, ui.chip, "accuracy-accelerometer")
    assert chip.props["color"] == ACCURACY_TONES[1].colour
    monitor.on_line("V,1,1,2000,2,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    assert chip.text == "medium"
    assert chip.props["color"] == ACCURACY_TONES[2].colour


@pytest.mark.parametrize("state", list(State))
async def test_the_connection_state_is_a_coloured_chip(
    user: User,
    state: State,
) -> None:
    sources = replay_sources(Monitor())
    sources = Sources(
        label=sources.label,
        status=lambda: Status(state, "stream lost", 3, 2),
        snapshot=sources.snapshot,
        history=sources.history,
        tick=sources.tick,
        commands=None,
        replay=None,
        recording=None,
    )
    await open_page(user, sources)
    chip = only(user, ui.chip, "connection-state")
    assert chip.text == state.value
    assert chip.props["color"] == STATE_COLOURS[state]
    assert chip.props["icon"] == STATE_ICONS[state]
    await user.should_see("stream lost · 3 lines, 2 too long and dropped")


async def test_the_header_names_the_instrument_and_the_source(user: User) -> None:
    await open_page(user, replay_sources(Monitor()))
    (heading,) = every(user, ui.label, content="BNO085")
    assert heading.text == "BNO085"
    assert heading.props["role"] == "heading"
    (source,) = every(user, ui.label, content="replay session.txt")
    assert source.text == "replay session.txt"


async def test_the_success_banner_holds_the_high_line(user: User) -> None:
    page = await open_page(user, replay_sources(calibrated((3, 0, 3))))
    banner = only(user, ui.row, "high-banner")
    assert banner.visible
    (line,) = every(user, ui.label, content=HIGH_LINE)
    assert inside(line, banner)
    page.mag.value = False
    page.accel.value = False
    page.refresh()
    assert not banner.visible


async def test_the_success_banner_is_hidden_below_high(user: User) -> None:
    await open_page(user, replay_sources(calibrated((3, 0, 2))))
    assert not only(user, ui.row, "high-banner").visible


async def test_the_silence_warning_is_an_alert(user: User) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    alert = only(user, ui.row, "stall-alert")
    assert not alert.visible
    clock.now += 5.0
    page.refresh()
    assert alert.visible
    assert inside(page.stall, alert)
    assert page.stall.text == "No sensor data for 5 s"
    monitor.on_line("V,1,1,2000,3,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    assert not alert.visible


async def test_the_explanations_sit_in_a_tooltip_or_an_expansion(
    user: User,
) -> None:
    page = await open_page(user, replay_sources(fed(ROTATION_LINES)))
    convention = only(user, ui.tooltip, "euler-convention")
    assert inside(page.convention, convention)
    assert page.convention.text == convention_text(0x05)
    frame = only(user, ui.tooltip, "reference-frame")
    assert inside(page.reference, frame)
    assert inside(page.unconfirmed, frame)
    assert page.reference.text == reference_text(0x05)
    assert "may show the inverse orientation" in page.unconfirmed.text
    note = only(user, ui.expansion, "accuracy-note")
    assert not note.value
    (fall,) = every(user, ui.label, content="it can fall again")
    assert inside(fall, note)
    levels = only(user, ui.tooltip, "accuracy-levels")
    (cited,) = every(user, ui.label, content="1000-3927 §3.1.5")
    assert inside(cited, levels)
    page.rotation_choice.value = 0x08
    page.refresh()
    assert page.convention.text == convention_text(0x08)
    assert page.reference.text == reference_text(0x08)


def readouts(user: User) -> list[str]:
    """Return the yaw, pitch and roll readouts."""
    return [
        only(user, ui.label, f"readout-{name}").text
        for name in ("yaw", "pitch", "roll")
    ]


async def test_the_euler_angles_are_three_readouts(user: User) -> None:
    page = await open_page(user, replay_sources(fed(ROTATION_LINES)))
    assert readouts(user) == ["-151.93", "-3.16", "-4.50"]
    assert page.euler.text == "yaw -151.93°, pitch -3.16°, roll -4.50°"
    await user.should_see("from Rotation vector (0x05)")
    page.rotation_choice.value = 0x2A
    page.refresh()
    await user.should_see("from Gyro-integrated rotation vector (0x2A)")
    game = orientation_of((0.99884, -0.03918, -0.02765, 0.00110))
    assert readouts(user) == list(euler_readouts(game))


async def test_the_readouts_show_dashes_without_a_sample(user: User) -> None:
    monitor = fed(())
    page = await open_page(user, replay_sources(monitor))
    assert readouts(user) == [NO_READING] * 3
    empty = only(user, ui.column, "orientation-empty")
    assert empty.visible
    assert inside(page.orientation_state, empty)
    # A sample of the selected source hides the empty state.
    monitor.on_line(ROTATION_LINES[1], 0.0)
    page.refresh()
    assert not empty.visible


async def test_an_empty_plot_says_what_to_do_next(user: User) -> None:
    monitor = fed(("V,1,0,1000000,2,0.10000,-0.20000,9.80000",))
    commands = FakeCommands()
    commands.enabled = frozenset({0x02})
    await open_page(user, live_sources(monitor, commands))
    hints = {
        sensor: only(user, ui.label, f"plot-hint-{sensor:02x}")
        for sensor in (0x01, 0x02, 0x03)
    }
    assert not hints[0x01].visible
    # The gyroscope is enabled and only waiting, so its hint does not ask
    # for it again; the magnetometer is not enabled.
    assert hints[0x02].visible
    assert hints[0x02].text == "Enabled; no sample has arrived yet."
    assert hints[0x03].visible
    assert hints[0x03].text == "Enable this sensor in the Sensors view."


async def test_a_replay_tells_no_one_to_enable_a_sensor(user: User) -> None:
    page = await open_page(user, replay_sources(fed(())))
    await user.should_see(
        "The recording has printed no sample of this sensor so far.",
    )
    hints = [
        page.orientation_state.text,
        *(label.text for label in every(user, ui.label, content="recording")),
        page.sensors.props["no-data-label"],
        page.health.props["no-data-label"],
    ]
    for hint in hints:
        assert "nable" not in hint, hint


async def test_an_empty_table_says_what_to_do_next(user: User) -> None:
    page = await open_page(user, live_sources(fed(()), FakeCommands()))
    for table in (page.sensors, page.health):
        assert table.props["no-data-label"] == (
            "No sensor has reported yet. Enable a sensor in the Sensors view."
        )


async def test_the_recording_state_is_a_chip(user: User) -> None:
    recording = FakeRecording()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=Monitor().snapshot,
        history=Monitor().history,
        tick=lambda: None,
        commands=None,
        replay=None,
        recording=recording.surface(),
    )
    page = await open_page(user, sources)
    chip = only(user, ui.chip, "recording-chip")
    assert chip.text == "idle"
    assert chip.props["color"] == MUTED_TONE.colour
    recording.start()
    page.refresh()
    assert chip.text == "recording"
    assert chip.props["color"] == "negative"


async def test_the_replay_progress_is_a_bar(user: User) -> None:
    replay = FakeReplay()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED),
        snapshot=Monitor().snapshot,
        history=Monitor().history,
        tick=lambda: None,
        commands=None,
        replay=replay.surface(),
        recording=None,
    )
    page = await open_page(user, sources)
    bar = only(user, ui.linear_progress, "replay-progress")
    assert bar.value == 0.5
    assert page.hold.props["icon"] == "pause"
    user.find(kind=ui.button, marker="hold").click()
    page.refresh()
    assert page.hold.props["icon"] == "play_arrow"


def lit(chip: ui.chip) -> tuple[str, bool]:
    """Return a lamp's colour and whether a fault fills it."""
    return (str(chip.props["color"]), "outline" not in chip.props)


@pytest.mark.parametrize(
    ("state", "colour", "filled"),
    [
        (State.IDLE, "grey", False),
        (State.CONNECTED, "positive", False),
        (State.ENDED, "info", False),
        (State.FAILED, "negative", True),
    ],
)
async def test_the_link_lamp_lights_for_each_connection_state(
    user: User,
    state: State,
    colour: str,
    filled: bool,
) -> None:
    monitor = Monitor()
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(state),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=None,
        recording=None,
    )
    await open_page(user, sources)
    assert lit(only(user, ui.chip, "connection-state")) == (colour, filled)


async def test_the_stream_lamp_follows_the_stream_and_the_silence(
    user: User,
) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    stream = only(user, ui.chip, "stream-lamp")
    assert lit(stream) == ("positive", False)
    clock.now += 5.0
    page.refresh()
    assert lit(stream) == ("negative", True)
    monitor.on_line("V,1,1,2000,3,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    assert lit(stream) == ("positive", False)


async def test_the_stream_lamp_is_dark_with_nothing_reporting(user: User) -> None:
    await open_page(user, live_sources(fed(()), FakeCommands()))
    assert lit(only(user, ui.chip, "stream-lamp")) == ("grey-6", False)


async def test_a_finished_replay_lights_the_stream_lamp_as_information(
    user: User,
) -> None:
    await open_page(user, replay_sources(fed(STALL_LINES)))
    assert lit(only(user, ui.chip, "stream-lamp")) == ("info", False)


@pytest.mark.parametrize(
    ("phase", "text", "colour", "filled"),
    [
        (Phase.CONNECTING, "connecting", "warning", False),
        (Phase.LIVE, "commands", "positive", False),
        (Phase.REFUSED, "refused", "negative", True),
    ],
)
async def test_the_command_lamp_lights_for_each_phase(
    user: User,
    phase: Phase,
    text: str,
    colour: str,
    filled: bool,
) -> None:
    commands = FakeCommands()
    commands.phase = phase
    await open_page(user, live_sources(fed(()), commands))
    lamp = only(user, ui.chip, "command-lamp")
    assert lamp.text == text
    assert lit(lamp) == (colour, filled)


async def test_a_replay_has_no_board_on_its_command_lamp(user: User) -> None:
    await open_page(user, replay_sources(fed(())))
    lamp = only(user, ui.chip, "command-lamp")
    assert lamp.text == "no board"
    assert lit(lamp) == ("grey-6", False)


async def test_the_recording_lamp_lights_while_recording(user: User) -> None:
    recording = FakeRecording()
    sources = board_sources(replay=False, recording=False)
    sources = Sources(
        label=sources.label,
        status=sources.status,
        snapshot=sources.snapshot,
        history=sources.history,
        tick=sources.tick,
        commands=sources.commands,
        replay=None,
        recording=recording.surface(),
    )
    page = await open_page(user, sources)
    lamp = only(user, ui.chip, "recording-lamp")
    assert lit(lamp) == ("grey-6", False)
    recording.start()
    page.refresh()
    assert lit(lamp) == ("negative", False)


async def test_the_replay_lamp_shows_the_share_read_and_a_hold(user: User) -> None:
    replay = FakeReplay()
    sources = replay_sources(Monitor())
    sources = Sources(
        label=sources.label,
        status=sources.status,
        snapshot=sources.snapshot,
        history=sources.history,
        tick=sources.tick,
        commands=None,
        replay=replay.surface(),
        recording=None,
    )
    page = await open_page(user, sources)
    assert only(user, ui.linear_progress, "replay-lamp-bar").value == 0.5
    await user.should_see("50%")
    replay.pause()
    page.refresh()
    await user.should_see("50% held")


async def test_a_lamp_painted_twice_alike_is_sent_once(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = fed(STALL_LINES)
    clock = FakeClock()
    page = await open_page(user, live_sources(monitor, FakeCommands()), clock)
    sent: list[str] = []
    for marker in ("stream-lamp", "command-lamp", "connection-state"):
        chip = only(user, ui.chip, marker)
        monkeypatch.setattr(chip, "update", lambda m=marker: sent.append(m))
    for name in ("x", "y", "z"):
        readout = only(user, ui.label, f"vector-01-{name}")
        monkeypatch.setattr(readout, "update", lambda n=name: sent.append(n))
    page.refresh()
    page.refresh()
    assert sent == []
    clock.now += 5.0
    page.refresh()
    # A lamp lit as a fault changes colour and fill; the outbox holds an
    # element once per send, keyed by its id (nicegui/outbox.py:63-67).
    assert set(sent) == {"stream-lamp"}


async def test_unchanged_text_and_bars_are_sent_once(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    progress = [0.501]
    monitor = fed(ROTATION_LINES)
    replay = ReplaySurface(
        pause=lambda: None,
        resume=lambda: None,
        restart=lambda: None,
        progress=lambda: progress[0],
        paused=lambda: False,
    )
    sources = Sources(
        label="replay session.txt",
        status=lambda: Status(State.ENDED, "", 100, 0),
        snapshot=monitor.snapshot,
        history=monitor.history,
        tick=lambda: None,
        commands=None,
        replay=replay,
        recording=None,
    )
    page = await open_page(user, sources)
    spied: list[ui.element] = [
        page.euler,
        page.controller,
        only(user, ui.linear_progress, "replay-lamp-bar"),
        only(user, ui.linear_progress, "replay-progress"),
        *(only(user, ui.label, f"readout-{name}") for name in ("yaw", "pitch", "roll")),
        *(
            label
            for label in every(user, ui.label)
            if label.text.endswith(" Hz") or label.text.endswith("%")
        ),
    ]
    assert len(spied) > 6
    sent: list[ui.element] = []
    for element in spied:
        monkeypatch.setattr(element, "update", lambda e=element: sent.append(e))
    page.refresh()
    # The fraction moves, the whole percent does not.
    progress[0] = 0.504
    page.refresh()
    page.refresh()
    assert sent == []
    progress[0] = 0.52
    page.refresh()
    assert sent
    assert all(isinstance(element, ui.linear_progress | ui.label) for element in sent)


async def test_the_command_path_text_is_sent_once_while_it_is_unchanged(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands = FakeCommands()
    page = await open_page(user, live_sources(fed(ROTATION_LINES), commands))
    sent: list[str] = []
    monkeypatch.setattr(page.controller, "update", lambda: sent.append("text"))
    page.refresh()
    page.refresh()
    assert sent == []
    commands.phase = Phase.REFUSED
    page.refresh()
    assert sent == ["text"]


async def test_the_orientation_readout_for_a_screen_reader_stays_hidden(
    user: User,
) -> None:
    page = await open_page(user, replay_sources(fed(ROTATION_LINES)))
    assert "sr-only" in page.euler.classes


def overrides_layer(user: User) -> str:
    """Return the body of the theme's `@layer overrides` block."""
    assert user.client is not None
    css = user.client.head_html
    opening = "@layer overrides {"
    start = css.index(opening) + len(opening)
    depth = 1
    for index in range(start, len(css)):
        depth += {"{": 1, "}": -1}.get(css[index], 0)
        if depth == 0:
            return css[start:index]
    pytest.fail("the overrides layer is not closed")


def contrast(foreground: str, background: str) -> float:
    """Return the WCAG 2 contrast ratio of two `#rrggbb` colours."""

    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted((luminance(foreground), luminance(background)))[::-1]
    return (light + 0.05) / (dark + 0.05)


# The lighter end of a panel's gradient, the darkest small text sits on.
PANEL = "#0b1016"


async def test_small_text_colours_reach_four_and_a_half_to_one(user: User) -> None:
    await open_page(user, replay_sources(replayed()))
    assert user.client is not None
    dim = re.search(r"--deck-dim: (#[0-9a-f]{6});", user.client.head_html)
    assert dim is not None
    grey = re.search(
        r"\.text-grey-6 \{ color: (#[0-9a-f]{6}) !important; \}",
        overrides_layer(user),
    )
    assert grey is not None
    options = motion_options(0x01, None)
    axes = [
        cast("dict[str, dict[str, str]]", options[name]) for name in ("xAxis", "yAxis")
    ]
    labels = [axis["axisLabel"]["color"] for axis in axes]
    for colour in (dim[1], grey[1], *labels):
        assert contrast(colour, PANEL) >= 4.5, colour


async def test_a_control_without_a_board_looks_disabled_and_says_why(
    user: User,
) -> None:
    await open_page(user, replay_sources(replayed()))
    layer = overrides_layer(user)
    # Quasar alone dims a disabled button to .7, which leaves a solid one
    # looking live; the theme draws it flat, with no fill and a dashed edge.
    # Outside the layer an important rule loses to Quasar's.
    assert ".q-btn.disabled, .q-btn[disabled] {" in layer
    for declaration in (
        "opacity: 1 !important",
        "background: transparent !important",
        "border: 1px dashed #3a4856 !important",
        "cursor: not-allowed !important",
    ):
        assert declaration in layer, declaration
    for marker in ("enable", "disable", "tare", "calibrate", "calget"):
        (button,) = every(user, ui.button, marker=marker)
        assert not button.enabled, marker
        tips = [child for child in button if isinstance(child, ui.tooltip)]
        assert [tip.text for tip in tips] == [NO_BOARD], marker


async def test_a_meter_painted_twice_alike_is_sent_once(
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = calibrated((1, 0, 0))
    page = await open_page(user, replay_sources(monitor))
    word = only(user, ui.label, "live-accuracy-accelerometer")
    sent: list[str] = []
    monkeypatch.setattr(word, "update", lambda: sent.append("word"))
    page.refresh()
    page.refresh()
    assert sent == []
    monitor.on_line("V,1,1,2000,2,0.50000,-0.80000,9.70000", 0.0)
    page.refresh()
    # The text and the colour change in one refresh; NiceGUI sends each.
    assert sent
    assert set(sent) == {"word"}


def segment_colours(meter: list[ui.element]) -> list[str]:
    """Return the colour class of each segment of a meter, or "unlit"."""
    colours = []
    for segment in meter:
        lit_class = [name for name in segment.classes if name.startswith("bg-")]
        colours.append(lit_class[0][3:] if lit_class else "unlit")
    return colours


def meters(user: User, name: str) -> list[list[ui.element]]:
    """Return the Live and the Calibrate meter of one calibrated sensor."""
    return [
        list(only(user, ui.row, f"{view}-meter-{name}")) for view in ("live", "step")
    ]


@pytest.mark.parametrize("level", range(len(ACCURACY_NAMES)))
async def test_each_accuracy_meter_lights_up_to_its_level(
    user: User,
    level: int,
) -> None:
    await open_page(user, replay_sources(calibrated((level, level, level))))
    expected = [
        ACCURACY_TONES[level].colour if index <= level else "unlit"
        for index in range(len(ACCURACY_NAMES))
    ]
    for name in ("accelerometer", "gyroscope", "magnetometer"):
        for meter in meters(user, name):
            assert segment_colours(meter) == expected
        word = only(user, ui.label, f"live-accuracy-{name}")
        assert word.text == ACCURACY_NAMES[level]
        assert f"text-{ACCURACY_TONES[level].colour}" in word.classes


async def test_a_sensor_without_an_accuracy_has_an_unlit_meter(user: User) -> None:
    await open_page(user, replay_sources(fed(())))
    for meter in meters(user, "gyroscope"):
        assert segment_colours(meter) == ["unlit"] * len(ACCURACY_NAMES)
    assert only(user, ui.label, "live-accuracy-gyroscope").text == "not reporting"


async def test_each_plotted_sensor_keeps_its_colour(user: User) -> None:
    monitor = fed(
        (
            "V,1,0,1000,2,0.50000,-0.80000,9.70000",
            "V,2,0,1000,2,0.00000,0.00000,0.00000",
            "V,3,0,1000,2,-26.00000,-39.00000,-50.00000",
        ),
    )
    page = await open_page(user, replay_sources(monitor))
    for sensor in (0x01, 0x02, 0x03):
        colour = sensor_colour(sensor)
        series = cast(
            "list[dict[str, dict[str, str]]]",
            page.motion[sensor].options["series"],
        )
        assert [entry["lineStyle"]["color"] for entry in series] == [
            f"{colour}{alpha}" for alpha in AXIS_ALPHAS
        ]
        # The stream row and the calibration step carry the same colour.
        row = only(user, ui.row, f"stream-{sensor:02x}")
        assert any(child.style.get("background") == colour for child in row)
    dots = [
        element for element in every(user, ui.element) if "deck-dot" in element.classes
    ]
    for sensor in (0x01, 0x02, 0x03):
        # The Live accuracy, the stream, the plot and the step.
        holding = [
            dot for dot in dots if dot.style.get("background") == sensor_colour(sensor)
        ]
        assert len(holding) == 4


async def test_the_stream_lists_each_reporting_sensor_with_its_rate(
    user: User,
) -> None:
    await open_page(user, replay_sources(fed(STALL_LINES)))
    for sensor in (0x01, 0x02, 0x03):
        assert only(user, ui.row, f"stream-{sensor:02x}").visible
    assert not only(user, ui.row, "stream-05").visible
    await user.should_not_see("No sensor has reported yet.")


async def test_the_stream_says_so_when_nothing_reports(user: User) -> None:
    await open_page(user, live_sources(fed(()), FakeCommands()))
    await user.should_see(
        "No sensor has reported yet. Enable a sensor in the Sensors view.",
    )


async def test_the_values_beside_a_plot_follow_its_latest_sample(
    user: User,
) -> None:
    monitor = fed(("V,1,0,1000,2,0.10000,-0.20000,9.80000",))
    page = await open_page(user, replay_sources(monitor))
    values = [only(user, ui.label, f"vector-01-{axis}").text for axis in "xyz"]
    assert values == ["+0.10", "-0.20", "+9.80"]
    gyro = [only(user, ui.label, f"vector-02-{axis}").text for axis in "xyz"]
    assert gyro == [NO_READING] * 3
    monitor.on_line("V,1,1,2000,2,1.50000,0.00000,-3.25000", 0.0)
    page.refresh()
    values = [only(user, ui.label, f"vector-01-{axis}").text for axis in "xyz"]
    assert values == ["+1.50", "+0.00", "-3.25"]


async def test_the_guided_flow_is_a_disabled_placeholder(user: User) -> None:
    commands = FakeCommands()
    await open_page(user, live_sources(replayed(), commands))
    placeholder = only(user, ui.row, "guided-placeholder")
    start = only(user, ui.button, "guided-start")
    assert inside(start, placeholder)
    assert not start.enabled
    assert not every(user, ui.badge, content="not yet available")
    (text,) = every(user, ui.label, content="Guided calibration is not yet available")
    assert inside(text, placeholder)
    assert text.text == (
        "Guided calibration is not yet available. Follow the steps below "
        "and watch each sensor's accuracy."
    )
    user.find(kind=ui.button, marker="guided-start").click()
    assert commands.submitted == []
