# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the AI tells the learner about grammar is in plain words: "You need the allative
ending with rounded front harmony" told a beginner nothing."""
import json

from dateacher import db, explain
from dateacher.ai.plain import JARGON, PLAIN
from dateacher.grammar import generator
from dateacher.grammar import grader as ai_grader
from test_grammar import cloze


def test_every_prompt_the_learner_reads_asks_for_plain_words():
    for prompt in (generator.SYSTEM, ai_grader.SYSTEM, explain.SYSTEM):
        assert PLAIN in prompt
    assert "conjugation" not in explain.SYSTEM.replace(PLAIN, "")


def test_an_exercise_in_grammar_terms_is_written_again():
    p = cloze(explanation="You need the allative ending with rounded front harmony.")
    problems = generator.check(p, set())
    assert any("grammar term (allative)" in x for x in problems)
    assert not any("grammar term" in x for x in generator.check(cloze(), set()))


def test_the_terms_found():
    for text in ("the inessive -ban", "Rounded front vowels", "definite conjugation",
                 "a postposition", "the infinitive"):
        assert JARGON.search(text), text
    for text in ("-hoz/-hez/-höz: to someone", "Ödön's last vowel is ö, so -höz",
                 "the 'the' form: látom"):
        assert not JARGON.search(text), text


def test_old_exercises_in_grammar_terms_go_on_update(tmp_path):
    path = tmp_path / "old.db"
    old = db.connect(path)
    old.execute("INSERT INTO grammar_points(key, title, ord, prereqs, rule, examples, "
                "pitfalls, exercise_types, updated_at) VALUES('x', 'x', 1, '[]', 'x', '[]', "
                "'', '[]', 'x')")
    old.execute("INSERT INTO items(kind, ref_id, direction) VALUES('grammar', 1, '')")
    rows = [("ready", "", cloze(explanation="The allative ending: -höz.")),
            ("ready", "", cloze()),
            ("used", "", cloze(hint="rounded front harmony")),
            ("ready", "course:x", cloze(explanation="the inessive"))]
    for status, model, payload in rows:
        old.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                    "created_at) VALUES(1, 'cloze_suffix', ?, ?, ?, 'x')",
                    (json.dumps(payload), status, model))
    old.execute(f"PRAGMA user_version={db.MIGRATIONS.index(db._exercises_in_plain_words)}")
    old.close()
    conn = db.connect(path)
    got = [r[0] for r in conn.execute("SELECT status FROM exercises ORDER BY id")]
    # Unused and in jargon: gone. Plain, already used, or a course's own: kept.
    assert got == ["rejected", "ready", "used", "ready"]
