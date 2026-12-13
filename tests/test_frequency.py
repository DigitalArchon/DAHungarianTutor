# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The order new words come in: how common they are, guided by a course's lessons."""
from conftest import easy, fsi, magyarok
from dateacher import db, frequency
from dateacher.anki import importer
from dateacher.grammar import morph
from test_grammar import needs_hunspell


class NoMedia:
    def media_bytes(self, name):
        return None


def test_lesson_numbers_in_deck_names():
    assert frequency.lesson_of("MagyarOK+::MagyarOK A2+::MagyarOK A2+: 7. Lecke") == (
        "MagyarOK+", 2, 7)
    assert frequency.lesson_of("My course::Lesson 12") == ("My course", 0, 12)
    assert frequency.lesson_of("Hungarian FSI I Vocab and Basic Sentences") is None
    assert frequency.lesson_of("Smart Hungarian Audio Course::Conversation 01") is None


def test_the_tables_are_there_and_ranked():
    ranks = frequency.ranks()
    assert ranks["a"] == 1 and ranks["van"] < ranks["ház"] < ranks["kórház"] < ranks["útlevél"]
    assert ranks["kávé"] < ranks["köztársaság"]      # everyday sentences count, not just print
    assert frequency.form_ranks()["vagyok"] > ranks["van"]
    steps = [s["hu"] for s in frequency.first_steps()]
    assert steps[0] == "Szia!" and "Egy kávét kérek." in steps[:5] and len(steps) > 80


@needs_hunspell
def test_every_form_counts_for_its_word_but_a_form_card_is_its_own():
    h = morph.checker()
    assert frequency.word_rank(h, "mentünk") == frequency.word_rank(h, "megy")
    assert frequency.word_rank(h, "vagyok", as_card=True) > frequency.word_rank(h, "van")
    # A compound is a word of its own, and so is a prefixed verb.
    assert {w for w, _ in frequency.readings(h, "tizenegy")} == {"tizenegy"}
    assert frequency.word_rank(h, "tizenegy", as_card=True) > frequency.word_rank(h, "egy")
    assert {w for w, _ in frequency.readings(h, "kivan")} == {"kivan"}
    assert {w for w, _ in frequency.readings(h, "Budapesten")} == {"budapest"}
    rank, phrase = frequency.entry_rank(h, "Jó napot kívánok!")
    assert phrase and rank == max(frequency.word_rank(h, w) for w in ("jó", "nap", "kíván"))
    assert frequency.entry_rank(h, "hoz (valamit)") == (
        frequency.word_rank(h, "hoz", as_card=True), False)


def _intro(conn):
    return [r[0] for r in conn.execute("SELECT hu FROM vocab ORDER BY intro_order")]


@needs_hunspell
def test_first_steps_then_common_words_and_a_phrase_after_its_words(conn, tmp_path):
    notes = [easy(1, "útlevél", "passport"), easy(2, "macska", "cat"), easy(3, "és", "and"),
             easy(4, "Boldog új évet kívánok!", "Happy New Year!"), easy(5, "kíván", "to wish"),
             easy(6, "Jó napot kívánok!", "Good day!"), easy(7, "Köszönöm.", "Thank you.")]
    importer.import_notes(conn, notes, NoMedia(), tmp_path)
    assert frequency.needs_reorder(conn)
    assert frequency.reorder(conn) == 7 and not frequency.needs_reorder(conn)
    order = _intro(conn)
    assert order[:2] == ["Köszönöm.", "Jó napot kívánok!"]      # first steps, in their order
    assert order.index("és") < order.index("macska") < order.index("útlevél")
    assert order.index("kíván") < order.index("Boldog új évet kívánok!")
    importer.import_notes(conn, [easy(9, "kutya", "dog")], NoMedia(), tmp_path)
    assert frequency.needs_reorder(conn)                 # a new word: in order again


def _plain_words(lo: int, n: int) -> list[str]:
    """n common single words from rank lo on: nouns and adjectives, no names."""
    out = []
    table = sorted(frequency.ranks().items(), key=lambda kv: kv[1])
    steps = {x["hu"].lower().strip("!?.") for x in frequency.first_steps()}
    for word, rank in table:
        if rank >= lo and word.isalpha() and word not in steps and len(word) > 3:
            out.append(word)
        if len(out) == n:
            return out
    return out


@needs_hunspell
def test_a_course_with_numbered_lessons_guides_the_order(conn, tmp_path):
    lesson = "MagyarOK+::MagyarOK A1+::MagyarOK A1+: {}. Lecke"
    first = _plain_words(1500, 34) + ["útlevél"]           # útlevél: rare, lesson 1
    second = _plain_words(2500, 35)
    notes = [magyarok(100 + i, w, "", w, deck=lesson.format(1)) for i, w in enumerate(first)]
    notes += [magyarok(300 + i, w, "", w, deck=lesson.format(2)) for i, w in enumerate(second)]
    notes += [fsi(50, "és", "and"), fsi(51, "zongora", "piano")]  # not in the course
    importer.import_notes(conn, notes, NoMedia(), tmp_path)
    frequency.reorder(conn)
    order = _intro(conn)
    # The lessons' own order holds, a rare word included...
    assert max(order.index(w) for w in first) < min(order.index(w) for w in second)
    assert [w for w in order if w in first] == first
    # ...and other words go by level, then where the course's words as common are.
    assert order.index("és") < order.index(first[0])
    assert order.index("zongora") > order.index(second[-1])
    assert db.get_state(conn, "word_order").startswith(frequency.VERSION)


