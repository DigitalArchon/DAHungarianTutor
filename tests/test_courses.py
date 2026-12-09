# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The course readers, on made-up material in the courses' shapes.

No text from the courses is used here (they are copyrighted): the EPUB, the zips
and the PDFs are built from invented sentences. The PDFs are written by hand
with the standard fonts, which is all the reader needs to see; most of the PDF
structure is tested from text runs directly.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from dateacher.courses import archive, pdftext
from dateacher.courses import catchbudapest as cb
from dateacher.courses.pdftext import Run

# ---- building material ------------------------------------------------------


def popup(msg: str) -> str:
    return cb.encode_kotobee({"type": "popup", "msg": msg, "popupMode": "text"})


def star(hu: str, literal: str, en: str) -> str:
    msg = f"<p>{hu}</p>\n\n<p><em>{literal}</em></p>\n\n<p>{en}</p>\n"
    return f'<a class="kInteractive link" data-kotobee="{popup(msg)}" href="">*</a>'


def gloss(text: str, msg: str) -> str:
    return f'<a class="kInteractive link" data-kotobee="{popup(msg)}" href="">{text}</a>'


def player(src: str) -> str:
    data = cb.encode_kotobee({"audioType": "file", "audio": src})
    return f'<div class="kInteractive audio" data-kotobee="{data}"></div>'


SUFFIX = ('<p>\n<style type="text/css"><!--td {border: 1px solid #ccc;}--></style>\n'
          "<u>-ben</u><br />\nmeaning: in; <em>garden</em> becomes <em>in the garden</em>"
          "<br />\ninessive suffix</p>\n")
PREFIX = "<p><u>meg-</u><br />\nprefix meaning: completion</p>"
TWO = ("<p><u>-(o)k</u><br />\nplural suffix</p>\n\n"
       "<p><u>-at</u><br />\naccusative suffix</p>")
WORD = "<p>present definite tense, 3rd person sing. of <em>mond</em><br />\nto say</p>"

STORY = f"""<?xml version='1.0' encoding='UTF-8'?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Kert</title>
<script>var x = "*";</script></head><body>
<h1>Kert{star("Kert", "Garden", "The Garden")}</h1>
<h2>Első rész - Chapter 1</h2>
{player("../../audio/kert11.mp3")}
<p>&#160;</p>
<p><span style="display:none"><br/></span>P&#233;ter egy fiatal kert&#233;sz.{
    star("Péter egy fiatal kertész.", "Péter a young gardener.", "Péter is a young gardener.")}
 Minden reggel a kert{gloss("ben", SUFFIX)} dolgozik.{
    star("Minden reggel a kertben dolgozik.", "Every morning the garden-in works.",
         "He works in the garden every morning.")}</p>
<p>– {gloss("Meg", PREFIX)}nézem a virág{gloss("okat", TWO)}! – mond{gloss("ja", WORD)}.*</p>
<p>Délben eszik. Utána sokat pihen.{
    star("Utána sokat pihen.", "After-it much rests.", "Afterwards he rests a lot.")}</p>
<h4>Összefoglaló – Summary</h4>
<p>Péter egy kertész, és sokat pihen.</p>
<h2>Második</h2>
{player("../../audio/kert12.mp3")}
<p>Este haz{gloss("a", WORD)}megy.{star("Este hazamegy.", "Evening home-goes.",
                                         "In the evening he goes home.")}</p>
<h2>Epilógus</h2>
<p>Gy&#245;z.{star("Győz.", "Wins.", "He wins.")}</p>
<div style="border-bottom: solid"><p class="MsoNormal">A note in English after the end.</p></div>
</body></html>"""

OPF = """<?xml version="1.0" encoding="UTF-8"?>
<package version="3.0" xmlns="http://www.idpf.org/2007/opf"><manifest>
<item id="html0" href="xhtml/raw/kert.xhtml" media-type="application/xhtml+xml"/>
<item id="contents" href="xhtml/raw/contents.xhtml" properties="nav"
      media-type="application/xhtml+xml"/>
<item id="aud0" href="audio/kert11.mp3" media-type="audio/mpeg"/>
</manifest><spine><itemref idref="html0"/></spine></package>"""

NAV = """<html><body><nav epub:type="toc"><ol>
<li><a href="kert.xhtml">A Kert</a></li></ol></nav></body></html>"""

CONTAINER = """<?xml version="1.0"?><container><rootfiles>
<rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>
</rootfiles></container>"""


def zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def cp852_zip(members: dict[str, bytes]) -> bytes:
    """A zip whose names are CP852 bytes without the UTF-8 flag, as Hungarian
    Windows writes them. zipfile only writes ASCII or flagged UTF-8, so the
    names go in as ASCII stand-ins of the same length and are patched after."""
    stand_in = {name: name.encode("cp852").decode("ascii", "replace").replace("�", "@")
                for name in members}
    data = zip_bytes({stand_in[n]: d for n, d in members.items()})
    for name, ascii_name in stand_in.items():
        data = data.replace(ascii_name.encode("ascii"), name.encode("cp852"))
    return data


def pdf(pages: list[list[tuple[str, int, int, int, str]]]) -> bytes:
    """A minimal PDF of text runs (font R/I/B, size, x, y, text) in the
    standard Helvetica fonts, CP1252-encoded (so no ő or ű)."""
    fonts = {"R": "Helvetica", "I": "Helvetica-Oblique", "B": "Helvetica-Bold"}
    objects: dict[int, bytes] = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    font_ids = {}
    for i, (key, base) in enumerate(fonts.items()):
        font_ids[key] = 3 + i
        objects[3 + i] = (f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} "
                          "/Encoding /WinAnsiEncoding >>").encode()
    resources = " ".join(f"/F{k} {v} 0 R" for k, v in font_ids.items())
    next_id, kids = 3 + len(fonts), []
    for runs in pages:
        ops = []
        for font, size, x, y, text in runs:
            s = text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(")
            s = s.replace(b")", b"\\)")
            ops.append(b"BT /F%s %d Tf %d %d Td (%s) Tj ET" % (font.encode(), size, x, y, s))
        stream = b"\n".join(ops)
        objects[next_id + 1] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)
        objects[next_id] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                            f"/Resources << /Font << {resources} >> >> "
                            f"/Contents {next_id + 1} 0 R >>").encode()
        kids.append(next_id)
        next_id += 2
    objects[2] = (f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
                  f"/Count {len(kids)} >>").encode()
    out, offsets = b"%PDF-1.4\n", {}
    for num in sorted(objects):
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, objects[num])
    xref, count = len(out), max(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % count
    out += b"".join(b"%010d 00000 n \n" % offsets[n] for n in range(1, count))
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref)
    return out


def body(lines: list[tuple[str, int, str] | None], top: int = 760) -> list:
    """Lines of runs down a page, 17 pt apart. A line is (font, size, text), or a
    list of those drawn side by side; None is an empty paragraph, which Word
    draws as a lone space."""
    runs, y = [], top
    for line in lines:
        parts = [("R", 11, " ")] if line is None else line if isinstance(line, list) else [line]
        x = 72
        for font, size, text in parts:
            runs.append((font, size, x, y, text))
            x += 6 * len(text)
        y -= 17 if parts[0][1] < 13 else 26
    return runs


# CP1252 has á, é, í, ó, ö, ú, ü but not ő or ű: "Elso" stands in for "Első".
WORKBOOK = pdf([
    [("R", 10, 300, 800, "Stories - Workbook")]
    + body([("B", 14, "1.1.1 Elso rész - Chapter 1: comprehension check"), None,
            ("B", 11, "1. Mit csinál Péter?"), ("B", 11, "2. Hol dolgozik"),
            ("B", 11, "   Péter?"), None,
            ("B", 11, "Comprehension Questions in English"), None,
            ("R", 11, "1. What does Péter do?"), ("R", 11, "2. Where does Péter work?"), None,
            ("B", 11, "Válaszok - Answer Key"),
            ("R", 11, "1. Péter kertész."), ("R", 11, "2. A kertben.")])
    + [("R", 10, 290, 38, "1"), ("R", 10, 420, 38, "(c) 2020 Catch Budapest")],
])

READING = pdf([
    body([("R", 11, "Utolsó mondat."), None,
          ("B", 14, "1.1.1 Összefoglaló - Summary"), None,
          ("R", 11, "Péter egy kertész,"), ("R", 11, "aki sokat pihen."), None,
          ("B", 16, "1.2 Második Fejezet"), ("R", 11, "Más szöveg.")]),
])


def epub_bytes(audio: bool = True) -> bytes:
    members = {"mimetype": b"application/epub+zip", "META-INF/container.xml": CONTAINER.encode(),
               "EPUB/package.opf": OPF.encode(), "EPUB/xhtml/raw/contents.xhtml": NAV.encode(),
               "EPUB/xhtml/raw/kert.xhtml": STORY.encode()}
    if audio:
        members["EPUB/audio/kert11.mp3"] = b"ID3 epub 1.1"
        members["EPUB/audio/kert12.mp3"] = b"ID3 epub 1.2"
    return zip_bytes(members)


