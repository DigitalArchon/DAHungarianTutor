# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the Catch Budapest courses the user bought into plain data.

  Hungarian Short Stories          a zip of zips: an interactive EPUB (Kotobee),
                                   an audiobook, an Anki deck, a Reading Book and
                                   a Workbook (PDF)
  Smart Hungarian Audio Course     20 conversations in 3 speeds (MP3), the course
                                   material (PDF) and an Anki deck
  The Most Essential Hungarian     one PDF: 15 verbs, their prefixed forms and
  Verbs                            example sentences

Sentences come in the order they are spoken, because audio is aligned to them.
A story chapter's recording starts with the chapter heading (and the first
chapter's with the story title as well), so those are sentences too; a
conversation's recording starts with its introduction, read out before the
dialogue.

read() unpacks a few hundred MB and parses a few hundred PDF pages: seconds of
work that can block on a slow disk. Run it in a worker process.
"""

from __future__ import annotations

import base64
import difflib
import html
import html.parser
import json
import re
import unicodedata
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import archive, pdftext
from .pdftext import Run

SHORT_STORIES = "Hungarian Short Stories"
AUDIO_COURSE = "Smart Hungarian Audio Course"
VERBS = "The Most Essential Hungarian Verbs"

MAX_XHTML = 16 << 20          # one EPUB chapter file
MAX_PDF = 64 << 20
MAX_MP3 = 256 << 20
MAX_DECK = 1 << 30
MAX_POPUP = 1 << 20           # one encoded popup


class CourseError(ValueError):
    pass


@dataclass
class Gloss:
    start: int        # character offsets into Sentence.hu of the marked part
    end: int
    kind: str         # "suffix" | "prefix" | "word"
    note: str         # plain text, as the book explains it (no HTML)
    html: str = ""    # the same as the book shows it: escaped, only <u>, <i>, <b>, <br>


@dataclass
class Sentence:
    hu: str
    literal: str = ""     # the morpheme-by-morpheme line, if the material has one
    en: str = ""
    glosses: list[Gloss] = field(default_factory=list)
    speaker: str = ""     # conversations: who says it, if the material says


@dataclass
class Question:
    hu: str
    en: str
    answer_hu: str


@dataclass
class Text:
    key: str              # stable, e.g. "short-stories/1.1", "audio-course/01", "verbs/megy"
    course: str
    kind: str             # "story" | "conversation" | "examples"
    title: str
    order: int            # reading order within its course
    sentences: list[Sentence]
    audio: dict[str, Path] = field(default_factory=dict)   # "normal" | "medium" | "slow"
    questions: list[Question] = field(default_factory=list)
    summary_hu: str = ""


@dataclass
class Course:
    name: str
    texts: list[Text]
    decks: list[Path] = field(default_factory=list)     # extracted .apkg files
    words: list[tuple[str, str]] = field(default_factory=list)   # (hu, en) outside the decks


# ---- text clean-up ----------------------------------------------------------

_SPACES = re.compile("[\\s\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))
# The books' fonts lack ő and ű in places, and their authors typed õ, û (or ô)
# instead; and now and then a grave accent, which Hungarian never has ("Àdám").
# A capital one is a typo in English lines too; a small one could be French.
_TYPOS = str.maketrans("õÕûÛôÔũŨÀÈÌÒÙ", "őŐűŰőŐűŰÁÉÍÓÚ")
_GRAVE = str.maketrans("àèìòù", "áéíóú")


def clean(text: str, hungarian: bool = False) -> str:
    text = unicodedata.normalize("NFC", text).translate(_INVISIBLE).translate(_TYPOS)
    if hungarian:
        text = text.translate(_GRAVE)
    return _SPACES.sub(" ", text).strip()


# ---- the interactive EPUB (Kotobee) -----------------------------------------

_KOTOBEE_KEY = b"kotobee%%author"


def decode_kotobee(value: str) -> dict:
    """A data-kotobee attribute: base64, XOR with the key in the book's own
    kotobeeInteractive.js (readData), then URI-encoded JSON."""
    if len(value) > MAX_POPUP:
        raise ValueError("popup too large")
    raw = base64.b64decode(value + "=" * (-len(value) % 4))
    key = _KOTOBEE_KEY
    text = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw)).decode("latin-1")
    try:
        text = urllib.parse.unquote(text, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        pass
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("popup is not an object")
    return data


def encode_kotobee(data: dict) -> str:
    """The inverse of decode_kotobee (for tests)."""
    text = urllib.parse.quote(json.dumps(data), safe="")
    key = _KOTOBEE_KEY
    raw = bytes(b ^ key[i % len(key)] for i, b in enumerate(text.encode("latin-1")))
    return base64.b64encode(raw).decode("ascii")


_STYLE = re.compile(r"<style\b.*?</style\s*>", re.I | re.S)
_BR = re.compile(r"<br\b[^>]*>", re.I)
_PARA_END = re.compile(r"</(?:p|div|h\d|li)\s*>", re.I)
_TAG = re.compile(r"<[^>]*>")


def _html_lines(msg: str) -> list[str]:
    """Popup HTML as plain lines; an empty line where a paragraph ended."""
    msg = _STYLE.sub("", msg)
    msg = re.sub(r"\s+", " ", msg)         # the source's own line breaks mean nothing
    msg = _BR.sub("\n", msg)
    msg = _PARA_END.sub("\n\n", msg)
    msg = html.unescape(_TAG.sub("", msg))
    return [clean(line) for line in msg.split("\n")]


def _paragraphs(msg: str) -> list[str]:
    paras, cur = [], []
    for line in _html_lines(msg) + [""]:
        if line:
            cur.append(line)
        elif cur:
            paras.append(" ".join(cur))
            cur = []
    return paras


def popup_triplet(msg: str) -> tuple[str, str, str]:
    """A sentence popup: <p>Hungarian</p><p><em>literal</em></p><p>English</p>.
    Titles put the three in one paragraph, a line each."""
    paras = _paragraphs(msg)
    if len(paras) == 1:
        paras = [line for line in _html_lines(msg) if line]
    paras += ["", "", ""]
    return paras[0], paras[1], " ".join(p for p in paras[2:] if p)


# The marks a note keeps, as the reader shows it: the affix underlined, the meanings in
# italics. Nothing else of the book's html is kept (no links, styles or attributes).
_MARKS = {"u": "u", "em": "i", "i": "i", "strong": "b", "b": "b"}
_PIECE = re.compile(r"<(/?)([A-Za-z][\w]*)[^>]*>|<|[^<]+")


def _rich_line(raw: str) -> str:
    """One line of a popup as safe html: its text escaped, only _MARKS kept, every
    mark closed within the line."""
    out, open_ = [], []
    for m in _PIECE.finditer(raw):
        if m.group(2) is None:
            text = html.unescape(m.group(0)) if m.group(0) != "<" else "<"
            out.append(html.escape(clean_inline(text), quote=False))
            continue
        mark = _MARKS.get(m.group(2).lower())
        if mark is None:
            continue
        if not m.group(1):
            open_.append(mark)
            out.append(f"<{mark}>")
        elif mark in open_:
            while open_:                          # close down to it, as html would
                last = open_.pop()
                out.append(f"</{last}>")
                if last == mark:
                    break
    out += [f"</{mark}>" for mark in reversed(open_)]
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _note_lines(msg: str) -> list[tuple[str, str]]:
    """Popup HTML as (plain, html) lines; an empty line where a paragraph ended."""
    msg = _STYLE.sub("", msg)
    msg = re.sub(r"\s+", " ", msg)
    msg = _BR.sub("\n", msg)
    msg = _PARA_END.sub("\n\n", msg)
    return [(clean(html.unescape(_TAG.sub("", raw))), _rich_line(raw))
            for raw in msg.split("\n")]


def gloss_items(msg: str) -> list[tuple[str, str, str]]:
    """A word popup as (kind, note, html) items: the note as plain text, and as the
    book shows it (underline, italics, bold; html.escape'd). One popup can explain
    several affixes of the marked part; the book leaves an empty line between them."""
    items, cur = [], []
    for plain, rich in _note_lines(msg) + [("", "")]:
        if plain:
            cur.append((plain, rich))
        elif cur:
            items.append(cur)
            cur = []
    out = []
    for lines in items:
        head = lines[0][0]
        if re.match(r"^[-–]\s*\(?\w", head):
            kind = "suffix"
        elif re.match(r"^\w[\w()]*-(?:\s|$)", head):
            kind = "prefix"
        else:
            kind = "word"
        out.append((kind, "\n".join(p for p, _ in lines), "<br>".join(r for _, r in lines)))
    return out


@dataclass
class _Seg:
    text: str
    popup: dict | None = None      # decoded data-kotobee of an anchor
    marker: bool = False           # the "*" that ends a sentence


@dataclass
class _Block:
    tag: str                       # p, h1, h2, h3, h4, li, audio
    segs: list[_Seg] = field(default_factory=list)
    audio: str = ""                # audio blocks: the file, relative to the chapter

    @property
    def text(self) -> str:
        return clean("".join(s.text for s in self.segs if not s.marker))

    @property
    def has_marker(self) -> bool:
        return any(s.marker for s in self.segs)


class _ChapterParser(html.parser.HTMLParser):
    """An EPUB story file as a flat list of blocks (paragraphs, headings, audio
    players), each a list of text pieces with their popups."""

    BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "div", "td", "blockquote"}
    SKIP = {"script", "style", "head", "title"}
    VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "col", "area"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[_Block] = []
        self._skip = 0
        self._hidden: list[str] = []       # open tags, from one styled display:none
        self._anchor: _Seg | None = None

    def _new(self, tag: str) -> None:
        self._close_anchor()               # an anchor the book left open ends here
        if not self.blocks or self.blocks[-1].segs or self.blocks[-1].tag == "audio":
            self.blocks.append(_Block(tag))
        else:
            self.blocks[-1].tag = tag

    def _close_anchor(self) -> None:
        seg, self._anchor = self._anchor, None
        if seg is not None and seg.text.strip() == "*":
            seg.marker = True

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        style = (a.get("style") or "").replace(" ", "").lower()
        if self._hidden or "display:none" in style:
            if tag not in self.VOID:
                self._hidden.append(tag)
            return
        if tag in self.SKIP:
            self._skip += 1
            return
        data = None
        if a.get("data-kotobee"):
            try:
                data = decode_kotobee(a["data-kotobee"])
            except (ValueError, UnicodeError):
                data = None
        if data is not None and data.get("audio") is not None:
            self.blocks.append(_Block("audio", audio=str(data.get("audio") or "")))
            return
        if tag in self.BLOCKS:
            self._new(tag)
        elif tag == "br":
            self._data(" ")
        elif tag == "a":
            popup = data if data and data.get("type") == "popup" else None
            if not self.blocks:
                self._new("p")
            self._close_anchor()
            self._anchor = _Seg("", popup)
            self.blocks[-1].segs.append(self._anchor)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:           # <a/>, <span/>: opened and closed at once
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._hidden:
            if tag in self._hidden:
                while self._hidden.pop() != tag:
                    pass
            return
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            self._close_anchor()
        elif tag in self.BLOCKS:
            self._new("p")

    def handle_data(self, data):
        if self._skip or self._hidden:
            return
        self._data(data)

    def _data(self, data: str) -> None:
        if self._anchor is not None:
            self._anchor.text += data
            return
        if not self.blocks:
            self._new("p")
        # A "*" outside an anchor is a sentence end whose popup the book lost.
        parts = data.split("*")
        segs = self.blocks[-1].segs
        for i, part in enumerate(parts):
            if i:
                segs.append(_Seg("*", marker=True))
            if part:
                segs.append(_Seg(part))


def _build(segs: Iterable[_Seg]) -> tuple[str, list[Gloss]]:
    """Join text pieces into one cleaned string, keeping the offsets of the
    pieces that carry a word popup."""
    out: list[str] = []
    glosses: list[Gloss] = []
    space = False
    for seg in segs:
        if seg.marker:
            continue
        text = clean_inline(seg.text)
        start = end = None
        for ch in text:
            if ch == " ":
                space = True
                continue
            if space and out:
                out.append(" ")
            space = False
            if start is None:
                start = len(out)
            out.append(ch)
            end = len(out)
        if seg.popup is not None and start is not None:
            while end > start and out[end - 1] in _EDGE_PUNCT:
                end -= 1
            while start < end and out[start] in _EDGE_PUNCT:
                start += 1
            if start < end:
                for kind, note, rich in gloss_items(str(seg.popup.get("msg") or "")):
                    glosses.append(Gloss(start, end, kind, note, rich))
    return "".join(out), glosses


_EDGE_PUNCT = set(".,;:!?…\"'“”„’‘»«–-()")


def clean_inline(text: str) -> str:
    """clean() without trimming: the spaces at a piece's edges separate words."""
    text = unicodedata.normalize("NFC", text).translate(_INVISIBLE).translate(_TYPOS)
    return _SPACES.sub(" ", text.translate(_GRAVE))


@dataclass
class _Chapter:
    heading: list[_Seg]
    audio: str
    blocks: list[_Block]
    summary: str = ""


_ORDINALS = ("Első", "Második", "Harmadik", "Negyedik", "Ötödik", "Hatodik")


def _sentences_of(blocks: list[_Block]) -> list[Sentence]:
    """A chapter's sentences: each runs up to the "*" whose popup translates it.
    Text after a paragraph's last "*" belongs to the next paragraph's first one
    (the book split a sentence across paragraphs there), and text with no "*"
    after it at all stands alone."""
    out: list[Sentence] = []
    pending: list[_Seg] = []
    for block in blocks:
        if block.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            # A heading inside a chapter ("Epilógus") is read out on its own.
            if pending and "".join(s.text for s in pending).strip():
                out.extend(_sentence(pending + [_Seg("", marker=True)]))
            pending = []
            out.append(_heading(block.segs))
            continue
        for seg in block.segs:
            pending.append(seg)
            if seg.marker:
                out.extend(_sentence(pending))
                pending = []
        if pending and not "".join(s.text for s in pending).strip():
            pending = []
        elif pending:
            pending.append(_Seg(" "))
    if pending and "".join(s.text for s in pending).strip():
        out.extend(_sentence(pending + [_Seg("", marker=True)]))
    return [s for s in out if s.hu]


def _sentence(segs: list[_Seg]) -> list[Sentence]:
    hu, glosses = _build(segs)
    marker = next((s for s in reversed(segs) if s.marker), None)
    if marker is None or not marker.popup:
        return [Sentence(hu, glosses=glosses)]
    popup_hu, literal, en = popup_triplet(str(marker.popup.get("msg") or ""))
    return _split_lost(Sentence(hu, literal, en, glosses), popup_hu)


def _letters(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _split_lost(sentence: Sentence, popup_hu: str) -> list[Sentence]:
    """Where the book lost a sentence's "*", that sentence ran into the next one
    and took its translation. The popup says where the translated one starts."""
    hu, target = sentence.hu, _letters(popup_hu)
    if not target or _letters(hu) == target or _similar(_letters(hu), target):
        return [sentence]
    for m in re.finditer(r"[.?!…]\s*(?=\S)", hu):
        cut = m.end()
        if _similar(_letters(hu[cut:]), target):
            head = hu[:cut].rstrip()
            return [Sentence(head, glosses=[g for g in sentence.glosses if g.end <= len(head)]),
                    Sentence(hu[cut:], sentence.literal, sentence.en,
                             [Gloss(g.start - cut, g.end - cut, g.kind, g.note, g.html)
                              for g in sentence.glosses if g.start >= cut])]
    return [sentence]


def _similar(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.9


def _heading(segs: list[_Seg], title: str = "") -> Sentence:
    """A chapter heading as read out: "Első Fejezet - Chapter 1" is read without
    its English label, and the book's lone "Harmadik" is "Harmadik Fejezet"."""
    hu, glosses = _build(segs)
    marker = next((s for s in reversed(segs) if s.marker), None)
    triplet = popup_triplet(str(marker.popup.get("msg") or "")) if marker and marker.popup \
        else ("", "", "")
    sentence = Sentence(hu, triplet[1], triplet[2], glosses)
    hu = re.sub(r"\s*[-–:]\s*Chapter\s+\d+\s*$", "", sentence.hu)
    if hu in _ORDINALS:
        hu += " Fejezet"
    if title and title != hu and title.endswith(hu):
        # The EPUB says "Tanyán" where the table of contents (and the narrator)
        # say "A Tanyán".
        shift = len(title) - len(hu)
        for g in sentence.glosses:
            g.start += shift
            g.end += shift
        hu = title
    sentence.hu = hu
    sentence.glosses = [g for g in sentence.glosses if g.end <= len(hu)]
    return sentence


def parse_story(xhtml: str) -> tuple[list[_Seg], list[_Chapter]]:
    """One story file: its title, and its chapters (one per audio player, each
    with the heading just above that player)."""
    parser = _ChapterParser()
    parser.feed(xhtml)
    parser.close()
    blocks = [b for b in parser.blocks if b.tag == "audio" or b.text or b.has_marker]
    title: list[_Seg] = []
    if blocks and blocks[0].tag == "h1":
        title = blocks.pop(0).segs
    chapters: list[_Chapter] = []
    current: list[_Block] = []
    for block in blocks:
        if block.tag != "audio":
            current.append(block)
            continue
        heading = current.pop().segs if current else []
        if chapters:
            chapters[-1].blocks = current
        elif current and not title:
            title = current[0].segs
        chapters.append(_Chapter(heading, block.audio, []))
        current = []
    if chapters:
        chapters[-1].blocks = current
    for chapter in chapters:
        chapter.blocks, chapter.summary = _drop_extras(chapter.blocks)
    return title, chapters


def _drop_extras(blocks: list[_Block]) -> tuple[list[_Block], str]:
    """Leave out what the narrator doesn't read: a chapter summary (a heading
    "Összefoglaló" and what follows it), and notes after the story's end, which
    have no translation marks."""
    kept: list[_Block] = []
    summary: list[str] = []
    in_summary = False
    for block in blocks:
        if block.tag in ("h3", "h4", "h5", "h6") and block.text.startswith("Összefoglaló"):
            in_summary = True
            continue
        if in_summary:
            if block.tag in ("h1", "h2"):
                in_summary = False
            else:
                summary.append(block.text)
                continue
        kept.append(block)
    while kept and not kept[-1].has_marker and kept[-1].tag not in ("h1", "h2", "h3"):
        kept.pop()
    return kept, clean(" ".join(summary), hungarian=True)


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1).lower(): html.unescape(m.group(2) if m.group(2) is not None
                                              else m.group(3))
            for m in re.finditer(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag)}


def _join(base: str, href: str) -> str | None:
    """An EPUB-internal link resolved against the file it is in; None if it
    leaves the book."""
    href = urllib.parse.unquote(href.split("#", 1)[0])
    parts: list[str] = []
    for part in PurePosixPath(base).parent.joinpath(href).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in (".", "/"):
            parts.append(part)
    return "/".join(parts)


@dataclass
class _EpubStory:
    number: int
    title: Sentence
    chapters: list[_Chapter]
    file: str                       # path of the story file inside the EPUB


def read_epub(files: dict[str, bytes]) -> list[_EpubStory]:
    """The stories of the interactive ebook, from its files by path. Only the
    container, the package, the table of contents and the story files are
    needed."""
    container = files.get("META-INF/container.xml", b"").decode("utf-8", "replace")
    m = re.search(r"<rootfile\b[^>]*>", container)
    opf_path = _attrs(m.group(0)).get("full-path", "") if m else ""
    opf = files.get(opf_path, b"").decode("utf-8", "replace")
    if not opf:
        raise CourseError("the ebook has no package file")
    items: dict[str, dict[str, str]] = {}
    for m in re.finditer(r"<item\b[^>]*>", opf):
        a = _attrs(m.group(0))
        if a.get("id") and a.get("href"):
            items[a["id"]] = a
    spine = [_attrs(m.group(0)).get("idref", "") for m in re.finditer(r"<itemref\b[^>]*>", opf)]
    # The table of contents names the stories as the book (and its narrator) does.
    toc: dict[str, str] = {}
    nav = next((a for a in items.values() if "nav" in a.get("properties", "").split()), None)
    if nav:
        nav_path = _join(opf_path, nav["href"]) or ""
        nav_html = files.get(nav_path, b"").decode("utf-8", "replace")
        for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", nav_html, re.S):
            target = _join(nav_path, _attrs(m.group(1)).get("href", ""))
            if target:
                toc[target] = clean(html.unescape(_TAG.sub("", m.group(2))), hungarian=True)
    stories = []
    for idref in spine:
        item = items.get(idref)
        path = _join(opf_path, item["href"]) if item else None
        if not path or path not in files:
            continue
        title_segs, chapters = parse_story(files[path].decode("utf-8", "replace"))
        if not chapters:
            continue
        title = _heading(title_segs, toc.get(path, ""))
        for ch in chapters:
            ch.audio = (_join(path, ch.audio) or "") if ch.audio else ""
        stories.append(_EpubStory(len(stories) + 1, title, chapters, path))
    if not stories:
        raise CourseError("the ebook has no stories with audio in it")
    return stories


# ---- PDFs: runs to lines to sections ----------------------------------------

HEADING_SIZE = 13.5     # body text is 11 pt, table headers 13, headings 14 to 18


@dataclass
class Line:
    page: int
    y: float
    runs: list[Run]

    @property
    def text(self) -> str:
        return clean("".join(r.text for r in self.runs))

    @property
    def blank(self) -> bool:
        return not self.text

    @property
    def size(self) -> float:
        return max((r.size for r in self.runs if r.text.strip()), default=0.0)

    @property
    def italic(self) -> bool:
        chars = [(len(r.text.strip()), r.italic) for r in self.runs if r.text.strip()]
        total = sum(n for n, _ in chars)
        return total > 0 and sum(n for n, it in chars if it) * 2 > total


def lines_of(runs: Iterable[Run]) -> list[Line]:
    """Runs grouped into lines, top to bottom, page after page. Running headers
    and footers (the book's title, the page number, "© 2020 Catch Budapest") sit
    in the top and bottom margins and are left out."""
    indexed = sorted(enumerate(runs), key=lambda ir: (ir[1].page, -ir[1].y, ir[0]))
    groups: list[tuple[Line, list[int]]] = []
    for i, run in indexed:
        h = run.page_height or 842.0
        if run.y > 0.915 * h or run.y < 0.065 * h:
            continue
        if groups:
            line, order = groups[-1]
            # A superscript ("26th") sits up to half the font size above its
            # line; the next line is a whole line height (1.5 sizes) away.
            tolerance = max(2.0, 0.6 * max(run.size, line.runs[0].size))
            if line.page == run.page and line.y - run.y <= tolerance:
                line.runs.append(run)
                order.append(i)
                continue
        groups.append((Line(run.page, run.y, [run]), [i]))
    lines = []
    for line, order in groups:
        # Drawn order is reading order within a line.
        line.runs = [r for _, r in sorted(zip(order, line.runs, strict=True),
                                          key=lambda pair: pair[0])]
        lines.append(line)
    return lines


@dataclass
class Section:
    heading: str
    size: float
    lines: list[Line]


def sections_of(lines: list[Line]) -> list[Section]:
    """Lines split at headings (set larger than the body text). A heading that
    wraps continues on the next line in the same size. Where pages were
    skipped, what precedes the next heading belongs to no section read."""
    out: list[Section] = []
    page = None
    for line in lines:
        if page is not None and line.page > page + 1:
            out.append(Section("", 0.0, []))
        page = line.page
        size = line.size
        if not line.blank and size >= HEADING_SIZE:
            prev = out[-1] if out else None
            if prev and prev.heading and not prev.lines and abs(prev.size - size) < 0.5 \
                    and not _heading_number(line.text):
                prev.heading = _join_lines([prev.heading, line.text])
            else:
                out.append(Section(line.text, size, []))
        elif out:
            out[-1].lines.append(line)
    return out


# "ANIKÓ:", "JUDIT, LUCA, BÁLINT, ANNA:"
_NAME = r"[A-ZÁÉÍÓÖŐÚÜŰ][A-ZÁÉÍÓÖŐÚÜŰ.]*"
_LABEL = re.compile(rf"^({_NAME}(?:,? {_NAME})*):\s*")


def _join_lines(texts: Iterable[str]) -> str:
    """Wrapped lines joined: Word breaks a line after a hyphen ("plans-hers-" /
    "about"), and that hyphen joins glosses, so no space goes in there."""
    out = ""
    for text in texts:
        if out and re.search(r"\w-$", out):
            out += text
        else:
            out = f"{out} {text}" if out else text
    return clean(out)


@dataclass
class _Part:
    lines: list[Line]
    italic: bool
    after_blank: bool

    @property
    def text(self) -> str:
        return _join_lines(line.text for line in self.lines)


def _parts(lines: list[Line]) -> list[_Part]:
    """Paragraphs: runs of lines in the same style (italic or not), up to an
    empty line. A speaker's label ("ANIKÓ:") starts a new one, unless the line
    before ends in "//", the course material's way of putting two speakers'
    lines into one turn. A paragraph simply continues over a page break: the
    books separate paragraphs with empty ones, never with the page."""
    parts: list[_Part] = []
    blank = True
    for line in lines:
        if line.blank:
            blank = True
            continue
        last = parts[-1] if parts else None
        joined = last is not None and last.lines[-1].text.endswith("//")
        if last and not blank and last.italic == line.italic and (
                joined or not _LABEL.match(line.text)):
            last.lines.append(line)
        else:
            parts.append(_Part([line], line.italic, blank))
        blank = False
    return parts


def triplets(lines: list[Line]) -> list[tuple[_Part, _Part | None, _Part | None]]:
    """(Hungarian, literal, English) paragraphs. The literal line is the italic
    one; what comes before it is the Hungarian, what follows it the English. A
    paragraph with no italic one after it stands alone (an explanation, or a
    word with its meaning)."""
    out: list[list] = []
    for part in _parts(lines):
        cur = out[-1] if out else None
        fresh = cur is not None and cur[1] is None and cur[2] is None
        if part.italic and part.after_blank:
            # Italic from its first line: the Hungarian is set in italics too
            # (the caller may split it), or it's a quote in an explanation.
            out.append([part, None, None])
        elif part.italic:
            if fresh and not cur[0].italic:
                cur[1] = part
            elif cur and cur[1] is not None and cur[2] is None:
                cur[1] = _Part(cur[1].lines + part.lines, True, False)
        elif cur and cur[1] is not None and cur[2] is None and not part.after_blank:
            cur[2] = part
        elif fresh and not part.after_blank and (
                cur[0].italic or (_LABEL.match(part.text) and _LABEL.match(cur[0].text))):
            cur[2] = part          # after an all-italic one, or a turn with no literal line
        elif cur and cur[1] is None and cur[2] is not None and not part.after_blank \
                and _LABEL.match(part.text) and _LABEL.match(cur[2].text):
            # A third labelled paragraph: the second was the literal line, set
            # in plain type by mistake.
            cur[1], cur[2] = cur[2], part
        else:
            out.append([part, None, None])
    return [tuple(t) for t in out]


def _unlabel(text: str, known: set[str] = frozenset()) -> tuple[str, str]:
    """("ANIKÓ", "Kész, vége, …") from "ANIKÓ: Kész, vége, …". A label whose
    colon the book left out counts if it names a known speaker."""
    m = _LABEL.match(text)
    if m:
        return m.group(1), text[m.end():].strip()
    m = re.match(rf"^({_NAME})\s+(?=\S)", text)
    if m and m.group(1) in known:
        return m.group(1), text[m.end():].strip()
    return "", text


def _speaker(label: str) -> str:
    return ", ".join(name.strip().title() for name in label.split(",") if name.strip())


def numbered(lines: list[Line]) -> list[str]:
    """A numbered list ("1. Hol él János?"), items joined across wrapped lines."""
    items: list[tuple[int, str]] = []
    open_item = False
    for line in lines:
        text = line.text
        m = re.match(r"^(\d{1,2})(?:[.)]|,(?=\s))\s*(.*)$", text)     # "5, What" is a typo
        if m:
            items.append((int(m.group(1)), m.group(2)))
            open_item = True
        elif line.blank:
            open_item = False
        elif open_item and items:
            items[-1] = (items[-1][0], _join_lines([items[-1][1], text]))
    return [(n, clean(t)) for n, t in items]


def _anchors(text: str) -> set[str]:
    """What a question and its translation share: names ("Juditnak", "Judit’s"
    both give "judi") and numbers ("3 példa", "3 examples")."""
    plain = unicodedata.normalize("NFD", text)
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    names = {w[:4].lower() for w in re.findall(r"\b[A-Z][a-z]{2,}", plain)}
    return names | set(re.findall(r"\d+", plain))


def pair_up(hu_items: list[tuple[int, str]],
            en_items: list[tuple[int, str]]) -> list[tuple[str, str]]:
    """Numbered questions with their numbered translations. The lists should
    match one to one, but an English list sometimes skips a question. If its
    numbers skip one too ("1 2 3 5"), they say which; if it was numbered anew,
    each translation goes to the question it shares the most names and numbers
    with, in order. A skipped question gets no translation."""
    hu = [t for _, t in hu_items]
    en = [t for _, t in en_items]
    if len(hu) == len(en) or not hu:
        return [(q, en[i] if i < len(en) else "") for i, q in enumerate(hu)]
    hu_nums = [n for n, _ in hu_items]
    en_nums = [n for n, _ in en_items]
    if en_nums != list(range(1, len(en) + 1)) and len(set(en_nums)) == len(en_nums) \
            and set(en_nums) <= set(hu_nums):
        by_number = dict(en_items)
        return [(t, by_number.get(n, "")) for n, t in hu_items]
    a, b = [_anchors(q) for q in hu], [_anchors(t) for t in en]
    n, m = len(hu), len(en)
    # best[i][j]: the most shared anchors pairing hu[i:] with en[j:] in order
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1],
                             len(a[i] & b[j]) + 1 + best[i + 1][j + 1])
    out, i, j = [], 0, 0
    while i < n:
        if j < m and best[i][j] == len(a[i] & b[j]) + 1 + best[i + 1][j + 1]:
            out.append((hu[i], en[j]))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((hu[i], ""))
            i += 1
        else:
            j += 1          # a translation of no question here
    return out


