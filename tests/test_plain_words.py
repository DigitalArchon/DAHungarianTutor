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


def _tool():
    import sys
    from pathlib import Path
    tools = str(Path(__file__).resolve().parents[1] / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import plain_words
    return plain_words


def test_no_shipped_card_uses_a_grammar_term():
    """144 cards did, in 225 places: "to eat (infinitive)", "őt (accusative)", "the
    imperative of lenni". The grammar lessons say the -ni form, the object form, a
    command; so do the cards now (tools/plain_words.py, which the builders apply)."""
    pw = _tool()
    for kind, (name, _rewrite, has_head) in pw.FILES.items():
        lines = [json.loads(x) for x in (pw.RESOURCES / name).read_text("utf-8").splitlines()
                 if x.strip()]
        rows = lines[1:] if has_head else lines
        left = [text for row in rows for text in pw.jargon(pw.shown(kind, row))]
        assert not left, (name, left[:5])


def test_the_shipped_cards_are_as_the_rewording_leaves_them():
    """Run again it changes nothing: the files and the tool agree, and each file's
    version is its rows' (a card changed by hand without it would install as the old)."""
    pw = _tool()
    for name, rewrite, has_head in pw.FILES.values():
        lines = [json.loads(x) for x in (pw.RESOURCES / name).read_text("utf-8").splitlines()
                 if x.strip()]
        head, rows = (lines[0], lines[1:]) if has_head else ({}, lines)
        assert rewrite(rows) == 0, name
        if "version" in head:
            assert head["version"] == pw.version(rows), name


def test_an_fsi_item_is_shown_without_its_label():
    """The course's "azt (accusative)" is the item's key and can't change; the card showed
    it whole, the label as part of the Hungarian word (and a note on the sound of c)."""
    pw = _tool()
    rows = [{"id": 1, "fields": {"Expression": "azt (accusative)", "Meaning": "that (object)"}},
            {"id": 2, "fields": {"Expression": "enni", "Meaning": "to eat (infinitive)"},
             "card": {"meanings": ["to eat (infinitive)", "to eat"],
                      "note": "The infinitive of eszik."}},
            {"id": 3, "fields": {"Expression": "esni (leesni)", "Meaning": "to fall"}},
            {"id": 4, "fields": {"Expression": "ház", "Meaning": "house"},
             "card": {"en": "house", "note": "A building."}}]
    untouched = json.dumps(rows[2:], sort_keys=True)
    assert pw.reword_fsi(rows) == 2
    assert rows[0]["card"] == {"hu": "azt"}
    assert rows[1]["card"] == {"en": "to eat (the -ni form)",
                               "meanings": ["to eat (the -ni form)", "to eat"],
                               "note": "The -ni form of eszik."}
    assert json.dumps(rows[2:], sort_keys=True) == untouched
    from dateacher import sounds
    shipped = [json.loads(x) for x in (pw.RESOURCES / "fsi.jsonl").read_text("utf-8")
               .splitlines()[1:]]
    shown = [pw.shown("fsi", r)["hu"] for r in shipped]
    assert "azt" in shown and not [hu for hu in shown if pw.LABEL.match(hu)]
    assert "c" not in sounds.first_occurrences("azt")