def short_stories_zip(with_pdfs: bool = True) -> bytes:
    members = {
        "Interactive_Ebook.zip": zip_bytes({
            "Interactive Ebook/Interactive Ebook - Kert.epub": epub_bytes(),
            "__MACOSX/._Interactive Ebook": b"\0\5\26\7"}),
        "Audiobook.zip": cp852_zip({"Short Story 1.1 - Á Kert.mp3": b"ID3 book 1.1",
                                    "Short Story 1.2 - Á Kert.mp3": b"ID3 book 1.2"}),
        "Anki_Flashcards.zip": zip_bytes({"Kert - Anki Deck.apkg": b"PK fake deck"}),
    }
    if with_pdfs:
        members["Hungarian_Short_Stories_-_Workbook.pdf"] = WORKBOOK
        members["Hungarian_Short_Stories_-_Reading_Book.pdf"] = READING
    return zip_bytes(members)


# ---- the short stories --------------------------------------------------------


def check_short_stories(course: cb.Course, workdir: Path) -> None:
    assert course.name == cb.SHORT_STORIES
    assert [t.key for t in course.texts] == ["short-stories/1.1", "short-stories/1.2"]
    first, second = course.texts
    assert first.title == "A Kert – 1. fejezet" and first.order == 1 and second.order == 2
    assert first.kind == "story" and first.course == cb.SHORT_STORIES
    hu = [s.hu for s in first.sentences]
    # Spoken order: the title (first chapter only), the heading without its
    # English label, then the text; the summary and its heading are not read.
    assert hu == ["A Kert", "Első rész", "Péter egy fiatal kertész.",
                  "Minden reggel a kertben dolgozik.",
                  "– Megnézem a virágokat! – mondja.",
                  "Délben eszik.", "Utána sokat pihen."]
    title = first.sentences[0]
    assert (title.literal, title.en) == ("Garden", "The Garden")
    s = first.sentences[3]
    assert (s.literal, s.en) == ("Every morning the garden-in works.",
                                 "He works in the garden every morning.")
    [g] = s.glosses
    assert s.hu[g.start:g.end] == "ben" and g.kind == "suffix"
    assert g.note.splitlines()[0] == "-ben" and "<" not in g.note
    assert "meaning: in; garden becomes in the garden" in g.note
    dialogue = first.sentences[4]
    assert dialogue.literal == dialogue.en == ""            # its "*" had no popup
    kinds = [(dialogue.hu[g.start:g.end], g.kind) for g in dialogue.glosses]
    assert kinds == [("Meg", "prefix"), ("okat", "suffix"), ("okat", "suffix"), ("ja", "word")]
    # The lost "*": the merged sentence is split where its popup's text starts.
    assert first.sentences[5].en == "" and first.sentences[6].en == "Afterwards he rests a lot."
    assert first.summary_hu.startswith("Péter egy kertész")
    # The book's õ for ő is mended; the note after the end is not read.
    assert [s.hu for s in second.sentences] == ["Második Fejezet", "Este hazamegy.",
                                                 "Epilógus", "Győz."]
    assert second.sentences[1].glosses[0].kind == "word"
    for text in course.texts:
        assert set(text.audio) == {"normal"}
        assert text.audio["normal"].is_relative_to(workdir)
    assert first.audio["normal"].read_bytes() == b"ID3 book 1.1"
    assert second.audio["normal"].read_bytes() == b"ID3 book 1.2"
    assert [d.name for d in course.decks] == ["Kert - Anki Deck.apkg"]
    assert course.decks[0].read_bytes() == b"PK fake deck"
    assert course.words == []
    leftovers = [p.name for p in workdir.rglob("*") if p.name.startswith((".unpack", ".part"))]
    assert leftovers == []


def test_short_stories_as_sold(tmp_path):
    src = tmp_path / "stories.zip"
    src.write_bytes(short_stories_zip())
    workdir = tmp_path / "work"
    course = cb.read(src, workdir)
    check_short_stories(course, workdir)
    first = course.texts[0]
    assert [(q.hu, q.en, q.answer_hu) for q in first.questions] == [
        ("Mit csinál Péter?", "What does Péter do?", "Péter kertész."),
        ("Hol dolgozik Péter?", "Where does Péter work?", "A kertben.")]
    assert first.summary_hu == "Péter egy kertész, aki sokat pihen."   # the Reading Book's
    assert course.texts[1].questions == []
    # Again into the same folder: the extracted files are kept, nothing doubles.
    again = cb.read(src, workdir)
    assert again == course
    assert len(list((workdir / "short-stories" / "audio").iterdir())) == 2