# ---- the PDFs of each course ------------------------------------------------

def _pages(outline: list[tuple[int, str, int]], wanted, page_count: int) -> list[int]:
    """Pages holding the outline entries wanted(title) picks, each up to where
    the next entry at its level or above starts."""
    pages: set[int] = set()
    for i, (depth, title, page) in enumerate(outline):
        if not wanted(title):
            continue
        end = next((p for d, _, p in outline[i + 1:] if d <= depth), page_count - 1)
        pages.update(range(page, max(page, end) + 1))
    return sorted(p for p in pages if 0 <= p < page_count)


def _pdf_lines(data: bytes, wanted=None) -> list[Line]:
    reader = pdftext.open_pdf(data)
    count = len(reader.pages)
    pages = range(count)
    if wanted is not None:
        marks = pdftext.outline(reader)
        if marks:
            pages = _pages(marks, wanted, count)
    runs: list[Run] = []
    for i in pages:
        runs.extend(pdftext.page_runs(reader, i))
    return lines_of(runs)


def _heading_number(heading: str) -> tuple[int, ...]:
    m = re.match(r"^(\d+(?:\.\d+)*)\.?\s", heading)
    return tuple(int(n) for n in m.group(1).split(".")) if m else ()


def conversations(sections: list[Section]) -> dict[int, dict]:
    """The audio course's conversations from its course material: for each
    number, the sentences (introduction, then the turns) and the questions."""
    out: dict[int, dict] = {}
    known = {m.group(1) for sec in sections for line in sec.lines
             if (m := _LABEL.match(line.text))}
    for sec in sections:
        num = _heading_number(sec.heading)
        if len(num) != 2:
            continue
        conv = out.setdefault(num[0], {"sentences": [], "hu": [], "en": []})
        title = sec.heading.lower()
        if "literal" in title:
            for hu, lit, en in triplets(sec.lines):
                conv["sentences"].extend(_turns(hu.text, lit.text if lit else "",
                                                en.text if en else "", known))
        elif "szövegértés" in title:
            conv["hu"] = [(n, clean(q, hungarian=True)) for n, q in numbered(sec.lines)]
        elif "comprehension" in title:
            conv["en"] = numbered(sec.lines)
    return {n: c for n, c in out.items() if c["sentences"]}


