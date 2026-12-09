# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The phrasebook add-on (MagyarOK 1's useful expressions): its table read from the
pages' text, its rows made cards with DATeacher's fixes (which hold none of the book's
text), and the cards coming with their chapter's words."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from dateacher import addons, frequency
from dateacher.anki import importer
from dateacher.courses import phrasebook as pb

E = 72          # the English column
N = 156         # the chapter number


def test_read_enforces_the_phrasebooks_size_limit(tmp_path, monkeypatch):
    path = tmp_path / "phrases.pdf"
    path.write_bytes(b"sample")
    monkeypatch.setattr(pb, "MAX_PDF", 4)
    with pytest.raises(pb.PhrasebookError, match="larger than the phrasebook"):
        pb.read(path)


def line(hu="", en="", num="", indent=0):
    out = " " * indent + hu
    if en:
        out = out.ljust(E) + en
    if num:
        out = out.ljust(N) + num
    return out


PAGE_1 = "\n".join([
    " " * 100 + "MagyarOK 1.: hasznos kifejezések",
    line("1. FEJEZET:", "CHAPTER 1:"),
    line("BEVEZETŐ: HANGOK", "INTRODUCTION: SOUNDS"),
    line("TÉMÁK", "TOPICS"),
    line("Kiejtés", "Pronunciation", "1"),
    line("KIFEJEZÉSEK", "EXPRESSIONS"),
    line("Zörög.", "It rattles.", "1"),
    line("Milyen üstöt festesz? (Ön) milyet fest?", "What kind of cauldron are you painting?", "1"),
    line("A robotom sárga /"),
    line("lila.", "My robot is yellow / purple.", "1"),
    line("Repedt a kürtöm.", "My horn is cracked. (= It", "1"),
    " Szita Szilvia és Pelcz Katalin  1",
])
PAGE_2 = "\n".join([
    line("", "needs mending.)"),
    line("Lobog a zászló.", "The flag is fluttering."),
    line("", "", "2"),
    line("Ha elszáll a lufi,", "If the balloon floats away,", "2"),
    line("emlékezetből lerajzolom a mintáját.", "I draw its pattern from memory.",
         "2", indent=3),
    line("integetek neki.", "I wave to it.", "2", indent=3),
    line("Próbálok / Tanulok…", "I try / I learn …", "2"),
    line("...zsonglőrködni.", "… to juggle.", "2", indent=2),
])


class NoMedia:
    def media_bytes(self, name):
        return None


@pytest.fixture
def rows():
    return pb.rows_from_pages([PAGE_1, PAGE_2])


def test_the_table_is_read_row_by_row(rows):
    got = [(r.chapter, r.hu, r.en) for r in rows]
    assert got == [
        (1, "Zörög.", "It rattles."),
        (1, "Milyen üstöt festesz? (Ön) milyet fest?", "What kind of cauldron are you painting?"),
        (1, "A robotom sárga / lila.",
         "My robot is yellow / purple."),
        (1, "Repedt a kürtöm.", "My horn is cracked. (= It needs mending.)"),
        (2, "Lobog a zászló.", "The flag is fluttering."),
        (2, "Ha elszáll a lufi, emlékezetből lerajzolom a mintáját.",
         "If the balloon floats away, I draw its pattern from memory."),
        (2, "Ha elszáll a lufi, integetek neki.",
         "If the balloon floats away, I wave to it."),
        (2, "Próbálok / Tanulok zsonglőrködni.", "I try / I learn to juggle."),
    ]
    assert [r.n for r in rows] == list(range(len(rows)))


def test_a_cards_hungarian_is_its_rows_words():
    hu = "Milyen üstöt festesz? (Ön) milyet fest?"
    assert pb.tokens(hu) == ["Milyen", "üstöt", "festesz?", "(Ön)", "milyet", "fest?"]
    assert pb.words_of(hu, [3, 4, 5]) == "Ön milyet fest?"
    assert pb.words_of("(Most) tarka zászló lobog.", [1, 2, 3]) == "Tarka zászló lobog."
    assert pb.words_of("Hol szövöd/szövi ezt?", [0, 3, 4]) == "Hol szövi ezt?"
    assert pb.tokens("Persze.(= Természetesen.)")[0] == "Persze."
    assert pb.words_of(hu, [9]) == ""                  # not this printing's words


def fixes_for(rows):
    by_hu = {r.hu: r.key for r in rows}
    return {
        by_hu["Milyen üstöt festesz? (Ön) milyet fest?"]: {"cards": [
            {"forms": [[0, 1, 2]], "hint": "(informal)", "note": "Te form."},
            {"forms": [[3, 4, 5], [4, 5]], "hint": "(formal)", "note": "Ön form."}]},
        by_hu["Zörög."]: {"cards": [
            {"forms": [[0]], "note": "A rattling sound."}]},
        by_hu["Lobog a zászló."]: {"drop": True},
    }


