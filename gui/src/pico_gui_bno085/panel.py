# SPDX-License-Identifier: MIT
"""The BNO085 page: the stream, its health, and the bench controls."""

import math
import time
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass

from nicegui import ui

from pico_gui.commands import CommandError
from pico_gui.session import Status
from pico_gui.shell import (
    REFRESH_INTERVAL_SECONDS,
    ConnectionBar,
    StatusLine,
)
from pico_gui.theme import apply_theme
from pico_gui.transport import TransportError
from pico_gui_bno085._look import (
    MUTED_TONE,
    NO_READING,
    Tone,
    accuracy_tone,
    degrees_text,
    empty_hint,
    euler_readouts,
)
from pico_gui_bno085.charts import (
    MOTION_PLOTS,
    WINDOW_SECONDS,
    Motion,
    motion_plot,
)
from pico_gui_bno085.commands import (
    MAX_RATE_HZ,
    TARE_AXES_NAMES,
    TARE_BASIS_NAMES,
    UNCONFIRMED_RATES,
    DeviceCommand,
    cal,
    calget,
    cfg,
    off,
    tare,
)
from pico_gui_bno085.controller import ControllerState, Phase
from pico_gui_bno085.model import SensorStats, Snapshot
from pico_gui_bno085.orientation import Orientation, orientation_of
from pico_gui_bno085.protocol import CalibrationStatus, Kind, Telemetry

# LP-6 names each sample kind and lists the sensor IDs that print it; these
# names are the SH-2 report names for those IDs.
_SENSOR_NAMES = {
    0x01: "Accelerometer",
    0x02: "Gyroscope",
    0x03: "Magnetometer",
    0x04: "Linear acceleration",
    0x05: "Rotation vector",
    0x06: "Gravity",
    0x07: "Uncalibrated gyroscope",
    0x08: "Game rotation vector",
    0x09: "Geomagnetic rotation vector",
    0x0F: "Uncalibrated magnetometer",
    0x28: "ARVR-stabilised rotation vector",
    0x29: "ARVR-stabilised game rotation vector",
    0x2A: "Gyro-integrated rotation vector",
}

# LP-4: the accuracy names of the status bits. The G line's report carries a
# placeholder accuracy (1000-3625 §6.5.44.2), so it reports none.
ACCURACY_NAMES = ("unreliable", "low", "medium", "high")
_G_ACCURACY = "not reported"
_NOT_REPORTING = "not reporting"

# The reason every command control gives when the source is a recording: a
# replay has no board to command.
NO_BOARD = "commands need a board; this session replays a recording"

_DEFAULT_INTERVAL_US = 10_000

# A chart redraws at most this often: its option set is the largest message
# the page sends, and ten drawings a second read as continuous motion.
CHART_INTERVAL_SECONDS = 0.1

# The page warns that no sensor data has arrived once this long has passed
# on the host's clock with the command path live and a sensor enabled. Two
# seconds is twice the bench's one-second `run` renewal, so a renewal gap
# never reaches it; it is raised to twice the slowest report interval this
# session commanded, so a deliberately slow sensor does not trip it.
_STALL_SECONDS = 2.0
_MICROSECONDS = 1_000_000

# The three rotation sources the page offers, all of LP-6's rotation kinds
# the bench prints: the rotation vector (`Q`), the game rotation vector
# (`R`) and the gyro-integrated rotation vector (`G`).
_ROTATION_SOURCES = {
    0x05: "Rotation vector",
    0x08: "Game rotation vector",
    0x2A: "Gyro-integrated rotation vector",
}
_DEFAULT_ROTATION_SOURCE = 0x05

# One sentence on the reading every rotation view takes (LP-6).
_ROTATION_UNCONFIRMED = (
    "LP-6 does not confirm the direction of the rotation the quaternion "
    "expresses or the axes of its reference frame, so this view may show "
    "the inverse orientation."
)
# The primes of the moved axes are escaped so the confusable-character
# check does not see them; the line renders with a prime on the Y and a
# double prime on the X.
_EULER_CONVENTION = (
    "Intrinsic Z-Y\u2032-X\u2033 angles: yaw about Z, then pitch about the new Y, "
    "then roll about the newest X, in degrees; yaw and roll in (-180, 180], "
    "pitch in [-90, 90]."
)
_NO_ORIENTATION = "the latest sample carries no orientation"

# The device axes of the board view (LP-6 frames: X to the right, Y along
# the face, Z out of the front face), drawn from the board's centre along
# each face. The outline is schematic and the arrows are the reference: the
# box is long along X and short along Y, and stands for no particular
# breakout. The colours follow the scene's own axes helper: X red, Y
# green, Z blue.
_BOARD_AXES = (
    ((1.8, 0.0, 0.0), "X", "#e74c3c"),
    ((0.0, 1.3, 0.0), "Y", "#2ecc71"),
    ((0.0, 0.0, 1.0), "Z", "#3498db"),
)
_BOARD_COLOUR = "#5b6770"

# The calibration procedure of 1000-3927 §3.2 (Figure 3-2), one line per
# sensor, and the sensors whose accuracy the tab reports (§3.1.5).
_CALIBRATION_PROCEDURE = (
    (
        "Accelerometer: hold the board still in four to six different "
        "orientations, about 1 s in each."
    ),
    "Gyroscope: set the board down on a stationary surface for about 2 to 3 s.",
    (
        "Magnetometer: turn the board about 180 degrees and back on each of "
        "roll, pitch and yaw, taking about 2 s on each."
    ),
)
_CALIBRATION_ACCURACY_NOTE = (
    "The accuracy shown is the hub's current estimate for each sensor, as "
    "the latest sample reports it. It is not progress through the procedure "
    "and it can fall again, so the hub does not say when calibration is "
    "finished. The calibration settings, the routines switched on, do not "
    "survive a hub reset (1000-3927 §3.1.1), so read the calibration state "
    "again after one."
)
_CALIBRATION_GYROSCOPE_CAUTION = (
    "Gyroscope calibration needs the tremor of a hand and can cause drift "
    "without it (1000-3927 §3.1.3); a board on a bench should leave it off."
)
_HIGH_ACCURACY = 3
_CALIBRATED_SENSORS = (
    (0x01, "accelerometer"),
    (0x02, "gyroscope"),
    (0x03, "magnetometer"),
)
_SCENE_WIDTH_PX = 340
# The instrument the header names before the source.
_INSTRUMENT = "BNO085"
_RECORDING_LIVE = "recording"
_RECORDING_IDLE = "idle"
_RECORDING_TONE = Tone("negative", "grey-1")
# A card pads its content on both sides by NiceGUI's default padding.
_ORIENTATION_CARD_STYLE = (
    f"min-width: calc({_SCENE_WIDTH_PX}px + 2 * var(--nicegui-default-padding))"
)