def test_short_stories_unpacked(tmp_path):
    """A folder the user unpacked the zip into, the inner zips unpacked too (and
    one left as it was)."""
    root = tmp_path / "Short Stories"
    with zipfile.ZipFile(io.BytesIO(short_stories_zip(with_pdfs=False))) as outer:
        outer.extractall(root)
    for name in ("Interactive_Ebook.zip", "Audiobook.zip"):
        with zipfile.ZipFile(root / name) as inner:
            inner.extractall(root / name.removesuffix(".zip"))
        (root / name).unlink()
    workdir = tmp_path / "work"
    check_short_stories(cb.read(root, workdir), workdir)


def test_short_stories_audio_from_the_ebook(tmp_path):
    """Without the audiobook, the ebook's own players give the audio."""
    src = tmp_path / "stories"
    (src / "ebook").mkdir(parents=True)
    (src / "ebook" / "Kert.epub").write_bytes(epub_bytes())
    course = cb.read(src, tmp_path / "work")
    assert course.texts[0].audio["normal"].read_bytes() == b"ID3 epub 1.1"
    assert course.decks == []


def test_kotobee_round_trip():
    data = {"type": "popup", "msg": "<p>Szép idő van.</p>"}
    assert cb.decode_kotobee(cb.encode_kotobee(data)) == data


def test_popup_triplet_shapes():
    assert cb.popup_triplet("<p>Hu.</p>\n<p><em>Lit.</em></p>\n<p>En.</p>") == \
        ("Hu.", "Lit.", "En.")
    # a title puts the three in one paragraph
    assert cb.popup_triplet("<p><strong>Cím<br />\n<em>Title</em><br />\nThe Title</strong>"
                            "</p>") == ("Cím", "Title", "The Title")
    assert cb.popup_triplet("<p>Hu.</p><p><em>Lit.</em></p>") == ("Hu.", "Lit.", "")


def test_clean_fixes_the_books_typos():
    assert cb.clean("Kérdező  õt, Àrpád ") == "Kérdező őt, Árpád"
    assert cb.clean("ügy û") == "ügy ű"                       # NFC
    assert cb.clean("àla", hungarian=True) == "ála"
    assert cb.clean("à la carte") == "à la carte"


# ---- PDFs: runs to structure ------------------------------------------------------


def run(text, x=72.0, y=700.0, size=11.0, font="OpenSans-Regular", page=0) -> Run:
    return Run(text, font, size, x, y, page)


def lines(*rows, page=0, top=700.0) -> list[cb.Line]:
    """Body lines 17 pt apart: a row is text (regular), ("i", text) for italic,
    ("b", text) for bold, ("h", text) for a 16 pt heading, or None for blank."""
    runs, y = [], top
    fonts = {"i": "OpenSans-Italic", "b": "OpenSans-Bold", "h": "OpenSans-Bold"}
    for row in rows:
        if row is None:
            runs.append(run(" ", y=y, page=page))
        elif isinstance(row, str):
            runs.append(run(row, y=y, page=page))
        else:
            style, text = row
            runs.append(run(text, y=y, page=page, font=fonts[style],
                            size=16.0 if style == "h" else 11.0))
        y -= 17
    return cb.lines_of(runs)


def test_lines_drop_running_headers_and_keep_superscripts():
    runs = [run("A Course Header", y=783.8), run("17", y=38.3),
            run("Second line", y=683.0),
            run("on the 26", x=72, y=700.0), run("th", x=120, y=705.0, size=7.0),
            run("! And so", x=126, y=700.0),
            run("next page", y=700.0, page=1)]
    out = cb.lines_of(runs)
    assert [(line.page, line.text) for line in out] == [
        (0, "on the 26th! And so"), (0, "Second line"), (1, "next page")]


def test_sections_join_a_wrapped_heading():
    secs = cb.sections_of(lines(("h", "1.4 Transcript (All-in-"), ("h", "one)"), "text",
                                ("h", "1.5 Vocabulary"), ("h", "1.6 Tips")))
    assert [(s.heading, [x.text for x in s.lines]) for s in secs] == [
        ("1.4 Transcript (All-in-one)", ["text"]), ("1.5 Vocabulary", []), ("1.6 Tips", [])]