def test_cards_from_the_fixes(rows):
    cards = {c["hu"]: c for c in pb.cards(rows, fixes_for(rows))}
    assert cards["Milyen üstöt festesz?"]["en"] == (
        "What kind of cauldron are you painting? (informal)")
    assert cards["Ön milyet fest?"]["en"] == "What kind of cauldron are you painting? (formal)"
    assert cards["Ön milyet fest?"]["variants"] == ["Milyet fest?"]
    assert "Lobog a zászló." not in cards                 # dropped
    assert cards["Repedt a kürtöm."]["note"] == ""               # no fix: as the book has it
    # A row made two cards: its English (for both) is no answer of either.
    assert cards["Milyen üstöt festesz?"]["pd_en"] == ""


def test_the_cards_come_in_with_their_fixes(conn, rows, tmp_path):
    fixed = fixes_for(rows)
    # As the app imports it: the fixes come with the notes, for the phrasebook's own deck.
    importer.import_notes(conn, pb.notes(rows, fixed), None, tmp_path / "m", builtin=True,
                          fixes=pb.corrections(rows, fixed))
    words = {r["hu"]: r for r in conn.execute("SELECT * FROM vocab")}
    assert {r["deck"] for r in words.values()} == {pb.DECK}
    formal = words["Ön milyet fest?"]
    assert formal["en"] == "What kind of cauldron are you painting? (formal)"
    assert formal["note"] == "Ön form."
    assert "Milyet fest?" in json.loads(formal["hu_variants"])
    assert words["Milyen üstöt festesz?"]["en"] == (
        "What kind of cauldron are you painting? (informal)")
    assert words["Zörög."]["note"].startswith("A rattling")
    decks = {d for (d,) in conn.execute("SELECT deck FROM vocab_sources")}
    assert decks == {f"{pb.DECK}::MagyarOK A1+: {n}. Lecke" for n in (1, 2)}


def test_its_chapters_are_magyaroks_lessons(conn, rows, tmp_path):
    from conftest import magyarok
    notes = [magyarok(n, f"szó{n}", "", f"word {n}", deck=f"MagyarOK+::MagyarOK A1+::"
                      f"MagyarOK A1+: {1 + n % 2}. Lecke") for n in range(1, 81)]
    importer.import_notes(conn, notes, NoMedia(), tmp_path / "m")
    importer.import_notes(conn, pb.notes(rows, {}), NoMedia(), tmp_path / "m", builtin=True)
    guide = frequency._guide(conn)
    phrase = conn.execute("SELECT v.id FROM vocab v JOIN vocab_sources s ON s.vocab_id=v.id "
                          "WHERE s.deck LIKE ? LIMIT 1", (pb.DECK + "%",)).fetchone()[0]
    assert phrase in guide                       # placed among MagyarOK's lessons
    assert addons.lesson_courses() == {pb.DECK: "MagyarOK+"}


def test_the_catalogue_knows_it():
    addon = addons.for_phrasebook(pb.NAME)
    assert addon.kind == "phrases" and addon.has_deck(pb.DECK) and addon.price == "paid"
    assert addon.url == "https://mnyi.eu/en"


def test_the_shipped_fixes_hold_no_text_of_the_book():
    lines = Path(pb.__file__).parent.parent.joinpath(
        "resources", "phrasebook_fixes.jsonl").read_text("utf-8").splitlines()
    head, rows = json.loads(lines[0]), [json.loads(x) for x in lines[1:]]
    assert head["phrasebook"] == pb.NAME
    assert rows and len({r["row"] for r in rows}) == len(rows)
    for r in rows:
        assert re.fullmatch(r"[0-9a-f]{16}", r["row"])
        assert set(r) <= {"row", "cards", "drop", "reverse"}
        for c in r.get("cards", []):
            assert set(c) <= {"forms", "en", "en_parts", "en_check", "hint", "note", "hu"}
            # An English that shares the book's words holds only their places, and
            # short pieces of DATeacher's own between them.
            assert ("en_parts" in c) == ("en_check" in c) and not ("en" in c and "en_parts" in c)
            for part in c.get("en_parts", []):
                assert isinstance(part, (int, str)) or (
                    isinstance(part, list) and len(part) == 2 and all(isinstance(i, int)
                                                                      for i in part))
            # A spelling of DATeacher's own (Nyitvatartás for the book's two words):
            # a word or two, never a sentence of the book.
            assert len(c.get("hu", "").split()) <= 2
            assert c["forms"] and all(f and all(isinstance(i, int) for i in f)
                                      for f in c["forms"])


