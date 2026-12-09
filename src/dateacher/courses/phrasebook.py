# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A phrasebook add-on: MagyarOK 1's "Hasznos kifejezések / Useful expressions", the
English PDF the textbook's authors (Szita Szilvia, Pelcz Katalin) give with it. Each
row of its table is an expression, its English and its chapter (1-8, the lessons of
MagyarOK A1+).

read() takes the rows from the table as pypdf lays its pages out as text (its layout
mode keeps the columns: the Hungarian, the English, the chapter): a row ends at the
line with its chapter number, English at the top of a page before any Hungarian is the
last row's, and an indented continuation or a tail after an ellipsis is joined to its
stem. notes() builds cards using DATeacher's fixes (resources/phrasebook_fixes.jsonl,
tools/build_phrasebook_fixes.py). A fix picks the words for each card and can supply
a distinct English prompt and a teaching note.
The fixes hold none of the book's sentences: a row is found by a hash of its
Hungarian, a card's Hungarian by the positions of its words in the row, and an English
that shares words with the book's by the positions of those words in its English.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path

from .. import textnorm
from . import pdftext

NAME = "MagyarOK 1: useful expressions"
DECK = "MagyarOK 1 hasznos kifejezések"
MAX_PDF = 4 << 20
MAX_PAGES = 60


@cache
def revision() -> str:
    """Include the bundled rows in the import stamp. Bump the prefix for reader changes."""
    data = resources.files("dateacher.resources").joinpath("phrasebook_fixes.jsonl").read_bytes()
    return "1-" + hashlib.sha256(data).hexdigest()[:16]


class PhrasebookError(ValueError):
    pass


@dataclass
class Row:
    n: int                # its place in the book, from 0
    chapter: int
    hu: str
    en: str

    @property
    def key(self) -> str:
        """What finds its fixes: a hash of its Hungarian, which they don't hold."""
        return hashlib.sha256(textnorm.normalize_answer(self.hu).encode()).hexdigest()[:16]


def identify(path: Path) -> str | None:
    """NAME if the file is the English edition of the phrasebook, else None."""
    path = Path(path)
    try:
        if path.suffix.lower() != ".pdf" or path.stat().st_size > MAX_PDF:
            return None
        reader = _open(path)
        text = " ".join(r.text for r in pdftext.page_runs(reader, 0)).upper()
    except (pdftext.PdfError, PhrasebookError, OSError):
        return None
    marks = ("MAGYAROK 1.", "HASZNOS KIFEJEZÉSEK", "USEFUL EXPRESSIONS")
    return NAME if all(m in text for m in marks) else None


def _open(path: Path):
    with path.open("rb") as source:
        data = source.read(MAX_PDF + 1)
    if len(data) > MAX_PDF:
        raise PhrasebookError("larger than the phrasebook")
    return pdftext.open_pdf(data)


def read(path: Path) -> list[Row]:
    try:
        reader = _open(Path(path))
        if len(reader.pages) > MAX_PAGES:
            raise PhrasebookError("longer than the phrasebook")
        pages = [page.extract_text(extraction_mode="layout") for page in reader.pages]
    except OSError as e:
        raise PhrasebookError(f"can't read {Path(path).name}: {e}") from None
    except pdftext.PdfError as e:
        raise PhrasebookError(str(e)) from None
    except Exception as e:                     # pypdf raises many kinds on a broken file
        raise PhrasebookError(f"can't read {Path(path).name} ({e})") from None
    rows = rows_from_pages(pages)
    if not rows:
        raise PhrasebookError("no expressions found in it")
    return rows


# ---- the pages' text to rows -----------------------------------------------------------

_HEADER = re.compile(r"MagyarOK 1\.\s*:\s*hasznos kifejez|Szita Szilvia\s+és\s+Pelcz", re.I)
_NUMBER = re.compile(r"\d{1,2}")


def _segments(line: str) -> list[tuple[int, str]]:
    """(column, text) for each piece of a line between gaps of two spaces or more."""
    return [(m.start(), m.group().strip()) for m in re.finditer(r"\S+(?: \S+)*", line)]


def _english_column(pages: list[str]) -> int:
    """Where the English starts: the column of the English beside the Hungarian headings
    (1. FEJEZET: | CHAPTER 1:, TÉMÁK | TOPICS, KIFEJEZÉSEK | EXPRESSIONS)."""
    cols = []
    for page in pages:
        for line in page.splitlines():
            segs = _segments(line)
            if (len(segs) >= 2 and segs[0][0] == 0
                    and re.search(r"FEJEZET|TÉMÁK|KIFEJEZÉSEK", segs[0][1].upper())):
                cols.append(segs[1][0])
    if not cols:
        raise PhrasebookError("not the phrasebook's table")
    return max(set(cols), key=cols.count)


