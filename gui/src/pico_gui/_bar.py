# SPDX-License-Identifier: MIT
"""The texts and icons of the connection bar, kept apart from its widgets."""

from pico_gui.session import State, Status

# Material icon names, served by NiceGUI from its own package.
STATE_ICONS = {
    State.IDLE: "radio_button_unchecked",
    State.CONNECTED: "link",
    State.ENDED: "stop_circle",
    State.FAILED: "error",
}

__all__ = ("STATE_ICONS", "counts_text", "detail_text")


def counts_text(status: Status) -> str:
    """Return the line count and any line dropped for being too long."""
    text = f"{status.lines} lines"
    if status.dropped:
        text += f", {status.dropped} too long and dropped"
    return text


def detail_text(status: Status) -> str:
    """Return the bar's secondary text: the failure detail, then the counts."""
    if status.detail:
        return f"{status.detail} · {counts_text(status)}"
    return counts_text(status)