__all__ = (
    "ACCURACY_NAMES",
    "CHART_INTERVAL_SECONDS",
    "HEALTH_COLUMNS",
    "NO_BOARD",
    "CommandSurface",
    "Page",
    "RecordingSurface",
    "ReplaySurface",
    "Sources",
    "accuracy_text",
    "build_page",
    "calibration_text",
    "commanded_hz",
    "controller_text",
    "convention_text",
    "euler_label",
    "health_rows",
    "interval_us",
    "missing_rotation_text",
    "motion_options",
    "motion_window_text",
    "no_motion_text",
    "progress_text",
    "recording_text",
    "reference_text",
    "response_text",
    "rotation_options",
    "sensor_name",
    "sensor_options",
    "sensor_rows",
    "summary",
)


@dataclass(frozen=True)
class CommandSurface:
    """How the page asks the session to run one bench command.

    `retry` asks for the connect sequence again after a refusal, a timeout
    or a send failure.
    """

    submit: Callable[[DeviceCommand], None]
    state: Callable[[], ControllerState]
    retry: Callable[[], None]


@dataclass(frozen=True)
class ReplaySurface:
    """How the page holds and restarts a replay."""

    pause: Callable[[], None]
    resume: Callable[[], None]
    restart: Callable[[], None]
    progress: Callable[[], float]
    paused: Callable[[], bool]


@dataclass(frozen=True)
class RecordingSurface:
    """How the page starts and stops a recording of the received lines."""

    start: Callable[[], None]
    stop: Callable[[], None]
    active: Callable[[], bool]
    name: Callable[[], str]
    failure: Callable[[], str]


@dataclass(frozen=True)
class Sources:
    """Everything the page reads or drives; the launcher or a test builds it.

    `history` returns one sensor's retained samples, oldest first, and
    feeds the motion plots. `commands` is none when the source is a
    recording, and every command control is then disabled with the reason
    above. `replay` and `recording` are none when the launcher was given
    no recording to drive and no directory to write into.
    """

    label: str
    status: Callable[[], Status]
    snapshot: Callable[[], Snapshot]
    history: Callable[[int], tuple[Telemetry, ...]]
    tick: Callable[[], None]
    commands: CommandSurface | None
    replay: ReplaySurface | None
    recording: RecordingSurface | None


def sensor_name(sensor: int) -> str:
    """Return the display name of a sensor ID."""
    name = _SENSOR_NAMES.get(sensor, "Sensor")
    return f"{name} (0x{sensor:02X})"


def sensor_options() -> dict[int, str]:
    """Return the select options of the sensors the bench can enable."""
    return {
        sensor: f"{sensor_name(sensor)}, at most {rate} Hz"
        + (", rate unconfirmed" if sensor in UNCONFIRMED_RATES else "")
        for sensor, rate in sorted(MAX_RATE_HZ.items())
    }


def rotation_options() -> dict[int, str]:
    """Return the select options of the three rotation sources."""
    return {
        sensor: f"{name} (0x{sensor:02X})"
        for sensor, name in sorted(_ROTATION_SOURCES.items())
    }


def reference_text(sensor: int) -> str:
    """Return the line under the view: what the source is referenced to."""
    if sensor == 0x05:
        return (
            "The rotation vector (0x05) is referenced to magnetic north "
            "and gravity (LP-6)."
        )
    if sensor == 0x08:
        return (
            "The game rotation vector (0x08) is referenced to gravity alone "
            "and has no heading reference (LP-6)."
        )
    return (
        "The gyro-integrated rotation vector (0x2A) is UNCONFIRMED in the "
        "frame it is referenced to (LP-6)."
    )


def convention_text(sensor: int) -> str:
    """Return the Euler convention line, with the game source's caveat."""
    if sensor == 0x08:
        return f"{_EULER_CONVENTION} Yaw has no heading reference."
    return _EULER_CONVENTION


def euler_label(
    sensor: int,
    orientation: Orientation | None,
    reported: bool,
) -> str:
    """Return the Euler readout line of the selected source.

    `reported` is false when the source has printed no sample at all, and
    an orientation of none is a sample whose quaternion is no rotation.
    """
    if not reported:
        return f"no samples of {sensor_name(sensor)} yet"
    if orientation is None:
        return _NO_ORIENTATION
    euler = orientation.euler
    return (
        f"yaw {degrees_text(euler.yaw_deg)}°, "
        f"pitch {degrees_text(euler.pitch_deg)}°, "
        f"roll {degrees_text(euler.roll_deg)}°"
    )


def missing_rotation_text(sensor: int) -> str:
    """Return the note when the selected source has printed nothing."""
    return f"no samples yet; enable {sensor_name(sensor)} to see the board"


def no_motion_text(sensor: int) -> str:
    """Return the note of a plot whose sensor has printed no `V` line."""
    return f"no samples yet for {sensor_name(sensor)}"


def motion_window_text(sensor: int) -> str:
    """Return the note of a plot that is drawing its window."""
    unit = MOTION_PLOTS[sensor].unit
    return f"{unit} against event time in seconds, the latest {WINDOW_SECONDS:g} s"