def test_triplets_by_style():
    rows = lines("Bence és Kata a parkban sétálnak.", ("i", "Bence and Kata the park-in"),
                 ("i", "walk-they."), "Bence and Kata are walking in the park.", None,
                 "KATA: Nézd, egy kutya!", ("i", "KATA: Look-you, a dog!"),
                 "KATA: Look, a dog!", None,
                 "BENCE: Hol?", "BENCE: Where?", None,
                 "An explanation in English.")
    out = [(hu.text, lit.text if lit else None, en.text if en else None)
           for hu, lit, en in cb.triplets(rows)]
    assert out == [
        ("Bence és Kata a parkban sétálnak.", "Bence and Kata the park-in walk-they.",
         "Bence and Kata are walking in the park."),
        ("KATA: Nézd, egy kutya!", "KATA: Look-you, a dog!", "KATA: Look, a dog!"),
        ("BENCE: Hol?", None, "BENCE: Where?"),
        ("An explanation in English.", None, None)]


def test_hyphen_at_a_line_end_joins_without_a_space():
    rows = lines("Pista", ("i", "Pista the house-his-"), ("i", "in sits."), "Pista sits in.")
    [(_, lit, _)] = cb.triplets(rows)
    assert lit.text == "Pista the house-his-in sits."


def test_conversations():
    secs = cb.sections_of(
        lines(("h", "1.2 Szövegértés"), "1. Hol van Kata?", "2. Mit lát", "Kata?",
              ("h", "1.3 Comprehension Questions"), "1. Where is Kata?", "2. What does Kata",
              "see?")
        + lines(("h", "1.4 Dialogue, English and Literal Version"),
                "Kata és Bence a parkban vannak.", ("i", "Kata and Bence the park-in are."),
                "Kata and Bence are in the park.", None,
                "KATA: Nézd! //", "BENCE: Mit?", ("i", "KATA: Look-you! //"),
                ("i", "BENCE: What?"), "KATA: Look! // BENCE: What?", None,
                "KATA Egy kutyát.", ("i", "KATA A dog(acc.)."), "KATA A dog.", None,
                "KATA, BENCE: Szia!", ("i", "KATA, BENCE: Hi!"), "KATA, BENCE: Hi!", None,
                "BENCE: Menjünk!", "BENCE: Go-we!", "BENCE: Let's go!",
                page=1))
    [(number, conv)] = cb.conversations(secs).items()
    assert number == 1
    got = [(s.speaker, s.hu, s.literal, s.en) for s in conv["sentences"]]
    assert got == [
        ("", "Kata és Bence a parkban vannak.", "Kata and Bence the park-in are.",
         "Kata and Bence are in the park."),
        ("Kata", "Nézd!", "Look-you!", "Look!"),
        ("Bence", "Mit?", "What?", "What?"),
        ("Kata", "Egy kutyát.", "A dog(acc.).", "A dog."),        # its colon was left out
        ("Kata, Bence", "Szia!", "Hi!", "Hi!"),
        ("Bence", "Menjünk!", "Go-we!", "Let's go!")]              # a literal in plain type
    assert conv["hu"] == [(1, "Hol van Kata?"), (2, "Mit lát Kata?")]
    assert conv["en"] == [(1, "Where is Kata?"), (2, "What does Kata see?")]


def test_pair_up_questions():
    hu = [(1, "Mit eszik Kata?"), (2, "Hol lakik Bence?"), (3, "Mikor jön Anna?")]
    assert cb.pair_up(hu, [(1, "a"), (2, "b"), (3, "c")]) == \
        [("Mit eszik Kata?", "a"), ("Hol lakik Bence?", "b"), ("Mikor jön Anna?", "c")]
    # The English list skips a question but keeps the numbers
    assert cb.pair_up(hu, [(1, "a"), (3, "c")]) == \
        [("Mit eszik Kata?", "a"), ("Hol lakik Bence?", ""), ("Mikor jön Anna?", "c")]
    # ... or numbers the rest anew: names say which is which
    assert cb.pair_up(hu, [(1, "What does Kata eat?"), (2, "When does Anna come?")]) == \
        [("Mit eszik Kata?", "What does Kata eat?"), ("Hol lakik Bence?", ""),
         ("Mikor jön Anna?", "When does Anna come?")]


def test_numbered_list_with_a_comma_typo():
    rows = lines("1. Első kérdés?", "2. Második", "kérdés?", None, "3, Harmadik kérdés?")
    assert cb.numbered(rows) == [(1, "Első kérdés?"), (2, "Második kérdés?"),
                                 (3, "Harmadik kérdés?")]


