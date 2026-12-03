# SPDX-License-Identifier: MIT
"""The widgets of the instrument look: panels, small headings and lamps.

A lamp is an outlined chip that names one state of the session in a word
and lights in the colour of that state; a fault fills it. The styles these
widgets name are set once by `pico_gui.theme`.
"""

import re
from dataclasses import dataclass

from nicegui import ui

__all__ = (
    "LAMP_OFF",
    "LampState",
    "caps_safe",
    "kicker",
    "lamp",
    "paint_lamp",
    "panel",
)

# A heading is set in capitals only when it is plain words. Capitals change
# a unit or a symbol (µ becomes M), so text holding anything else keeps
# the case it was written in.
_PLAIN_WORDS = re.compile(r"[A-Za-z]+( [A-Za-z]+)*")
# An unlit lamp is grey-6, whose visible colour is the theme's override
# (#8a8a8a), not Quasar's own grey-6 (#757575), which is below 4.5:1 on a panel.
_OFF_COLOUR = "grey-6"


@dataclass(frozen=True)
class LampState:
    """How a lamp is lit: its Quasar colour and whether a fault fills it."""

    colour: str
    alarm: bool = False


LAMP_OFF = LampState(_OFF_COLOUR)


def caps_safe(text: str) -> bool:
    """Whether `text` reads the same set in capitals: words of letters only."""
    return _PLAIN_WORDS.fullmatch(text) is not None


def kicker(text: str) -> ui.label:
    """Build the small, spaced heading that names a panel or a group."""
    label = ui.label(text).classes("deck-kicker")
    if caps_safe(text):
        label.classes("deck-caps")
    return label


def panel() -> ui.element:
    """Return an empty instrument panel: a hairline box with corner marks."""
    return ui.element("div").classes("deck-panel")


def lamp(text: str, icon: str, marker: str) -> ui.chip:
    """Build an unlit lamp that reads `text` beside `icon`.

    `text` must be plain words, because a lamp is set in capitals.
    """
    if not caps_safe(text):
        message = f"a lamp's text must be plain words, not {text!r}"
        raise ValueError(message)
    return (
        ui.chip(text, icon=icon, color=_OFF_COLOUR)
        .props("outline square")
        .classes("deck-lamp deck-caps")
        .mark(marker)
    )


def paint_lamp(chip: ui.chip, state: LampState) -> None:
    """Light `chip` as `state` says; NiceGUI sends only what changed."""
    chip.set_background_color(state.colour)
    if state.alarm:
        chip.props(remove="outline")
    else:
        chip.props("outline")