def motion_options(sensor: int, motion: Motion | None) -> dict[str, object]:
    """Return the ECharts options of one sensor's motion plot."""
    newest = 0.0 if motion is None else motion.newest_s
    series: list[dict[str, object]] = []
    for index, axis in enumerate("xyz"):
        points: list[list[float]] = []
        if motion is not None:
            points = [[time_s, value] for time_s, value in motion.points[index]]
        series.append(
            {
                "name": axis,
                "type": "line",
                "showSymbol": False,
                "data": points,
            },
        )
    return {
        "animation": False,
        "legend": {"top": 0},
        "grid": {"left": 56, "right": 12, "top": 28, "bottom": 28},
        "tooltip": {"trigger": "axis"},
        "xAxis": {
            "type": "value",
            "name": "event time (s)",
            "min": newest - WINDOW_SECONDS,
            "max": newest,
        },
        "yAxis": {"type": "value", "name": MOTION_PLOTS[sensor].unit},
        "series": series,
    }


def interval_us(value: float | None) -> int:
    """Return the report interval the interval input stands for, or raise."""
    if value is None:
        raise CommandError("the report interval is empty")
    if not math.isfinite(value) or value <= 0 or value != int(value):
        raise CommandError("the report interval is a whole number of microseconds")
    return int(value)


def accuracy_text(stats: SensorStats) -> str:
    """Return the latest accuracy of one sensor as its LP-4 name."""
    if stats.latest.kind is Kind.G:
        return _G_ACCURACY
    return ACCURACY_NAMES[stats.latest.accuracy]


def commanded_hz(commanded_us: int) -> str:
    """Return the rate a commanded interval asks for, to the nearest hertz."""
    return f"{round(1_000_000 / commanded_us)} Hz"


def sensor_rows(
    snapshot: Snapshot,
    enabled: Container[int],
    commanded: Mapping[int, int],
) -> list[dict[str, str | int]]:
    """Return the rows of the sensors table."""
    rows: list[dict[str, str | int]] = []
    for stats in snapshot.sensors:
        interval = commanded.get(stats.sensor)
        rows.append(
            {
                "sensor": sensor_name(stats.sensor),
                "state": "enabled" if stats.sensor in enabled else "off",
                "commanded": "—" if interval is None else commanded_hz(interval),
                "rate": f"{stats.figures.rate_hz:.1f}",
                "count": stats.figures.count,
                "accuracy": accuracy_text(stats),
            },
        )
    return rows


def health_rows(snapshot: Snapshot) -> list[dict[str, str | int]]:
    """Return the rows of the stream health table."""
    rows: list[dict[str, str | int]] = []
    for stats in snapshot.sensors:
        figures = stats.figures
        basis = "commanded" if figures.nominal_is_commanded else "observed"
        rows.append(
            {
                "sensor": sensor_name(stats.sensor),
                "rate": f"{figures.rate_hz:.1f}",
                "missing": figures.missing,
                "repeats": figures.repeats,
                "inversions": figures.timestamps.inversions,
                "backward": figures.timestamps.worst_backward_us,
                "clock_faults": figures.clock_faults,
                "jitter": f"{figures.timestamps.p99_ratio:.3f}",
                "nominal": f"{figures.nominal_interval_us} µs ({basis})",
            },
        )
    return rows


def _is_run_renewal(line: str) -> bool:
    """Whether `line` is the `run` the controller renews every second.

    Its reply is awaited most of the time, so it shows nothing; a refusal,
    a timeout or a missing done line reaches the detail instead.
    """
    return line.split(maxsplit=1)[:1] == ["run"]


def controller_text(state: ControllerState) -> str:
    """Return the one-line state of the command path."""
    text = f"commands: {state.phase.value}"
    if state.in_flight is not None and not _is_run_renewal(state.in_flight):
        text += f", awaiting the reply to '{state.in_flight}'"
    if state.queued:
        text += f", {state.queued} queued"
    if state.detail:
        text += f"; {state.detail}"
    return text


def _reporting(snapshot: Snapshot) -> dict[int, SensorStats]:
    """Return the sensors with a sample in the stream window, by number.

    This is the window behind the Sensors table's count; a sensor with none
    is not reporting now, whatever its last sample said.
    """
    return {
        stats.sensor: stats for stats in snapshot.sensors if stats.figures.count > 0
    }


def _calibration_accuracy(snapshot: Snapshot) -> dict[int, tuple[str, int | None]]:
    """Return each calibrated sensor's accuracy text and level, by number.

    A sensor with no sample in the window reads "not reporting", and one
    whose latest sample is a G line reads "not reported"; neither has a
    level.
    """
    by_sensor = _reporting(snapshot)
    accuracy: dict[int, tuple[str, int | None]] = {}
    for sensor, _ in _CALIBRATED_SENSORS:
        stats = by_sensor.get(sensor)
        if stats is None:
            accuracy[sensor] = (_NOT_REPORTING, None)
        else:
            level = None if stats.latest.kind is Kind.G else stats.latest.accuracy
            accuracy[sensor] = (accuracy_text(stats), level)
    return accuracy


def _calibration_high_text(snapshot: Snapshot, switched_on: Container[int]) -> str:
    """Return the line for the switched-on sensors reporting high, else nothing.

    `switched_on` holds the sensors whose calibration switch is on. The line
    names them and says what the hub reports now (1000-3927 §3.1.5), not
    that calibration is finished: the accuracy is an estimate and can fall.
    A sensor with no sample in the window, or whose latest sample is a G line
    with a placeholder accuracy, does not count as high; with no switch on
    there is no line.
    """
    by_sensor = _reporting(snapshot)
    names = []
    for sensor, name in _CALIBRATED_SENSORS:
        if sensor not in switched_on:
            continue
        stats = by_sensor.get(sensor)
        if (
            stats is None
            or stats.latest.kind is Kind.G
            or stats.latest.accuracy != _HIGH_ACCURACY
        ):
            return ""
        names.append(name)
    if not names:
        return ""
    listed = " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)
    return f"the hub reports high accuracy for the {listed}"