def rows_from_pages(pages: list[str]) -> list[Row]:
    """The expressions' rows from the pages' text (see the module's notes)."""
    en_col = _english_column(pages) - 8
    rows: list[Row] = []
    mode = ""                                  # "topics" | "expressions"
    hu: list[str] = []
    en: list[str] = []
    indented = False

    def end_row(chapter: int) -> None:
        nonlocal hu, en, indented
        if hu or en:
            text_hu = " ".join(hu).strip()
            if text_hu:
                rows.append(Row(len(rows), chapter, ("\t" if indented else "") + text_hu,
                                " ".join(en).strip()))
            elif rows:                          # English only: the last row's, run on
                rows[-1].en = f"{rows[-1].en} {' '.join(en)}".strip()
        hu, en, indented = [], [], False

    for page in pages:
        first = True                           # nothing of this page's rows yet
        for line in page.splitlines():
            if not line.strip() or _HEADER.search(line):
                continue
            upper = line.upper()
            if "FEJEZET" in upper or re.search(r"\bTÉMÁK\b", upper):
                end_row(rows[-1].chapter if rows else 0)
                mode = "topics"
                continue
            if "KIFEJEZÉSEK" in upper and "HASZNOS" not in upper:     # not the title
                end_row(rows[-1].chapter if rows else 0)
                mode = "expressions"
                continue
            if mode != "expressions":
                continue
            segs = _segments(line)
            number = None
            if segs and _NUMBER.fullmatch(segs[-1][1]) and segs[-1][0] > en_col + 20:
                number = int(segs.pop()[1])
            line_hu = [t for c, t in segs if c < en_col]
            line_en = [t for c, t in segs if c >= en_col]
            if first and not line_hu and rows and not hu:
                # The top of a page, before any Hungarian: the last row runs on.
                rows[-1].en = f"{rows[-1].en} {' '.join(line_en)}".strip()
                if number is None:
                    continue
                first = False
                continue
            first = False
            if line_hu and not hu and segs and segs[0][0] >= 2:
                indented = True
            hu += line_hu
            en += line_en
            if number is not None:
                end_row(number)
    end_row(rows[-1].chapter if rows else 0)
    return _join_stems([r for r in rows if r.chapter])


_STEM_END = re.compile(r"\s*(…|\.\.\.)$")
_TAIL_START = re.compile(r"^(\t|…|\.\.\.)\s*")


def _join_stems(rows: list[Row]) -> list[Row]:
    """Join each indented or ellipsis-led tail to its stem. Omit the stem on its own."""
    out: list[Row] = []
    stem: Row | None = None
    for r in rows:
        tail = _TAIL_START.match(r.hu)
        if tail and stem is not None:
            hu = r.hu[tail.end():].lstrip(".… ")
            en = re.sub(r"^(…|\.\.\.)\s*", "", r.en)
            out.append(Row(0, r.chapter, f"{_STEM_END.sub('', stem.hu)} {hu}",
                           f"{_STEM_END.sub('', stem.en)} {en}"))
            if out and out[-1] is not stem and stem in out:
                out.remove(stem)               # the stem alone isn't a row
            continue
        r.hu = r.hu.lstrip("\t")
        stem = r if (_STEM_END.search(r.hu) or r.hu.endswith(",")) else None
        out.append(r)
    for n, r in enumerate(out):
        r.n = n
    return out


# ---- a row's words, and cards of them ------------------------------------------------

def tokens(hu: str) -> list[str]:
    """A row's words as the fixes count them: each word with its punctuation, each "/" a
    token of its own ("csinálsz/csinál" is three)."""
    return re.findall(r"/|[^\s/]+", re.sub(r"(?<=\S)\(", " (", hu))   # "Persze.(= ...)"


def words_of(hu: str, picked: list[int]) -> str:
    """The Hungarian a fix's word positions make: brackets, "/", "…" dropped, a capital
    to start. Drop an internal full stop when the sentence continues after a gap.
    A shortened question keeps its question mark, and a number keeps its suffix."""
    toks = tokens(hu)
    if not picked or any(not 0 <= i < len(toks) for i in picked):
        return ""
    words = [i for i in picked if toks[i] != "/"]
    parts = []
    for n, i in enumerate(words):
        tok = toks[i]
        if n + 1 < len(words) and words[n + 1] != i + 1:
            tok = tok.rstrip(".")                     # a sentence that goes on elsewhere
        parts.append(tok)
    text = " ".join(parts)
    text = re.sub(r"[()]|…|\.\.\.", "", text)
    text = re.sub(r"\s+([.,!?;:])", r"\1", re.sub(r"\s+", " ", text)).strip(" ,;")
    text = re.sub(r"(\d) -(?=\w)", r"\1-", text)
    end = re.search(r"[.?!]$", re.sub(r"[()]", "", toks[-1]))
    if words and words[-1] < len(toks) - 1 and end and not re.search(r"[.?!]$", text):
        text += end.group()
    return text[:1].upper() + text[1:]


