# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A mistaken ending is told what it means (offline): házba is 'into', not 'in'."""
from datetime import UTC, datetime

from dateacher import endings, lessons, selector, srs
from test_grammar import add_ready, mix, seed

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def test_what_the_ending_typed_says():
    assert endings.feedback("házba", "házban") == (
        "Házba means 'into' (-ba/-be); for 'in', it's házban (-ban/-ben).")
    assert "for 'in', it's iskolában" in endings.feedback("iskolába", "iskolában")
    assert "'onto'" in endings.feedback("A könyv az asztalra van.", "A könyv az asztalon van.")
    assert "'to (someone, something)'" in endings.feedback("Péterhez", "Péternél")


def test_a_word_typed_right_is_never_corrected():
    """Házról házra járunk ma, with one word too many, was told "Házról means 'off,
    about' ... for 'onto', it's házra": both words were right, and each was compared
    with the other."""
    assert endings.feedback("Házról házra járunk ma.", "Házról házra járunk.") == ""
    assert endings.mismatch("Házról házra járunk ma.", "Házról házra járunk.") is None
    assert endings.feedback("Házra házról járunk.", "Házról házra járunk.") == ""   # the order
    # A wrong ending is still found among words typed right, and beside an extra word.
    assert endings.mismatch("Ma házról házban járunk.", "Házról házra járunk.") == (
        "házban", "házra")
    assert endings.mismatch("A házba megyek a házból.", "A házban megyek a házból.") == (
        "házba", "házban")


def test_a_towns_endings_say_in_to_and_from():
    """Budapestre for Budapesten was told it "means 'onto' ... for 'on'". Budapest takes
    the on endings, as the lesson teaches, and there they say to and in."""
    assert endings.feedback("Budapestre", "Budapesten") == (
        "Budapestre means 'to Budapest' (-ra/-re); for 'in Budapest', it's Budapesten "
        "(-on/-en/-ön/-n).")
    assert endings.feedback("Magyarországon", "Magyarországról") == (
        "Magyarországon means 'in Hungary' (-on/-en/-ön/-n); for 'from or about Hungary', it's "
        "Magyarországról (-ról/-ről).")
    assert "for 'in Nyíregyháza', it's Nyíregyházán" in endings.feedback(
        "Nyíregyházában", "Nyíregyházán")
    # A town that takes -ban/-ben, and a thing, keep the endings' own meanings.
    assert "means 'onto'" in endings.feedback("Londonra", "Londonban")
    assert "means 'onto'" in endings.feedback("asztalra", "asztalon")


def test_nothing_to_say_when_the_ending_isnt_the_mistake():
    assert endings.feedback("kertben", "kertben") == ""
    assert endings.feedback("ház", "házban") == ""                # no ending typed
    assert endings.feedback("kutyában", "házban") == ""           # another word
    assert endings.feedback("házben", "házban") == ""             # the same 'in', other vowel


def test_from_and_about_depend_on_what_the_sentence_says():
    assert "for 'about Budapest'" in endings.feedback(
        "Budapestre beszélünk.", "Budapestről beszélünk.")
    assert "for 'from Hungary'" in endings.feedback(
        "Jövök Magyarországra.", "Jövök Magyarországról.")
    assert "means 'from or about Budapest'" in endings.feedback("Budapestről", "Budapesten")
    assert "for 'from or about Budapest'" in endings.feedback(
        "Budapesten jövök, és útközben beszélünk.", "Budapestről jövök, és útközben beszélünk.")


def test_a_gap_keeps_the_sentence_when_explaining_a_place():
    gap = lessons.Lesson(1, None, "grammar", "___ beszélünk.", "", "", ["Budapestről"],
                         False, "Budapestről beszélünk.", "", "", base_form="Budapest")
    assert "for 'about Budapest'" in lessons.ending_note(gap, "re")


def test_a_miss_in_a_lesson_says_it(conn, tmp_path):
    seed(conn, tmp_path)
    add_ready(conn, "vowel_harmony")                              # Az orvos a ___ (kórház)
    c = selector.next_item(conn, NOW, mix())
    lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id)
    lesson.shown_at = NOW
    done = lessons.record(conn, lesson, "ba", srs.make_scheduler(fuzz=False), NOW)
    assert done.result == "wrong"
    assert lesson.explanation.startswith("Kórházba means 'into'")