def _turns(hu: str, literal: str, en: str, known: set[str]) -> list[Sentence]:
    """One paragraph triplet as sentences: usually one speaker's turn, but where
    the course joined two speakers' lines with "//", one sentence for each."""
    pieces = [re.split(r"\s*//\s*", t) if t else [] for t in (hu, literal, en)]
    if len(pieces[0]) > 1 and all(len(p) in (0, len(pieces[0])) for p in pieces):
        rows = list(zip(*(p or [""] * len(pieces[0]) for p in pieces), strict=True))
    else:
        rows = [(hu, literal, en)]
    out = []
    for h, li, e in rows:
        label, text = _unlabel(h, known)
        if text:
            out.append(Sentence(clean(text, hungarian=True), _unlabel(li, known)[1],
                                _unlabel(e, known)[1], speaker=_speaker(label)))
    return out


def workbook_questions(sections: list[Section]) -> dict[tuple[int, int], list[Question]]:
    """The Workbook's comprehension questions per (story, chapter): Hungarian,
    then "Comprehension Questions in English", then "Válaszok - Answer Key"."""
    out: dict[tuple[int, int], list[Question]] = {}
    for sec in sections:
        num = _heading_number(sec.heading)
        if len(num) != 3 or num[1] != 1 or "comprehension" not in sec.heading.lower():
            continue
        groups: list[list[Line]] = [[]]
        for line in sec.lines:
            low = line.text.lower()
            if low.startswith("comprehension questions in english") or \
                    low.startswith("válaszok"):
                groups.append([])
            else:
                groups[-1].append(line)
        hu, en, answers = (numbered(g) for g in (groups + [[], [], []])[:3])
        out[(num[0], num[2])] = [
            Question(clean(q, hungarian=True), e, clean(a, hungarian=True))
            for (q, e), (_, a) in zip(pair_up(hu, en), pair_up(hu, answers), strict=True)]
    return out


