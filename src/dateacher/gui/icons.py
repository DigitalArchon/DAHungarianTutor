# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's icons, drawn here rather than taken from an emoji font.

Emoji come from a colour font, and the Qt in the PySide6 wheel can't draw every
kind: Fedora's Noto Color Emoji is COLRv1 only, and there the speaker and
microphone buttons were empty and the marks before a lesson's result were missing.
So nothing the app draws itself uses an emoji (a test checks): each icon is a small
SVG in the theme's colours, written into the data folder's marks like the
stylesheet's ticks (theme.mark_file).

* `set_icon(button, name)`: a button's icon. Qt draws the SVG at whatever size
  and screen scale it needs, and dimmed (text_disabled) when the button is off.
* `img(name)`: an <img> for a label's rich text, with 2× and 3× copies that Qt
  picks on a 1.5×, 2× or 3× screen.

A theme change (theme.apply) calls `refresh`: every button's icon is drawn again
in the new colours, and each window that wrote icons into its text writes it
again (its `redraw_icons`).
"""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QSize, QUrl
from PySide6.QtGui import QIcon

from . import theme

ICON = 16              # a button's icon beside its words, in pixels
ICON_ALONE = 18        # a button that is only an icon
PROPERTY = "drawnIcon"  # on a button: the icon's name (and +"Colour": its colour's)

# Line icons: strokes in the icon's colour, with round ends.
_LINE = 'fill="none" stroke="{fg}" stroke-linecap="round" stroke-linejoin="round"'
# Filled shapes, with a thin edge of the same colour to round their corners.
_SOLID = 'fill="{fg}" stroke="{fg}" stroke-width="1" stroke-linejoin="round"'
# A mark cut into a filled shape, in the window's colour.
_CUT = 'fill="none" stroke="{bg}" stroke-linecap="round" stroke-linejoin="round"'

# Each drawn in a 16×16 box: {fg} is the icon's colour, {bg} the window's.
SHAPES: dict[str, str] = {
    # A loudspeaker with two sound waves: play a recording.
    "speaker": (f'<path d="M1.75 5.75 H4.5 L8 2.75 V13.25 L4.5 10.25 H1.75 Z" {_SOLID}/>'
                f'<path d="M10.1 5.6 A3 3 0 0 1 10.1 10.4 M12 3.4 A5.8 5.8 0 0 1 12 12.6" '
                f'{_LINE} stroke-width="1.5"/>'),
    # Two people, one behind the other: hear someone else say it.
    "speakers": ('<circle cx="10.75" cy="4.25" r="2.25" fill="{fg}"/>'
                 f'<path d="M7 11.75 C7 8.25 14.5 8.25 14.5 11.75 Z" {_SOLID}/>'
                 f'<circle cx="5.75" cy="6.5" r="3" {_CUT} stroke-width="1.5"/>'
                 '<circle cx="5.75" cy="6.5" r="2.5" fill="{fg}"/>'
                 f'<path d="M1.25 14.5 C1.25 10.25 10.25 10.25 10.25 14.5 Z" {_CUT} '
                 'stroke-width="1.5"/>'
                 f'<path d="M1.25 14.5 C1.25 10.25 10.25 10.25 10.25 14.5 Z" {_SOLID}/>'),
    # A microphone on its stand: record yourself.
    "mic": ('<rect x="5.5" y="1.25" width="5" height="8.5" rx="2.5" fill="{fg}"/>'
            f'<path d="M3.25 7.5 A4.75 4.75 0 0 0 12.75 7.5 M8 12.25 V14.75 '
            f'M5.25 14.75 H10.75" {_LINE} stroke-width="1.5"/>'),
    # An exclamation mark in a circle: a computer voice not yet checked by a person.
    "unsure": ('<circle cx="8" cy="8" r="6.75" fill="{fg}"/>'
               f'<path d="M8 4.5 V8.75" {_CUT} stroke-width="1.9"/>'
               '<circle cx="8" cy="11.4" r="1.05" fill="{bg}"/>'),
    "stop": '<rect x="3.5" y="3.5" width="9" height="9" rx="1.75" fill="{fg}"/>',
    "play": f'<path d="M5 2.75 L13.25 8 L5 13.25 Z" {_SOLID}/>',
    "close": f'<path d="M4 4 L12 12 M12 4 L4 12" {_LINE} stroke-width="1.8"/>',
    # An old desk telephone: a call heard through a phone line.
    "phone": (f'<path d="M2.5 6.5 C3.5 3 12.5 3 13.5 6.5" {_LINE} stroke-width="2.2"/>'
              '<rect x="1" y="5.5" width="4" height="2.75" rx="1.1" fill="{fg}"/>'
              '<rect x="11" y="5.5" width="4" height="2.75" rx="1.1" fill="{fg}"/>'
              f'<path d="M5.25 9.5 H10.75 L13.5 14.25 H2.5 Z" {_SOLID}/>'
              '<circle cx="8" cy="11.9" r="1.35" fill="{bg}"/>'),
    # A pencil, point down to the left: a correction.
    "pencil": ('<g transform="rotate(45 8 8)">'
               f'<path d="M5.8 2.95 A2.2 2.2 0 0 1 10.2 2.95 V11 L8 15.25 L5.8 11 Z" '
               f'{_SOLID}/>'
               f'<path d="M5.8 5 H10.2 M5.8 11 H10.2" {_CUT} stroke-width="0.9"/></g>'),
    # Results: right, an accent slip, wrong; and the answer shown (a light bulb).
    "correct": ('<circle cx="8" cy="8" r="7.25" fill="{fg}"/>'
                f'<path d="M4.6 8.2 L7 10.5 L11.4 5.6" {_CUT} stroke-width="1.9"/>'),
    "accent": ('<path d="M8 1.5 L14.75 13.25 H1.25 Z" fill="{fg}" stroke="{fg}" '
               'stroke-width="1.5" stroke-linejoin="round"/>'
               f'<path d="M8 5.75 V9" {_CUT} stroke-width="1.9"/>'
               '<circle cx="8" cy="11.25" r="1.05" fill="{bg}"/>'),
    "wrong": ('<circle cx="8" cy="8" r="7.25" fill="{fg}"/>'
              f'<path d="M5.4 5.4 L10.6 10.6 M10.6 5.4 L5.4 10.6" {_CUT} '
              'stroke-width="1.9"/>'),
    "hint": (f'<path d="M5.75 10.75 C5.75 9.25 3.5 8.25 3.5 5.75 A4.5 4.5 0 0 1 12.5 5.75 '
             f'C12.5 8.25 10.25 9.25 10.25 10.75 Z" {_SOLID}/>'
             f'<path d="M5.9 5.6 A2.2 2.2 0 0 1 8 3.4" {_CUT} stroke-width="1.1"/>'
             f'<path d="M6 12.75 H10 M6.75 14.75 H9.25" {_LINE} stroke-width="1.5"/>'),
    # A plain tick: in use, in your lessons.
    "check": f'<path d="M3 8.5 L6.5 12 L13 4.5" {_LINE} stroke-width="2"/>',
}

# The colour (a theme colour's name) each icon has unless one is given.
COLOURS = {"correct": "success", "accent": "warning", "wrong": "error", "hint": "accent",
           "pencil": "warning", "check": "success", "unsure": "error"}

_icons: dict[tuple[Path, Path], QIcon] = {}


def svg(name: str, fg: str, bg: str, size: int = 16) -> str:
    """The icon `name` as an SVG `size` pixels square, in `fg` on `bg` (#rrggbb)."""
    body = SHAPES[name].format(fg=fg, bg=bg)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
            f'viewBox="0 0 16 16">{body}</svg>')


