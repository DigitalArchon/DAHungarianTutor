# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add-ons: decks and courses other people publish, some free and some paid, that make
DAHungarianTutor better when the learner has them (native recordings, more words, pictures,
stories and conversations). DAHungarianTutor works without any of them.

resources/addons.json lists the ones DAHungarianTutor knows: what each gives, who publishes
it, where to get it, and how to tell its file by what is in it (an Anki deck's name, a
course's contents), whatever the file is called. The learner puts the ones they have
in one folder; `scan` finds them there (any other file is left alone), and the
import-folder command imports each once, with DAHungarianTutor's fixes for its cards laid
over it (resources/addon_fixes.jsonl: corrections and spelling links by word, from an
AI review of these decks).

Reading a file can block on a slow disk or share, so scanning and importing run in a
worker process (`dateacher import-folder`); the app only reads what it left in the
database (state addons_scan, addons_files).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from . import db

SUFFIXES = {".apkg", ".colpkg", ".zip", ".pdf"}
MAX_DEPTH = 3                     # the folder, and folders in it this deep (Hun/ANKI/...)
MAX_FILES = 500
# What the course reader takes from a course's files; one more whenever it takes more
# (2: the notes as the book formats them), so the next import reads them again.
COURSE_READER = 2


@dataclass(frozen=True)
class Addon:
    id: str
    kind: str                     # "anki" | "course" | "phrases" (a phrasebook PDF)
    name: str
    publisher: str
    price: str                    # "free" | "paid" | ""
    url: str
    get: str                      # what to put in the folder
    gives: str
    decks: tuple[str, ...] = ()   # top-level Anki deck names; "Name*" matches a prefix
    course: str = ""              # the course's name, as courses/catchbudapest.py reads it
    parts: int = 1                # files it comes in (a dictionary in three)
    builtin: bool = False         # comes with DAHungarianTutor (public domain): nothing to import
    # Only its recordings are taken, for words that are in already: a dictionary's
    # thousands of rare words would be no help to a learner.
    recordings_only: bool = False
    phrasebook: str = ""          # its name, as courses/phrasebook.py identifies it
    # Its deck's lessons are another course's (MagyarOK's): they come in that order.
    lessons_as: str = ""
    # No longer imported (what DAHungarianTutor's own deck has replaced it with): found,
    # it is left alone and the learner told why, as the FSI deck is.
    retired: str = ""

    def has_deck(self, deck: str) -> bool:
        return any(deck.startswith(d[:-1]) if d.endswith("*") else deck == d
                   for d in self.decks)


_CATALOGUE: list[Addon] = []


def catalogue() -> list[Addon]:
    if not _CATALOGUE:
        raw = json.loads(resources.files("dateacher.resources").joinpath(
            "addons.json").read_text("utf-8"))
        _CATALOGUE.extend(Addon(**{**a, "decks": tuple(a.get("decks", []))}) for a in raw)
    return _CATALOGUE


def offered() -> list[Addon]:
    """The add-ons the Add-ons panel lists: not the retired ones."""
    return [a for a in catalogue() if not a.retired]


def by_id(addon_id: str) -> Addon | None:
    return next((a for a in catalogue() if a.id == addon_id), None)


def for_deck(deck: str) -> Addon | None:
    """The add-on an Anki deck (its top-level name) belongs to."""
    return next((a for a in catalogue() if a.has_deck(deck)), None)


def without_retired(notes: list) -> tuple[list, list[str]]:
    """The notes that aren't a retired add-on's, and why each retired one found isn't
    imported (a collection can hold MagyarOK's deck beside decks of the learner's own)."""
    kept, why = [], {}
    for n in notes:
        addon = for_deck(n.cards[0].deck.split("::")[0]) if n.cards else None
        if addon is not None and addon.retired:
            why[addon.id] = addon.retired
        else:
            kept.append(n)
    return kept, list(why.values())


def for_phrasebook(name: str) -> Addon | None:
    return next((a for a in catalogue() if a.phrasebook and a.phrasebook == name), None)


def lesson_courses() -> dict[str, str]:
    """A deck's top-level name -> the course whose lessons its lessons are."""
    return {d: a.lessons_as for a in catalogue() if a.lessons_as for d in a.decks}


def for_course(course: str) -> Addon | None:
    return next((a for a in catalogue() if a.course and a.course == course), None)


# -- finding them in a folder -------------------------------------------------------------

@dataclass
class Found:
    path: Path
    addon: str
    complete: bool = True         # False: a course's Anki deck without the course
    decks: set[str] = field(default_factory=set)    # an Anki file's decks of this add-on
    size: int = 0
    mtime: int = 0

    @property
    def stamp(self) -> list[int | str]:
        addon = by_id(self.addon)
        if addon is not None and addon.kind == "phrases":
            from .courses import phrasebook
            return [self.size, self.mtime, phrasebook.revision()]
        reader = [COURSE_READER] if addon is not None and addon.kind == "course" else []
        return [self.size, self.mtime, *reader]


def files_in(folder: Path) -> list[Path]:
    """Files that could be add-ons: in the folder and the folders in it (not hidden
    ones, not through links), by name."""
    out: list[Path] = []
    folder = Path(folder)
    for root, dirs, files in os.walk(folder):
        depth = len(Path(root).relative_to(folder).parts)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and depth + 1 < MAX_DEPTH
                         and not (Path(root) / d).is_junction())
        for name in sorted(files):
            if Path(name).suffix.lower() in SUFFIXES and not name.startswith("."):
                path = Path(root) / name
                try:
                    mode = path.lstat().st_mode
                except OSError:
                    continue
                if not stat.S_ISREG(mode):
                    continue
                out.append(path)
                if len(out) >= MAX_FILES:
                    return out
    return out