def test_workbook_questions_and_summaries():
    secs = cb.sections_of(lines(
        ("h", "4.1.2 Második rész - Chapter 2: comprehension check"),
        ("b", "1. Mit vesz Kata?"), ("b", "2. Hova megy?"), ("b", "3. Kivel?"),
        ("b", "Comprehension Questions in English"),
        "1. What does Kata buy?", "3. With whom?",
        ("b", "Válaszok - Answer Key"), "1. Kenyeret.", "2. Haza.", "3. Bencével.",
        ("h", "4.1.3 Összefoglaló - Summary"), "Kata vásárol,", "aztán hazamegy."))
    questions = cb.workbook_questions(secs)
    assert [(q.hu, q.en, q.answer_hu) for q in questions[(4, 2)]] == [
        ("Mit vesz Kata?", "What does Kata buy?", "Kenyeret."),
        ("Hova megy?", "", "Haza."), ("Kivel?", "With whom?", "Bencével.")]
    assert cb.reading_summaries(secs) == {(4, 1): "Kata vásárol, aztán hazamegy."}


def test_verbs():
    secs = cb.sections_of(lines(
        ("h", "1 Important Hungarian Verb #1: Fut (valahova)"),
        "Meaning: to run, to flow", "(of water)", None,
        "Some explanation – not an entry.", None,
        "Kata fut.", ("i", "Kata runs-she."), "Kata is running.", None,
        ("h", "1.1 “Fut” and its prefixes:"),
        "elfut / kifut (valahonnan) – to run away / out", None,
        "Kata elfutott.", "Kata away-ran-she.", "Kata ran away.", None,
        "“átfut” – to run across", None,
        "lefut (valamiről)– to run down", None,
        "Bence átfut az úton.", ("i", "Bence runs across the road."),
        "Bence across-runs the road-on.", None,
        ("i", "Fut a víz."), ("i", "Runs the water."), "The water is running."))
    [text], words = cb.verbs(secs)
    assert (text.key, text.title, text.kind, text.order) == ("verbs/fut", "Fut (valahova)",
                                                             "examples", 1)
    assert [(s.hu, s.literal, s.en) for s in text.sentences] == [
        ("Kata fut.", "Kata runs-she.", "Kata is running."),
        ("Kata elfutott.", "Kata away-ran-she.", "Kata ran away."),       # all plain type
        ("Bence átfut az úton.", "Bence across-runs the road-on.",       # swapped in the book
         "Bence runs across the road."),
        ("Fut a víz.", "Runs the water.", "The water is running.")]      # all italic
    assert words == [("fut (valahova)", "to run, to flow (of water)"),
                     ("elfut / kifut (valahonnan)", "to run away / out"),
                     ("átfut", "to run across"), ("lefut (valamiről)", "to run down")]


# ---- the PDF layer and whole courses with PDFs ----------------------------------


VERBS_PDF = pdf([
    body([("B", 18, "1 Important Hungarian Verb #1: Fut (valahova)"), None,
          ("R", 11, "Meaning: to run"), None,
          ("R", 11, "Kata fut."), ("I", 11, "Kata runs-she."), ("R", 11, "Kata is running."),
          None, ("B", 16, "1.1 Fut and its prefixes:"), None,
          ("R", 11, "elfut – to run away"), None]),
    # a paragraph in two fonts, as the book sets the verb in bold
    body([[("R", 11, "Bence "), ("B", 11, "elfut"), ("R", 11, " gyorsan.")],
          [("I", 11, "Bence "), ("I", 11, "away-runs quickly.")],
          ("R", 11, "Bence runs away quickly.")]),
])


def test_pdf_runs_carry_font_size_and_position():
    reader = pdftext.open_pdf(VERBS_PDF)
    runs = pdftext.page_runs(reader, 0)
    heading = next(r for r in runs if r.text.startswith("1 Important"))
    assert (heading.font, heading.size, heading.x, heading.y) == ("Helvetica-Bold", 18.0,
                                                                  72.0, 760.0)
    assert heading.bold and not heading.italic
    literal = next(r for r in runs if r.text == "Kata runs-she.")
    assert literal.italic and literal.font == "Helvetica-Oblique"
    assert pdftext.outline(reader) == []


def test_verbs_pdf(tmp_path):
    src = tmp_path / "verbs.pdf"
    src.write_bytes(VERBS_PDF)
    course = cb.read(src, tmp_path / "work")
    assert course.name == cb.VERBS and course.decks == []
    [text] = course.texts
    assert [(s.hu, s.literal, s.en) for s in text.sentences] == [
        ("Kata fut.", "Kata runs-she.", "Kata is running."),
        ("Bence elfut gyorsan.", "Bence away-runs quickly.", "Bence runs away quickly.")]
    assert course.words == [("fut (valahova)", "to run"), ("elfut", "to run away")]