def reading_summaries(sections: list[Section]) -> dict[tuple[int, int], str]:
    """The Reading Book's "Összefoglaló - Summary" after each chapter."""
    out: dict[tuple[int, int], str] = {}
    for sec in sections:
        num = _heading_number(sec.heading)
        if len(num) == 3 and "összefoglaló" in sec.heading.lower():
            text = clean(" ".join(line.text for line in sec.lines), hungarian=True)
            if text:
                out[(num[0], num[1])] = text
    return out


_VERB = re.compile(r"^\d+\s+Important Hungarian Verb\s*#\s*\d+\s*:\s*(.+)$", re.I)
# "<verb> / <verb> (<where, what>) – <English> ...", sometimes quoted
# ("“átszól” – ...") or with the space before the dash missing.
_ENTRY = re.compile(r"^((?:[“\"])?[a-záéíóöőúüű][^–.]{0,80}?)\s*–\s+(.+)$")


def verbs(sections: list[Section]) -> tuple[list[Text], list[tuple[str, str]]]:
    """The verbs book: a text of example sentences per verb, and the verbs with
    their prefixed forms as words (the verb's "Meaning:", and each
    "<verb> / <verb> (<where, what>) – <English> ..." entry)."""
    texts: list[Text] = []
    words: list[tuple[str, str]] = []
    current: Text | None = None
    for sec in sections:
        m = _VERB.match(sec.heading)
        if m:
            title = clean(m.group(1), hungarian=True)
            head = title.split()[0].lower()
            current = Text(f"verbs/{head}", VERBS, "examples", title, len(texts) + 1, [])
            texts.append(current)
            for part in _parts(sec.lines):
                mm = re.match(r"^Meaning:\s*(.+)$", part.text)
                if mm:
                    words.append((title[0].lower() + title[1:], clean(mm.group(1))))
                    break
        if current is None:
            continue
        prefixes = "prefix" in sec.heading.lower()
        for hu, lit, en in triplets(sec.lines):
            mm = _ENTRY.match(hu.text) if prefixes and lit is None and not hu.italic else None
            if mm:
                head = re.sub(r"\s*/\s*", " / ", re.sub(r"[“”\"]", "", mm.group(1)))
                words.append((clean(head, hungarian=True), clean(mm.group(2))))
                continue
            if lit is not None:
                triple = (hu.text, lit.text, en.text if en else "")
            elif hu.italic and en is not None:
                pair = _sentence_groups(hu.lines)
                if len(pair) != 2:
                    continue
                triple = (pair[0], pair[1], en.text)
            else:
                triple = _plain_triplet(hu.lines)
                if triple is None:
                    continue                    # an explanation
            hu_text, literal, english = triple
            if not _glossed(literal) and _glossed(english):
                literal, english = english, literal     # the book swapped them
            current.sentences.append(Sentence(clean(hu_text, hungarian=True), literal, english))
    return [t for t in texts if t.sentences], words


