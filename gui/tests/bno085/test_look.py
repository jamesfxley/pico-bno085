# SPDX-License-Identifier: MIT
import pytest

from pico_gui_bno085._look import (
    ACCURACY_TONES,
    MUTED_TONE,
    NO_READING,
    Tone,
    accuracy_tone,
    degrees_text,
    empty_hint,
    euler_readouts,
)
from pico_gui_bno085.orientation import orientation_of
from pico_gui_bno085.panel import ACCURACY_NAMES


def test_every_accuracy_level_has_a_tone() -> None:
    assert len(ACCURACY_TONES) == len(ACCURACY_NAMES)


@pytest.mark.parametrize(
    ("level", "tone"),
    [
        (0, Tone("negative", "grey-1")),
        (1, Tone("deep-orange", "grey-1")),
        (2, Tone("amber", "grey-10")),
        (3, Tone("positive", "grey-1")),
    ],
)
def test_each_level_runs_from_red_to_green(level: int, tone: Tone) -> None:
    assert accuracy_tone(level) == tone


def test_no_level_is_muted() -> None:
    assert accuracy_tone(None) == MUTED_TONE
    assert MUTED_TONE not in ACCURACY_TONES


def test_the_tones_differ_by_level() -> None:
    assert len({tone.colour for tone in ACCURACY_TONES}) == len(ACCURACY_TONES)


def test_a_degree_reading_has_two_decimals_and_no_negative_zero() -> None:
    assert degrees_text(12.345) == "12.35"
    assert degrees_text(-0.001) == "0.00"
    assert degrees_text(-1.5) == "-1.50"


def test_the_readouts_are_dashes_without_an_orientation() -> None:
    assert euler_readouts(None) == (NO_READING, NO_READING, NO_READING)


def test_the_readouts_are_yaw_pitch_and_roll() -> None:
    orientation = orientation_of((0.24121, -0.03625, 0.03137, -0.96930))
    assert euler_readouts(orientation) == ("-151.93", "-3.16", "-4.50")


def test_an_empty_view_points_a_board_at_the_sensors_tab() -> None:
    assert empty_hint(board=True) == "Enable it in the Sensors tab."


def test_an_empty_replay_view_waits_for_the_recording() -> None:
    assert empty_hint(board=False) == "The recording has printed none so far."