def english_parts(text: str, book: str) -> list:
    """`text` as the fixes keep an English that shares words with the book's: a book word
    by its place in the row's English (an int, or [first, last] for a run of them), the
    rest as strings of DATeacher's own. english_from() makes it again from the book."""
    from difflib import SequenceMatcher
    own, theirs = text.split(), book.split()
    parts: list = []
    at = 0
    for block in SequenceMatcher(None, theirs, own, autojunk=False).get_matching_blocks():
        if block.b > at:
            parts.append(" ".join(own[at:block.b]))
        if block.size:
            first, last = block.a, block.a + block.size - 1
            parts.append(first if first == last else [first, last])
        at = block.b + block.size
    return parts


def english_from(parts: list, book: str) -> str:
    """The English english_parts() took apart, from the learner's copy of the row; "" if
    their printing's row hasn't the words."""
    theirs = book.split()
    words = []
    for part in parts:
        if isinstance(part, str):
            words.append(part)
            continue
        first, last = (part, part) if isinstance(part, int) else part
        if not 0 <= first <= last < len(theirs):
            return ""
        words.extend(theirs[first:last + 1])
    return " ".join(words)


def english_check(text: str) -> str:
    """A short hash of an English made of the book's words: another printing's row, whose
    words are elsewhere, makes a different English, and the card keeps the book's."""
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def fixes() -> dict[str, dict]:
    """Row key -> its fix (resources/phrasebook_fixes.jsonl)."""
    try:
        text = resources.files("dateacher.resources").joinpath(
            "phrasebook_fixes.jsonl").read_text("utf-8")
    except FileNotFoundError:
        return {}
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    return {r["row"]: r for r in rows if "row" in r}


def cards(rows: list[Row], fixed: dict[str, dict] | None = None) -> list[dict]:
    """Each card: hu (shown), variants (also right), en, note, chapter, id (stable)."""
    fixed = fixes() if fixed is None else fixed
    out = []
    for r in rows:
        fix = fixed.get(r.key)
        if fix and fix.get("drop"):
            continue
        made = []
        for n, card in enumerate((fix or {}).get("cards", [])):
            forms = [words_of(r.hu, picked) for picked in card.get("forms", [])]
            if not forms or not all(forms):
                made = []                             # not this printing's words
                break
            en = card.get("en")
            if "en_parts" in card:
                # An English that shares words with the book's: made from your copy.
                en = english_from(card["en_parts"], r.en)
                if english_check(en) != card.get("en_check"):
                    en = ""                           # not this printing's words
            en = en or (r.en + (f" {card['hint']}" if card.get("hint") else ""))
            # A card may spell its words as they're written today (Nyitvatartás for the
            # book's two words): DATeacher's own spelling, not the book's text.
            made.append({"id": f"{r.key}-{n}", "hu": card.get("hu") or forms[0],
                         "variants": forms[1:],
                         "en": en, "pd_en": r.en, "note": card.get("note", ""),
                         "chapter": r.chapter, "reverse": fix.get("reverse", False)})
        if not made:                                  # no fix (or not for these words)
            made = [{"id": f"{r.key}-0", "hu": r.hu, "variants": [], "en": r.en,
                     "pd_en": r.en, "note": "", "chapter": r.chapter}]
        if len(made) > 1:
            for c in made:                            # the row's English says more than it
                c["pd_en"] = ""
        out.extend(made)
    return out


def notes(rows: list[Row], fixed: dict[str, dict] | None = None) -> list:
    """The cards as notes of the deck DECK::MagyarOK A1+: <chapter>. Lecke, so they come
    with their chapter's words (addons.json: its lessons are MagyarOK's); corrections()
    keeps the PDF's English as a right answer too, and the note. Their ids are negative
    (no Anki note has one) and stable."""
    from ..anki.model import Card, Note
    out = []
    for c in cards(rows, fixed):
        nid = -int(hashlib.sha1(f"{DECK}\0{c['id']}".encode()).hexdigest()[:13], 16) - 1
        # "first / other": the first is shown, any is right (anki/mapping.py), while the
        # English has no " / " of its own.
        hu = " / ".join([c["hu"], *c["variants"]])
        en = re.sub(r"\s+/\s+", "/", c["en"])
        deck = f"{DECK}::MagyarOK A1+: {c['chapter']}. Lecke"
        fields = {"Hungarian": hu, "English": en}
        if c.get("reverse"):
            fields["DATeacher reverse"] = "yes"
        out.append(Note(note_id=nid, notetype=DECK, fields=fields,
                        tags=[], cards=[Card(nid, 0, deck, 0, 0, 0, 0)]))
    return out


def corrections(rows: list[Row], fixed: dict[str, dict] | None = None) -> list[dict]:
    """DATeacher's fixes as corrections of the cards' words (corrections.store_rows, as
    an AI review's): the English to show, the PDF's English still right, and the note.
    Made here, from your copy of the book: the shipped fixes hold none of its text."""
    from ..anki.mapping import key_for
    out = []
    for c in cards(rows, fixed):
        if c["en"] == c["pd_en"] and not c["note"]:
            continue
        meanings = list(dict.fromkeys(m for m in (c["en"], c["pd_en"]) if m))
        out.append({"key": key_for(c["hu"], "word"), "source": "ai-review",
                    "fields": {"en": c["en"], "meanings": meanings, "note": c["note"]}})
    return out
