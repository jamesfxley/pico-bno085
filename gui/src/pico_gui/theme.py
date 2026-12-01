# SPDX-License-Identifier: MIT
"""The shared look of every family GUI.

The scheme is dark: a bench is often a dim room, and a dark page keeps the
bright state colours legible at a glance. The palette is a slate page with
slightly lighter cards, one blue accent and four state colours. The spacing
scale is NiceGUI's own padding and gap, set once here for every element.
"""

from nicegui import ui

from pico_gui.session import State

_PRIMARY = "#3b82f6"
_PALETTE = {
    "secondary": "#64748b",
    "accent": "#a78bfa",
    "dark": "#161c24",
    "dark_page": "#0d1117",
    "positive": "#16a34a",
    "negative": "#dc2626",
    "info": "#0284c7",
    "warning": "#d97706",
}
# NiceGUI pads a card and spaces a row or a column by these variables, so
# one rule sets the spacing of the whole page.
_CSS = """
:root {
  --nicegui-default-padding: 1rem;
  --nicegui-default-gap: 0.75rem;
}
.q-card { border-radius: 10px; }
"""
STATE_COLOURS = {
    State.IDLE: "grey",
    State.CONNECTED: "positive",
    State.ENDED: "info",
    State.FAILED: "negative",
}

__all__ = ("STATE_COLOURS", "apply_theme")


def apply_theme() -> None:
    """Set the dark scheme, the palette and the spacing for the current page."""
    ui.dark_mode(value=True)
    ui.colors(primary=_PRIMARY, **_PALETTE)
    ui.add_css(_CSS)
