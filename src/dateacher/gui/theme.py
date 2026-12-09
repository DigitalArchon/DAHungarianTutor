# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Colours, after Sealed Lore's themes: Dark, and High contrast for poor eyesight.

resources/style.qss names colours (@panel, @text_dim); a theme fills them in.
New colours go into the themes here, never straight into the stylesheet.

Contrast (WCAG): in Dark, body text is 12-14:1 on its grounds; dim, hint,
placeholder and disabled text at least 4.5:1; the outlines of fields, buttons and
tick boxes at least 3:1. High contrast keeps every text at 6:1 or more and every
outline at 3:1 or more against black.

Qt draws some marks itself in its light palette's black (the arrows on spin boxes
and drop-downs, a tick in a box styled by the sheet): the stylesheet names them
like colours (`image: @check`), and each is a small SVG in the theme's colour, in
the data folder's marks folder (`mark_file`). The app's icons (icons.py) are
drawn there the same way.
"""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path

from PySide6.QtGui import QColor, QPalette

from .. import paths

DARK: dict[str, str] = {
    "window": "#16181d",
    "panel": "#1b1e25",
    "field": "#14161a",
    "row_alternate": "#171a20",
    "border": "#23262f",
    "control_border": "#646c7e",
    "button": "#252a36",
    "button_border": "#646c7e",
    "button_hover": "#2e3445",
    "button_pressed": "#1f2330",
    "button_disabled": "#1a1c22",
    "button_disabled_border": "#3a3f4b",
    "hover_border": "#8891ad",
    "indicator_border": "#646c7e",
    "primary": "#3b5ea8",
    "primary_border": "#5a80cc",
    "primary_hover": "#4670c0",
    "primary_text": "#f2f5fb",
    "text": "#d8dbe2",
    "text_bright": "#e4e7ee",
    "text_heading": "#c9ceda",
    "text_dim": "#8a91a0",
    "text_hint": "#828a99",
    "text_placeholder": "#7f8798",
    "text_disabled": "#80889a",
    "text_soft": "#b9bfcb",
    "accent": "#7aa2f7",
    "selection": "#2b3a5c",
    "text_selection": "#33456b",
    "scrollbar": "#4a5165",
    "scrollbar_hover": "#626b84",
    "success": "#9ece6a",
    "warning": "#e0af68",
    "error": "#f7768e",
    "lesson_border": "#3b4261",
    "recording": "#4a2030",
    "recording_heard": "#6b2a3d",
    "recording_heard_border": "#ff9fb0",
    # The tray badge: a few snoozed lessons, then many. Told apart by more than hue
    # (2.6:1 between them, and dark figures on the one, white on the other).
    "badge_few": "#e0af68",
    "badge_few_text": "#16181d",
    "badge_many": "#c9304f",
    "badge_many_text": "#ffffff",
}

# High contrast: black grounds, white text, outlines that show, yellow for focus and
# what is current (as Sealed Lore's).
HIGH_CONTRAST: dict[str, str] = {
    "window": "#000000",
    "panel": "#000000",
    "field": "#000000",
    "row_alternate": "#161616",
    "border": "#b3b3b3",
    "control_border": "#ffffff",
    "button": "#000000",
    "button_border": "#ffffff",
    "button_hover": "#2e2e2e",
    "button_pressed": "#474747",
    "button_disabled": "#000000",
    "button_disabled_border": "#8c8c8c",
    "hover_border": "#ffff00",
    "indicator_border": "#ffffff",
    "primary": "#0a4fc4",
    "primary_border": "#ffffff",
    "primary_hover": "#0847b0",
    "primary_text": "#ffffff",
    "text": "#ffffff",
    "text_bright": "#ffffff",
    "text_heading": "#ffffff",
    "text_dim": "#e6e6e6",
    "text_hint": "#d9d9d9",
    "text_placeholder": "#bfbfbf",
    "text_disabled": "#999999",
    "text_soft": "#ffffff",
    "accent": "#ffff00",
    "selection": "#0a3d91",
    "text_selection": "#0a4fc4",
    "scrollbar": "#bfbfbf",
    "scrollbar_hover": "#ffffff",
    "success": "#80ff80",
    "warning": "#ffd400",
    "error": "#ff7070",
    "lesson_border": "#ffffff",
    "recording": "#5c0018",
    "recording_heard": "#8c0026",
    "recording_heard_border": "#ff7070",
    "badge_few": "#ffd400",
    "badge_few_text": "#000000",
    "badge_many": "#c9304f",
    "badge_many_text": "#ffffff",
}

THEMES = {"dark": DARK, "high_contrast": HIGH_CONTRAST}
LABELS = {"dark": "Dark", "high_contrast": "High contrast"}
DEFAULT = "dark"

_current = DEFAULT


def known(name: str) -> str:
    """`name` if there is such a theme, else the default."""
    return name if name in THEMES else DEFAULT


def set_theme(name: str) -> str:
    """Choose the theme `colour`, `palette` and `stylesheet` read (`apply` uses it)."""
    global _current
    _current = known(name)
    return _current


def current() -> str:
    return _current


def colour(name: str, theme: str | None = None) -> str:
    return THEMES[known(theme or _current)][name]


# -- marks Qt would draw in black -----------------------------------------------------

# Name: (shape, colour name).
MARKS: dict[str, tuple[str, str]] = {
    "check": ("check", "primary_text"),
    "dot": ("dot", "primary_text"),
    "chevron_down": ("down", "text_soft"),
    "chevron_down_hover": ("down", "text_bright"),
    "chevron_down_disabled": ("down", "text_disabled"),
    "chevron_up": ("up", "text_soft"),
    "chevron_up_hover": ("up", "text_bright"),
    "chevron_up_disabled": ("up", "text_disabled"),
}
_PATHS = {
    "down": "M4 6.5 L8 10.5 L12 6.5",
    "up": "M4 9.5 L8 5.5 L12 9.5",
    "check": "M3.5 8.5 L6.5 11.5 L12.5 4.5",
}
_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" '
        'viewBox="0 0 16 16">{body}</svg>')
_checked: set[Path] = set()      # mark files already compared with their drawing this run


def _marks_folder() -> Path:
    # In the data folder, not a temporary one: the same few small files each start, so
    # nothing is left behind when the app is killed. (Made when a mark is written.)
    return paths.data_dir() / "marks"


def mark_file(name: str, svg: str) -> Path:
    """The marks folder's file `name`, holding `svg`. Compared once a run and written
    when missing or different, so a drawing changed in a new version replaces the old
    one; after that, asking again touches no file. Not fsynced: a file lost in a crash
    is simply written again."""
    path = _marks_folder() / name
    if path not in _checked:
        data = svg.encode("utf-8")
        try:
            same = path.read_bytes() == data
        except OSError:
            same = False
        if not same:
            paths.atomic_write(path, data, 0o644, sync=False)
        _checked.add(path)
    return path


def mark_url(shape: str, colour_value: str) -> str:
    """A stylesheet url() of the `shape` mark in `colour_value` (#rrggbb)."""
    if shape == "dot":
        body = f'<circle cx="8" cy="8" r="3.2" fill="{colour_value}"/>'
    else:
        width = "2" if shape == "check" else "1.8"
        body = (f'<path d="{_PATHS[shape]}" fill="none" stroke="{colour_value}" '
                f'stroke-width="{width}" stroke-linecap="round" '
                'stroke-linejoin="round"/>')
    path = mark_file(f"{shape}-{colour_value.lstrip('#')}.svg", _SVG.format(body=body))
    return f'url("{path.as_posix()}")'


# -- the stylesheet and the palette --------------------------------------------------------

def stylesheet(theme: str | None = None) -> str:
    template = resources.files("dateacher.resources").joinpath("style.qss").read_text("utf-8")
    colours = THEMES[known(theme or _current)]
    values = dict(colours)
    values.update({name: mark_url(shape, colours[c]) for name, (shape, c) in MARKS.items()})

    def fill(m: re.Match) -> str:
        return values[m.group(1)]

    return re.sub(r"@([a-z_]+)", fill, template)


def palette(theme: str | None = None) -> QPalette:
    """Qt's palette in the theme's colours: what the stylesheet doesn't draw (a frame,
    an arrow left to the style, a dialog Qt builds) is drawn from the palette, and
    Qt's own is light: black marks on dark grounds."""
    colours = THEMES[known(theme or _current)]

    def c(name: str) -> QColor:
        return QColor(colours[name])

    result = QPalette()
    roles = {
        QPalette.ColorRole.Window: "window",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "field",
        QPalette.ColorRole.AlternateBase: "row_alternate",
        QPalette.ColorRole.ToolTipBase: "panel",
        QPalette.ColorRole.ToolTipText: "text_bright",
        QPalette.ColorRole.PlaceholderText: "text_placeholder",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.Button: "button",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.BrightText: "text_bright",
        QPalette.ColorRole.Light: "hover_border",
        QPalette.ColorRole.Midlight: "button_border",
        QPalette.ColorRole.Mid: "control_border",
        QPalette.ColorRole.Dark: "border",
        QPalette.ColorRole.Shadow: "window",
        QPalette.ColorRole.Highlight: "selection",
        QPalette.ColorRole.HighlightedText: "text_bright",
        QPalette.ColorRole.Link: "accent",
        QPalette.ColorRole.LinkVisited: "accent",
    }
    for role, name in roles.items():
        result.setColor(role, c(name))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        result.setColor(QPalette.ColorGroup.Disabled, role, c("text_disabled"))
    return result


def apply(app, theme: str | None = None) -> None:
    """The theme on the whole application: its palette, its stylesheet, then its
    icons. Windows open now redraw, icons too (icons.refresh); colours a window drew
    into its text when it was filled (the add-ons list, a story's sentences) change
    when it is filled again."""
    from . import icons  # it reads the theme: imported here, when needed

    set_theme(theme or _current)
    app.setPalette(palette())
    app.setStyleSheet(stylesheet())
    icons.refresh(app)