COURSE_MATERIAL = pdf([
    body([("B", 18, "1 Conversation 1"), ("B", 16, "1.1 Transcript"), None,
          ("R", 11, "ANNA: Not read from here."), None,
          ("B", 16, "1.2 Szövegértés"), None, ("R", 11, "1. Hol van Anna?"),
          None, ("B", 16, "1.3 Comprehension Questions"), None,
          ("R", 11, "1. Where is Anna?")]),
    body([("B", 16, "1.4 Dialogue, English and Literal Version (Side by"),
          ("B", 16, "side)"), None,
          ("R", 11, "Anna a kertben van."), ("I", 11, "Anna the garden-in is."),
          ("R", 11, "Anna is in the garden."), None,
          [("B", 11, "ANNA: "), ("R", 11, "Szia!")], [("I", 11, "ANNA: "), ("I", 11, "Hi!")],
          [("B", 11, "ANNA: "), ("R", 11, "Hello!")], None,
          ("B", 16, "1.5 Vocabulary List"), ("R", 11, "szia      hi")]),
    body([("B", 18, "2 Conversation 2"), ("B", 16, "2.4 Dialogue and Literal Version"),
          None, [("B", 11, "PAPA: "), ("R", 11, "Jó!")],
          [("I", 11, "PAPA: "), ("I", 11, "Good!")], [("B", 11, "PAPA: "), ("R", 11, "Good!")]]),
])


def audio_course_zip() -> bytes:
    def mp3(n, s):
        return f"{n:02d}{s} - Conversation {n:02d} - Speed.mp3"
    speeds = {mp3(1, "S"): b"slow 1", mp3(1, "M"): b"medium 1", mp3(1, "N"): b"normal 1",
              "__MACOSX/._" + mp3(1, "N"): b"resource fork", mp3(2, "N"): b"normal 2"}
    return zip_bytes({
        "20_Audio_Conversations_in_3_Speeds.zip": zip_bytes(speeds),
        "Audio_Course_Material.pdf": COURSE_MATERIAL,
        "BONUS_Vocabulary_Trainer_and_Anki_Flashcards.zip": zip_bytes(
            {"Conversations deck 1.1.apkg": b"PK deck"}),
    })


def test_audio_course_as_sold(tmp_path):
    src = tmp_path / "audio.zip"
    src.write_bytes(audio_course_zip())
    workdir = tmp_path / "work"
    course = cb.read(src, workdir)
    assert course.name == cb.AUDIO_COURSE
    assert [(t.key, t.title, t.kind, t.order) for t in course.texts] == [
        ("audio-course/01", "Conversation 1", "conversation", 1),
        ("audio-course/02", "Conversation 2", "conversation", 2)]
    first, second = course.texts
    assert [(s.speaker, s.hu, s.literal, s.en) for s in first.sentences] == [
        ("", "Anna a kertben van.", "Anna the garden-in is.", "Anna is in the garden."),
        ("Anna", "Szia!", "Hi!", "Hello!")]
    assert first.summary_hu == "Anna a kertben van."
    assert [(q.hu, q.en, q.answer_hu) for q in first.questions] == \
        [("Hol van Anna?", "Where is Anna?", "")]
    assert {k: v.read_bytes() for k, v in first.audio.items()} == \
        {"slow": b"slow 1", "medium": b"medium 1", "normal": b"normal 1"}
    assert {k: v.read_bytes() for k, v in second.audio.items()} == {"normal": b"normal 2"}
    assert second.summary_hu == ""                  # it starts with a speaker's turn
    assert [d.read_bytes() for d in course.decks] == [b"PK deck"]


# ---- what isn't a course, and what a course must not do ------------------------


def test_not_a_course(tmp_path):
    other = tmp_path / "other.zip"
    other.write_bytes(zip_bytes({"photo.jpg": b"jpeg"}))
    with pytest.raises(cb.CourseError, match="isn't one of the Catch Budapest courses"):
        cb.read(other, tmp_path / "work")
    with pytest.raises(cb.CourseError, match="doesn't exist"):
        cb.read(tmp_path / "missing.zip", tmp_path / "work")
    text = tmp_path / "notes.txt"
    text.write_text("hello")
    with pytest.raises(cb.CourseError, match="neither a folder nor a zip"):
        cb.read(text, tmp_path / "work")
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 nothing else")
    with pytest.raises(ValueError):
        cb.read(broken, tmp_path / "work")
    no_verbs = tmp_path / "other.pdf"
    no_verbs.write_bytes(pdf([body([("R", 11, "Just a letter.")])]))
    with pytest.raises(cb.CourseError, match="isn't the verbs book"):
        cb.read(no_verbs, tmp_path / "work")
    assert not any((tmp_path / "work").rglob("*.mp3"))