def _file(name: str, colour: str, scale: int = 1) -> Path:
    fg, bg = theme.colour(colour), theme.colour("window")
    stem = f"icon-{name}-{fg.lstrip('#')}"
    if "{bg}" in SHAPES[name]:
        stem += f"-{bg.lstrip('#')}"
    # Qt's own naming: on a 2x screen it takes name@2x.svg in place of name.svg.
    suffix = f"@{scale}x" if scale > 1 else ""
    return theme.mark_file(f"{stem}{suffix}.svg", svg(name, fg, bg, 16 * scale))


def icon(name: str, colour: str | None = None) -> QIcon:
    """The icon `name` in the theme's `colour` (its usual one if not given), and in
    text_disabled on a button that is off."""
    normal = _file(name, colour or COLOURS.get(name, "text"))
    disabled = _file(name, "text_disabled")
    if (normal, disabled) not in _icons:
        drawn = QIcon(str(normal))
        drawn.addFile(str(disabled), QSize(), QIcon.Mode.Disabled)
        _icons[normal, disabled] = drawn
    return _icons[normal, disabled]


def set_icon(button, name: str, colour: str | None = None, size: int = ICON) -> None:
    """Show the icon `name` on `button` (anything with setIcon), redrawn on a theme
    change. A button that is only an icon keeps a tooltip and an accessible name."""
    button.setProperty(PROPERTY, name)
    button.setProperty(PROPERTY + "Colour", colour or "")
    button.setIcon(icon(name, colour))
    button.setIconSize(QSize(size, size))


def shown(widget) -> str:
    """The name of the icon `widget` shows ("" if none)."""
    return widget.property(PROPERTY) or ""


def img(name: str, colour: str | None = None, size: int = 16) -> str:
    """An inline <img> of the icon for a label's rich text, `size` pixels square."""
    for scale in (2, 3):
        _file(name, colour or COLOURS.get(name, "text"), scale)
    url = QUrl.fromLocalFile(str(_file(name, colour or COLOURS.get(name, "text"))))
    return (f'<img src="{html.escape(url.toString())}" width="{size}" height="{size}" '
            'style="vertical-align: middle">')


def rich(text: str, mark: str | None = None, colour: str | None = None,
         size: int = 16) -> str:
    """Plain `text` as rich text (escaped, its lines kept), after the icon `mark`."""
    body = html.escape(text, quote=False).replace("\n", "<br>")
    if not mark:
        return body
    return f"{img(mark, colour, size)}&nbsp;{body}" if body else img(mark, colour, size)


def refresh(app) -> None:
    """After a theme change: every button's icon in the new colours, and every window
    that wrote icons into its text writes it again."""
    for widget in app.allWidgets():
        name = widget.property(PROPERTY)
        if name and hasattr(widget, "setIcon"):
            widget.setIcon(icon(name, widget.property(PROPERTY + "Colour") or None))
        redraw = getattr(widget, "redraw_icons", None)
        if callable(redraw):
            redraw()