BOOK = Path(__file__).resolve().parents[1] / "reference" / "Hun" / "MOK1_useful_expressions.pdf"


@pytest.mark.skipif(not BOOK.exists(), reason="the book isn't on this computer")
def test_the_real_book():
    assert pb.identify(BOOK) == pb.NAME
    rows = pb.read(BOOK)
    assert len(rows) > 300 and all(r.en for r in rows)
    fixed = pb.fixes()
    assert sum(1 for r in rows if r.key in fixed) == len(rows)          # a fix for each
    # No two cards show the same English (a row the book has twice is one card).
    by_en: dict[str, set[str]] = {}
    for c in pb.cards(rows):
        by_en.setdefault(c["en"], set()).add(c["hu"])
    assert [hu for hu in by_en.values() if len(hu) > 1] == []
    # Every English kept as the book's words' places is made again from this copy.
    for r in rows:
        for c in fixed.get(r.key, {}).get("cards", []):
            if "en_parts" in c:
                made = pb.english_from(c["en_parts"], r.en)
                assert pb.english_check(made) == c["en_check"], r.n


@pytest.mark.skipif(not BOOK.exists(), reason="the book isn't on this computer")
def test_nothing_shipped_repeats_four_words_of_the_book():
    """The project's rule: no run of four words or more from a commercial course, in the
    shipped fixes or in the hand-reviewed rows the exporter reads."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import build_phrasebook_fixes as builder
    rows = pb.read(BOOK)
    book = [t for r in rows for t in (r.hu, r.en) if t]
    shipped = list(pb.fixes().values())
    reviewed = [json.loads(x) for x in builder.REVIEWED.read_text("utf-8").splitlines()]
    copied = [(f["row"], field) for f in shipped + reviewed for c in f.get("cards", [])
              for field in builder.book_text_in(c, book)]
    assert copied == []
    # Nor the examples in the source that works with the book: the tool, these tests.
    here = Path(__file__).resolve()
    for source in (Path(builder.__file__), here, here.with_name("test_buildtools.py")):
        lines = source.read_text("utf-8").splitlines()
        assert [n for n, line in enumerate(lines, 1) if builder._copies(line, book)] == [], \
            source.name


def test_an_english_of_the_books_words_is_made_from_the_learners_copy():
    """Invented row: the card's English keeps the book's words as their places, and
    DATeacher's own words between them; the learner's copy gives the rest back."""
    book = "The owl sleeps on the high/low branch."
    mine = "The owl sleeps on the high branch."
    parts = pb.english_parts(mine, book)
    assert parts == [[0, 4], "high", 6]
    assert pb.english_from(parts, book) == mine
    row = pb.Row(0, 1, "A bagoly a bal ágon alszik.", book)
    card = {"forms": [[0, 1, 2, 3, 4, 5]], "en_parts": parts,
            "en_check": pb.english_check(mine)}
    made = pb.cards([row], {row.key: {"row": row.key, "cards": [card]}})
    assert made[0]["en"] == mine and made[0]["pd_en"] == book
    # Another printing, whose row has other words there: the card keeps the book's.
    other = pb.Row(0, 1, row.hu, "The owl is asleep on a branch.")
    assert pb.cards([other], {row.key: {"row": row.key, "cards": [card]}})[0]["en"] == other.en
    short = pb.Row(0, 1, row.hu, "Owl.")
    assert pb.english_from(parts, short.en) == ""
    assert pb.cards([short], {row.key: {"row": row.key, "cards": [card]}})[0]["en"] == "Owl."


def test_a_cards_words_read_as_a_sentence_of_their_own():
    """Made from part of a row: no full stop in the middle where the card skips on, the
    row's closing mark where the card stops early, and a number keeps its ending."""
    assert pb.words_of("Ott ül. Itt áll. Ott ül a robot.", [0, 1, 6, 7]) == "Ott ül a robot."
    assert pb.words_of("Ott ül. Itt áll. Ott ül a robot.", [0, 1]) == "Ott ül."
    assert pb.words_of("Melyik üstöt fested / festi?", [0, 1, 2]) == (
        "Melyik üstöt fested?")
    assert pb.words_of("Melyik üstöt fested / festi?", [0, 1, 4]) == "Melyik üstöt festi?"
    assert pb.words_of("Merre zörög a kék 38 -as villamos?", list(range(7))) == (
        "Merre zörög a kék 38-as villamos?")
    assert pb.words_of("Igen. Köszönöm.", [0, 1]) == "Igen. Köszönöm."   # side by side: kept


