# SPDX-License-Identifier: MIT
from nicegui import ElementFilter, ui
from nicegui.testing import User

from pico_gui.session import State, Status
from pico_gui.shell import (
    REFRESH_HZ,
    REFRESH_INTERVAL_SECONDS,
    ConnectionBar,
    describe,
)
from pico_gui.theme import STATE_COLOURS


def test_the_refresh_rate_is_at_most_thirty_hertz() -> None:
    assert REFRESH_HZ <= 30
    assert REFRESH_INTERVAL_SECONDS >= 1 / 30


def test_describe_names_state_and_counts() -> None:
    assert describe(Status(State.CONNECTED, "", 12, 0)) == "connected (12 lines)"


def test_describe_includes_a_failure_detail_and_dropped_lines() -> None:
    text = describe(Status(State.FAILED, "stream lost", 3, 2))
    assert text == "failed: stream lost (3 lines, 2 too long and dropped)"


def test_every_state_has_a_colour() -> None:
    assert set(STATE_COLOURS) == set(State)


async def test_without_a_title_the_source_is_the_heading(user: User) -> None:
    @ui.page("/")
    def build() -> None:
        ConnectionBar("replay session.txt")

    await user.open("/")
    assert user.client is not None
    with user.client:
        (heading,) = ElementFilter(kind=ui.label, content="replay session.txt")
    assert heading.props["role"] == "heading"


async def test_a_title_heads_the_source(user: User) -> None:
    @ui.page("/")
    def build() -> None:
        ConnectionBar("replay session.txt", title="BNO085")

    await user.open("/")
    assert user.client is not None
    with user.client:
        (heading,) = ElementFilter(kind=ui.label, content="BNO085")
        (source,) = ElementFilter(kind=ui.label, content="replay session.txt")
    assert heading.props["role"] == "heading"
    assert "role" not in source.props
