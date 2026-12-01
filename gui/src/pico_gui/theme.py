# SPDX-License-Identifier: MIT
"""The shared look of every family GUI: a dark instrument panel.

A bench is often a dim room, and a near-black page keeps the lit states
legible at a glance. Panels are hairline boxes with a cyan mark on two
corners; live values are phosphor cyan; magenta marks the guided step;
four state colours light the lamps: green for a good state, red for a
fault, blue for information and amber for a caution. The spacing scale is
NiceGUI's own padding and gap, set once here for every element.
"""

from nicegui import ui

from pico_gui.session import State

_PRIMARY = "#5ee7ff"
_PALETTE = {
    "secondary": "#7d8ea1",
    "accent": "#f472d0",
    "dark": "#0b1016",
    "dark_page": "#06080b",
    "positive": "#22c55e",
    "negative": "#f87171",
    "info": "#38bdf8",
    "warning": "#fbbf24",
}
# NiceGUI pads a card and spaces a row or a column by its two variables, so
# one rule sets the spacing of the whole page. The `deck-` classes are the
# widgets of `pico_gui._deck`. Small text is at least 4.5:1 against its
# panel (WCAG 2).
#
# NiceGUI declares the cascade layers `theme, base, quasar, nicegui,
# components, utilities, overrides, quasar_importants`. For `!important`
# declarations the layer order reverses, so Quasar's important rules in
# `quasar_importants` beat every unlayered important rule and lose to an
# important rule in `overrides`. The rules that must beat a Quasar
# `!important` therefore sit in `overrides`: the grey-6 text colour, raised
# from Quasar's #757575 to 4.5:1, and the disabled button, drawn flat and
# dashed rather than merely dimmed.
_CSS = """
:root {
  --nicegui-default-padding: 1rem;
  --nicegui-default-gap: 0.75rem;
  --deck-line: #1a2430;
  --deck-dim: #7d8ea1;
  --deck-ink: #d7e0ea;
  --deck-cyan: #5ee7ff;
}
body { color: var(--deck-ink); }
.deck-header { background: #05070a; border-bottom: 1px solid var(--deck-line); }
.deck-panel {
  position: relative; min-width: 0; padding: 14px 16px;
  background: linear-gradient(180deg, #0b1016, #090d12);
  border: 1px solid var(--deck-line); border-radius: 4px;
}
.deck-panel::before, .deck-panel::after {
  content: ""; position: absolute; width: 10px; height: 10px;
  border-color: var(--deck-cyan); opacity: .55; pointer-events: none;
}
.deck-panel::before {
  top: -1px; left: -1px; border-top: 2px solid; border-left: 2px solid;
}
.deck-panel::after {
  bottom: -1px; right: -1px; border-bottom: 2px solid; border-right: 2px solid;
}
.deck-kicker {
  font-size: 11px; letter-spacing: .16em; font-weight: 500; color: var(--deck-dim);
}
.deck-caps { text-transform: uppercase; }
.deck-num { font-variant-numeric: tabular-nums; }
.deck-lamp.q-chip {
  border-radius: 3px; font-size: 11px; letter-spacing: .14em; margin: 0;
}
.deck-lamp.q-chip--outline .q-icon { filter: drop-shadow(0 0 4px currentColor); }
.deck-alert {
  border: 1px solid #f87171; border-radius: 4px;
  background: repeating-linear-gradient(135deg, #7f1d1d 0 14px, #6b1717 14px 28px);
}
.deck-panel .q-table__card, .deck-panel .q-table {
  background: transparent; box-shadow: none;
}
.deck-panel .q-table th { color: var(--deck-dim); white-space: normal; }
.deck-panel .q-table td, .deck-panel .q-table th {
  border-color: var(--deck-line) !important;
}
.q-tooltip {
  background: #111a23; border: 1px solid var(--deck-line); color: var(--deck-ink);
}
.deck-strip { border-bottom: 1px solid var(--deck-line); padding-bottom: 6px; }
.deck-strip .q-tab { letter-spacing: .12em; min-height: 36px; }
.deck-views.q-tab-panels { background: transparent; }
.deck-dot {
  width: 8px; height: 8px; border-radius: 50%; flex: none; display: inline-block;
}
.deck-tick { width: 14px; height: 2px; background: var(--deck-cyan); opacity: .7; }
.deck-readout {
  font-size: 54px; font-weight: 200; line-height: 1; color: var(--deck-cyan);
  text-shadow: 0 0 18px rgba(94, 231, 255, .25);
}
.deck-readout-unit { font-size: 22px; font-weight: 200; color: var(--deck-dim); }
.deck-vector { font-size: 16px; font-weight: 300; color: var(--deck-cyan); }
.deck-numeral {
  font-size: 30px; font-weight: 200; line-height: 1; color: var(--deck-dim);
}
.deck-meter-label { font-size: 10px; letter-spacing: .04em; }
.deck-seg { height: 6px; border-radius: 1px; min-width: 18px; }
.deck-seg-off { background: #1a232d; }
.deck-overlay {
  background: #06090d; border: 1px solid var(--deck-line); border-radius: 4px;
  z-index: 10;
}
.deck-good { border: 1px solid #22c55e; border-radius: 4px; background: #0c2416; }
.deck-guided {
  padding: 16px 18px; border: 1px dashed rgba(244, 114, 208, .55);
  border-radius: 4px; background: #160b14;
}
.deck-panel.deck-current {
  border-color: #f472d0;
  box-shadow: 0 0 0 1px rgba(244, 114, 208, .55), 0 0 18px rgba(244, 114, 208, .18);
}
.deck-current::before, .deck-current::after { border-color: #f472d0; opacity: 1; }
.deck-current .deck-numeral { color: #f472d0; }
.deck-replay-lamp {
  gap: 8px; height: 24px; padding: 0 10px; border: 1px solid #1b4a57;
  border-radius: 3px; background: #080c10; color: var(--deck-cyan);
  font-size: 11px; letter-spacing: .14em;
}
.deck-scope + .deck-scope { border-top: 1px solid var(--deck-line); }
.deck-rule { background: var(--deck-line); }
.deck-retry.q-btn { padding: 2px 12px; }
@layer overrides {
  .text-grey-6 { color: #8a8a8a !important; }
  .q-btn.disabled, .q-btn[disabled] {
    opacity: 1 !important; cursor: not-allowed !important;
    pointer-events: auto !important; background: transparent !important;
    color: #8a8a8a !important; box-shadow: none !important;
    border: 1px dashed #3a4856 !important;
  }
  .q-btn.disabled::before, .q-btn[disabled]::before {
    border-color: transparent !important; box-shadow: none !important;
  }
}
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
