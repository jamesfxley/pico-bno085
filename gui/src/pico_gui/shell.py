# SPDX-License-Identifier: MIT
"""Shell components shared by every family GUI."""

from nicegui import ui

from pico_gui._bar import STATE_ICONS, counts_text, detail_text
from pico_gui._deck import LampState, lamp, paint_lamp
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
    """The page header: the instrument, the data source and the link lamp.

    `title` names the instrument as the heading and `source` sits under it
    as secondary text; without a title the source is the heading. The link
    lamp reads the connection state, lit in its state colour and filled on
    a failure; the failure detail and the line counts sit beside it.
    """

    def __init__(self, source: str, *, title: str = "") -> None:
        with ui.header(bordered=True).classes(
            "deck-header items-center no-wrap q-px-md q-py-sm",
        ):
            ui.icon("sensors", size="sm", color="primary")
            with ui.column().classes("gap-0"):
                heading = title or source
                ui.label(heading).classes(
                    "text-subtitle1 text-weight-bold deck-num",
                ).props('role=heading aria-level="1"').style(
                    "letter-spacing: .08em; line-height: 1.2",
                )
                if title:
                    ui.label(source).classes("text-caption text-grey-5").style(
                        "line-height: 1.2",
                    )
            ui.space()
            self._detail = ui.label().classes("text-caption text-grey-6 deck-num")
            self._chip = lamp(
                State.IDLE.value,
                STATE_ICONS[State.IDLE],
                "connection-state",
            )
            paint_lamp(self._chip, LampState(STATE_COLOURS[State.IDLE]))

    def update(self, status: Status) -> None:
        self._chip.set_text(status.state.value)
        self._chip.set_icon(STATE_ICONS[status.state])
        paint_lamp(
            self._chip,
            LampState(
                STATE_COLOURS[status.state],
                alarm=status.state is State.FAILED,
            ),
        )
        self._detail.set_text(detail_text(status))


class StatusLine:
    """One line of secondary text."""

    def __init__(self) -> None:
        self._label = ui.label().classes("text-caption text-grey-5")

    def update(self, text: str) -> None:
        self._label.set_text(text)