_GLOSSED = re.compile(r"\w-\w|\((?:acc|pl|inf|imp)\.\)|\[enhancement\]", re.I)


def _glossed(text: str) -> bool:
    """Whether a line reads like a literal translation ("store-into", "(acc.)")."""
    return bool(_GLOSSED.search(text))


def _sentence_groups(lines: list[Line]) -> list[str]:
    """Lines grouped into the sentences they end (a line ending in . ? ! closes one)."""
    groups: list[list[str]] = [[]]
    for line in lines:
        groups[-1].append(line.text)
        if re.search(r"[.?!…]['’”\")]*$", line.text):
            groups.append([])
    return [clean(" ".join(g)) for g in groups if g]


def _plain_triplet(lines: list[Line]) -> tuple[str, str, str] | None:
    """A few of the verbs book's examples have the literal line in the same
    plain style as the others: three sentences on lines of their own, the
    middle one glossed."""
    groups = _sentence_groups(lines)
    if len(groups) != 3 or not _glossed(groups[1]):
        return None
    return groups[0], groups[1], groups[2]


# ---- reading a course as sold -----------------------------------------------

_SPEEDS = {"S": "slow", "M": "medium", "N": "normal"}


def _wanted_zip(path: str) -> bool:
    low = path.lower()
    return low.endswith((".zip", ".epub")) and "__macosx" not in low