def calibration_text(calibration: CalibrationStatus | None) -> str:
    """Return the decoded state of the last `# cal` line."""
    if calibration is None:
        return "no calibration response since the hub last became ready"
    routines = "; ".join(
        f"{name} {'on' if flag else 'off'}"
        for name, flag in (
            ("accelerometer", calibration.accel),
            ("gyroscope", calibration.gyro),
            ("magnetometer", calibration.mag),
        )
    )
    return (
        f"status {calibration.status} (0 is success); {routines}; "
        f"planar accelerometer {'on' if calibration.planar else 'off'}; "
        f"on-table {'on' if calibration.table else 'off'}"
    )


def _stall_text(seconds: float) -> str:
    """Return the warning for a stream that has gone quiet for `seconds`.

    It states how long ago the last sensor data arrived and asserts no cause.
    """
    return f"No sensor data for {int(seconds)} s"


def response_text(line: str) -> str:
    """Return the last command response as it was received."""
    return f"last command response: {line}" if line else "no command response yet"


def progress_text(progress: float, paused: bool) -> str:
    """Return the replay progress as one line."""
    text = f"replay at {progress:.0%}"
    if paused:
        return text + ", held"
    return text


def recording_text(active: bool, name: str, message: str) -> str:
    """Return the recording state as one line.

    `message` is the control's last word when no recording is running: a
    refusal to start one that is already active, the reason one failed, or
    the note naming the file a finished recording left and its line count.
    """
    if active:
        return f"recording to {name}"
    if message:
        return message
    return "not recording"


def summary(snapshot: Snapshot) -> str:
    """Return the line shown below the tables."""
    return (
        f"{snapshot.replies} replies, "
        f"{snapshot.rejected} lines not part of the protocol"
    )


_SENSOR_COLUMNS = [
    {"name": "sensor", "label": "Sensor", "field": "sensor", "align": "left"},
    {"name": "state", "label": "State", "field": "state", "align": "left"},
    {"name": "commanded", "label": "Commanded", "field": "commanded", "align": "right"},
    {"name": "rate", "label": "Rate (Hz)", "field": "rate", "align": "right"},
    {"name": "count", "label": "Samples", "field": "count", "align": "right"},
    {"name": "accuracy", "label": "Accuracy", "field": "accuracy", "align": "left"},
]

HEALTH_COLUMNS = [
    {"name": "sensor", "label": "Sensor", "field": "sensor", "align": "left"},
    {"name": "rate", "label": "Rate (Hz)", "field": "rate", "align": "right"},
    {"name": "missing", "label": "Missing", "field": "missing", "align": "right"},
    {"name": "repeats", "label": "Repeats", "field": "repeats", "align": "right"},
    {
        "name": "inversions",
        "label": "Inversions",
        "field": "inversions",
        "align": "right",
    },
    {
        "name": "backward",
        "label": "Worst back (µs)",
        "field": "backward",
        "align": "right",
    },
    {
        "name": "clock_faults",
        "label": "Clock faults (back ≥ 400 µs)",
        "field": "clock_faults",
        "align": "right",
    },
    {
        "name": "jitter",
        "label": "p99 jitter (intervals)",
        "field": "jitter",
        "align": "right",
    },
    {
        "name": "nominal",
        "label": "Nominal interval",
        "field": "nominal",
        "align": "right",
    },
]


