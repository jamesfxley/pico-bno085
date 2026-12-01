# SPDX-License-Identifier: MIT
"""The BNO085 page: the stream, its health, and the bench controls."""

import math
import time
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass

from nicegui import ui

from pico_gui._deck import kicker, lamp, paint_lamp, panel
from pico_gui.commands import CommandError
from pico_gui.session import State, Status
from pico_gui.shell import (
    REFRESH_INTERVAL_SECONDS,
    ConnectionBar,
    StatusLine,
)
from pico_gui.theme import apply_theme
from pico_gui.transport import TransportError
from pico_gui_bno085._guide import Guide, Result, Save, Stage
from pico_gui_bno085._look import (
    AXIS_ALPHAS,
    MUTED_TONE,
    NO_READING,
    UNLIT_SEGMENT,
    Tone,
    accuracy_tone,
    command_lamp,
    degrees_text,
    euler_readouts,
    meter_segments,
    plot_hint,
    recording_lamp,
    sensor_colour,
    stream_lamp,
    table_hint,
    vector_readouts,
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
# The plots' hairlines and labels, in the theme's colours.
_CHART_LINE = "#1a2430"
_CHART_GRID = "#111a23"
_CHART_DIM = "#7d8ea1"
_CHART_INK = "#d7e0ea"
_CHART_TOOLTIP = "#0b1016"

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
_BOARD_COLOUR = "#2b3d4d"
# The board's top face is outlined so its turn reads against the dark page.
_BOARD_EDGE_COLOUR = "#5ee7ff"
_BOARD_TOP = (
    (-1.5, -1.0, 0.15),
    (1.5, -1.0, 0.15),
    (1.5, 1.0, 0.15),
    (-1.5, 1.0, 0.15),
)
_BOARD_EDGES = tuple(
    (corner, _BOARD_TOP[(index + 1) % len(_BOARD_TOP)])
    for index, corner in enumerate(_BOARD_TOP)
)
# The floor grid under the board, in scene units: lines every 0.6 out to
# five steps either side, in a plane below the board drawn flat.
_FLOOR_LINES = 5
_FLOOR_STEP = 0.6
_FLOOR_Z = -0.9
_FLOOR_COLOUR = "#14202b"
_SCENE_BACKGROUND = "#040608"

# The calibration procedure of 1000-3927 §3.2 (Figure 3-2), one line per
# sensor, and the sensors whose accuracy the page reports (§3.1.5).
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
# What Start does, in words a replay can show: no command line.
_GUIDE_IDLE = (
    "Start enables the accelerometer, gyroscope and magnetometer reports, "
    "switches on the routines chosen under Routines, then leads you through "
    "one step per routine. Each step moves on once the hub has reported high "
    "accuracy for its sensor for 2 s."
)
_GUIDE_SUMMARY = (
    "Every step has been visited. Each level is the hub's current estimate, "
    "not a record of the step."
)
# Save DCD (1000-3625 §6.4.5); 1000-3927 §3.4 names the flash record system
# (FRS) as where the data is saved.
_SAVE_CONFIRM = (
    "Save to flash asks the hub to save the dynamic calibration data it holds "
    "now to its flash record system (Save DCD, 1000-3625 §6.4.5; 1000-3927 "
    "§3.4). The data saved is the hub's, whatever the levels shown."
)
# The quotation is the wording of 1000-3927 §3.4.
_DCD_NOTE = (
    "Saving is optional. The hub keeps the data in RAM itself: “The BNO08X "
    "stores updated Dynamic Calibration Data (DCD) to RAM frequently (every 5 "
    "seconds). At non-power-up reset, the hub will persist the last-stored DCD "
    "from RAM to FRS.” (1000-3927 §3.4)"
)
_FLOW_LOCK = (
    "The guided calibration is using the bench; Cancel or finish it to use this."
)
_FLOW_PREPARING_LOCK = (
    "The guided calibration is preparing the hub; a tare now would replace "
    "the wait for its calibration response."
)
_HIGH_ACCURACY = 3
_CALIBRATED_SENSORS = (
    (0x01, "accelerometer"),
    (0x02, "gyroscope"),
    (0x03, "magnetometer"),
)
_SCENE_WIDTH_PX = 520
_SCENE_HEIGHT_PX = 360
# The instrument the header names above the source.
_INSTRUMENT = "BNO085"
# The view the page opens on. The lamps under the header carry the
# replay's progress and the recording state on every view, so the page
# opens on the data.
_FIRST_VIEW = "live"
_RECORDING_LIVE = "recording"
_RECORDING_IDLE = "idle"
_RECORDING_TONE = Tone("negative", "grey-1")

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
    """Return the ECharts options of one sensor's motion plot.

    The three traces are the sensor's colour at falling opacity for x, y
    and z; the values beside the plot name them, and the note beside it
    gives the unit and the event-time axis.
    """
    newest = 0.0 if motion is None else motion.newest_s
    colour = sensor_colour(sensor)
    series: list[dict[str, object]] = []
    for index, (axis, alpha) in enumerate(zip("xyz", AXIS_ALPHAS, strict=True)):
        points: list[list[float]] = []
        if motion is not None:
            points = [[time_s, value] for time_s, value in motion.points[index]]
        series.append(
            {
                "name": axis,
                "type": "line",
                "showSymbol": False,
                "data": points,
                "lineStyle": {"width": 1.4, "color": f"{colour}{alpha}"},
                "itemStyle": {"color": f"{colour}{alpha}"},
            },
        )
    return {
        "animation": False,
        "grid": {"left": 44, "right": 12, "top": 8, "bottom": 22},
        "tooltip": {
            "trigger": "axis",
            "backgroundColor": _CHART_TOOLTIP,
            "borderColor": _CHART_LINE,
            "textStyle": {"color": _CHART_INK},
        },
        "xAxis": {
            "type": "value",
            "min": newest - WINDOW_SECONDS,
            "max": newest,
            "axisLine": {"lineStyle": {"color": _CHART_LINE}},
            "splitLine": {"lineStyle": {"color": _CHART_GRID}},
            "axisLabel": {
                "color": _CHART_DIM,
                "fontSize": 9,
                "formatter": "{value} s",
                "showMinLabel": False,
                "showMaxLabel": False,
            },
        },
        "yAxis": {
            "type": "value",
            "splitNumber": 2,
            "axisLine": {"show": False},
            "splitLine": {"lineStyle": {"color": _CHART_GRID}},
            "axisLabel": {"color": _CHART_DIM, "fontSize": 9},
        },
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
    """The built page; `refresh` reads the sources and updates every widget.

    Under the header sit the view switcher and the lamps, the command path,
    the silence alert and the high-accuracy banner; they stay in place on
    every view. One view shows at a time: Live, Calibrate, Sensors, Health
    and, with a replay or a recording, Session.
    """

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
        self._guide = Guide()
        self._flow_tips: dict[int, ui.tooltip] = {}
        apply_theme()
        self.bar = ConnectionBar(sources.label, title=_INSTRUMENT)
        with ui.column().classes("w-full gap-3"):
            self._build_strip()
            self._build_command_path()
            with self._banner("stall-alert") as self._stall_alert:
                self._stall_alert.classes("deck-alert text-white")
                ui.icon("warning", size="sm")
                self.stall = ui.label().classes(
                    "text-subtitle1 text-weight-medium",
                )
            self._build_high_banner()
            with (
                ui.tab_panels(self._tabs, value=_FIRST_VIEW)
                .classes("w-full deck-views")
                .mark("views") as self._views
            ):
                for name, _, _, build in self._views_built():
                    with ui.tab_panel(name).classes("q-pa-none"):
                        build()
        if sources.commands is None:
            self.controller.set_text(NO_BOARD)
        ui.timer(REFRESH_INTERVAL_SECONDS, self.refresh)

    def _views_built(self) -> list[tuple[str, str, str, Callable[[], None]]]:
        """Return each view's name, label, icon and builder, in order.

        Session appears only with a replay or a recording to drive.
        """
        views: list[tuple[str, str, str, Callable[[], None]]] = [
            ("live", "Live", "speed", self._build_live),
            ("calibrate", "Calibrate", "explore", self._build_calibrate),
            ("sensors", "Sensors", "sensors", self._build_sensors),
            ("health", "Health", "monitor_heart", self._build_health),
        ]
        if self._sources.replay is not None or self._sources.recording is not None:
            views.append(("session", "Session", "album", self._build_session))
        return views

    @staticmethod
    def _banner(marker: str) -> ui.row:
        """Return a hidden banner row; the caller fills and colours it.

        The page shows it while its text is not empty.
        """
        banner = (
            ui.row().classes("w-full items-center no-wrap q-px-md q-py-sm").mark(marker)
        )
        banner.set_visibility(False)
        return banner

    @staticmethod
    def _info(marker: str, icon: str = "info_outline") -> ui.tooltip:
        """Build an information icon and return its empty tooltip to fill."""
        with ui.icon(icon, size="18px", color="grey-6").classes("cursor-pointer"):
            return (
                ui.tooltip()
                .classes("text-body2")
                .style("max-width: 26rem")
                .mark(marker)
            )

    @staticmethod
    def _dot(colour: str) -> None:
        """Build the small round mark of one sensor's colour."""
        ui.element("span").classes("deck-dot").style(f"background: {colour}")

    def _build_strip(self) -> None:
        """Build the view switcher and the lamps beside it.

        The lamps read the stream, the command path, the recording and the
        replay's progress, so each is visible whatever view is open.
        """
        with ui.row().classes("w-full items-center deck-strip"):
            with (
                ui.tabs()
                .props(
                    "dense inline-label align=left active-color=primary "
                    "indicator-color=primary",
                )
                .classes("text-grey-5") as self._tabs
            ):
                for name, label, icon, _ in self._views_built():
                    ui.tab(name, label, icon).mark(f"tab-{name}")
            ui.space()
            with ui.row().classes("items-center gap-2"):
                self._stream_lamp = lamp("stream", "graphic_eq", "stream-lamp")
                text, _ = command_lamp(Phase.CONNECTING if self._board() else None)
                self._command_lamp = lamp(text, "terminal", "command-lamp")
                if self._sources.recording is not None:
                    self._recording_lamp = lamp(
                        "rec",
                        "fiber_manual_record",
                        "recording-lamp",
                    )
                if self._sources.replay is not None:
                    self._build_replay_lamp()

    def _build_replay_lamp(self) -> None:
        """Build the replay lamp: its word, a thin progress bar and the share.

        The share holds a percent sign, so only the word is in capitals.
        """
        with ui.element("div").classes("deck-replay-lamp row items-center no-wrap"):
            ui.icon("replay", size="16px")
            ui.label("replay").classes("deck-caps")
            self._replay_lamp_bar = (
                ui.linear_progress(value=0.0, show_value=False)
                .props("size=4px color=primary track-color=grey-9")
                .style("width: 80px")
                .mark("replay-lamp-bar")
            )
            self._replay_lamp_share = ui.label().classes("deck-num")

    def _build_command_path(self) -> None:
        """Build the command-path line with Retry, and the note beside it."""
        with ui.row().classes("w-full items-center no-wrap q-px-xs"):
            ui.icon("terminal", size="16px", color="grey-6")
            self.controller = ui.label().classes("text-caption text-grey-5")
            if self._sources.commands is not None:
                self.retry = (
                    ui.button(
                        "Retry connect",
                        icon="refresh",
                        on_click=self._retry_clicked,
                    )
                    .props("outline dense size=sm color=warning")
                    .classes("deck-retry")
                    .mark("retry")
                )
                self.retry.disable()
            ui.space()
            self.note = StatusLine()

    def _build_high_banner(self) -> None:
        """Build the banner that names the sensors the hub reports high.

        It sits above the views, so it shows whichever view is open.
        """
        with self._banner("high-banner") as self._calibration_banner:
            self._calibration_banner.classes("deck-good text-positive")
            ui.icon("verified", size="sm")
            # The line is a lower-case phrase; the banner sets it as a
            # sentence by capitalising its first letter.
            self._calibration_high = ui.label().classes(
                "text-subtitle2 text-weight-medium first-letter:uppercase",
            )

    def _build_live(self) -> None:
        """Build the Live view: attitude, calibration, stream and plots.

        The attitude panel is the largest; beside it the accuracy of the
        calibrated sensors leads into the Calibrate view and the stream
        lists the sensors reporting with their rates. The plots run the
        width of the page below them. In a window narrower than 1024 px the
        attitude panel takes the width, the calibration and stream panels
        share the next row, and below 768 px every panel stacks.
        """
        with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-3 gap-3"):
            self._build_orientation()
            with ui.element("div").classes(
                "grid grid-cols-1 md:grid-cols-2 lg:grid-cols-1 gap-3 "
                "content-start min-w-0",
            ):
                self._build_live_accuracy()
                self._build_stream()
            self._build_motion()

    def _build_orientation(self) -> None:
        """Build the attitude panel: board view, readouts and source select."""
        with panel().classes("lg:col-span-2 column gap-2"):
            with ui.row().classes("w-full items-center no-wrap"):
                kicker("Attitude")
                ui.space()
                self.rotation_choice = (
                    ui.select(
                        options=rotation_options(),
                        value=_DEFAULT_ROTATION_SOURCE,
                        label="rotation source",
                    )
                    .props("dense borderless options-dense")
                    .style("min-width: 17rem")
                )
                with self._info("reference-frame"):
                    self.reference = ui.label()
                    self.unconfirmed = ui.label(_ROTATION_UNCONFIRMED).classes(
                        "q-mt-xs",
                    )
            with ui.row().classes("w-full items-center justify-center gap-6"):
                with ui.element("div").classes("relative"):
                    self._build_scene()
                    with (
                        ui.column()
                        .classes(
                            "absolute-center items-center gap-1 q-pa-md "
                            "deck-overlay text-center",
                        )
                        .mark("orientation-empty") as self._orientation_empty
                    ):
                        ui.icon("hourglass_empty", size="sm", color="grey-5")
                        self.orientation_state = ui.label().classes(
                            "text-body2 text-grey-4",
                        )
                        if self._board():
                            ui.button(
                                "Open the Sensors view",
                                icon="arrow_forward",
                                on_click=lambda: self._open("sensors"),
                            ).props("flat dense no-caps color=primary").mark(
                                "open-sensors",
                            )
                self._build_euler()
            self.euler = ui.label().classes("sr-only")

    def _build_scene(self) -> None:
        """Build the scene and the board group one rotation turns whole.

        The scene's own axes: NiceGUI's scene points the camera up along
        +Z (`nicegui/elements/scene/scene.js:86-87`), so +Z is up. The
        camera is moved to (0, -3.1, 2.5) looking at the origin, so the
        viewer looks along +Y and down onto the floor grid, drawn here in
        the XY plane below the board. The device frame of LP-6 — X to the
        right, Y along the face, Z out of the front face — maps one-to-one
        onto the scene's X, Y and Z, so the board drawn flat shows its
        front face up. `rotate_R`'s matrix becomes the object's own
        rotation (`scene.js:29-35`).
        """
        with ui.scene(
            width=_SCENE_WIDTH_PX,
            height=_SCENE_HEIGHT_PX,
            grid=False,
            background_color=_SCENE_BACKGROUND,
        ) as scene:
            for step in range(-_FLOOR_LINES, _FLOOR_LINES + 1):
                offset = step * _FLOOR_STEP
                reach = _FLOOR_LINES * _FLOOR_STEP
                scene.line(
                    [offset, -reach, _FLOOR_Z],
                    [offset, reach, _FLOOR_Z],
                ).material(_FLOOR_COLOUR)
                scene.line(
                    [-reach, offset, _FLOOR_Z],
                    [reach, offset, _FLOOR_Z],
                ).material(_FLOOR_COLOUR)
            with scene.group() as self.board:
                scene.box(3.0, 2.0, 0.3).material(_BOARD_COLOUR)
                for start, end in _BOARD_EDGES:
                    scene.line(list(start), list(end)).material(
                        _BOARD_EDGE_COLOUR,
                    )
                for tip, name, colour in _BOARD_AXES:
                    scene.line([0.0, 0.0, 0.0], list(tip)).material(colour)
                    scene.text(
                        name,
                        f"font-size: 14px; font-weight: bold; color: {colour}",
                    ).move(*tip)
            scene.move_camera(x=0.0, y=-3.1, z=2.5, duration=0.0)

    def _build_euler(self) -> None:
        """Build the yaw, pitch and roll readouts of the selected source.

        Each angle is a large, thin, fixed-width readout; `euler` holds the
        same reading as one line for a screen reader, and the convention
        sits in the information tooltip beside the source's name.
        """
        self._readouts: list[ui.label] = []
        with ui.column().classes("gap-4").style("min-width: 13rem"):
            for name in ("yaw", "pitch", "roll"):
                with ui.column().classes("gap-1"):
                    with ui.row().classes("items-center gap-2"):
                        ui.element("span").classes("deck-tick")
                        kicker(name)
                    with ui.row().classes("items-start no-wrap gap-1"):
                        self._readouts.append(
                            ui.label(NO_READING)
                            .classes("deck-readout deck-num")
                            .mark(f"readout-{name}"),
                        )
                        ui.label("°").classes("deck-readout-unit")
            with ui.row().classes("items-center no-wrap gap-2"):
                self._euler_source = ui.label().classes("text-caption text-grey-5")
                with self._info("euler-convention", "help_outline"):
                    self.convention = ui.label()

    def _build_live_accuracy(self) -> None:
        """Build the accuracy summary of the calibrated sensors.

        Each sensor has its colour, a four-segment meter and its level; the
        button opens the Calibrate view, where the procedure is.
        """
        self._live_meters: dict[int, list[ui.element]] = {}
        self._live_levels: dict[int, ui.label] = {}
        with panel().classes("column gap-3 w-full"):
            with ui.row().classes("w-full items-center no-wrap"):
                kicker("Calibration")
                ui.space()
                ui.button(
                    "Calibrate",
                    icon="arrow_forward",
                    on_click=lambda: self._open("calibrate"),
                ).props("flat dense no-caps color=primary").mark("open-calibrate")
            with ui.grid(columns="auto 1fr auto").classes(
                "w-full items-center gap-x-3 gap-y-2",
            ):
                for sensor, name in _CALIBRATED_SENSORS:
                    with ui.row().classes("items-center no-wrap gap-2"):
                        self._dot(sensor_colour(sensor))
                        ui.label(name.capitalize()).classes("text-body2")
                    self._live_meters[sensor] = self._meter(f"live-meter-{name}")
                    self._live_levels[sensor] = (
                        ui.label(_NOT_REPORTING)
                        .classes("text-caption text-grey-6")
                        .mark(f"live-accuracy-{name}")
                    )

    @staticmethod
    def _meter(marker: str) -> list[ui.element]:
        """Build an unlit four-segment accuracy meter and return its segments."""
        with ui.row().classes("no-wrap gap-1 w-full").mark(marker):
            return [
                ui.element("div").classes(_segment_classes(UNLIT_SEGMENT))
                for _ in ACCURACY_NAMES
            ]

    def _build_stream(self) -> None:
        """Build the stream summary: each reporting sensor and its rate.

        A row is built for every sensor the bench can enable and shown
        while that sensor has a sample in the window.
        """
        self._stream_rows: dict[int, ui.row] = {}
        self._stream_rates: dict[int, ui.label] = {}
        with panel().classes("column gap-2 w-full"):
            kicker("Stream")
            self._stream_empty = ui.label(self._no_sensor_text()).classes(
                "text-caption text-grey-5",
            )
            for sensor in sorted(MAX_RATE_HZ):
                with (
                    ui.row()
                    .classes("w-full items-center no-wrap gap-2")
                    .mark(f"stream-{sensor:02x}") as row
                ):
                    self._dot(sensor_colour(sensor))
                    ui.label(sensor_name(sensor)).classes("text-body2 col")
                    self._stream_rates[sensor] = ui.label().classes(
                        "text-body2 deck-num text-grey-4",
                    )
                row.set_visibility(False)
                self._stream_rows[sensor] = row
            ui.separator().classes("deck-rule")
            self.line = StatusLine()

    def _build_motion(self) -> None:
        """Build the plots, one trace row per plotted vector sensor.

        Beside each trace sit its sensor's name in its colour, the latest
        x, y and z values and the note saying what the trace shows.
        """
        self.motion: dict[int, ui.echart] = {}
        self.motion_notes: dict[int, ui.label] = {}
        self._motion_hints: dict[int, ui.label] = {}
        self._vector_readouts: dict[int, list[ui.label]] = {}
        with panel().classes("lg:col-span-3 column gap-0").style("padding: 4px 16px"):
            for sensor, spec in MOTION_PLOTS.items():
                colour = sensor_colour(sensor)
                with ui.row().classes("deck-scope w-full items-center gap-4 q-py-sm"):
                    with ui.column().classes("gap-1").style("width: 15rem"):
                        with ui.row().classes("items-center no-wrap gap-2"):
                            self._dot(colour)
                            ui.label(f"{spec.label} (0x{sensor:02X})").classes(
                                "text-body2 text-weight-medium",
                            )
                        with ui.row().classes("no-wrap gap-3"):
                            readouts: list[ui.label] = []
                            for axis, alpha in zip("xyz", AXIS_ALPHAS, strict=True):
                                with ui.column().classes("gap-0"):
                                    ui.label(axis).classes("text-caption").style(
                                        f"color: {colour}{alpha}",
                                    )
                                    readouts.append(
                                        ui.label(NO_READING)
                                        .classes("deck-vector deck-num")
                                        .mark(f"vector-{sensor:02x}-{axis}"),
                                    )
                            self._vector_readouts[sensor] = readouts
                        self.motion_notes[sensor] = ui.label().classes(
                            "text-caption text-grey-6",
                        )
                    with (
                        ui.element("div")
                        .classes("col relative")
                        .style(
                            "min-width: 16rem",
                        )
                    ):
                        self.motion[sensor] = ui.echart(
                            options=motion_options(sensor, None),
                        ).style("height: 120px; width: 100%")
                        self._motion_hints[sensor] = (
                            ui.label(plot_hint(self._board(), enabled=False))
                            .classes(
                                "absolute-center text-caption text-grey-5 "
                                "text-center deck-overlay q-px-sm",
                            )
                            .mark(f"plot-hint-{sensor:02x}")
                        )

    def _build_calibrate(self) -> None:
        """Build the Calibrate view: the guided flow, the steps and controls.

        The guided flow leads; the three steps of the procedure of
        1000-3927 §3.2 follow, each with its sensor's accuracy and, while
        the flow runs, its hold. Then come the routine switches with
        Calibrate and Read calibration state, the decoded state, and the
        tare controls.
        """
        with ui.column().classes("w-full gap-3"):
            self._build_guided()
            with ui.row().classes("w-full items-center no-wrap q-px-xs"):
                kicker("Procedure")
                ui.label("1000-3927 §3.2").classes("text-caption text-grey-6")
                with self._info("accuracy-levels"):
                    ui.label(
                        "The hub's accuracy estimate for each sensor: "
                        "unreliable, low, medium or high (1000-3927 §3.1.5).",
                    )
                ui.label("To calibrate, with the routines switched on:").classes(
                    "text-caption text-grey-4 q-ml-md",
                )
            self._build_steps()
            with (
                ui.expansion("What the accuracy means", icon="help_outline")
                .props("dense")
                .classes("w-full text-grey-5")
                .mark("accuracy-note")
            ):
                ui.label(_CALIBRATION_ACCURACY_NOTE).classes("text-body2")
            with ui.element("div").classes(
                "w-full grid grid-cols-1 md:grid-cols-2 gap-3",
            ):
                self._build_routines()
                self._build_tare()

    def _build_guided(self) -> None:
        """Build the guided flow: its state line, its controls and summary.

        Start needs a board; the summary and the save confirmation show
        only at the end of the flow.
        """
        with ui.column().classes("w-full gap-3 deck-guided").mark("guided"):
            with ui.row().classes("w-full items-center no-wrap gap-4"):
                ui.icon("route", size="lg", color="accent")
                with ui.column().classes("col gap-1"):
                    ui.label("Guided calibration").classes(
                        "text-h6 text-weight-regular text-accent",
                    )
                    self.guided_status = (
                        ui.label(_GUIDE_IDLE)
                        .classes("text-body2 text-grey-5")
                        .mark("guided-status")
                    )
                self.guided_back = (
                    ui.button("Back", on_click=self._guided_back_clicked)
                    .props("flat no-caps color=accent icon=arrow_back")
                    .mark("guided-back")
                )
                self.guided_skip = (
                    ui.button("Skip", on_click=self._guided_skip_clicked)
                    .props("flat no-caps color=accent icon=skip_next")
                    .mark("guided-skip")
                )
                self.guided_cancel = (
                    ui.button("Cancel", on_click=self._guided_cancel_clicked)
                    .props("outline no-caps color=grey-5 icon=close")
                    .mark("guided-cancel")
                )
                self.guided_start = (
                    self._board_control("Start", self._guided_start_clicked)
                    .props("outline no-caps color=accent icon=play_arrow")
                    .mark("guided-start")
                )
                for button in (self.guided_back, self.guided_skip, self.guided_cancel):
                    button.set_visibility(False)
            self._build_guided_summary()
        if self._board():
            self._build_save_dialog()

    def _build_guided_summary(self) -> None:
        """Build the summary: each step's result, its level and the save."""
        self._summary_rows: dict[int, ui.row] = {}
        self._summary_results: dict[int, ui.label] = {}
        self._summary_levels: dict[int, ui.label] = {}
        with ui.column().classes("w-full gap-2").mark("guided-summary") as box:
            self._guided_summary = box
            ui.label(_GUIDE_SUMMARY).classes("text-body2 text-grey-4")
            for sensor, name in _CALIBRATED_SENSORS:
                with (
                    ui.row()
                    .classes("w-full items-center no-wrap gap-3")
                    .mark(f"guided-row-{name}") as row
                ):
                    self._dot(sensor_colour(sensor))
                    ui.label(name.capitalize()).classes("text-body2").style(
                        "min-width: 8rem",
                    )
                    self._summary_results[sensor] = (
                        ui.label()
                        .classes("text-body2")
                        .style("min-width: 12rem")
                        .mark(f"guided-result-{name}")
                    )
                    self._summary_levels[sensor] = (
                        ui.label(_NOT_REPORTING)
                        .classes("text-caption text-grey-6")
                        .mark(f"guided-level-{name}")
                    )
                self._summary_rows[sensor] = row
            with ui.row().classes("w-full items-center no-wrap gap-3 q-mt-sm"):
                self.guided_save = (
                    ui.button("Save to flash", on_click=self._guided_save_clicked)
                    .props("outline no-caps color=accent icon=save")
                    .mark("guided-save")
                )
                self.guided_saved = (
                    ui.label()
                    .classes("text-caption text-grey-5 font-mono col")
                    .mark("guided-save-result")
                )
            ui.label(_DCD_NOTE).classes("text-caption text-grey-6").mark(
                "guided-dcd-note",
            )
        box.set_visibility(False)

    def _build_save_dialog(self) -> None:
        """Build the confirmation the save to flash needs before it is sent."""
        with (
            ui.dialog().mark("guided-save-dialog") as self._save_dialog,
            ui.card().classes("deck-panel gap-3").style("max-width: 30rem"),
        ):
            kicker("Save to flash")
            ui.label(_SAVE_CONFIRM).classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=self._save_dialog.close).props(
                    "flat no-caps color=grey-5",
                ).mark("guided-save-cancel")
                ui.button(
                    "Save to flash",
                    on_click=self._guided_save_confirmed,
                ).props("unelevated no-caps color=accent text-color=dark").mark(
                    "guided-save-confirm",
                )

    def _build_steps(self) -> None:
        """Build one numbered column per step, with its sensor's accuracy.

        Each column also holds the flow's hold bar and the step's state,
        hidden until the flow starts.
        """
        self._accuracy_chips: dict[int, ui.chip] = {}
        self._step_meters: dict[int, list[ui.element]] = {}
        self._step_panels: dict[int, ui.element] = {}
        self._step_numerals: dict[int, ui.label] = {}
        self._step_holds: dict[int, ui.column] = {}
        self._step_bars: dict[int, ui.linear_progress] = {}
        self._step_states: dict[int, ui.label] = {}
        with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-3 gap-3"):
            for number, ((sensor, name), step) in enumerate(
                zip(_CALIBRATED_SENSORS, _CALIBRATION_PROCEDURE, strict=True),
                start=1,
            ):
                with panel().classes("column gap-2").mark(f"step-{name}") as step_panel:
                    self._step_panels[sensor] = step_panel
                    with ui.row().classes("w-full items-center no-wrap gap-3"):
                        self._step_numerals[sensor] = (
                            ui.label(f"{number:02d}")
                            .classes("deck-numeral deck-num")
                            .mark(f"step-number-{name}")
                        )
                        self._dot(sensor_colour(sensor))
                        ui.label(name.capitalize()).classes(
                            "text-subtitle1 text-weight-medium col",
                        )
                        self._accuracy_chips[sensor] = (
                            ui.chip(
                                _NOT_REPORTING,
                                color=MUTED_TONE.colour,
                                text_color=MUTED_TONE.text_colour,
                            )
                            .props("square dense")
                            .mark(f"accuracy-{name}")
                        )
                    self._step_meters[sensor] = self._meter(f"step-meter-{name}")
                    with ui.row().classes("w-full no-wrap gap-1"):
                        for level in ACCURACY_NAMES:
                            ui.label(level).classes(
                                "col text-grey-6 deck-meter-label",
                            )
                    # Each step leads with its sensor's name, which the
                    # column's heading already gives.
                    ui.label(step.split(": ", 1)[1]).classes(
                        "text-body2 text-grey-4 first-letter:uppercase",
                    )
                    with ui.column().classes("w-full gap-1") as hold:
                        self._step_bars[sensor] = (
                            ui.linear_progress(value=0.0, show_value=False)
                            .props(
                                "size=6px color=accent track-color=grey-9 "
                                "instant-feedback",
                            )
                            .mark(f"step-hold-{name}")
                        )
                        self._step_states[sensor] = (
                            ui.label()
                            .classes("text-caption text-grey-5")
                            .mark(f"step-state-{name}")
                        )
                    hold.mark(f"step-progress-{name}").set_visibility(False)
                    self._step_holds[sensor] = hold

    def _build_routines(self) -> None:
        """Build the routine switches, Calibrate, and the calibration state."""
        with panel().classes("column gap-2"):
            kicker("Routines")
            with ui.row().classes("w-full items-center"):
                self.accel = ui.switch("accelerometer", value=True).mark("accel")
                self.gyro = ui.switch("gyroscope", value=False).mark("gyro")
                self.mag = ui.switch("magnetometer", value=True).mark("mag")
            with ui.row().classes("w-full items-start no-wrap text-warning"):
                ui.icon("warning", size="xs")
                ui.label(_CALIBRATION_GYROSCOPE_CAUTION).classes("text-caption col")
            with ui.row().classes("w-full items-center"):
                self.calibrate = (
                    self._board_control(
                        "Calibrate",
                        self._calibrate_clicked,
                        flow_tip=_FLOW_LOCK,
                    )
                    .props("unelevated color=primary text-color=dark icon=tune")
                    .mark("calibrate")
                )
                self.calget = (
                    self._board_control(
                        "Read calibration state",
                        self._calget_clicked,
                    )
                    .props("outline color=primary icon=download")
                    .mark("calget")
                )
            ui.label(
                "Calibrate also turns the planar-accelerometer and on-table "
                "routines off.",
            ).classes("text-caption text-grey-6")
            kicker("Calibration state").classes("q-mt-sm")
            self.calibration = ui.label().classes("text-body2")
            self.response = ui.label().classes("text-caption text-grey-6 font-mono")

    def _build_tare(self) -> None:
        """Build the tare controls."""
        with panel().classes("column gap-2"):
            kicker("Tare")
            self.axes = (
                ui.select(
                    options=dict(TARE_AXES_NAMES),
                    value=0x7,
                    label="tare axes",
                )
                .props("dense outlined")
                .classes("w-full")
            )
            self.basis = (
                ui.select(
                    options=dict(TARE_BASIS_NAMES),
                    value=0,
                    label="tare basis",
                )
                .props("dense outlined")
                .classes("w-full")
            )
            self.tare = (
                self._board_control(
                    "Tare",
                    self._tare_clicked,
                    flow_tip=_FLOW_PREPARING_LOCK,
                )
                .props(
                    "unelevated color=primary text-color=dark icon=center_focus_strong",
                )
                .classes("self-start")
                .mark("tare")
            )

    def _build_sensors(self) -> None:
        """Build the Sensors view: the sensors table and the enable controls."""
        with panel().classes("column gap-3 w-full"):
            kicker("Reported sensors")
            self.sensors = (
                ui.table(
                    columns=_SENSOR_COLUMNS,
                    rows=[],
                    row_key="sensor",
                )
                .classes("w-full")
                .props(f'flat dense no-data-label="{self._no_sensor_text()}"')
            )
            kicker("Enable a sensor").classes("q-mt-sm")
            with ui.row().classes("w-full items-end"):
                self.sensor_choice = (
                    ui.select(
                        options=sensor_options(),
                        value=0x01,
                        label="sensor",
                    )
                    .props("dense outlined")
                    .classes("col-12 col-md")
                )
                self.interval = (
                    ui.number(
                        label="report interval (µs)",
                        value=_DEFAULT_INTERVAL_US,
                    )
                    .props("dense outlined")
                    .style("width: 12rem")
                )
                self.enable = (
                    self._board_control(
                        "Enable",
                        self._enable_clicked,
                        flow_tip=_FLOW_LOCK,
                    )
                    .props("unelevated color=primary text-color=dark icon=play_arrow")
                    .mark("enable")
                )
                self.disable = (
                    self._board_control(
                        "Disable",
                        self._disable_clicked,
                        flow_tip=_FLOW_LOCK,
                    )
                    .props("outline color=primary icon=stop")
                    .mark("disable")
                )

    def _no_sensor_text(self) -> str:
        """Return a table's empty state: no sensor yet, and what to do next."""
        return table_hint(self._board())

    def _build_health(self) -> None:
        """Build the Health view: the stream health table."""
        with panel().classes("column gap-3 w-full"):
            kicker("Rolling two second window")
            self.health = (
                ui.table(
                    columns=HEALTH_COLUMNS,
                    rows=[],
                    row_key="sensor",
                )
                .classes("w-full")
                .props(f'flat dense no-data-label="{self._no_sensor_text()}"')
            )

    def _build_session(self) -> None:
        """Build the Session view: the replay and recording controls."""
        with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 gap-3"):
            if self._sources.replay is not None:
                self._build_replay()
            if self._sources.recording is not None:
                self._build_recording()

    def _build_recording(self) -> None:
        """Build the record button and its state line."""
        with panel().classes("column gap-3"):
            kicker("Recording")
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
                    .props(
                        "unelevated icon=fiber_manual_record color=negative "
                        "text-color=dark",
                    )
                    .mark("record-start")
                )
                self.record_stop = (
                    self._any_control("Stop", self._record_stop_clicked)
                    .props("outline color=primary icon=stop")
                    .mark("record-stop")
                )

    def _build_replay(self) -> None:
        """Build the replay progress and its hold and restart controls."""
        with panel().classes("column gap-3"):
            kicker("Replay")
            self.progress = ui.label().classes("text-h6 text-weight-light deck-num")
            self._progress_bar = (
                ui.linear_progress(value=0.0, show_value=False)
                .props("size=8px color=primary track-color=grey-9")
                .mark("replay-progress")
            )
            with ui.row():
                self.hold = (
                    self._any_control("Hold", self._hold_clicked)
                    .props("unelevated color=primary text-color=dark icon=pause")
                    .mark("hold")
                )
                self.restart = (
                    self._any_control("Restart", self._restart_clicked)
                    .props("outline color=primary icon=replay")
                    .mark("restart")
                )

    def _open(self, view: str) -> None:
        """Show `view`."""
        self._views.set_value(view)

    def refresh(self) -> None:
        """Read the sources and update every widget; nothing here raises."""
        sources = self._sources
        sources.tick()
        current = sources.snapshot()
        status = sources.status()
        self.bar.update(status)
        commands = sources.commands
        enabled: Container[int] = ()
        if commands is None:
            self._show_sensors(sensor_rows(current, (), {}))
            phase = None
        else:
            state = commands.state()
            self._send_guided(self._guide.poll(state, current.calibration))
            enabled = state.enabled
            phase = state.phase
            self.controller.set_text(controller_text(state))
            if state.phase is Phase.REFUSED:
                self.retry.enable()
            else:
                self.retry.disable()
            self._show_sensors(
                sensor_rows(current, state.enabled, state.commanded),
            )
            self._refresh_stall(current, state)
        reporting = _reporting(current)
        self._refresh_lamps(phase, bool(reporting), status)
        self._refresh_orientation(current, enabled)
        rows = health_rows(current)
        if rows != self._health_rows:
            self._health_rows = rows
            self.health.rows = rows
        self._refresh_motion(current, enabled)
        self._refresh_stream(reporting)
        self._refresh_accuracy(current)
        self._refresh_guided(current)
        self.calibration.set_text(calibration_text(current.calibration))
        self.response.set_text(response_text(current.response_line))
        if sources.recording is not None:
            self._refresh_recording(sources.recording)
        if sources.replay is not None:
            self._refresh_replay(sources.replay)
        self.line.update(summary(current))

    def _refresh_lamps(
        self,
        phase: Phase | None,
        flowing: bool,
        status: Status,
    ) -> None:
        """Light the stream and command lamps from this refresh's state."""
        paint_lamp(
            self._stream_lamp,
            stream_lamp(
                stalled=bool(self.stall.text),
                flowing=flowing,
                live=status.state is State.CONNECTED,
            ),
        )
        text, lit = command_lamp(phase)
        self._command_lamp.set_text(text)
        paint_lamp(self._command_lamp, lit)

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
        """Show each accuracy as a chip, a meter and a word, and the banner."""
        for sensor, (text, level) in _calibration_accuracy(current).items():
            chip = self._accuracy_chips[sensor]
            chip.set_text(text)
            _paint(chip, accuracy_tone(level))
            segments = meter_segments(level)
            for meter in (self._live_meters[sensor], self._step_meters[sensor]):
                for segment, colour in zip(meter, segments, strict=True):
                    segment.classes(replace=_segment_classes(colour))
            word = self._live_levels[sensor]
            word.set_text(text)
            word.classes(replace=_level_word_classes(level))
        high = _calibration_high_text(current, self._switched_on())
        self._calibration_high.set_text(high)
        self._calibration_banner.set_visibility(bool(high))

    def _refresh_guided(self, current: Snapshot) -> None:
        """Show the guided flow: its state, its controls, steps and summary.

        The current step's samples go to the flow first, so a step that has
        just held high shows as passed in the same refresh.
        """
        guide = self._guide
        sensor = guide.current
        if sensor is not None:
            guide.observe(
                self._sources.history(sensor),
                sensor in _reporting(current) and not self.stall.text,
            )
        stage = guide.stage
        running = guide.running
        self.guided_status.set_text(self._guided_status())
        self.guided_status.classes(
            replace="text-body2 "
            + ("text-warning" if stage is Stage.STOPPED else "text-grey-5"),
        )
        self.guided_start.set_visibility(not running)
        self.guided_back.set_visibility(stage in {Stage.STEP, Stage.SUMMARY})
        self.guided_back.set_enabled(
            guide.save is not Save.SENDING
            and (stage is Stage.SUMMARY or guide.index > 0),
        )
        self.guided_skip.set_visibility(stage is Stage.STEP)
        self.guided_cancel.set_visibility(running)
        self.guided_cancel.set_text("Close" if stage is Stage.SUMMARY else "Cancel")
        shown = guide.steps if running else tuple(s for s, _ in _CALIBRATED_SENSORS)
        accuracy = _calibration_accuracy(current)
        for sensor, _ in _CALIBRATED_SENSORS:
            in_flow = sensor in shown
            self._step_panels[sensor].set_visibility(in_flow)
            if in_flow:
                self._step_numerals[sensor].set_text(
                    f"{shown.index(sensor) + 1:02d}",
                )
            self._step_panels[sensor].classes(
                **{"add" if sensor == guide.current else "remove": "deck-current"},
            )
            self._step_holds[sensor].set_visibility(running and in_flow)
            share, text = self._step_progress(sensor)
            self._step_bars[sensor].set_value(share)
            self._step_states[sensor].set_text(text)
            self._summary_rows[sensor].set_visibility(in_flow)
            result = guide.results.get(sensor)
            self._summary_results[sensor].set_text(
                "" if result is None else result.value,
            )
            word, level = accuracy[sensor]
            self._summary_levels[sensor].set_text(f"now {word}")
            self._summary_levels[sensor].classes(replace=_level_word_classes(level))
        self._guided_summary.set_visibility(stage is Stage.SUMMARY)
        self._lock_for_guide()
        self.guided_save.set_enabled(guide.can_save())
        self.guided_saved.set_text(guide.save_text(current.response_line))

    def _lock_for_guide(self) -> None:
        """Disable the controls that would disturb the flow, with a tooltip.

        Calibrate and the Sensors view's Enable and Disable are off while the
        flow needs the command path. Tare is off while the flow prepares the
        hub, because an accepted `tare` replaces the wait for the `cal`
        response (LP-7) and the flow would wait for ever. Read calibration
        state stays on: its response is the same kind as `cal`'s and, if it
        matches the routines chosen, ends the wait.
        """
        if not self._board():
            return
        guide = self._guide
        for button, locked in (
            (self.calibrate, guide.locked),
            (self.enable, guide.locked),
            (self.disable, guide.locked),
            (self.tare, guide.preparing),
        ):
            button.set_enabled(not locked)
            tip = self._flow_tips[button.id]
            if locked:
                tip.props(remove="no-parent-event")
            else:
                tip.props(add="no-parent-event")

    def _preparing_status(self) -> str:
        """Return the state line while the flow prepares the hub."""
        guide = self._guide
        if guide.awaiting_response:
            return (
                "Preparing the hub: waiting for its calibration response, "
                "which reports the routines on. It can be lost silently "
                "(LP-7), so there is no time limit: Cancel ends the flow, "
                "and Read calibration state asks again, its matching "
                "response ends the wait."
            )
        where = f"Preparing the hub, {guide.prepared + 1} of {guide.preparation}: "
        if guide.awaiting_ready:
            return where + f"waiting for the hub's '# ready' before '{guide.sending}'"
        return where + f"sending '{guide.sending}'"

    def _guided_status(self) -> str:
        """Return the guided flow's state line."""
        guide = self._guide
        stage = guide.stage
        if stage is Stage.PREPARING:
            return self._preparing_status()
        if stage is Stage.STEP:
            sensor = guide.steps[guide.index]
            return (
                f"Step {guide.index + 1} of {len(guide.steps)}: "
                f"{sensor_name(sensor).split(' (', 1)[0].lower()}. Follow the "
                "procedure in its column; the flow moves on once the hub has "
                "reported high accuracy for 2 s."
            )
        if stage is Stage.SUMMARY:
            return "Summary"
        if stage is Stage.STOPPED:
            return f"Stopped: {guide.reason}"
        return _GUIDE_IDLE

    def _step_progress(self, sensor: int) -> tuple[float, str]:
        """Return one step's hold share and its state, as the column shows."""
        guide = self._guide
        result = guide.results.get(sensor)
        if result is Result.HELD:
            return 1.0, result.value
        if result is Result.SKIPPED:
            return 0.0, result.value
        if sensor != guide.current:
            if guide.stage is Stage.PREPARING:
                return 0.0, "waiting for the hub to be prepared"
            return 0.0, "to come"
        held = guide.held_us
        if held == 0:
            return 0.0, (
                "current step: the sensor is not reporting"
                if guide.silent
                else "current step: waiting for high accuracy"
            )
        text = (
            f"current step: high held {held / _MICROSECONDS:.1f} s of "
            f"{guide.hold_us / _MICROSECONDS:g} s"
        )
        return round(held / guide.hold_us, 2), text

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

    def _refresh_stream(self, reporting: Mapping[int, SensorStats]) -> None:
        """Show each reporting sensor's row with its delivered rate."""
        for sensor, row in self._stream_rows.items():
            stats = reporting.get(sensor)
            row.set_visibility(stats is not None)
            if stats is not None:
                self._stream_rates[sensor].set_text(
                    f"{stats.figures.rate_hz:.0f} Hz",
                )
        self._stream_empty.set_visibility(not reporting)

    def _refresh_orientation(self, current: Snapshot, enabled: Container[int]) -> None:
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
            self.orientation_state.set_text(
                _orientation_empty_text(sensor, self._board(), sensor in enabled),
            )
            self.euler.set_text(euler_label(sensor, None, False))
        elif orientation is None:
            self.orientation_state.set_text(_NO_ORIENTATION)
            self.euler.set_text(euler_label(sensor, None, True))
        else:
            self.orientation_state.set_text("")
            self.board.rotate_R([list(row) for row in orientation.matrix])
            self.euler.set_text(euler_label(sensor, orientation, True))
        self._orientation_empty.set_visibility(bool(self.orientation_state.text))

    def _refresh_motion(self, current: Snapshot, enabled: Container[int]) -> None:
        """Redraw each plot whose sensor has a new sample, at most 10 Hz.

        A sensor whose latest sample has not changed is left alone, and a
        chart drawn less than `CHART_INTERVAL_SECONDS` ago keeps its drawing
        until a later refresh. A sensor with no payload line left to draw
        shows an empty chart and the "no samples" note. After a replay
        restart the model is empty, so every note reads "no samples", but
        each chart keeps its last drawing until a sample arrives that
        differs from the one last drawn. The values beside each plot follow
        the sensor's latest sample at every refresh.
        """
        latest = {stats.sensor: stats.latest for stats in current.sensors}
        board = self._board()
        for sensor, chart in self.motion.items():
            sample = latest.get(sensor)
            values = None if sample is None else sample.values
            for readout, text in zip(
                self._vector_readouts[sensor],
                vector_readouts(values),
                strict=True,
            ):
                readout.set_text(text)
            hint = self._motion_hints[sensor]
            hint.set_text(plot_hint(board, enabled=sensor in enabled))
            if sample is None:
                self.motion_notes[sensor].set_text(no_motion_text(sensor))
                hint.set_visibility(True)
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
            hint.set_visibility(motion is None)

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
        paint_lamp(self._recording_lamp, recording_lamp(active))
        if active:
            self.record_start.disable()
        else:
            self.record_start.enable()

    def _refresh_replay(self, replay: ReplaySurface) -> None:
        paused = replay.paused()
        progress = replay.progress()
        self.progress.set_text(progress_text(progress, paused))
        # Rounded to whole percent, so a bar is sent at most once a percent.
        share = round(progress, 2)
        self._progress_bar.set_value(share)
        self._replay_lamp_bar.set_value(share)
        self._replay_lamp_share.set_text(
            f"{progress:.0%}" + (" held" if paused else ""),
        )
        self.hold.set_text("Resume" if paused else "Hold")
        self.hold.props(f"icon={'play_arrow' if paused else 'pause'}")

    def _board_control(
        self,
        text: str,
        handler: Callable[[], None],
        *,
        flow_tip: str | None = None,
    ) -> ui.button:
        """Build a button that needs a board, disabled when there is none.

        With `flow_tip`, the button is one the guided flow disables while it
        runs, and the tip, which names the flow, is shown only then.
        """
        button = ui.button(text, on_click=handler)
        if not self._board():
            button.disable()
            with button:
                ui.tooltip(NO_BOARD)
        elif flow_tip is not None:
            with button:
                self._flow_tips[button.id] = ui.tooltip(flow_tip).props(
                    "no-parent-event",
                )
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

    def _send_guided(self, command: DeviceCommand | None) -> None:
        """Send a command of the guided flow; a refusal on the host stops it."""
        commands = self._sources.commands
        if command is None or commands is None:
            return
        try:
            commands.submit(command)
        except CommandError as error:
            self._guide.refused(str(error))

    def _guided_start_clicked(self) -> None:
        self._guide.start(
            bool(self.accel.value),
            bool(self.gyro.value),
            bool(self.mag.value),
        )
        self.refresh()

    def _guided_back_clicked(self) -> None:
        self._guide.back()
        self.refresh()

    def _guided_skip_clicked(self) -> None:
        self._guide.skip()
        self.refresh()

    def _guided_cancel_clicked(self) -> None:
        self._guide.cancel()
        self.refresh()

    def _guided_save_clicked(self) -> None:
        if self._guide.can_save():
            self._save_dialog.open()

    def _guided_save_confirmed(self) -> None:
        self._save_dialog.close()
        self._guide.confirm_save(self._sources.snapshot().response_line)
        self.refresh()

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


def _segment_classes(colour: str) -> str:
    """Return the classes of one accuracy meter segment lit in `colour`."""
    if colour == UNLIT_SEGMENT:
        return "deck-seg deck-seg-off col"
    return f"deck-seg bg-{colour} col"


def _level_word_classes(level: int | None) -> str:
    """Return the classes of the accuracy word beside a Live meter."""
    colour = "grey-6" if level is None else accuracy_tone(level).colour
    return f"text-caption text-{colour}"


def _orientation_empty_text(sensor: int, board: bool, enabled: bool) -> str:
    """Return the board view's note when the selected source has printed nothing.

    A replay has no board to command, so it only waits for the recording;
    a source this session already enabled is only waiting for its sample.
    """
    if not board:
        return f"no samples of {sensor_name(sensor)} in the recording so far"
    if enabled:
        return f"no samples of {sensor_name(sensor)} yet; it is enabled"
    return missing_rotation_text(sensor)


def build_page(sources: Sources) -> Page:
    """Build the page for one client.

    A timer refreshes it at most 30 times a second; the tables, the readouts
    and the board view send only what changed, and a chart is drawn at most
    10 times a second.
    """
    return Page(sources)