@needs_hunspell
def test_a_short_first_lesson_doesnt_guide(conn, tmp_path):
    lesson = "MagyarOK+::MagyarOK A1+::MagyarOK A1+: {}. Lecke"
    intro = ["teniszütő", "űrhajós", "váza"]                 # an alphabet lesson's words
    main = _plain_words(1500, 35)
    notes = [magyarok(100 + i, w, "", w, deck=lesson.format(1)) for i, w in enumerate(intro)]
    notes += [magyarok(300 + i, w, "", w, deck=lesson.format(2)) for i, w in enumerate(main)]
    importer.import_notes(conn, notes, NoMedia(), tmp_path)
    frequency.reorder(conn)
    order = _intro(conn)
    assert order.index("teniszütő") > order.index(main[-1])   # not first: by its rarity


@needs_hunspell
def test_a_phrasebooks_short_first_chapter_still_comes_first(conn, tmp_path):
    """MagyarOK 1's useful expressions: the first chapter's few classroom phrases come
    first, in its order, however rare their words; the deck itself isn't needed."""
    from conftest import note
    lesson = "MagyarOK 1 hasznos kifejezések::MagyarOK A1+: {}. Lecke"

    def phrase(nid, hu, chapter):
        return note(nid, "Basic", lesson.format(chapter), {"Hungarian": hu, "English": hu})

    first = ["Fogalmam sincs.", "Külföldi vagyok.", "Nem beszélek magyarul."]
    second = [f"A {w} itt van." for w in _plain_words(1500, 35)]
    notes = [phrase(100 + i, p, 1) for i, p in enumerate(first)]
    notes += [phrase(300 + i, p, 2) for i, p in enumerate(second)]
    importer.import_notes(conn, notes, NoMedia(), tmp_path)
    frequency.reorder(conn)
    order = _intro(conn)
    assert max(order.index(p) for p in first) < min(order.index(p) for p in second)


def test_a_phrase_of_words_met_comes_right_after_the_last_of_them():
    E = frequency.Entry

    def entries(lesson_after=("ez",)):
        return [E("ez", rank=20), E("mi", rank=5), E("ház", rank=300),
                E("Mi ez?", rank=400, phrase=True, after=("mi", "ez")),
                E("Szia!", step=0), E("Hány?", rank=9, phrase=True, step=1, after=("mi",)),
                E("A kertben vagyok.", rank=50, phrase=True, lesson=(0, 1),
                  after=lesson_after)]

    keys = [e.key for e in frequency.arrange(entries())]
    assert keys.index("Mi ez?") == keys.index("ez") + 1  # not after rarer ház
    assert keys[:2] == ["Szia!", "Hány?"]                # first steps keep their places
    # A lesson's phrase keeps its lesson's place, whatever its words.
    unmoved = [e.key for e in frequency.arrange(entries(lesson_after=()))]
    assert keys.index("A kertben vagyok.") == unmoved.index("A kertben vagyok.")


def test_a_numbered_course_guides_the_shared_card(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(frequency, "MIN_LESSON", 1)
    importer.import_notes(conn, [easy(1, "ház", "house", deck="DATeacher")], NoMedia(), tmp_path,
                          builtin=True)
    importer.import_notes(conn, [magyarok(2, "ház", "~ak", "house")], NoMedia(), tmp_path)
    card, = conn.execute("SELECT id FROM study_vocab")
    assert frequency._guide(conn) == {card["id"]: (0, 1)}


def test_everyday_words_a_beginner_needs_are_a1():
    """Rarely printed, so levelled late by how often they are, but needed early (jobs,
    people, the town): the shipped table has them as A1, as the build tool says."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import build_word_levels
    levels = frequency.levels()
    assert all(levels.get(w) == 0 for w in build_word_levels.EVERYDAY)
    assert {"pályaudvar", "fodrász", "tegnapelőtt", "esernyő"} <= set(build_word_levels.EVERYDAY)


def test_a_phrase_that_bends_a_first_step_word_stays_out_of_the_first_steps():
    """három hete (three weeks ago) came between seven and eight, for hét: a phrase goes
    right after its words, and hete is hét. Among the first steps only a phrase of
    words as their cards have them goes in (Köszönöm, igen.)."""
    E = frequency.Entry

    def entries(bent):
        return [E("három", step=0), E("hét", step=1), E("nyolc", step=2), E("ház", rank=300),
                E("három hete", rank=900, phrase=True, after=("három", "hét"), bent=bent)]

    assert [e.key for e in frequency.arrange(entries(False))] == [
        "három", "hét", "három hete", "nyolc", "ház"]
    assert [e.key for e in frequency.arrange(entries(True))] == [
        "három", "hét", "nyolc", "ház", "három hete"]
    # After a word that isn't a first step, a bent form still follows its words.
    later = [E("kert", rank=200), E("nagy", rank=100),
             E("nagy kertek", rank=900, phrase=True, after=("nagy", "kert"), bent=True),
             E("ház", rank=300)]
    assert [e.key for e in frequency.arrange(later)] == ["nagy", "kert", "nagy kertek", "ház"]
