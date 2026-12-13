# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Text clean-up shared by the Anki import and the grader."""

from __future__ import annotations

import html
import re
import unicodedata

_SOUND = re.compile(r"\[sound:([^\]]+)\]")
_IMG = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_BR = re.compile(r"<\s*br\s*/?\s*>|</\s*(?:div|p|li)\s*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile("[ \\t\\u00a0\\u2000-\\u200b\\u202f\\u205f\\u3000]+")


def sounds(field: str) -> list[str]:
    return [m.strip() for m in _SOUND.findall(field)]


def images(field: str) -> list[str]:
    return [html.unescape(src) for match in _IMG.findall(field) for src in match if src]


def strip_html(field: str, keep_lines: bool = False) -> str:
    """Anki field HTML to plain text. Media references are removed."""
    text = _SOUND.sub(" ", field)
    text = _BR.sub("\n", text)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    text = unicodedata.normalize("NFC", text)
    lines = [_SPACE.sub(" ", line).strip() for line in text.split("\n")]
    if keep_lines:
        return "\n".join(lines).strip("\n")
    return " ".join(line for line in lines if line)


def lines(field: str) -> list[str]:
    return [line for line in strip_html(field, keep_lines=True).split("\n") if line]


# ---- grading ---------------------------------------------------------------

_FINAL_PUNCT = re.compile(r"[\s.!?…,;:]+$")
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "„": '"', "–": "-", "—": "-"})


def normalize_answer(text: str) -> str:
    """Trim, collapse whitespace, ignore case and final punctuation."""
    text = unicodedata.normalize("NFC", text).translate(_QUOTES)
    text = _SPACE.sub(" ", text).strip().casefold()
    return _FINAL_PUNCT.sub("", text)


def strip_accents(text: str) -> str:
    """á→a, ő→o, ü→u … The grader uses it to spot accent-only mistakes."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize(
        "NFC", "".join(c for c in decomposed if not unicodedata.combining(c))
    )


_ASKED = re.compile(r"^\s*(?:please\s+)?translate(?:\s+(?:this|it|the sentence))?"
                    r"(?:\s+(?:in)?to\s+hungarian)?\s*[:.–-]\s*", re.IGNORECASE)
_QUOTED = re.compile(r"^([\"'“‘])(.+)([\"'”’])$", re.DOTALL)


def sentence_asked(text: str) -> str:
    """A translation exercise's English without an instruction in front of it or quotes
    round it: the AI wrote 'Translate into Hungarian: "Sorry, Anna isn't in."' as the
    sentence, and the lesson says "Say it in Hungarian" itself."""
    bare = _ASKED.sub("", text, count=1).strip()
    if bare == text.strip():
        return bare
    quoted = _QUOTED.match(bare)
    return quoted.group(2).strip() if quoted else bare


HUNGARIAN_LETTERS = set("áéíóöőúüűÁÉÍÓÖŐÚÜŰ")


def hungarian_accent_count(text: str) -> int:
    return sum(1 for c in text if c in HUNGARIAN_LETTERS)