def _skip(entry: archive.Entry) -> bool:
    low = entry.path.lower()
    return "__macosx/" in low or entry.name.startswith("._")


def read(path: Path, workdir: Path) -> Course:
    """Read one course from what the user has: one of the zips as sold, an extracted folder of it,
    or the verbs PDF. Binary parts (audio, decks) are extracted into workdir and referred to by
    path there. Raises CourseError (a ValueError) with a plain message if it isn't one of these."""
    path = Path(path)
    workdir = Path(workdir)
    try:
        if path.is_file() and path.suffix.lower() == ".pdf":
            if path.stat().st_size > MAX_PDF:
                raise CourseError(f"{path.name} is larger than any course PDF")
            return _read_verbs(path.read_bytes(), path.name)
        if not path.exists():
            raise CourseError(f"{path} doesn't exist")
        with archive.Tree(path, workdir, _wanted_zip) as tree:
            entries = [e for e in tree.entries if not _skip(e)]
            if any(e.name.lower().endswith(".epub") for e in entries):
                return _read_short_stories(tree, entries, workdir)
            if any(re.match(r"^\d{2}[SMN]\b.*\.mp3$", e.name, re.I) for e in entries) or \
                    any("course_material" in e.name.lower() for e in entries):
                return _read_audio_course(tree, entries, workdir)
            raise CourseError(f"{path.name} isn't one of the Catch Budapest courses this "
                              "app knows (Hungarian Short Stories, Smart Hungarian Audio "
                              "Course, or the verbs PDF)")
    except CourseError:
        raise
    except (archive.ArchiveError, pdftext.PdfError) as e:
        raise CourseError(f"{path.name}: {e}") from None
    except OSError as e:
        raise CourseError(f"{path.name} can't be read: {e.strerror or e}") from None


