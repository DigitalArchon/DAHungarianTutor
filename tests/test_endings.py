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


def test_nothing_to_say_when_the_ending_isnt_the_mistake():
    assert endings.feedback("kertben", "kertben") == ""
    assert endings.feedback("ház", "házban") == ""                # no ending typed
    assert endings.feedback("kutyában", "házban") == ""           # another word
    assert endings.feedback("házben", "házban") == ""             # the same 'in', other vowel


def test_a_miss_in_a_lesson_says_it(conn, tmp_path):
    seed(conn, tmp_path)
    add_ready(conn, "vowel_harmony")                              # Az orvos a ___ (kórház)
    c = selector.next_item(conn, NOW, mix())
    lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id)
    lesson.shown_at = NOW
    done = lessons.record(conn, lesson, "ba", srs.make_scheduler(fuzz=False), NOW)
    assert done.result == "wrong"
    assert lesson.explanation.startswith("Kórházba means 'into'")
