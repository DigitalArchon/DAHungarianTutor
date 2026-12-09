# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""PDF pages to text runs: each piece of text with its font, size and position.

This is the only layer that touches pypdf. What a run means (a heading, an italic
literal translation, a page footer) is the caller's business, so that the
structure can be worked out, and tested, from plain Run values.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass

from pypdf import PdfReader

MAX_PAGES = 2000


class PdfError(ValueError):
    pass


@dataclass(frozen=True)
class Run:
    text: str
    font: str          # base font with the subset tag dropped: "OpenSans-Italic"
    size: float        # as drawn, in points
    x: float
    y: float           # from the bottom of the page
    page: int          # 0-based
    page_height: float = 842.0

    @property
    def italic(self) -> bool:
        f = self.font.lower()
        return "italic" in f or "oblique" in f

    @property
    def bold(self) -> bool:
        return "bold" in self.font.lower()


def open_pdf(data: bytes) -> PdfReader:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        pages = len(reader.pages)
    except Exception as e:            # pypdf raises many kinds on a broken file
        raise PdfError(f"not a readable PDF ({e})") from None
    if pages > MAX_PAGES:
        raise PdfError(f"{pages} pages: more than a course book has")
    return reader


def outline(reader: PdfReader) -> list[tuple[int, str, int]]:
    """The bookmarks as (depth, title, 0-based page), in document order."""
    out: list[tuple[int, str, int]] = []

    def walk(items, depth):
        for item in items:
            if isinstance(item, list):
                walk(item, depth + 1)
                continue
            try:
                page = reader.get_destination_page_number(item)
            except Exception:
                continue
            if page is not None and page >= 0:
                out.append((depth, str(item.title or ""), page))
            if len(out) > 10_000:
                raise PdfError("an outline longer than any book's")

    try:
        walk(reader.outline, 0)
    except PdfError:
        raise
    except Exception:
        return []
    return out


def _font_name(font) -> str:
    try:
        name = str(font.get("/BaseFont", "")) if font else ""
    except Exception:
        name = ""
    name = name.lstrip("/")
    tag, plus, rest = name.partition("+")
    if plus and len(tag) == 6 and tag.isupper():
        name = rest
    return name


def page_runs(reader: PdfReader, index: int) -> list[Run]:
    page = reader.pages[index]
    try:
        height = float(page.mediabox.height)
    except Exception:
        height = 842.0
    runs: list[Run] = []

    def visit(text, cm, tm, font, size):
        # pypdf reports line breaks as runs of their own, with a meaningless matrix.
        text = text.replace("\n", "")
        if not text:
            return
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        scale = math.hypot(tm[2], tm[3]) * math.hypot(cm[2], cm[3])
        runs.append(Run(text, _font_name(font), round(size * (scale or 1.0), 1),
                        round(x, 1), round(y, 1), index, height))

    try:
        page.extract_text(visitor_text=visit)
    except Exception as e:
        raise PdfError(f"page {index + 1} can't be read ({e})") from None
    return runs
