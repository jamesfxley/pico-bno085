# SPDX-License-Identifier: MIT
from pico_gui._bar import STATE_ICONS, counts_text, detail_text
from pico_gui.session import State, Status


def test_every_state_has_an_icon() -> None:
    assert set(STATE_ICONS) == set(State)


def test_the_counts_name_the_lines() -> None:
    assert counts_text(Status(State.CONNECTED, "", 12, 0)) == "12 lines"


def test_the_counts_add_the_dropped_lines() -> None:
    text = counts_text(Status(State.CONNECTED, "", 12, 2))
    assert text == "12 lines, 2 too long and dropped"


def test_the_detail_is_the_counts_without_a_failure() -> None:
    assert detail_text(Status(State.ENDED, "", 7, 0)) == "7 lines"


def test_the_detail_leads_with_a_failure() -> None:
    text = detail_text(Status(State.FAILED, "stream lost", 3, 2))
    assert text == "stream lost · 3 lines, 2 too long and dropped"
