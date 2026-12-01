# SPDX-License-Identifier: MIT
"""Shell components shared by every family GUI."""

from nicegui import ui

from pico_gui._bar import STATE_ICONS, counts_text, detail_text
from pico_gui.session import State, Status
from pico_gui.theme import STATE_COLOURS

REFRESH_HZ = 30
REFRESH_INTERVAL_SECONDS = 1 / REFRESH_HZ

__all__ = (
    "REFRESH_HZ",
    "REFRESH_INTERVAL_SECONDS",
    "ConnectionBar",
    "StatusLine",
    "describe",
)


def describe(status: Status) -> str:
    """Return the connection state as one line of text."""
    text = status.state.value
    if status.detail:
        text += f": {status.detail}"
    return f"{text} ({counts_text(status)})"


class ConnectionBar:
    """A header bar naming the data source and the connection state.

    The state is a coloured chip; the failure detail and the line counts sit
    beside it as secondary text.
    """

    def __init__(self, source: str) -> None:
        with (
            ui.header()
            .classes("items-center q-px-md q-py-sm bg-dark")
            .props(
                "bordered",
            )
        ):
            ui.icon("sensors", size="sm", color="primary")
            ui.label(source).classes("text-h6 text-weight-medium")
            ui.space()
            self._detail = ui.label().classes("text-caption text-grey-5")
            self._chip = (
                ui.chip(
                    State.IDLE.value,
                    icon=STATE_ICONS[State.IDLE],
                    color=STATE_COLOURS[State.IDLE],
                    text_color="grey-1",
                )
                .props("square")
                .mark("connection-state")
            )

    def update(self, status: Status) -> None:
        self._chip.set_text(status.state.value)
        self._chip.set_background_color(STATE_COLOURS[status.state])
        self._chip.set_icon(STATE_ICONS[status.state])
        self._detail.set_text(detail_text(status))


class StatusLine:
    """One line of secondary text."""

    def __init__(self) -> None:
        self._label = ui.label().classes("text-caption text-grey-5")

    def update(self, text: str) -> None:
        self._label.set_text(text)
