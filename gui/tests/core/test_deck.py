# SPDX-License-Identifier: MIT
import pytest

from pico_gui._bar import STATE_ICONS
from pico_gui._deck import LAMP_OFF, caps_safe, lamp
from pico_gui.session import State


@pytest.mark.parametrize("text", ["stream", "no board", "Rolling two second window"])
def test_plain_words_can_be_set_in_capitals(text: str) -> None:
    assert caps_safe(text)


@pytest.mark.parametrize(
    "text",
    ["µT", "m/s²", "1000-3927 §3.2", "50%", "Acceleration (0x01)", "", " stream"],
)
def test_a_unit_or_a_symbol_keeps_its_case(text: str) -> None:
    assert not caps_safe(text)


def test_every_link_lamp_text_can_be_set_in_capitals() -> None:
    for state in State:
        assert caps_safe(state.value)
    assert set(STATE_ICONS) == set(State)


def test_a_lamp_refuses_text_it_would_change() -> None:
    with pytest.raises(ValueError, match="plain words"):
        lamp("50%", "replay", "replay-lamp")


def test_an_unlit_lamp_is_grey_and_outlined() -> None:
    assert LAMP_OFF.colour.startswith("grey")
    assert not LAMP_OFF.alarm
