# SPDX-License-Identifier: MIT
import pytest

from pico_gui._deck import LAMP_OFF, LampState, caps_safe
from pico_gui_bno085._look import (
    ACCURACY_TONES,
    MUTED_TONE,
    NO_READING,
    OTHER_SENSOR_COLOUR,
    UNLIT_SEGMENT,
    Tone,
    accuracy_tone,
    command_lamp,
    degrees_text,
    empty_hint,
    euler_readouts,
    meter_segments,
    plot_hint,
    recording_lamp,
    sensor_colour,
    stream_lamp,
    table_hint,
    vector_readouts,
)
from pico_gui_bno085.controller import Phase
from pico_gui_bno085.orientation import orientation_of
from pico_gui_bno085.panel import ACCURACY_NAMES


def test_every_accuracy_level_has_a_tone() -> None:
    assert len(ACCURACY_TONES) == len(ACCURACY_NAMES)


@pytest.mark.parametrize(
    ("level", "tone"),
    [
        (0, Tone("negative", "grey-10")),
        (1, Tone("deep-orange", "grey-10")),
        (2, Tone("amber", "grey-10")),
        (3, Tone("positive", "grey-10")),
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


def test_an_empty_view_points_a_board_at_the_sensors_view() -> None:
    assert empty_hint(board=True) == "Enable a sensor in the Sensors view."


def test_an_empty_replay_view_waits_for_the_recording() -> None:
    assert empty_hint(board=False) == (
        "The recording has printed no sensor line so far."
    )


def test_an_empty_table_says_no_sensor_has_reported() -> None:
    assert table_hint(board=True) == (
        "No sensor has reported yet. Enable a sensor in the Sensors view."
    )
    assert table_hint(board=False).startswith("No sensor has reported yet. ")


def test_a_plot_hint_asks_for_a_sensor_only_when_it_is_off() -> None:
    assert plot_hint(board=True, enabled=False) == (
        "Enable this sensor in the Sensors view."
    )
    assert plot_hint(board=True, enabled=True) == (
        "Enabled; no sample has arrived yet."
    )


def test_a_replay_plot_hint_asks_for_nothing() -> None:
    for enabled in (False, True):
        hint = plot_hint(board=False, enabled=enabled)
        assert "nable" not in hint
        assert hint == "The recording has printed no sample of this sensor so far."


@pytest.mark.parametrize(
    ("level", "lit"),
    [(None, 0), (0, 1), (1, 2), (2, 3), (3, 4)],
)
def test_a_meter_lights_one_segment_per_level_reached(
    level: int | None,
    lit: int,
) -> None:
    segments = meter_segments(level)
    assert len(segments) == len(ACCURACY_NAMES)
    colour = UNLIT_SEGMENT if level is None else ACCURACY_TONES[level].colour
    assert segments[:lit] == (colour,) * lit
    assert segments[lit:] == (UNLIT_SEGMENT,) * (len(segments) - lit)


def test_each_plotted_sensor_has_its_own_colour() -> None:
    colours = [sensor_colour(sensor) for sensor in (0x01, 0x02, 0x03)]
    assert len(set(colours)) == 3
    assert OTHER_SENSOR_COLOUR not in colours
    assert sensor_colour(0x05) == OTHER_SENSOR_COLOUR


def test_vector_readouts_are_signed_to_two_decimals() -> None:
    assert vector_readouts((0.1, -0.204, 9.8, 7.0)) == ("+0.10", "-0.20", "+9.80")


def test_vector_readouts_are_dashes_without_three_values() -> None:
    assert vector_readouts(None) == (NO_READING,) * 3
    assert vector_readouts(()) == (NO_READING,) * 3


@pytest.mark.parametrize(
    ("stalled", "flowing", "live", "state"),
    [
        (True, True, True, LampState("negative", alarm=True)),
        (True, False, True, LampState("negative", alarm=True)),
        (False, True, True, LampState("positive")),
        (False, True, False, LampState("info")),
        (False, False, True, LAMP_OFF),
        (False, False, False, LAMP_OFF),
    ],
)
def test_the_stream_lamp(
    stalled: bool,
    flowing: bool,
    live: bool,
    state: LampState,
) -> None:
    assert stream_lamp(stalled=stalled, flowing=flowing, live=live) == state


@pytest.mark.parametrize(
    ("phase", "text", "state"),
    [
        (None, "no board", LAMP_OFF),
        (Phase.CONNECTING, "connecting", LampState("warning")),
        (Phase.LIVE, "commands", LampState("positive")),
        (Phase.REFUSED, "refused", LampState("negative", alarm=True)),
    ],
)
def test_the_command_lamp(phase: Phase | None, text: str, state: LampState) -> None:
    assert command_lamp(phase) == (text, state)


def test_every_lamp_text_can_be_set_in_capitals() -> None:
    phases: list[Phase | None] = [None, *Phase]
    for phase in phases:
        assert caps_safe(command_lamp(phase)[0])


def test_the_recording_lamp_is_red_while_recording() -> None:
    assert recording_lamp(active=True) == LampState("negative")
    assert recording_lamp(active=False) == LAMP_OFF