@contextmanager
def pinned_file(root_fd: int | Path, relative: Path, workdir: Path):
    """Give path-based package and PDF readers a stable file with its original suffix."""
    from . import paths
    with paths.open_regular(root_fd, relative) as source:
        alias = paths.ensure_dir(workdir) / relative.name
        try:
            if os.name == "nt":
                # Path-only readers need a private snapshot. Keep the original mtime
                # so the next scan can still recognise an unchanged add-on.
                with alias.open("xb") as out:
                    shutil.copyfileobj(source, out, length=1 << 20)
                st = os.fstat(source.fileno())
                os.utime(alias, ns=(st.st_atime_ns, st.st_mtime_ns))
            else:
                alias.symlink_to(f"/proc/self/fd/{source.fileno()}")
            yield alias
        finally:
            alias.unlink(missing_ok=True)


def identify(path: Path, workdir: Path) -> list[Found]:
    """What add-ons a file holds (an Anki collection can hold several), or []."""
    from . import paths
    from .anki.colpkg import Package, PackageError
    from .courses import catchbudapest
    st = path.stat()
    stamp = {"size": st.st_size, "mtime": st.st_mtime_ns}
    suffix = path.suffix.lower()
    if suffix in (".apkg", ".colpkg"):
        try:
            with Package(path, paths.data_dir()) as package:
                decks = package.card_decks()
        except (PackageError, sqlite3.Error, OSError):
            return []
        found: dict[str, Found] = {}
        for deck in sorted(decks):
            addon = for_deck(deck)
            if addon:
                f = found.setdefault(addon.id, Found(path, addon.id, addon.kind == "anki",
                                                     **stamp))
                f.decks.add(deck)
        return list(found.values())
    if suffix in (".zip", ".pdf"):
        course = catchbudapest.identify(path, workdir)
        addon = for_course(course) if course else None
        if addon is None and suffix == ".pdf":
            from .courses import phrasebook
            name = phrasebook.identify(path)
            addon = for_phrasebook(name) if name else None
        return [Found(path, addon.id, True, **stamp)] if addon else []
    return []


def choose(found: list[Found]) -> dict[str, list[Found]]:
    """The file(s) to import for each add-on found: a course's zip over its deck alone,
    a deck's own .apkg over a whole collection holding it, then the newest; as many
    files as the add-on has parts."""
    out: dict[str, list[Found]] = {}
    for addon in catalogue():
        mine = [f for f in found if f.addon == addon.id]
        if not mine:
            continue
        mine.sort(key=lambda f: (not f.complete, f.path.suffix.lower() == ".colpkg",
                                 -f.mtime, str(f.path)))
        if mine[0].complete:
            mine = [f for f in mine if f.complete]
        chosen: list[Found] = []
        for f in mine:
            if len(chosen) >= addon.parts:
                break
            if all(f.size != c.size for c in chosen):       # the same part twice
                chosen.append(f)
        out[addon.id] = chosen
    return out


# -- DAHungarianTutor's fixes for their cards ----------------------------------------------------

_FIXES: list[dict] = []


def fixes() -> list[dict]:
    if not _FIXES:
        text = resources.files("dateacher.resources").joinpath(
            "addon_fixes.jsonl").read_text("utf-8")
        _FIXES.extend(json.loads(line) for line in text.splitlines() if line.strip())
    return _FIXES