def tree(tmp_path, data: bytes, expand=lambda p: p.endswith(".zip")) -> archive.Tree:
    src = tmp_path / "src.zip"
    src.write_bytes(data)
    return archive.Tree(src, tmp_path / "work", expand)


def test_archive_names_and_escapes(tmp_path):
    data = cp852_zip({"Short Story 4.1 - Ő Álma.mp3": b"x"})
    raw = zip_bytes({"../../evil.mp3": b"x", "/abs.mp3": b"x", "ok/fine.mp3": b"x"})
    with tree(tmp_path, data) as t:
        assert [e.path for e in t.entries] == ["Short Story 4.1 - Ő Álma.mp3"]
    with tree(tmp_path, raw) as t:
        assert [e.path for e in t.entries] == ["ok/fine.mp3"]
        with pytest.raises(archive.ArchiveError, match="outside"):
            t.copy(t.entries[0], tmp_path / "elsewhere" / "x.mp3", 100,
                   inside=tmp_path / "work")
        with pytest.raises(archive.ArchiveError, match="outside"):
            t.copy(t.entries[0], tmp_path / "work" / ".." / "x.mp3", 100,
                   inside=tmp_path / "work")


def test_archive_limits(tmp_path, monkeypatch):
    bomb = zip_bytes({"big.mp3": b"\0" * (1 << 20)})        # deflates to about 1 KB
    with tree(tmp_path, bomb) as t:
        [big] = t.entries
        dest = tmp_path / "work" / "big.mp3"
        with pytest.raises(archive.ArchiveError, match="larger than"):
            t.copy(big, dest, 1 << 19, inside=tmp_path / "work")
        assert not dest.exists() and not list(dest.parent.glob(".part-*"))
        with pytest.raises(archive.ArchiveError, match="larger than"):
            t.read(big, 1 << 10)
    nested = b"leaf"
    for depth in range(archive.MAX_DEPTH + 1):
        nested = zip_bytes({f"level{depth}.zip": nested})
    with pytest.raises(archive.ArchiveError, match="nested"):
        tree(tmp_path, nested)
    monkeypatch.setattr(archive, "MAX_ENTRIES", 3)
    with pytest.raises(archive.ArchiveError, match="more than 3"):
        tree(tmp_path, zip_bytes({f"{i}.txt": b"x" for i in range(4)}))
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 1000)
    with tree(tmp_path, zip_bytes({"a.mp3": b"x" * 600, "b.mp3": b"y" * 600})) as t:
        t.read(t.entries[0], 1 << 20)
        with pytest.raises(archive.ArchiveError, match="unpacked"):
            t.read(t.entries[1], 1 << 20)
    assert not list((tmp_path / "work").glob(".unpack-*"))


def test_course_limits_surface_as_course_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(cb, "MAX_MP3", 4)
    src = tmp_path / "stories.zip"
    src.write_bytes(short_stories_zip(with_pdfs=False))
    with pytest.raises(cb.CourseError, match="larger than"):
        cb.read(src, tmp_path / "work")


def test_a_notes_formatting_is_kept_and_only_its_formatting():
    msg = ('<p><u>-ban</u><br />\nmeaning: <em>in; </em><em>flat</em> becomes <em>in the '
           'flat</em><br />\n<span style="x">inessive</span> &amp; <b onclick="x">back</b>'
           '</p>\n\n<p><u>-<em>a</em></u> <script>alert(1)</script> &lt;b&gt; <strong>open'
           '</p>')
    first, second = cb.gloss_items(msg)
    kind, note, rich = first
    assert kind == "suffix" and note.splitlines()[0] == "-ban" and "<" not in note
    assert rich == ("<u>-ban</u><br>meaning: <i>in; </i><i>flat</i> becomes <i>in the flat"
                    "</i><br>inessive &amp; <b>back</b>")
    # No tag but the marks, no attribute; the text escaped; a mark left open is closed.
    assert second[2] == "<u>-<i>a</i></u> alert(1) &lt;b&gt; <b>open</b>"