def test_a_card_can_spell_its_words_its_own_way():
    rows = [pb.Row(0, 1, "Nyitva tartás", "Opening hours")]
    key = rows[0].key
    fixed = {key: {"row": key, "cards": [{"forms": [[0, 1]], "hu": "Nyitvatartás"}]}}
    (card,) = pb.cards(rows, fixed)
    assert card["hu"] == "Nyitvatartás" and card["variants"] == []


def test_rescan_upgrades_old_phrases_and_keeps_study_history(tmp_path, monkeypatch):
    from dateacher import __main__ as cli
    from dateacher import db, lessons, paths, srs

    folder = tmp_path / "books"
    folder.mkdir()
    pdf = folder / "expressions.pdf"
    pdf.write_bytes(b"test edition")
    row = pb.Row(0, 1, "Lassan / gyorsan gurul.", "It rolls slowly or quickly.")
    monkeypatch.setattr(pb, "identify", lambda _: pb.NAME)
    monkeypatch.setattr(pb, "read", lambda _: [row])
    reviewed = {"reverse": True, "cards": [{"forms": [[0, 3]], "en": "It rolls slowly."},
                                          {"forms": [[2, 3]], "en": "It rolls quickly."}]}
    monkeypatch.setattr(pb, "fixes", lambda: {row.key: reviewed})
    old = {row.key: {"cards": [{"forms": [[0, 3], [2, 3]]}]}}
    with closing(db.connect()) as conn:
        importer.import_notes(conn, pb.notes([row], old), NoMedia(), paths.media_dir(),
                              builtin=True, fixes=pb.corrections([row], old))
        stat = pdf.stat()
        db.set_state(conn, "addons_files", json.dumps({
            str(pdf): {"mok1phrases": {"stamp": [stat.st_size, stat.st_mtime_ns]}}}))
        item = conn.execute("SELECT id FROM items WHERE direction='hu_en'").fetchone()[0]
        lesson = lessons.build(conn, item)
        lesson.shown_at = db.now()
        lessons.record(conn, lesson, lesson.accepted[0], srs.make_scheduler(fuzz=False))
        history = tuple(conn.execute("SELECT ref_id, fsrs_state, due_at FROM items WHERE id=?",
                                     (item,)).fetchone())
    messages = []
    monkeypatch.setattr(cli, "_emit", messages.append)
    args = ["import-folder", str(folder), "--no-pictures"]
    assert cli.main(args) == 0
    assert messages[-1] == {"done": True, "imported": 1}
    assert any("update_note" in m.get("imported", {}) for m in messages if "done" not in m)
    with closing(db.connect()) as conn:
        assert tuple(conn.execute("SELECT ref_id, fsrs_state, due_at FROM items WHERE id=?",
                                  (item,)).fetchone()) == history
        assert conn.execute("SELECT count(*) FROM reviews WHERE item_id=?", (item,)).fetchone()[0]
        prompts = [lessons.build(conn, i) for (i,) in conn.execute(
            "SELECT id FROM items WHERE direction='en_hu'")]
        assert len(prompts) == 2
        for lesson in prompts:
            slow = lesson.prompt == "It rolls slowly."
            assert lesson.prompt in {"It rolls slowly.", "It rolls quickly."}
            assert lessons.grade_answer(lesson, "Lassan gurul.").result == (
                "correct" if slow else "wrong")
            assert lessons.grade_answer(lesson, "Gyorsan gurul.").result == (
                "wrong" if slow else "correct")
    backup, = paths.backups_dir().glob("dateacher-*.db")
    with closing(sqlite3.connect(backup)) as saved:
        assert saved.execute("SELECT count(*) FROM vocab").fetchone()[0] == 1
    assert cli.main(args) == 0
    assert messages[-1] == {"done": True, "imported": 0}
    messages.clear()
    assert cli.main([*args, "--force"]) == 0
    assert not any("update_note" in m.get("imported", {}) for m in messages if "done" not in m)


@pytest.mark.skipif(not BOOK.exists(), reason="the book isn't on this computer")
def test_each_split_meaning_has_its_own_prompt_in_both_directions(conn, tmp_path):
    from dateacher import lessons
    rows = [r for r in pb.read(BOOK) if r.key in {
        "8dbf8ad5debaeb24", "7bbc06ab88688d86", "759716cbd3062782"}]
    importer.import_notes(conn, pb.notes(rows), NoMedia(), tmp_path, builtin=True,
                          fixes=pb.corrections(rows))
    prompts = [lessons.build(conn, i) for (i,) in conn.execute("SELECT id FROM items")]
    for direction in ("hu_en", "en_hu"):
        cards = [c for c in prompts if c.mode == direction]
        assert len(cards) == len({c.prompt for c in cards}) == 7
        for card in cards:
            for other in cards:
                answer = other.hu if direction == "en_hu" else other.en
                assert lessons.grade_answer(card, answer).result == (
                    "correct" if card is other else "wrong")