def identify(path: Path, workdir: Path) -> str | None:
    """Which course a file is (its name, as read() would give it), or None: from the
    names of the files in it, or for a PDF its chapters. Cheaper than read(): nothing
    is copied out but the zips inside a zip."""
    path = Path(path)
    try:
        if path.is_file() and path.suffix.lower() == ".pdf":
            if path.stat().st_size > MAX_PDF:
                return None
            return _read_verbs(path.read_bytes(), path.name).name
        with archive.Tree(path, Path(workdir), _wanted_zip) as tree:
            entries = [e for e in tree.entries if not _skip(e)]
            if any(e.name.lower().endswith(".epub") for e in entries):
                return SHORT_STORIES
            if any(re.match(r"^\d{2}[SMN]\b.*\.mp3$", e.name, re.I) for e in entries) or \
                    any("course_material" in e.name.lower() for e in entries):
                return AUDIO_COURSE
    except (CourseError, archive.ArchiveError, pdftext.PdfError, OSError):
        return None
    return None


def _read_verbs(data: bytes, name: str) -> Course:
    lines = _pdf_lines(data, lambda title: bool(re.match(r"^\d+\s", title)))
    texts, words = verbs(sections_of(lines))
    if not texts:
        raise CourseError(f"{name} isn't the verbs book (The 15 Most Important Hungarian "
                          "Words): no verb chapters in it")
    return Course(VERBS, texts, [], words)