def fix_key_hash(key: str) -> str:
    """Hash the exact base key made by the importer, including its punctuation."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def resolve_fix(row: dict, base: str) -> dict:
    """Make an ordinary correction from its matching imported headword."""
    fixed = dict(row)
    del fixed["key_hash"]
    fixed["key"] = base + fixed.pop("suffix", "")
    if "hu_edits" in fixed:
        hu = base
        for start, end, replacement in reversed(fixed.pop("hu_edits")):
            hu = hu[:start] + replacement + hu[end:]
        fixed["fields"] = {**fixed["fields"], "hu": hu}
    return fixed


def fixes_for(keys: set[str]) -> list[dict]:
    """The corrections and spelling links for these imported base keys, in file order."""
    by_hash = {fix_key_hash(key): key for key in keys}
    found = []
    for row in fixes():
        if "key_hash" in row:
            base = by_hash.get(row["key_hash"])
            if base is not None:
                found.append(resolve_fix(row, base))
        elif (("key" in row and row["key"].partition("#")[0] in keys)
              or row.get("alias") in keys):
            found.append(row)
    return found


def fix_count(addon_id: str) -> int:
    """How many fixes DAHungarianTutor has for an add-on's cards: said before an import,
    which asks whether to use them (an add-on can be imported as it is). None for one
    that is built in or only lends recordings."""
    addon = by_id(addon_id)
    if addon is None or addon.builtin or addon.recordings_only:
        return 0
    if addon.kind == "phrases":
        from .courses import phrasebook
        return sum(len(f.get("cards", [])) for f in phrasebook.fixes().values())
    return sum(1 for r in fixes() if addon_id in r.get("for", ()))


def recognised(tops: set[str] | list[str]) -> list[dict]:
    """The add-ons among these top-level decks (or course names) that have fixes:
    {"addon", "name", "fixes"} each, for the question before an import."""
    out: dict[str, dict] = {}
    for top in sorted(tops):
        addon = for_deck(top) or next((a for a in catalogue() if a.course == top), None)
        if addon is None or addon.id in out:
            continue
        count = fix_count(addon.id)
        if count:
            out[addon.id] = {"addon": addon.id, "name": addon.name, "fixes": count}
    return list(out.values())


def note_fixes(notes: list) -> list[dict]:
    """Before importing an add-on's notes: keep DAHungarianTutor's fixes for their words (they
    apply as the words come in; yours always win). See corrections.store_rows."""
    from .anki.mapping import candidate_from_note
    keys = {c.key for c in map(candidate_from_note, notes) if c}
    return fixes_for(keys)


def known_notes(notes: list) -> list:
    """The notes of add-on decks (an import of anything else gets no fixes)."""
    return [n for n in notes if n.cards and for_deck(n.cards[0].deck.split("::")[0])]


# -- what the learner has -----------------------------------------------------------------

def present(conn: sqlite3.Connection) -> dict[str, str]:
    """Add-on id -> "complete", or "deck" for a course whose Anki deck is in but not the
    course itself: from what the database holds, however it was imported. A
    recordings-only add-on (the dictionary) has no words of its own: its notes are kept
    as lenders (lent_notes), not as sources."""
    decks = {r[0].split("::")[0] for r in conn.execute(
        "SELECT DISTINCT deck FROM vocab_sources UNION SELECT DISTINCT deck FROM lent_notes")}
    courses = {r[0] for r in conn.execute("SELECT DISTINCT course FROM texts")}
    out: dict[str, str] = {}
    for addon in catalogue():
        if addon.course and addon.course in courses:
            out[addon.id] = "complete"
        elif any(addon.has_deck(d) for d in decks):
            out[addon.id] = "deck" if addon.kind == "course" else "complete"
    return out


def scan_state(conn: sqlite3.Connection) -> dict:
    """The last scan: {"folder", "at", "found": {id: [file names]}, "unknown": [names]}."""
    try:
        return json.loads(db.get_state(conn, "addons_scan") or "{}")
    except ValueError:
        return {}


def words_stamp(conn: sqlite3.Connection) -> str:
    """Which words the learner has, in short: a recordings-only add-on is imported
    again when it changes, to lend new words their recordings."""
    import hashlib
    keys = "\n".join(k for (k,) in conn.execute("SELECT key FROM vocab ORDER BY key"))
    return hashlib.sha256(keys.encode()).hexdigest()[:16]


def imported_files(conn: sqlite3.Connection) -> dict:
    """Import records by file and add-on. Older profiles kept one add-on per file."""
    try:
        files = json.loads(db.get_state(conn, "addons_files") or "{}")
    except ValueError:
        return {}
    return {path: {record["addon"]: record} if "addon" in record else record
            for path, record in files.items()}


def parts_in(conn: sqlite3.Connection) -> dict[str, int]:
    """How many files of each add-on were imported (for one in parts)."""
    files = imported_files(conn)
    out: dict[str, int] = {}
    for info in files.values():
        for addon in info:
            out[addon] = out.get(addon, 0) + 1
    return out
