# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The lesson-now shortcut as one of Cinnamon's own custom keyboard shortcuts.

Why not grab the key: Cinnamon's window manager grabs the keyboard while
Super is held (Super alone opens the menu), so another program's Super+key
grab never fires. A custom shortcut is Cinnamon's own, works with any key,
shows in its Keyboard settings, and runs `dateacher --lesson-now`, which
reaches the running app through its single-instance socket.

What Cinnamon wants (learned in DA Assistant): its custom-list holds bare
names, here custom-<crc32> (which never clashes with the custom0, custom1 its
own dialog adds); the binding is a list of strings; and adding or removing a
"__dummy__" entry in the list makes it rebuild its bindings. gsettings runs
as a subprocess with a timeout, never on the GUI thread.
"""

from __future__ import annotations

import ast
import zlib

from .. import proc
from . import entries

LIST_SCHEMA = "org.cinnamon.desktop.keybindings"
LIST_KEY = "custom-list"
ITEM_SCHEMA = "org.cinnamon.desktop.keybindings.custom-keybinding"
BASE = "/org/cinnamon/desktop/keybindings/custom-keybindings"
ENTRY = f"custom-{zlib.crc32(b'dateacher-lesson-now')}"
DUMMY = "__dummy__"
TIMEOUT = 3.0


def gtk_accel(text: str) -> str:
    """"Meta+H" -> "<Super>h"."""
    names = {"meta": "<Super>", "super": "<Super>", "win": "<Super>", "ctrl": "<Primary>",
             "control": "<Primary>", "alt": "<Alt>", "shift": "<Shift>"}
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return ""
    mods = []
    for p in parts[:-1]:
        if p.lower() not in names:
            raise ValueError(f"unknown modifier {p!r}")
        mods.append(names[p.lower()])
    key = parts[-1].lower() if len(parts[-1]) == 1 else parts[-1]
    return "".join(mods) + key


def _gvariant_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _gvariant_list(values: list[str]) -> str:
    return "[" + ", ".join(_gvariant_string(v) for v in values) + "]"


def _run(args: list[str]) -> str:
    try:
        done = proc.run(["gsettings", *args], timeout=TIMEOUT)
    except FileNotFoundError as exc:
        raise OSError("gsettings is not installed") from exc
    except proc.TimedOut as exc:
        raise OSError("gsettings didn't answer") from exc
    if done.returncode != 0:
        raise OSError(f"gsettings {' '.join(args[:3])}: "
                      f"{done.stderr.decode(errors='replace').strip()[:200]}")
    return done.stdout.decode(errors="replace")


def _current() -> list[str]:
    text = _run(["get", LIST_SCHEMA, LIST_KEY]).strip()
    if text.startswith("@as "):
        text = text[4:]
    try:
        return [str(e) for e in ast.literal_eval(text)] if text else []
    except (ValueError, SyntaxError) as exc:
        raise OSError(f"can't read {LIST_KEY}: {text[:80]!r}") from exc


def apply(hotkey: str) -> str:
    """Set (or, with an empty hotkey, remove) our shortcut. Returns a status line."""
    current = _current()
    item = f"{ITEM_SCHEMA}:{BASE}/{ENTRY}/"
    wanted = [e for e in current if e not in (ENTRY, DUMMY)]
    if hotkey:
        accel = gtk_accel(hotkey)
        _run(["set", item, "name", _gvariant_string("DAHungarianTutor: lesson now")])
        _run(["set", item, "command", _gvariant_string(f"{entries.command()} --lesson-now")])
        _run(["set", item, "binding", _gvariant_list([accel])])
        wanted.append(ENTRY)
    else:
        if ENTRY not in current:
            return "off"
        _run(["reset-recursively", item])
    # Toggle the dummy so Cinnamon rebuilds its bindings from the list.
    if DUMMY not in current:
        wanted.append(DUMMY)
    if wanted != current:
        _run(["set", LIST_SCHEMA, LIST_KEY, _gvariant_list(wanted)])
    return f"bound: {hotkey} (in Cinnamon's keyboard shortcuts)" if hotkey else "off"