def _decks(tree: archive.Tree, entries: list[archive.Entry], dest: Path,
           workdir: Path) -> list[Path]:
    out: list[Path] = []
    for e in entries:
        target = dest / _safe_name(e.name)
        # A folder the user unpacked may hold a deck twice: in its zip and out.
        if e.name.lower().endswith(".apkg") and target not in out:
            tree.copy(e, target, MAX_DECK, inside=workdir)
            out.append(target)
    return out


def _safe_name(name: str) -> str:
    name = re.sub(r"[^\w.\- \[\]()]+", "_", unicodedata.normalize("NFC", name)).strip(" .")
    return name[:120] or "file"


def _read_short_stories(tree: archive.Tree, entries: list[archive.Entry],
                        workdir: Path) -> Course:
    dest = workdir / "short-stories"
    epub = next(e for e in entries if e.name.lower().endswith(".epub"))
    prefix = epub.path + "/"
    files = {}
    for e in entries:
        if not e.path.startswith(prefix):
            continue
        inner = e.path[len(prefix):]
        if inner.endswith((".xhtml", ".html", ".htm", ".opf", ".xml", ".ncx")):
            files[inner] = tree.read(e, MAX_XHTML)
    stories = read_epub(files)

    # The audiobook's files are the ebook's, named "Short Story 4.1 - …"; take
    # them by number. Without the audiobook, the ebook's own players will do.
    audiobook: dict[tuple[int, int], archive.Entry] = {}
    for e in entries:
        m = re.match(r"^Short Story (\d+)\.(\d+)\b.*\.mp3$", e.name, re.I)
        if m and not e.path.startswith(prefix):
            audiobook.setdefault((int(m.group(1)), int(m.group(2))), e)
    by_path = {e.path[len(prefix):]: e for e in entries if e.path.startswith(prefix)}

    questions: dict[tuple[int, int], list[Question]] = {}
    summaries: dict[tuple[int, int], str] = {}
    for e in entries:
        low = e.name.lower()
        if low.endswith(".pdf") and "workbook" in low:
            questions = workbook_questions(sections_of(_pdf_lines(
                tree.read(e, MAX_PDF), lambda t: "comprehension questions" in t.lower())))
        elif low.endswith(".pdf") and "reading" in low and "book" in low:
            summaries = reading_summaries(sections_of(_pdf_lines(
                tree.read(e, MAX_PDF), lambda t: "összefoglaló" in t.lower())))

    texts: list[Text] = []
    for story in stories:
        for c, ch in enumerate(story.chapters, 1):
            sentences = ([story.title] if c == 1 else []) + [_heading(ch.heading)]
            sentences += _sentences_of(ch.blocks)
            key = (story.number, c)
            source = audiobook.get(key) or by_path.get(ch.audio)
            audio = {}
            if source is not None:
                target = dest / "audio" / f"{story.number}.{c}.mp3"
                tree.copy(source, target, MAX_MP3, inside=workdir)
                audio["normal"] = target
            texts.append(Text(
                f"short-stories/{story.number}.{c}", SHORT_STORIES, "story",
                f"{story.title.hu} – {c}. fejezet", len(texts) + 1,
                [s for s in sentences if s.hu], audio, questions.get(key, []),
                summaries.get(key) or ch.summary))
    return Course(SHORT_STORIES, texts, _decks(tree, entries, dest, workdir))


def _read_audio_course(tree: archive.Tree, entries: list[archive.Entry],
                       workdir: Path) -> Course:
    dest = workdir / "audio-course"
    material = next((e for e in entries if e.name.lower().endswith(".pdf")
                     and "course_material" in e.name.lower().replace(" ", "_")), None)
    if material is None:
        raise CourseError("the course material PDF (Smart_Hungarian_Audio_Course_-_Course_"
                          "Material.pdf) is missing: it has the transcripts")
    wanted = re.compile(r"^\d+\.\d+\s+(transcript, translation|szövegértés|comprehension)",
                        re.I)
    convs = conversations(sections_of(_pdf_lines(
        tree.read(material, MAX_PDF), lambda t: bool(wanted.match(t)))))
    if not convs:
        raise CourseError(f"{material.name} has no conversation transcripts in it")
    audio: dict[int, dict[str, archive.Entry]] = {}
    for e in entries:
        m = re.match(r"^(\d{2})([SMN])\b.*\.mp3$", e.name, re.I)
        if m:
            audio.setdefault(int(m.group(1)), {}).setdefault(_SPEEDS[m.group(2).upper()], e)
    texts = []
    for n in sorted(convs):
        conv = convs[n]
        files = {}
        for speed, e in sorted(audio.get(n, {}).items()):
            target = dest / "audio" / f"{n:02d}-{speed}.mp3"
            tree.copy(e, target, MAX_MP3, inside=workdir)
            files[speed] = target
        questions = [Question(q, e, "") for q, e in pair_up(conv["hu"], conv["en"])]
        sentences = conv["sentences"]
        # The introduction, read out before the dialogue, is what the course
        # tells learners to read first for context: a summary.
        summary = sentences[0].hu if sentences and not sentences[0].speaker else ""
        texts.append(Text(f"audio-course/{n:02d}", AUDIO_COURSE, "conversation",
                          f"Conversation {n}", len(texts) + 1, sentences, files,
                          questions, summary))
    return Course(AUDIO_COURSE, texts, _decks(tree, entries, dest, workdir))
