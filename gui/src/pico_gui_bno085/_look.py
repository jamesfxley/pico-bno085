# SPDX-License-Identifier: MIT
"""How the BNO085 page renders values: colours of states and readout texts.

Every function here takes values and returns values; the panel binds the
results to its widgets.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pico_gui._deck import LAMP_OFF, LampState
from pico_gui_bno085.controller import Phase
from pico_gui_bno085.orientation import Orientation

# The readout of an angle or a value the source does not give.
NO_READING = "—"


@dataclass(frozen=True)
class Tone:
    """The background and text colour of a chip, as Quasar colour names."""

    colour: str
    text_colour: str


# The accuracy levels in the order of their status bits (LP-4; 1000-3927
# §3.1.5): unreliable, low, medium and high, from red through amber to green.
# The colours are light on the dark page, so the text on them is dark.
ACCURACY_TONES = (
    Tone("negative", "grey-10"),
    Tone("deep-orange", "grey-10"),
    Tone("amber", "grey-10"),
    Tone("positive", "grey-10"),
)
# A sensor that reports no accuracy now: not in the window, or a G line.
MUTED_TONE = Tone("grey-8", "grey-4")

# One colour per plotted sensor, the same on every view: the dot beside its
# name, its trace and its step. A sensor without its own colour is slate.
SENSOR_COLOURS = {
    0x01: "#2dd4bf",
    0x02: "#a78bfa",
    0x03: "#60a5fa",
}
OTHER_SENSOR_COLOUR = "#64748b"
# The x, y and z traces of one sensor are its colour at falling opacity, as
# two hexadecimal digits of alpha.
AXIS_ALPHAS = ("ff", "b0", "66")
# An accuracy meter has one segment per level; the segments up to the
# current level are lit in that level's colour, the rest are unlit.
UNLIT_SEGMENT = "unlit"

__all__ = (
    "ACCURACY_TONES",
    "AXIS_ALPHAS",
    "MUTED_TONE",
    "NO_READING",
    "OTHER_SENSOR_COLOUR",
    "SENSOR_COLOURS",
    "UNLIT_SEGMENT",
    "Tone",
    "accuracy_tone",
    "command_lamp",
    "degrees_text",
    "empty_hint",
    "euler_readouts",
    "meter_segments",
    "plot_hint",
    "recording_lamp",
    "sensor_colour",
    "stream_lamp",
    "table_hint",
    "vector_readouts",
)


def accuracy_tone(level: int | None) -> Tone:
    """Return the chip colours of an accuracy level, or muted for none."""
    if level is None:
        return MUTED_TONE
    return ACCURACY_TONES[level]


def meter_segments(level: int | None) -> tuple[str, ...]:
    """Return the colour of each segment of an accuracy meter.

    Segment `n` stands for level `n`; it is lit in the colour of the
    current level when the level reaches it. A sensor with no level, and
    every segment above the level, is unlit.
    """
    lit = -1 if level is None else level
    return tuple(
        ACCURACY_TONES[lit].colour if index <= lit else UNLIT_SEGMENT
        for index in range(len(ACCURACY_TONES))
    )


def sensor_colour(sensor: int) -> str:
    """Return the colour that marks `sensor` on every view."""
    return SENSOR_COLOURS.get(sensor, OTHER_SENSOR_COLOUR)


def degrees_text(value: float) -> str:
    """Return `value` as a degree reading, without a sign on a zero.

    A reading that rounds to zero is a zero whatever side of it the
    arithmetic landed on, so the readout never shows `-0.00`.
    """
    text = f"{value:.2f}"
    return text[1:] if text == "-0.00" else text


def euler_readouts(orientation: Orientation | None) -> tuple[str, str, str]:
    """Return the yaw, pitch and roll readouts, or a dash for each without one."""
    if orientation is None:
        return (NO_READING, NO_READING, NO_READING)
    euler = orientation.euler
    return (
        degrees_text(euler.yaw_deg),
        degrees_text(euler.pitch_deg),
        degrees_text(euler.roll_deg),
    )


def vector_readouts(values: Sequence[float] | None) -> tuple[str, str, str]:
    """Return the x, y and z readouts of a vector sample, signed.

    A sample with fewer than three values, such as an `E` line, and no
    sample at all read a dash on each axis.
    """
    if values is None or len(values) < 3:
        return (NO_READING, NO_READING, NO_READING)
    x, y, z = values[:3]
    return (f"{x:+.2f}", f"{y:+.2f}", f"{z:+.2f}")


def empty_hint(board: bool) -> str:
    """Return what to do next when nothing has reported.

    With a board, a sensor is enabled from the Sensors view; a replay has
    no board to command, so it can only wait for the recording.
    """
    if board:
        return "Enable a sensor in the Sensors view."
    return "The recording has printed no sensor line so far."


def table_hint(board: bool) -> str:
    """Return the empty state of a table of sensors."""
    return f"No sensor has reported yet. {empty_hint(board)}"


def plot_hint(board: bool, enabled: bool) -> str:
    """Return the empty state of one sensor's plot.

    `enabled` is whether this session has enabled the sensor; a sensor
    already enabled is only waiting, so the hint does not ask for it again.
    """
    if not board:
        return "The recording has printed no sample of this sensor so far."
    if enabled:
        return "Enabled; no sample has arrived yet."
    return "Enable this sensor in the Sensors view."


def stream_lamp(stalled: bool, flowing: bool, live: bool) -> LampState:
    """Return how the stream lamp is lit.

    `stalled` is the silence alert, `flowing` that a sensor has a sample in
    the window and `live` that the session is connected. A silence is a
    fault; samples on a live session are good, and samples on a session
    that is no longer connected, such as a finished replay, are information.
    """
    if stalled:
        return LampState("negative", alarm=True)
    if not flowing:
        return LAMP_OFF
    return LampState("positive" if live else "info")


def command_lamp(phase: Phase | None) -> tuple[str, LampState]:
    """Return the command lamp's text and how it is lit.

    A phase of none is a replay, which has no board to command.
    """
    if phase is None:
        return ("no board", LAMP_OFF)
    if phase is Phase.LIVE:
        return ("commands", LampState("positive"))
    if phase is Phase.CONNECTING:
        return ("connecting", LampState("warning"))
    return ("refused", LampState("negative", alarm=True))


def recording_lamp(active: bool) -> LampState:
    """Return how the recording lamp is lit: red while a recording runs."""
    return LampState("negative") if active else LAMP_OFF
