# SPDX-License-Identifier: MIT
"""How the BNO085 page renders values: colours of states and readout texts.

Every function here takes values and returns values; the panel binds the
results to its widgets.
"""

from dataclasses import dataclass

from pico_gui_bno085.orientation import Orientation

# The readout of an angle the selected source does not give.
NO_READING = "—"


@dataclass(frozen=True)
class Tone:
    """The background and text colour of a chip, as Quasar colour names."""

    colour: str
    text_colour: str


# The accuracy levels in the order of their status bits (LP-4; 1000-3927
# §3.1.5): unreliable, low, medium and high, from red through amber to green.
ACCURACY_TONES = (
    Tone("negative", "grey-1"),
    Tone("deep-orange", "grey-1"),
    Tone("amber", "grey-10"),
    Tone("positive", "grey-1"),
)
# A sensor that reports no accuracy now: not in the window, or a G line.
MUTED_TONE = Tone("grey-8", "grey-4")

__all__ = (
    "ACCURACY_TONES",
    "MUTED_TONE",
    "NO_READING",
    "Tone",
    "accuracy_tone",
    "degrees_text",
    "empty_hint",
    "euler_readouts",
)


def accuracy_tone(level: int | None) -> Tone:
    """Return the chip colours of an accuracy level, or muted for none."""
    if level is None:
        return MUTED_TONE
    return ACCURACY_TONES[level]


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


def empty_hint(board: bool) -> str:
    """Return what to do next when a view has no samples to show.

    With a board, a sensor is enabled from the Sensors tab; a replay has no
    board to command, so it can only wait for the recording.
    """
    if board:
        return "Enable it in the Sensors tab."
    return "The recording has printed none so far."