class Page:
    """The built page; `refresh` reads the sources and updates every widget."""

    def __init__(
        self,
        sources: Sources,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sources = sources
        self._clock = clock
        self._drawn: dict[int, tuple[int, int]] = {}
        self._drawn_at: dict[int, float] = {}
        self._sensor_rows: list[dict[str, str | int]] | None = None
        self._health_rows: list[dict[str, str | int]] | None = None
        self._samples_seen: tuple[tuple[int, int, int], ...] = ()
        self._data_at: float | None = None
        apply_theme()
        self.bar = ConnectionBar(f"{_INSTRUMENT} · {sources.label}")
        with ui.row().classes("w-full items-start"):
            with ui.column().classes("col-12 col-md"):
                with ui.row().classes("w-full items-center no-wrap"):
                    ui.icon("terminal", color="grey-6")
                    self.controller = ui.label().classes("text-body2 text-grey-4")
                    if sources.commands is not None:
                        self.retry = (
                            ui.button(
                                "Retry connect",
                                icon="refresh",
                                on_click=self._retry_clicked,
                            )
                            .props("outline dense color=warning")
                            .mark("retry")
                        )
                        self.retry.disable()
                with self._banner(
                    "negative",
                    "warning",
                    "stall-alert",
                ) as self._stall_alert:
                    self.stall = ui.label().classes(
                        "text-subtitle1 text-weight-medium",
                    )
                self.note = StatusLine()
                with ui.row().classes("w-full items-stretch"):
                    self._build_orientation()
                    self._build_euler()
                self._build_motion()
                self.line = StatusLine()
            self._build_tabs()
        if sources.commands is None:
            self.controller.set_text(NO_BOARD)
        ui.timer(REFRESH_INTERVAL_SECONDS, self.refresh)

    @staticmethod
    def _banner(colour: str, icon: str, marker: str) -> ui.row:
        """Return a hidden banner row in `colour` that leads with `icon`.

        The caller fills it and shows it while its text is not empty.
        """
        banner = (
            ui.row()
            .classes(
                f"w-full items-center no-wrap rounded-borders q-px-md q-py-sm "
                f"bg-{colour} text-white",
            )
            .mark(marker)
        )
        with banner:
            ui.icon(icon, size="sm")
        banner.set_visibility(False)
        return banner

    @staticmethod
    def _card() -> ui.card:
        """Return a card in the page's one card style."""
        return ui.card().props("flat bordered")

    @staticmethod
    def _header(title: str, icon: str) -> ui.row:
        """Build a card's header row: its icon and title, then a free end.

        Entering the returned row adds to the end, after a spacer, for
        instance an information icon.
        """
        with ui.row().classes("w-full items-center no-wrap") as header:
            ui.icon(icon, size="sm", color="primary")
            ui.label(title).classes("text-subtitle1 text-weight-medium")
            ui.space()
        return header

    @staticmethod
    def _info(marker: str) -> ui.tooltip:
        """Build an information icon and return its empty tooltip to fill."""
        with ui.icon("info", size="xs", color="grey-5").classes("cursor-pointer"):
            return (
                ui.tooltip()
                .classes("text-body2")
                .style("max-width: 24rem")
                .mark(marker)
            )

    @staticmethod
    def _section(title: str) -> None:
        """Build the small heading of one group of controls in a tab."""
        ui.label(title).classes("text-overline text-grey-5 q-mt-sm")

    def _build_tabs(self) -> None:
        """Build the tab panel of controls, one group visible at a time.

        Recording and Replay appear only with their sources. A replay's or a
        recording's tab opens first so its progress is visible at once;
        without either, Sensors opens first, because nothing shows data until
        a sensor reports.
        """
        groups: list[tuple[str, str, str, Callable[[], None]]] = [
            ("Sensors", "sensors", "sensors", self._build_sensors),
            ("Health", "health", "monitor_heart", self._build_health),
            ("Calibration", "calibration", "tune", self._build_calibration),
        ]
        first = "sensors"
        if self._sources.recording is not None:
            groups.append(
                (
                    "Recording",
                    "recording",
                    "fiber_manual_record",
                    self._build_recording,
                ),
            )
            first = "recording"
        if self._sources.replay is not None:
            groups.append(("Replay", "replay", "replay", self._build_replay))
            first = "replay"
        with (
            ui.column().classes("col-12 col-md-4"),
            self._card().classes("w-full q-pa-none"),
        ):
            with (
                ui.tabs()
                .classes("w-full")
                .props("dense align=justify active-color=primary") as tabs
            ):
                for label, name, icon, _ in groups:
                    ui.tab(name, label, icon).mark(f"tab-{name}")
            ui.separator()
            with ui.tab_panels(tabs, value=first).classes("w-full"):
                for _, name, _, build in groups:
                    with ui.tab_panel(name):
                        build()

    def _build_sensors(self) -> None:
        """Build the sensors table and the controls that enable a sensor."""
        self.sensors = (
            ui.table(
                columns=_SENSOR_COLUMNS,
                rows=[],
                row_key="sensor",
            )
            .classes("w-full")
            .props(f'flat bordered dense no-data-label="{self._no_sensor_text()}"')
        )
        self._section("Enable a sensor")
        with ui.row().classes("w-full items-end"):
            self.sensor_choice = (
                ui.select(
                    options=sensor_options(),
                    value=0x01,
                    label="sensor",
                )
                .props("dense outlined")
                .classes("w-full")
            )
            self.interval = (
                ui.number(
                    label="report interval (µs)",
                    value=_DEFAULT_INTERVAL_US,
                )
                .props("dense outlined")
                .classes("col")
            )
            self.enable = (
                self._board_control("Enable", self._enable_clicked)
                .props("icon=play_arrow")
                .mark("enable")
            )
            self.disable = (
                self._board_control("Disable", self._disable_clicked)
                .props("icon=stop outline")
                .mark("disable")
            )

    def _no_sensor_text(self) -> str:
        """Return a table's empty state: no sensor yet, and what to do next."""
        return f"No sensor has reported yet. {empty_hint(self._board())}"

    def _build_health(self) -> None:
        """Build the stream health table."""
        self.health = (
            ui.table(
                columns=HEALTH_COLUMNS,
                rows=[],
                row_key="sensor",
            )
            .classes("w-full")
            .props(f'flat bordered dense no-data-label="{self._no_sensor_text()}"')
        )

    def _build_orientation(self) -> None:
        """Build the board view, its source select and its reference notes."""
        # The scene has a fixed pixel width, so the card keeps room for it and
        # the row wraps instead of letting the scene overlap the Euler card.
        with self._card().classes("col").style(_ORIENTATION_CARD_STYLE):
            self._header("Board orientation", "3d_rotation")
            self.rotation_choice = (
                ui.select(
                    options=rotation_options(),
                    value=_DEFAULT_ROTATION_SOURCE,
                    label="rotation source",
                )
                .props("dense outlined")
                .classes("w-full")
            )
            with (
                ui.row()
                .classes("w-full items-center no-wrap text-grey-4")
                .mark("orientation-empty") as self._orientation_empty
            ):
                ui.icon("info", size="xs")
                self.orientation_state = ui.label().classes("text-body2")
            self._build_scene()
            with (
                ui.expansion("Reference frame", icon="help_outline")
                .props("dense")
                .classes("w-full text-grey-5")
                .mark("reference-frame")
            ):
                self.reference = ui.label().classes("text-body2")
                self.unconfirmed = ui.label(_ROTATION_UNCONFIRMED).classes(
                    "text-body2",
                )

    def _build_scene(self) -> None:
        """Build the scene and the board group one rotation turns whole.

        The scene's own axes: NiceGUI's scene points the camera up along
        +Z and places the camera at (0, -3, 5)
        (`nicegui/elements/scene/scene.js:86-87`; the same defaults sit in
        `nicegui/elements/scene/scene.py:30-37`), so +Z is up, the viewer
        looks along +Y and the grid lies in the XY plane (`scene.js:155-158`).
        The device frame of LP-6 — X to the right, Y along the face, Z
        out of the front face — maps one-to-one onto the scene's X, Y and
        Z, so the board drawn flat shows its front face up. `rotate_R`'s
        matrix becomes the object's own rotation (`scene.js:29-35`).
        """
        with (
            ui.scene(width=_SCENE_WIDTH_PX, height=280).classes(
                "self-center",
            ) as scene,
            scene.group() as self.board,
        ):
            scene.box(3.0, 2.0, 0.3).material(_BOARD_COLOUR)
            for tip, name, colour in _BOARD_AXES:
                scene.line([0.0, 0.0, 0.0], list(tip)).material(colour)
                scene.text(
                    name,
                    f"font-size: 14px; font-weight: bold; color: {colour}",
                ).move(*tip)

    def _build_euler(self) -> None:
        """Build the Euler readouts of the selected rotation source.

        Each angle is a large fixed-width readout; `euler` holds the same
        reading as one line for a screen reader, and the convention sits in
        the header's information tooltip.
        """
        with self._card().classes("col"):
            with (
                self._header("Euler angles", "explore"),
                self._info("euler-convention"),
            ):
                self.convention = ui.label()
            self._euler_source = ui.label().classes("text-caption text-grey-5")
            self._readouts: list[ui.label] = []
            with ui.row().classes("w-full justify-around items-start q-py-md"):
                for name in ("yaw", "pitch", "roll"):
                    with ui.element("div").classes("column items-center"):
                        ui.label(name).classes("text-overline text-grey-5")
                        with ui.row().classes("items-baseline no-wrap gap-1"):
                            self._readouts.append(
                                ui.label(NO_READING)
                                .classes(
                                    "text-h4 text-weight-medium font-mono tabular-nums",
                                )
                                .mark(f"readout-{name}"),
                            )
                            ui.label("°").classes("text-h6 text-grey-5")
            self.euler = ui.label().classes("sr-only")

    def _build_motion(self) -> None:
        """Build one plot card per plotted vector sensor, in one row."""
        self.motion: dict[int, ui.echart] = {}
        self.motion_notes: dict[int, ui.label] = {}
        self._motion_hints: dict[int, ui.label] = {}
        hint = empty_hint(self._board())
        with ui.row().classes("w-full items-stretch"):
            for sensor, spec in MOTION_PLOTS.items():
                with self._card().classes("col").style("min-width: 14rem"):
                    self._header(f"{spec.label} (0x{sensor:02X})", "show_chart")
                    self.motion_notes[sensor] = ui.label().classes(
                        "text-caption text-grey-5",
                    )
                    self._motion_hints[sensor] = ui.label(hint).classes(
                        "text-caption text-grey-4",
                    )
                    self.motion[sensor] = ui.echart(
                        options=motion_options(sensor, None),
                    )

    def _build_calibration(self) -> None:
        """Build the calibration state and the tare and calibrate controls."""
        with (
            self._header("Accuracy and calibration", "tune"),
            self._info("accuracy-levels"),
        ):
            ui.label(
                "The hub's accuracy estimate for each sensor: unreliable, low, "
                "medium or high (1000-3927 §3.1.5).",
            )
        self._accuracy_chips: dict[int, ui.chip] = {}
        with ui.grid(columns="auto 1fr").classes("w-full items-center gap-y-1"):
            for sensor, name in _CALIBRATED_SENSORS:
                ui.label(name).classes("text-body2")
                self._accuracy_chips[sensor] = (
                    ui.chip(
                        _NOT_REPORTING,
                        color=MUTED_TONE.colour,
                        text_color=MUTED_TONE.text_colour,
                    )
                    .props("square dense")
                    .classes("justify-self-start")
                    .mark(f"accuracy-{name}")
                )
        with self._banner(
            "positive",
            "verified",
            "high-banner",
        ) as self._calibration_banner:
            # The line is a lower-case phrase; the banner sets it as a
            # sentence by capitalising its first letter.
            self._calibration_high = ui.label().classes(
                "text-subtitle2 text-weight-medium first-letter:uppercase",
            )
        with (
            ui.expansion("What the accuracy means", icon="help_outline")
            .props("dense")
            .classes("w-full text-grey-5")
            .mark("accuracy-note")
        ):
            ui.label(_CALIBRATION_ACCURACY_NOTE).classes("text-body2")
        self._section("Calibration state")
        self.calibration = ui.label().classes("text-body2")
        self.response = ui.label().classes("text-caption text-grey-5 font-mono")
        self._section("Procedure (1000-3927 §3.2)")
        ui.label("To calibrate, with the routines switched on:").classes(
            "text-body2",
        )
        for number, step in enumerate(_CALIBRATION_PROCEDURE, start=1):
            with ui.row().classes("w-full items-start no-wrap"):
                ui.badge(str(number), color="primary").props("rounded")
                ui.label(step).classes("text-body2 col")
        self._section("Routines")
        with ui.row().classes("w-full items-center"):
            self.accel = ui.switch("accelerometer", value=True).mark("accel")
            self.gyro = ui.switch("gyroscope", value=False).mark("gyro")
            self.mag = ui.switch("magnetometer", value=True).mark("mag")
        with ui.row().classes("w-full items-start no-wrap text-warning"):
            ui.icon("warning", size="xs")
            ui.label(_CALIBRATION_GYROSCOPE_CAUTION).classes("text-body2 col")
        with ui.row().classes("w-full items-center"):
            self.calibrate = (
                self._board_control("Calibrate", self._calibrate_clicked)
                .props("icon=tune")
                .mark("calibrate")
            )
            self.calget = (
                self._board_control(
                    "Read calibration state",
                    self._calget_clicked,
                )
                .props("icon=download outline")
                .mark("calget")
            )
        ui.label(
            "Calibrate also turns the planar-accelerometer and on-table routines off.",
        ).classes("text-caption text-grey-5")
        self._section("Tare")
        with ui.row().classes("w-full items-end"):
            self.axes = (
                ui.select(
                    options=dict(TARE_AXES_NAMES),
                    value=0x7,
                    label="tare axes",
                )
                .props("dense outlined")
                .classes("col")
            )
            self.basis = (
                ui.select(
                    options=dict(TARE_BASIS_NAMES),
                    value=0,
                    label="tare basis",
                )
                .props("dense outlined")
                .classes("col")
            )
            self.tare = (
                self._board_control("Tare", self._tare_clicked)
                .props("icon=center_focus_strong")
                .mark("tare")
            )

    def _build_recording(self) -> None:
        """Build the record button and its state line."""
        with ui.row().classes("w-full items-center no-wrap"):
            self._recording_chip = (
                ui.chip(
                    _RECORDING_IDLE,
                    icon="fiber_manual_record",
                    color=MUTED_TONE.colour,
                    text_color=MUTED_TONE.text_colour,
                )
                .props("square dense")
                .mark("recording-chip")
            )
            self.recording_state = ui.label().classes("text-body2 col")
        with ui.row():
            self.record_start = (
                self._any_control("Start", self._record_start_clicked)
                .props("icon=fiber_manual_record color=negative")
                .mark("record-start")
            )
            self.record_stop = (
                self._any_control("Stop", self._record_stop_clicked)
                .props("icon=stop outline")
                .mark("record-stop")
            )

    def _build_replay(self) -> None:
        """Build the replay progress and its hold and restart controls."""
        self.progress = ui.label().classes("text-body2")
        self._progress_bar = ui.linear_progress(
            value=0.0,
            show_value=False,
        ).props("rounded size=8px")
        with ui.row():
            self.hold = (
                self._any_control("Hold", self._hold_clicked)
                .props("icon=pause")
                .mark("hold")
            )
            self.restart = (
                self._any_control("Restart", self._restart_clicked)
                .props("icon=replay outline")
                .mark("restart")
            )

    def refresh(self) -> None:
        """Read the sources and update every widget; nothing here raises."""
        sources = self._sources
        sources.tick()
        current = sources.snapshot()
        self.bar.update(sources.status())
        commands = sources.commands
        if commands is None:
            self._show_sensors(sensor_rows(current, (), {}))
        else:
            state = commands.state()
            self.controller.set_text(controller_text(state))
            if state.phase is Phase.REFUSED:
                self.retry.enable()
            else:
                self.retry.disable()
            self._show_sensors(
                sensor_rows(current, state.enabled, state.commanded),
            )
            self._refresh_stall(current, state)
        self._refresh_orientation(current)
        rows = health_rows(current)
        if rows != self._health_rows:
            self._health_rows = rows
            self.health.rows = rows
        self._refresh_motion(current)
        self._refresh_accuracy(current)
        self.calibration.set_text(calibration_text(current.calibration))
        self.response.set_text(response_text(current.response_line))
        if sources.recording is not None:
            self._refresh_recording(sources.recording)
        if sources.replay is not None:
            self._refresh_replay(sources.replay)
        self.line.update(summary(current))

    def _refresh_stall(self, current: Snapshot, state: ControllerState) -> None:
        """Warn when a live, enabled bench has sent no telemetry for a while.

        The time is the host's: the model's event times stop with the
        stream, so they cannot show a silence. The silence counts from the
        last new sample, or from the moment the first sensor was enabled or
        the command path became live, whichever is later; a refresh with no
        sensor enabled or the path not live restarts it.
        """
        now = self._clock()
        seen = tuple(
            (stats.sensor, stats.latest.time_us, stats.latest.seq)
            for stats in current.sensors
        )
        if (
            seen != self._samples_seen
            or self._data_at is None
            or not state.enabled
            or state.phase is not Phase.LIVE
        ):
            self._samples_seen = seen
            self._data_at = now
        silent = now - self._data_at
        slowest = max(
            (state.commanded.get(sensor, 0) for sensor in state.enabled),
            default=0,
        )
        limit = max(_STALL_SECONDS, 2 * slowest / _MICROSECONDS)
        self.stall.set_text(_stall_text(silent) if silent > limit else "")
        self._stall_alert.set_visibility(bool(self.stall.text))

    def _refresh_accuracy(self, current: Snapshot) -> None:
        """Colour each accuracy chip by its level and show the high banner."""
        for sensor, (text, level) in _calibration_accuracy(current).items():
            chip = self._accuracy_chips[sensor]
            chip.set_text(text)
            _paint(chip, accuracy_tone(level))
        high = _calibration_high_text(current, self._switched_on())
        self._calibration_high.set_text(high)
        self._calibration_banner.set_visibility(bool(high))

    def _switched_on(self) -> set[int]:
        """Return the sensors whose calibration switch is on."""
        switches = (self.accel, self.gyro, self.mag)
        return {
            sensor
            for (sensor, _), switch in zip(_CALIBRATED_SENSORS, switches, strict=True)
            if switch.value
        }

    def _show_sensors(self, rows: list[dict[str, str | int]]) -> None:
        """Send the sensors table to the browser only when its rows changed.

        Assigning `rows` sends the table; assigning an equal list would
        send it again.
        """
        if rows != self._sensor_rows:
            self._sensor_rows = rows
            self.sensors.rows = rows

    def _refresh_orientation(self, current: Snapshot) -> None:
        """Turn the board to the selected source's latest sample."""
        sensor = int(self.rotation_choice.value)
        stats = next(
            (entry for entry in current.sensors if entry.sensor == sensor),
            None,
        )
        self.reference.set_text(reference_text(sensor))
        self.convention.set_text(convention_text(sensor))
        self._euler_source.set_text(f"from {sensor_name(sensor)}")
        orientation = None if stats is None else orientation_of(stats.latest.values)
        for readout, text in zip(
            self._readouts,
            euler_readouts(orientation),
            strict=True,
        ):
            readout.set_text(text)
        if stats is None:
            self.orientation_state.set_text(missing_rotation_text(sensor))
            self.euler.set_text(euler_label(sensor, None, False))
        elif orientation is None:
            self.orientation_state.set_text(_NO_ORIENTATION)
            self.euler.set_text(euler_label(sensor, None, True))
        else:
            self.orientation_state.set_text("")
            self.board.rotate_R([list(row) for row in orientation.matrix])
            self.euler.set_text(euler_label(sensor, orientation, True))
        self._orientation_empty.set_visibility(bool(self.orientation_state.text))

    def _refresh_motion(self, current: Snapshot) -> None:
        """Redraw each plot whose sensor has a new sample, at most 10 Hz.

        A sensor whose latest sample has not changed is left alone, and a
        chart drawn less than `CHART_INTERVAL_SECONDS` ago keeps its drawing
        until a later refresh. A sensor with no payload line left to draw
        shows an empty chart and the "no samples" note. After a replay
        restart the model is empty, so every note reads "no samples", but
        each chart keeps its last drawing until a sample arrives that
        differs from the one last drawn.
        """
        latest = {stats.sensor: stats.latest for stats in current.sensors}
        for sensor, chart in self.motion.items():
            sample = latest.get(sensor)
            if sample is None:
                self.motion_notes[sensor].set_text(no_motion_text(sensor))
                self._motion_hints[sensor].set_visibility(True)
                continue
            if self._drawn.get(sensor) == (sample.time_us, sample.seq):
                continue
            now = self._clock()
            if now - self._drawn_at.get(sensor, -math.inf) < CHART_INTERVAL_SECONDS:
                continue
            motion = motion_plot(self._sources.history(sensor))
            self._drawn[sensor] = (sample.time_us, sample.seq)
            self._drawn_at[sensor] = now
            chart.options.clear()
            chart.options.update(motion_options(sensor, motion))
            chart.update()
            self.motion_notes[sensor].set_text(
                no_motion_text(sensor)
                if motion is None
                else motion_window_text(sensor),
            )
            self._motion_hints[sensor].set_visibility(motion is None)

    def _refresh_recording(self, recording: RecordingSurface) -> None:
        active = recording.active()
        self.recording_state.set_text(
            recording_text(active, recording.name(), recording.failure()),
        )
        self._recording_chip.set_text(_RECORDING_LIVE if active else _RECORDING_IDLE)
        _paint(
            self._recording_chip,
            _RECORDING_TONE if active else MUTED_TONE,
        )
        if active:
            self.record_start.disable()
        else:
            self.record_start.enable()

    def _refresh_replay(self, replay: ReplaySurface) -> None:
        paused = replay.paused()
        progress = replay.progress()
        self.progress.set_text(progress_text(progress, paused))
        # Rounded to whole percent, so the bar is sent at most once a percent.
        self._progress_bar.set_value(round(progress, 2))
        self.hold.set_text("Resume" if paused else "Hold")
        self.hold.props(f"icon={'play_arrow' if paused else 'pause'}")

    def _board_control(self, text: str, handler: Callable[[], None]) -> ui.button:
        """Build a button that needs a board, disabled when there is none."""
        button = ui.button(text, on_click=handler)
        if not self._board():
            button.disable()
        return button

    def _board(self) -> bool:
        """Whether the page has a board to command."""
        return self._sources.commands is not None

    def _any_control(self, text: str, handler: Callable[[], None]) -> ui.button:
        """Build a button that works whatever the source is."""
        return ui.button(text, on_click=handler)

    def _say(self, message: str) -> None:
        self.note.update(message)

    def _submit(self, command: DeviceCommand) -> None:
        commands = self._sources.commands
        if commands is None:
            return
        try:
            commands.submit(command)
        except CommandError as error:
            self._say(str(error))

    def _enable_clicked(self) -> None:
        sensor = int(self.sensor_choice.value)
        try:
            self._submit(cfg(sensor, interval_us(self.interval.value)))
        except CommandError as error:
            self._say(str(error))

    def _disable_clicked(self) -> None:
        self._submit(off(int(self.sensor_choice.value)))

    def _tare_clicked(self) -> None:
        axes, basis = self.axes.value, self.basis.value
        if axes is None or basis is None:
            self._say("choose the tare axes and basis first")
            return
        try:
            command = tare(int(axes), int(basis))
        except CommandError as error:
            self._say(str(error))
            return
        self._submit(command)

    def _calibrate_clicked(self) -> None:
        # `cal` takes three booleans and cannot be refused on the host, so
        # the build needs no guard of its own.
        self._submit(
            cal(
                bool(self.accel.value),
                bool(self.gyro.value),
                bool(self.mag.value),
            ),
        )

    def _calget_clicked(self) -> None:
        self._submit(calget())

    def _record_start_clicked(self) -> None:
        recording = self._sources.recording
        if recording is None:
            return
        try:
            recording.start()
        except TransportError as error:
            self._say(str(error))

    def _record_stop_clicked(self) -> None:
        recording = self._sources.recording
        if recording is None:
            return
        try:
            recording.stop()
        except TransportError as error:
            self._say(str(error))

    def _retry_clicked(self) -> None:
        commands = self._sources.commands
        if commands is None:
            return
        commands.retry()

    def _hold_clicked(self) -> None:
        replay = self._sources.replay
        if replay is None:
            return
        if replay.paused():
            replay.resume()
        else:
            replay.pause()

    def _restart_clicked(self) -> None:
        replay = self._sources.replay
        if replay is None:
            return
        try:
            replay.restart()
        except TransportError as error:
            self._say(str(error))


def _paint(chip: ui.chip, tone: Tone) -> None:
    """Colour `chip`; NiceGUI sends a colour only when it changes."""
    chip.set_background_color(tone.colour)
    chip.set_text_color(tone.text_colour)


def build_page(sources: Sources) -> Page:
    """Build the page for one client.

    A timer refreshes it at most 30 times a second; the tables, the readouts
    and the board view send only what changed, and a chart is drawn at most
    10 times a second.
    """
    return Page(sources)
