# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from conftest import in_trouble, lessons_done, magyarok
from dateacher import db, lessons, selector, srs
from dateacher.ai.client import Reply
from dateacher.anki import importer
from dateacher.grammar import factory, generator, morph, syllabus

NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)


class NoMedia:
    def media_bytes(self, name):
        return None


def seed(conn, tmp_path, known=False):
    words = [magyarok(i, hu, "~", en) for i, (hu, en) in enumerate(
        [("ház", "house"), ("kert", "garden"), ("lakik", "live"), ("orvos", "doctor"),
         ("dolgozik", "work"), ("kórház", "hospital")], 1)]
    importer.import_notes(conn, words, NoMedia(), tmp_path / "m", now=NOW)
    if known:
        # Exercises are built from words the learner knows (and wait for them).
        conn.execute("UPDATE vocab SET known=1")
    syllabus.sync(conn, syllabus.load())
    lessons_done(conn)              # so a point may open by itself: see the helper
    if known:
        in_trouble(conn)            # and the writer has a point to write for


def cloze(**over):
    p = {"type": "cloze_suffix", "grammar_id": "case_inessive",
         "prompt_hu": "Az orvos a ___ dolgozik. (kórház)", "prompt_en": "The doctor works in "
         "the hospital.", "full_sentence_hu": "Az orvos a kórházban dolgozik.",
         "base_form": "kórház", "base_gloss": "hospital", "accepted_answers": ["kórházban"],
         "task_en": "Put kórház (hospital) in the blank with the ending for 'in' (-ban or -ben).",
         "hint": "look at its vowels", "explanation": "kórház has only a and á, so -ban (in).",
         "content_words": ["orvos", "kórház", "dolgozik"],
         "new_words": [], "register": "te"}
    p.update(over)
    return p


# -- syllabus ----------------------------------------------------------------------------

def test_builtin_syllabus_loads_in_order_with_prereqs(conn):
    points = syllabus.load()
    assert len(points) == 32 and points[0].key == "polite_or_informal"
    assert points[1].key == "listen_and_answer" and points[2].key == "vowel_harmony"
    assert [p.order for p in points] == sorted(p.order for p in points)
    syllabus.sync(conn, points)
    assert conn.execute("SELECT count(*) FROM items WHERE kind='grammar'").fetchone()[0] == 32


def test_user_syllabus_wins_and_removed_points_are_suspended(conn, tmp_path):
    syllabus.sync(conn, syllabus.load())
    own = syllabus.user_file()
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text("- id: case_inessive\n  title: In\n  rule: -ban/-ben\n"
                   "  exercise_types: [cloze_suffix]\n")
    points = syllabus.load()
    assert [p.key for p in points] == ["case_inessive"]
    syllabus.sync(conn, points)
    live = conn.execute("SELECT count(*) FROM items WHERE kind='grammar' AND suspended=0"
                        ).fetchone()[0]
    assert live == 1
    assert conn.execute("SELECT rule FROM grammar_points WHERE key='case_inessive'"
                        ).fetchone()[0] == "-ban/-ben"


@pytest.mark.parametrize("text,error", [
    ("not: a list", "list"),
    ("- title: no id\n  rule: x\n", "id and a rule"),
    ("- id: a\n  rule: x\n  prereqs: [b]\n", "unknown prerequisite"),
    ("- id: a\n  rule: x\n- id: a\n  rule: y\n", "same id"),
    (": : :", "YAML"),
])
def test_bad_syllabus_is_refused(tmp_path, text, error):
    f = tmp_path / "s.yaml"
    f.write_text(text)
    with pytest.raises(syllabus.SyllabusError, match=error):
        syllabus.load(f)


# -- checks ---------------------------------------------------------------------------------

ALLOWED = {"orvos", "kórház", "dolgozik", "lakik", "ház"} | generator.FUNCTION_WORDS


def test_good_cloze_passes():
    assert generator.check(cloze(), ALLOWED) == []


def test_cloze_answer_must_rebuild_the_sentence():
    problems = generator.check(cloze(accepted_answers=["kórházon"]), ALLOWED)
    assert any("doesn't give the full sentence" in p for p in problems)


def test_cloze_shape():
    assert generator.check(cloze(prompt_hu="Az orvos a kórház___ dolgozik."), ALLOWED)
    assert generator.check(cloze(prompt_hu="___ a ___ (x)"), ALLOWED)


def test_a_new_word_only_as_a_gap_exercises_word_in_brackets():
    """Glossed and in brackets, a new word is the task (put it in the right form); in
    a translation it would be a word to produce from nothing (főz: "Are you cooking
    tomorrow evening too?"), so there it's unknown, glossed or not."""
    allowed = ALLOWED - {"kórház"}
    p = cloze(content_words=["orvos", "kórház", "dolgozik"])
    assert any("kórház" in x for x in generator.check(p, allowed))
    p["new_words"] = [{"hu": "kórház", "en": "hospital"}]               # the bracketed one
    assert generator.check(p, allowed) == []
    p = cloze(content_words=["orvos", "kórház", "dolgozik", "sebész"],
              new_words=[{"hu": "sebész", "en": "surgeon"}])            # not in brackets
    assert any("sebész" in x for x in generator.check(p, ALLOWED))
    p["new_words"].append({"hu": "kés", "en": "knife"})
    assert any("more than one" in x for x in generator.check(p, ALLOWED))
    t = {"type": "translation", "content_words": ["holnap", "este", "főz"],
         "new_words": [{"hu": "főz", "en": "to cook"}]}
    assert generator.strangers(t, ALLOWED | {"holnap", "este"}) == ["főz"]


def test_names_are_fine_and_length_is_limited():
    p = cloze(content_words=["Péter", "orvos"])
    assert generator.check(p, ALLOWED) == []
    long = "Az orvos a nagy kórházban dolgozik minden nap reggel és este is ma"
    assert any("longer" in x for x in generator.check(
        cloze(full_sentence_hu=long, prompt_hu=long.replace("kórházban", "___") + " (kórház)"),
        ALLOWED))


def test_translation_checks():
    p = {"type": "translation", "prompt_hu": "", "prompt_en": "", "base_form": "",
         "full_sentence_hu": "A kertben vagyok.", "accepted_answers": ["Kertben vagyok."],
         "explanation": "x", "content_words": ["kert"], "new_words": []}
    problems = generator.check(p, ALLOWED | {"kert"})
    assert any("English sentence" in x for x in problems)
    assert any("among the accepted" in x for x in problems)


def test_generate_builds_the_prompt_from_the_syllabus_and_known_words(conn, tmp_path,
                                                                      monkeypatch):
    seed(conn, tmp_path)
    conn.execute("UPDATE vocab SET known=1")       # the writer gets only words you know
    seen = {}

    def fake(model, system, user, schema, **kw):
        seen["user"] = user
        return Reply(cloze(), model, 1.0)

    monkeypatch.setattr(generator, "complete_json", fake)
    point = {p.key: p for p in syllabus.load()}["case_inessive"]
    g = generator.generate(conn, point, "anthropic:claude-opus-5-5", kind="cloze_suffix")
    assert g.ok and g.payload["grammar_id"] == "case_inessive"
    assert "ö, ő, ü, ű usually -ben" in seen["user"]
    assert "kórház (hospital)" in seen["user"] and "cloze_suffix" in seen["user"]


# -- factory ------------------------------------------------------------------------------

def _answered(conn, item, result, mode="grammar"):
    stamp = db.iso(db.now())
    conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, user_answer, result, "
                 "mode) VALUES(?, ?, ?, 'x', ?, ?)", (item, stamp, stamp, result, mode))


def test_the_writer_writes_for_points_met_and_first_where_theres_trouble(conn, tmp_path):
    """The writer used to write ahead, for the next points to open. Grammar starts with
    the lessons' own questions now, checked by hand. The writer adds questions that check
    a point met is still there: first, and more, where the learner is having trouble."""
    seed(conn, tmp_path)
    writer = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    vowels = add_ready(conn, "vowel_harmony")           # one written by an earlier version
    plural = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                          "WHERE g.key='plural_k'").fetchone()[0]
    assert factory.troubled_points(conn) == [] and writer.next_task(conn, 5) is None
    # Met, and answered right: no trouble, and one question to check it by.
    conn.execute("UPDATE items SET fsrs_state=? WHERE id IN (?, ?)",
                 (srs.introduce().to_json(), vowels, plural))
    _answered(conn, vowels, "correct")
    _answered(conn, vowels, "wrong", mode="listen")      # misheard: not the grammar
    assert factory.troubled_points(conn) == []
    assert writer.next_task(conn, 5) == plural           # vowels has its one already
    # A miss: written for, the latest miss first, until READY_DUE are ready for it.
    _answered(conn, vowels, "wrong")
    _answered(conn, plural, "accent")
    assert factory.troubled_points(conn) == [plural, vowels]
    assert writer.next_task(conn, 5) == plural
    add_ready(conn, "plural_k")
    add_ready(conn, "plural_k")
    assert writer.next_task(conn, 5) == vowels           # one ready for it, of two wanted
    # Known: nothing more. Right TROUBLE_WINDOW times since: out of trouble, and the
    # one question it has is enough.
    conn.execute("UPDATE grammar_points SET known=1 WHERE key='plural_k'")
    for _ in range(factory.TROUBLE_WINDOW):
        _answered(conn, vowels, "correct")
    assert factory.troubled_points(conn) == [] and writer.next_task(conn, 5) is None


def test_questions_written_ahead_dont_hold_up_the_ones_needed_now(conn, tmp_path):
    """An earlier version's questions for points not met yet wait there, unasked. They
    mustn't count as the writer's queue being full."""
    seed(conn, tmp_path)
    for _ in range(5):
        add_ready(conn, "plural_k")                      # not met
    vowels = in_trouble(conn)
    writer = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    assert writer.next_task(conn, 5) == vowels
    for _ in range(5):
        add_ready(conn, "vowel_harmony")
    assert writer.next_task(conn, 5) is None             # these do fill it


def test_the_writer_writes_for_the_point_in_trouble_up_to_its_share(conn, tmp_path,
                                                                    monkeypatch):
    seed(conn, tmp_path, known=True)
    made = []

    def fake_generate(conn_, point, model, **kw):
        made.append(point.key)
        return generator.Generated("cloze_suffix", cloze(grammar_id=point.key), model)

    monkeypatch.setattr(factory, "generate", fake_generate)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", queue_target=3),
                        rng=random.Random(1))
    while f.step(conn) == 0:
        pass
    # The one point met (and missed lately), and no other: nothing is written ahead.
    assert made == ["vowel_harmony", "vowel_harmony"]
    assert factory.ready_count(conn) == 2      # READY_DUE for it, though the queue takes 3


def test_factory_skips_an_item_that_keeps_failing(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", lambda *a, **k: generator.Generated(
        "cloze_suffix", cloze(), "m", ["bad"]))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", queue_target=5))
    for _ in range(5):
        f.step(conn)
    statuses = [r[0] for r in conn.execute("SELECT status FROM exercises")]
    assert statuses == ["rejected"] * factory.MAX_FAILURES


def test_factory_backs_off_without_a_generator(conn, tmp_path):
    seed(conn, tmp_path, known=True)
    f = factory.Factory(lambda: factory.Settings("", queue_target=5))
    assert f.step(conn) == factory.IDLE_WAIT and "off" in f.status


def test_factory_backs_off_on_api_errors(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", lambda *a, **k: generator.Generated(
        "cloze_suffix", {}, "m", ["generator: no API key"]))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", queue_target=5))
    assert f.step(conn) == factory.ERROR_WAIT
    assert conn.execute("SELECT count(*) FROM exercises").fetchone()[0] == 0


# -- selection and lessons ----------------------------------------------------------------

def add_ready(conn, key, payload=None):
    item = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE g.key=?", (key,)).fetchone()[0]
    conn.execute("INSERT INTO exercises(item_id, type, payload, status, created_at) "
                 "VALUES(?, 'cloze_suffix', ?, 'ready', ?)",
                 (item, json.dumps(payload or cloze(grammar_id=key)), db.iso(NOW)))
    return item


def mix(**kw):
    # The seeded six words are plenty here: no words met needed before a new point.
    return selector.Mix(**({"new_words_per_day": 0, "grammar_ratio": 1.0,
                            "words_per_point": 0} | kw))


def test_a_new_points_first_card_shows_the_endings_before_the_answer(conn, tmp_path):
    """The present tense's first card asked for 'they' (számolnak) with only the rule's
    first sentence on show: the endings (-nak/-nek) were under More, which opens only
    after answering. The grammar course's pages for the point now come with the card;
    later cards answered right don't repeat them."""
    seed(conn, tmp_path)
    payload = {"type": "cloze_suffix", "prompt_hu": "Ők is ___: egy, kettő, három. (számol)",
               "prompt_en": "They're counting too: one, two, three.",
               "full_sentence_hu": "Ők is számolnak: egy, kettő, három.",
               "base_form": "számol", "accepted_answers": ["számolnak"],
               "task_en": "Put számol (to count) in the blank so it matches 'they' (ők)",
               "explanation": "", "content_words": [], "new_words": [], "register": "te"}
    item = add_ready(conn, "present_indefinite", payload)
    exercise = conn.execute("SELECT max(id) FROM exercises").fetchone()[0]
    lesson = lessons.build(conn, item, exercise_id=exercise)
    assert lesson.new_point and not lesson.reminder
    assert lesson.instruction.startswith("New: Present tense: the plain verb forms.\nPut "
                                         "számol")
    assert lesson.rule_rest.startswith("The ending says who\n\nA Hungarian verb")
    assert "-nak/-nek" in lesson.rule_rest and "tanulnak" in lesson.rule_rest
    assert "• ül (sit): ülök, ülsz, ül, ülünk, ültök, ülnek" in lesson.rule_rest
    assert "Mi a kertben ülünk. — We're sitting in the garden." in lesson.rule_rest
    # Up to the page that practises it: not the next point's page (to be).
    assert "Some you-forms" in lesson.rule_rest and "vagyok" not in lesson.rule_rest
    lesson.shown_at = NOW
    lessons.record(conn, lesson, "számolnak", srs.make_scheduler(fuzz=False), NOW)
    conn.execute("UPDATE exercises SET status='ready' WHERE id=?", (exercise,))
    again = lessons.build(conn, item, exercise_id=exercise)
    assert not again.new_point and again.rule_rest == ""


def test_a_point_the_course_doesnt_teach_opens_with_its_rule():
    points = {p.key: p for p in syllabus.load()}
    p = points["polite_or_informal"]
    g = {"key": p.key, "title": p.title, "rule": p.rule, "pitfalls": p.pitfalls}
    headline, below = lessons._introduction(g)
    first = lessons._first_sentence(p.rule)
    assert headline.startswith(f"New: {p.title}") and headline.endswith(first)
    assert below.startswith(p.rule[len(first):].strip()[:20]) and "Watch out:" in below
    # A sentence doesn't end at "e.g.".
    assert lessons._first_sentence(points["vowel_harmony"].rule).endswith("-hoz/-hez/-höz).")


def present(answer, base, prompt):
    return {"type": "cloze_suffix", "prompt_hu": prompt, "prompt_en": "",
            "full_sentence_hu": prompt.replace("___", answer), "base_form": base,
            "accepted_answers": [answer], "task_en": "", "explanation": "",
            "content_words": [], "new_words": [], "register": "te"}


def test_a_card_missed_comes_back_with_the_endings_for_its_form(conn, tmp_path):
    """Only the missed exercise gets the reminder for its form on a retry."""
    seed(conn, tmp_path)
    sched = srs.make_scheduler(fuzz=False)
    item = add_ready(conn, "present_indefinite",
                     present("számolnak", "számol", "Ők is ___: egy, kettő, három."))
    first = conn.execute("SELECT max(id) FROM exercises").fetchone()[0]
    lesson = lessons.build(conn, item, exercise_id=first)
    lesson.shown_at = NOW
    lessons.record(conn, lesson, "számolunk", sched, NOW)
    # The same sentence again (a miss is asked again): no longer new, the 'they' line.
    assert selector.ready_exercise(conn, item) == first
    again = lessons.build(conn, item, exercise_id=first)
    assert not again.new_point and not again.rule_rest
    assert "they (ők): -nak / -nek (tanulnak, beszélnek, ülnek)" in again.reminder
    assert "I (én)" not in again.reminder and "we (mi)" not in again.reminder
    assert "a, á, o, ó, u, ú" in again.reminder and "tanítanak" in again.reminder
    # Another sentence of the same point still tests independent recall.
    add_ready(conn, "present_indefinite", present("lakom", "lakik", "Budapesten ___."))
    other = conn.execute("SELECT max(id) FROM exercises").fetchone()[0]
    mine = lessons.build(conn, item, exercise_id=other)
    assert not mine.reminder and not mine.assisted
    # Answered right: the next card asks without help.
    again.shown_at = NOW
    lessons.record(conn, again, "számolnak", sched, NOW)
    assert lessons.build(conn, item, exercise_id=other).reminder == ""


def remind(key, base, answer):
    """The lines for a form that the reminder shows (its other lines are for every form)."""
    point = next(p for p in syllabus.load() if p.key == key)
    text = lessons.reminder({"rule": point.rule, "reminder": json.dumps(point.reminder)},
                            base, answer)
    forms = [line["text"] for line in point.reminder if "endings" in line]
    return [line.split(":")[0] for line in text.split("\n") if line in forms]


@pytest.mark.parametrize("key, base, answer, shown", [
    ("present_indefinite", "számol", "számolnak", ["they (ők)"]),
    ("present_indefinite", "lakik", "lakom", ["I (én)"]),
    ("present_indefinite", "tanít", "tanítasz", ["you (te)"]),
    ("present_indefinite", "olvas", "olvasol", ["you (te)"]),
    ("present_indefinite", "fest", "festetek", ["you, several (ti)"]),
    ("present_indefinite", "beszél", "beszél", ["he, she (ő)"]),
    ("definite_indefinite", "olvas", "olvassa", ["he, she (ő)"]),
    ("definite_indefinite", "néz", "nézzük", ["we (mi)"]),
    ("definite_indefinite", "kér", "kéritek", ["you, several (ti)"]),
    ("possessive_sg", "alma", "almám", ["my"]),
    ("possessive_sg", "táska", "táskád", ["your (te)"]),
    ("possessive_sg", "kert", "kertje", ["his, her"]),
    ("possessive_pl_owner", "kutya", "kutyánk", ["our"]),
    ("possessive_pl_owner", "ház", "házatok", ["your (ti)"]),
    ("possessive_pl_owner", "autó", "autójuk", ["their"]),
    ("past_tense", "megy", "mentem", ["I (én)"]),
    ("past_tense", "eszik", "ettünk", ["we (mi)"]),
    ("past_tense", "lát", "Láttad", ["you (te)"]),
    ("past_tense", "kér", "kértetek", ["you, several (ti)"]),
    ("past_tense", "olvas", "olvasott", ["he, she (ő)"]),
    ("past_tense", "kér", "kérték", ["they (ők)"]),
    ("imperative", "megy", "Menjünk", ["let's (mi)"]),
    ("imperative", "jön", "jöjjön", ["you, polite (ön), and he, she"]),
    ("conditional", "segít", "Segítenél", ["you (te)"]),
    # Two forms spelled the same: both lines.
    ("conditional", "szeret", "Szeretnék", ["I (én)", "they (ők)"]),
])
def test_a_reminder_shows_the_line_for_the_form_asked(key, base, answer, shown):
    assert remind(key, base, answer) == shown


def card(conn, key, payload):
    item = add_ready(conn, key, payload)
    return lessons.build(conn, item, exercise_id=conn.execute(
        "SELECT max(id) FROM exercises").fetchone()[0])


needs_hunspell = pytest.mark.skipif(
    morph.checker() is None, reason="no Hunspell (run tools/fetch_hunspell.py)")


@pytest.fixture
def form_dictionary():
    assert lessons.feedback.start().wait(10)


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_a_wrong_form_is_told_which_form_it_is(conn, tmp_path):
    """számoltak for számolnak was marked wrong with nothing said: the note on endings
    knew only nouns' cases. The tables of endings say which form was typed."""
    seed(conn, tmp_path)
    now = card(conn, "present_indefinite",
               present("számolnak", "számol", "Ők is ___: egy, kettő, három."))
    note = lambda lesson, typed: lessons.ending_note(lesson, typed, conn)  # noqa: E731
    assert note(now, "számoltak") == ("Számoltak: -tak is for they (ők) in the past tense. "
                                      "Here it's the present tense: számolnak.")
    assert note(now, "számolunk") == "Számolunk: -unk is for we (mi). For they (ők): számolnak."
    assert note(now, "-unk") == note(now, "számolunk")                 # just the ending
    assert note(now, "Ők is számolunk: egy, kettő, három.") == note(now, "számolunk")
    assert note(now, "számol") == ("Számol, with no ending, is for he, she (ő). For they "
                                   "(ők): számolnak.")
    assert note(now, "számolnek") == ""        # the form is right: the slip is its vowels
    assert note(now, "valami") == ""           # not számol with an ending
    assert lessons.ending_note(now, "számoltak") == ""                 # no tables to hand
    past = card(conn, "past_tense", present("ettünk", "eszik", "Este pizzát ___."))
    assert note(past, "eszünk") == ("Eszünk: -ünk is for we (mi) in the present tense. "
                                    "Here it's the past tense: ettünk.")
    would = card(conn, "conditional", present("várnék", "vár", "Szívesen ___."))
    assert note(would, "várok") == ("Várok: -ok is for I (én) in the present tense. Here "
                                    "it's the 'would' forms: várnék.")      # I, or they ... it
    order = card(conn, "imperative", present("várj", "vár", "___ egy kicsit!"))
    assert note(order, "vár") == ("Vár, with no ending, is for he, she (ő) in the present "
                                  "tense. Here it's a command, for you (te): várj.")
    # An owner's ending is told among owners' endings, never as a verb's.
    bag = card(conn, "possessive_sg", present("táskád", "táska", "Hol van a ___?"))
    assert note(bag, "táskám") == "Táskám: -m is for my. For your (te): táskád."
    assert note(bag, "táskánk") == "Táskánk: -nk is for our. For your (te): táskád."


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_a_drill_says_which_form_was_typed(conn, tmp_path):
    seed(conn, tmp_path)
    sched = srs.make_scheduler(fuzz=False)
    payload = present("számolnak", "számol", "Ők is ___: egy, kettő, három.")
    for _ in range(2):
        lesson = card(conn, "present_indefinite", payload)
        lesson.shown_at = NOW
        lessons.record(conn, lesson, "számoltak", sched, NOW)
    assert lesson.explanation.startswith("Számoltak: -tak is for they (ők) in the past")
    drill = lessons.build(conn, conn.execute("SELECT id FROM items WHERE kind='form'"
                                             ).fetchone()[0])
    assert "they (ők): -nak / -nek" in drill.reminder and drill.more
    drill.shown_at = NOW
    lessons.record(conn, drill, "számoltak", sched, NOW)
    assert drill.explanation == ("Számoltak: -tak is for they (ők) in the past tense. Here "
                                 "it's the present tense: számolnak.\nszámol → számolnak "
                                 "(Present tense: the plain verb forms)")


def test_a_reminder_shows_every_line_when_the_form_cant_be_told():
    everyone = ["you (te)", "you, polite (ön), and he, she", "let's (mi)",
                "you, several (ti)", "they (ők)", "I (én)"]
    assert remind("imperative", "jön", "gyere") == everyone          # not the base + an ending
    assert remind("imperative", "vár", "") == everyone               # a sentence to translate
    assert len(remind("definite_indefinite", "lát", "Látok")) == 6    # the plain form
    point = next(p for p in syllabus.load() if p.key == "case_inessive")
    assert lessons.reminder({"rule": point.rule, "reminder": "[]"}, "ház", "házban") == \
        point.rule                                                    # no table: its rule


def test_new_grammar_needs_a_ready_exercise_and_met_prerequisites(conn, tmp_path):
    seed(conn, tmp_path)
    assert selector.next_item(conn, NOW, mix()) is None
    add_ready(conn, "case_inessive")           # its prerequisite isn't introduced yet
    assert selector.next_item(conn, NOW, mix()) is None
    vh = add_ready(conn, "vowel_harmony")
    c = selector.next_item(conn, NOW, mix())
    assert (c.item_id, c.kind, c.new) == (vh, "grammar", True) and c.exercise_id


def test_grammar_lesson_takes_the_ending_alone_and_is_recorded(conn, tmp_path):
    seed(conn, tmp_path)
    item = add_ready(conn, "vowel_harmony")
    c = selector.next_item(conn, NOW, mix())
    lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id)
    assert lesson.mode == "grammar" and lesson.new_point and "___" in lesson.prompt
    assert "Fill the blank" in lesson.ai_task and not lesson.translation   # grader: all
    assert lessons.grade_answer(lesson, "ban").result == "correct"      # kórház + ban
    assert lessons.grade_answer(lesson, "kórhazban").result == "accent"
    assert lesson.hint() == "look at its vowels" and lesson.hint() == "-b…"
    lesson.shown_at = NOW
    done = lessons.record(conn, lesson, "ban", srs.make_scheduler(fuzz=False), NOW)
    assert done.result == "correct"
    row = conn.execute("SELECT fsrs_state, introduced_at FROM items WHERE id=?", (item,)
                       ).fetchone()
    assert row[0] and row[1]
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "used"
    assert selector.grammar_introduced_today(conn, NOW) == 1


def test_daily_grammar_limit_and_accuracy_gate(conn, tmp_path):
    seed(conn, tmp_path)
    vh = add_ready(conn, "vowel_harmony")
    conn.execute("UPDATE items SET fsrs_state='{}', due_at=?, introduced_at=? WHERE id=?",
                 (db.iso(NOW + timedelta(days=3)), db.iso(NOW), vh))
    add_ready(conn, "case_inessive")
    assert selector.next_item(conn, NOW, mix(new_grammar_per_day=1)).reason == "early"
    # Introduced isn't enough: the prerequisite must have been answered right since.
    assert not selector.next_item(conn, NOW, mix(new_grammar_per_day=2)).new
    for result in ("correct", "correct"):                 # its introduction, then a recall
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, ?)", (vh, db.iso(NOW), db.iso(NOW), result))
    c = selector.next_item(conn, NOW, mix(new_grammar_per_day=2))
    assert c.new
    for _ in range(6):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, 'wrong')", (vh, db.iso(NOW), db.iso(NOW)))
    assert not selector.next_item(conn, NOW, mix(new_grammar_per_day=2)).new


def test_misses_on_a_point_marked_known_dont_keep_new_grammar_shut(conn, tmp_path):
    seed(conn, tmp_path)
    vh = add_ready(conn, "vowel_harmony")
    conn.execute("UPDATE items SET fsrs_state='{}', due_at=?, introduced_at=? WHERE id=?",
                 (db.iso(NOW + timedelta(days=3)), db.iso(NOW), vh))
    for result in ("wrong", "correct", "correct", "correct", "wrong", "correct", "wrong"):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result) "
                     "VALUES(?, ?, ?, ?)", (vh, db.iso(NOW), db.iso(NOW), result))
    assert selector.grammar_accuracy(conn) < 0.8
    conn.execute("UPDATE grammar_points SET known=1 WHERE key='vowel_harmony'")
    # Never asked again, so its misses could never be made up: they no longer count.
    assert selector.grammar_accuracy(conn) is None
    add_ready(conn, "case_inessive")                    # vowel harmony, Known, opens it
    c = selector.next_item(conn, NOW, mix(new_grammar_per_day=2))
    assert c.kind == "grammar" and c.new
    conn.execute("UPDATE grammar_points SET known=0 WHERE key='vowel_harmony'")
    conn.execute("UPDATE items SET suspended=1 WHERE id=?", (vh,))   # taken out of lessons
    assert selector.grammar_accuracy(conn) is None


def test_ratio_mixes_grammar_and_vocab(conn, tmp_path):
    seed(conn, tmp_path)
    vh = add_ready(conn, "vowel_harmony")
    for _ in range(3):
        add_ready(conn, "vowel_harmony")
    past = db.iso(NOW - timedelta(days=1))
    conn.execute("UPDATE items SET fsrs_state='{}', due_at=?, introduced_at=? WHERE id=?",
                 (past, past, vh))
    conn.execute("UPDATE items SET fsrs_state='{}', due_at=?, introduced_at=? "
                 "WHERE kind='vocab'", (past, past))
    rng = random.Random(7)
    kinds = [selector.next_item(conn, NOW, mix(grammar_ratio=0.7), rng=rng).kind
             for _ in range(200)]
    assert 0.6 < kinds.count("grammar") / 200 < 0.8


def test_accepted_variants_are_kept(conn, tmp_path):
    seed(conn, tmp_path)
    add_ready(conn, "vowel_harmony", {**cloze(), "type": "translation",
                                      "prompt_en": "I'm in the house."})
    c = selector.next_item(conn, NOW, mix())
    lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id)
    lessons.accept_variant(conn, lesson, "A házban vagyok")
    p = json.loads(conn.execute("SELECT payload FROM exercises").fetchone()[0])
    assert "A házban vagyok" in p["accepted_answers"] and p["ai_added"] == ["A házban vagyok"]
    vocab_item = conn.execute("SELECT id FROM items WHERE kind='vocab' AND direction='hu_en'"
                              ).fetchone()[0]
    vl = lessons.build(conn, vocab_item)
    lessons.accept_variant(conn, vl, "home")
    # Right next time, but never shown as a meaning: the grader lets typos pass.
    again = lessons.build(conn, vocab_item)
    assert "home" in again.accepted
    assert "home" not in again.explanation + " ".join(again.more)
    assert "home" not in json.loads(conn.execute("SELECT meanings FROM vocab WHERE id=?",
                                                 (vl.vocab_id,)).fetchone()[0])


def test_flagging_an_exercise_takes_it_out(conn, tmp_path):
    seed(conn, tmp_path)
    add_ready(conn, "vowel_harmony")
    eid = conn.execute("SELECT id FROM exercises").fetchone()[0]
    lessons.flag(conn, None, "odd", exercise_id=eid)
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "flagged"
    assert selector.next_item(conn, NOW, mix()) is None


def test_change_exercises():
    p = {"type": "register_switch", "prompt_hu": "Hova mész?", "prompt_en": "Say it formally "
         "(ön).", "full_sentence_hu": "Hova megy?", "accepted_answers": ["Hova megy?",
                                                                        "Ön hova megy?"],
         "base_form": "", "explanation": "Formal uses the 3rd person.",
         "content_words": ["megy"], "new_words": []}
    assert generator.check(p, ALLOWED) == []
    assert generator.check({**p, "accepted_answers": ["Hova mész?", "Hova megy?"]}, ALLOWED)
    assert generator.check({**p, "prompt_en": ""}, ALLOWED)


def test_change_lesson_is_ai_gradable(conn, tmp_path):
    seed(conn, tmp_path)
    payload = {"type": "tense_switch", "prompt_hu": "Eszem.", "prompt_en": "Past tense, 3rd "
               "person plural", "full_sentence_hu": "Ettek.", "accepted_answers": ["Ettek."],
               "hint": "", "explanation": "", "new_words": [], "base_form": ""}
    item = add_ready(conn, "past_tense", payload)
    conn.execute("UPDATE exercises SET type='tense_switch'")
    lesson = lessons.build(conn, item)
    assert lesson.prompt == "Eszem." and lesson.instruction.endswith("3rd person plural")
    assert "Eszem." in lesson.ai_task and lessons.grade_answer(lesson, "ettek").result == "correct"
    conn.execute("UPDATE items SET fsrs_state='{}' WHERE id=?", (item,))
    conn.execute("UPDATE exercises SET audio_hash='sentence.wav'")
    heard = lessons.build(conn, item, listen=True)
    assert heard.mode == "listen" and heard.explanation == "Ettek." and not heard.en


def test_a_form_missed_twice_becomes_a_drill(conn, tmp_path):
    seed(conn, tmp_path)
    sched = srs.make_scheduler(fuzz=False)
    for _ in range(2):
        item = add_ready(conn, "vowel_harmony")
        c = selector.next_item(conn, NOW, mix())
        lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id)
        lesson.shown_at = NOW
        lessons.record(conn, lesson, "kórházon", sched, NOW)
    drill = conn.execute("SELECT * FROM forms").fetchone()
    assert (drill["base"], drill["form"]) == ("kórház", "kórházban")
    form_item = conn.execute("SELECT id FROM items WHERE kind='form'").fetchone()[0]
    c = selector.next_item(conn, NOW + timedelta(minutes=5), mix(), exclude=item)
    assert c.kind == "form" and c.item_id == form_item
    lesson = lessons.build(conn, form_item)
    assert lesson.prompt == "Az orvos a ___ dolgozik."
    assert "kórház (hospital)" in lesson.instruction and "-ban or -ben" in lesson.instruction
    # A form missed twice: the point's endings before the answer (no table for this point:
    # its rule), and its rule under More, as on the point's own cards.
    rule = conn.execute("SELECT rule FROM grammar_points WHERE key='vowel_harmony'").fetchone()[0]
    assert lesson.reminder == rule and lesson.more[0] == f"Rule: {rule}"
    assert lesson.hint() == "look at its vowels"
    assert lessons.grade_answer(lesson, "Az orvos a kórházban dolgozik.").result == "correct"
    assert lesson.tag == "drill · kórház" and lessons.grade_answer(lesson, "ban").result == \
        "correct"
    lesson.shown_at = NOW + timedelta(minutes=5)
    lessons.record(conn, lesson, "kórházban", sched, NOW + timedelta(minutes=5))
    assert lessons.build(conn, form_item).reminder == ""            # answered right: no help
    # F on the drill: it stops, and its exercise goes to the review list.
    lessons.flag_drill(conn, form_item)
    assert conn.execute("SELECT suspended FROM items WHERE id=?", (form_item,)).fetchone()[0]
    flag = conn.execute("SELECT exercise_id, note FROM flags").fetchone()
    assert flag["exercise_id"] is not None and "kórház → kórházban" in flag["note"]


def test_sentences_are_built_from_words_the_learner_has_met(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path)
    # A beginner who has met nothing gets the first words in learning order (for a
    # conversation); the exercise writer, only the words met.
    assert len(generator.familiar_vocabulary(conn)) == 6
    assert generator.familiar_vocabulary(conn, top_up=False) == []
    assert "kert" not in generator.allowed_words(conn, top_up=False)
    monkeypatch.setattr(generator, "MIN_VOCABULARY", 0)
    assert generator.familiar_vocabulary(conn) == []
    ids = [r[0] for r in conn.execute(
        "SELECT i.id FROM items i JOIN vocab v ON v.id=i.ref_id WHERE v.key IN ('kert', 'orvos') "
        "AND i.direction='hu_en' ORDER BY v.key DESC")]
    sched = srs.make_scheduler(fuzz=False)
    for item in ids:
        lesson = lessons.build(conn, item, new=True)
        lesson.shown_at = NOW
        lessons.record(conn, lesson, lesson.hu, sched, NOW)
    met = [hu for hu, _en in generator.familiar_vocabulary(conn)]
    assert sorted(met) == ["kert", "orvos"]
    assert "ház" not in generator.allowed_words(conn)


def test_listening_misses_are_not_missed_forms(conn, tmp_path):
    seed(conn, tmp_path)
    sched = srs.make_scheduler(fuzz=False)
    for _ in range(3):
        item = add_ready(conn, "vowel_harmony")
        conn.execute("UPDATE exercises SET audio_hash='s.mp3'")
        c = selector.next_item(conn, NOW, mix())
        if conn.execute("SELECT fsrs_state FROM items WHERE id=?", (item,)).fetchone()[0] is None:
            conn.execute("UPDATE items SET fsrs_state=?, introduced_at=? WHERE id=?",
                         (srs.introduce(NOW).to_json(), db.iso(NOW), item))
        lesson = lessons.build(conn, c.item_id, exercise_id=c.exercise_id, listen=True)
        assert lesson.mode == "listen"
        lesson.shown_at = NOW
        lessons.record(conn, lesson, "Az orvos a kórházon dolgozik.", sched, NOW)
    assert conn.execute("SELECT count(*) FROM forms").fetchone()[0] == 0
    assert {r[0] for r in conn.execute("SELECT mode FROM reviews")} == {"listen"}


# -- known words, in any form; every person in turn -----------------------------------------

@needs_hunspell
def test_known_words_pass_in_any_form_and_others_are_named():
    h = morph.checker()
    known = generator.known_lemmas(h, generator.FUNCTION_WORDS | {"ház", "kutya", "megy",
                                                                   "lát", "kávézó"})
    assert morph.unknown_words(h, "Tegnap láttuk a kutyátokat a házaitokban.", known) == [
        "Tegnap"]                               # láttuk, kutyátokat, házaitokban: known
    assert morph.unknown_words(h, "Mentünk a kávézóba Annával.", known) == []
    assert morph.unknown_words(h, "Kimentünk a házból.", known) == ["Kimentünk"]
    assert morph.unknown_words(h, "Kimentünk a házból.", known, prefixes_ok=True) == []
    p = cloze(full_sentence_hu="A sebész a kórházban dolgozik.",
              prompt_hu="A sebész a ___ dolgozik. (kórház)")
    problems = generator.check(p, ALLOWED, h, generator.known_lemmas(h, ALLOWED))
    assert problems == [generator.UNKNOWN + "sebész"]
    # Glossed, but not the word in brackets: still a word they don't know.
    glossed = {**p, "new_words": [{"hu": "sebész", "en": "surgeon"}]}
    assert generator.check(glossed, ALLOWED, h, generator.known_lemmas(h, ALLOWED)) == [
        generator.UNKNOWN + "sebész"]
    # The word in brackets may be new: kórházban is built on it.
    known = generator.known_lemmas(h, ALLOWED - {"kórház"})
    new = cloze(new_words=[{"hu": "kórház", "en": "hospital"}])
    assert generator.check(cloze(), ALLOWED, h, known) == [generator.UNKNOWN + "kórházban"]
    assert generator.check(new, ALLOWED, h, known) == []
    # In a translation, never: Holnap este is főzöl? with főz glossed.
    t = {"type": "translation", "full_sentence_hu": "Holnap este is főzöl?",
         "new_words": [{"hu": "főz", "en": "to cook"}]}
    assert generator.strangers(t, set(), h, generator.known_lemmas(
        h, generator.FUNCTION_WORDS | {"holnap", "este"})) == ["főzöl"]


@needs_hunspell
def test_unknown_words_get_one_more_try_saying_which(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path)
    conn.execute("UPDATE vocab SET known=1")
    prompts = []
    replies = [cloze(full_sentence_hu="A sebész a kórházban dolgozik.",
                     prompt_hu="A sebész a ___ dolgozik. (kórház)"), cloze()]

    def fake(model, system, user, schema, **kw):
        prompts.append(user)
        return Reply(replies[len(prompts) - 1], model, 1.0)

    monkeypatch.setattr(generator, "complete_json", fake)
    point = {p.key: p for p in syllabus.load()}["case_inessive"]
    g = generator.generate(conn, point, "anthropic:x", kind="cloze_suffix")
    assert g.ok and len(prompts) == 2 and "used sebész" in prompts[1]


def test_persons_take_turns_and_the_prompt_lists_learned_grammar(conn, tmp_path):
    seed(conn, tmp_path)
    point = {p.key: p for p in syllabus.load()}["case_inessive"]
    item = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE g.key='case_inessive'").fetchone()[0]
    rng, seen = random.Random(3), []
    for _ in range(6):
        person = generator.pick_person(conn, point, "cloze_suffix", "te", rng)
        seen.append(person)
        conn.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                     "problems, created_at) VALUES(?, 'cloze_suffix', ?, 'ready', 'm', '[]', "
                     "'2026-12-04T00:00:00Z')", (item, json.dumps(cloze(person=person))))
    assert sorted(seen) == sorted(["én", "te", "ő", "mi", "ti", "ők"])
    assert generator.pick_person(conn, point, "register_switch", "te", rng) == ""
    assert generator.pick_person(conn, point, "cloze_suffix", "ön", rng) in ("ön", "önök")
    done, todo = generator.learned_grammar(conn, point)
    assert done == [point.title] and len(todo) == 30
    prompt = generator.build_prompt(point, "cloze_suffix", [], "te", [], person="mi",
                                    learned=(done, todo))
    assert "we (mi)" in prompt and "Not learned yet" in prompt


def test_the_writer_hears_only_of_grammar_mistakes(conn, tmp_path):
    seed(conn, tmp_path)
    item = add_ready(conn, "vowel_harmony")
    eid = conn.execute("SELECT id FROM exercises").fetchone()[0]
    for answer, mode in (("kórházba", "grammar"), ("", "grammar"),
                         ("Az orvos a korházba dolgozik", "listen")):
        conn.execute("INSERT INTO reviews(item_id, exercise_id, shown_at, user_answer, result, "
                     "mode) VALUES(?, ?, ?, ?, 'wrong', ?)", (item, eid, db.iso(NOW), answer,
                                                              mode))
    # Not a sentence misheard, nor an empty "I don't know".
    assert factory.recent_errors(conn, item) == [
        "answered 'kórházba' where 'kórházban' was right"]


def test_a_new_syllabus_gets_exercises_and_a_changed_rule_new_ones(conn, tmp_path):
    seed(conn, tmp_path, known=True)
    for _ in range(3):
        add_ready(conn, "vowel_harmony")
    assert factory.ready_count(conn, written=True) == 3
    own = syllabus.user_file()
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text("- id: my_inessive\n  title: In\n  rule: -ban/-ben\n"
                   "  exercise_types: [cloze_suffix]\n")
    syllabus.sync(conn, syllabus.load())
    # The old point's exercises are never asked, so they don't fill the queue.
    assert factory.ready_count(conn, written=True) == 0
    assert selector.counts(conn, NOW)["ready"] == 0
    writer = factory.Factory(lambda: factory.Settings("x", 3))
    assert writer.next_task(conn, 3) is None             # not met: nothing is written
    in_trouble(conn, "my_inessive")
    assert syllabus.point_for_item(conn, writer.next_task(conn, 3)).key == "my_inessive"

    add_ready(conn, "my_inessive")
    own.write_text("- id: my_inessive\n  title: In\n  rule: -ban after back vowels\n"
                   "  exercise_types: [cloze_suffix]\n")
    syllabus.sync(conn, syllabus.load())
    assert factory.ready_count(conn) == 0                # written for the old rule
    add_ready(conn, "my_inessive")
    syllabus.sync(conn, syllabus.load())                 # unchanged: kept
    assert factory.ready_count(conn) == 1


def test_the_writer_is_asked_for_what_the_checks_allow():
    assert f"At most {generator.MAX_WORDS} words" in generator.SYSTEM
    assert f"at most {generator.MAX_EXPLANATION_WORDS} words" in generator.SYSTEM
    sentence = "Az orvos ma a nagy kórházban dolgozik reggel és este is"
    for n, too_long in ((generator.MAX_WORDS, False), (generator.MAX_WORDS + 1, True)):
        full = " ".join(sentence.split()[:n - 1] + ["ott."])
        p = cloze(full_sentence_hu=full, prompt_hu=full.replace("kórházban", "___")
                  + " (kórház)")
        assert any("longer" in x for x in generator.check(p, ALLOWED)) == too_long
    explained = cloze(explanation=" ".join(["szó"] * (generator.MAX_EXPLANATION_WORDS + 1)))
    assert "the explanation is too long" in generator.check(explained, ALLOWED)


def test_exercises_are_built_only_from_words_the_learner_knows(conn, tmp_path):
    """Not from words just being learned (seen in a lesson or two): those count for a
    conversation, not for a grammar exercise (Settings › Learning: "a word counts as
    known after")."""
    seed(conn, tmp_path)
    sched = srs.make_scheduler(fuzz=False)
    item = conn.execute("SELECT i.id FROM items i JOIN vocab v ON v.id=i.ref_id WHERE "
                        "v.key='kert' AND i.direction='hu_en'").fetchone()[0]
    lesson = lessons.build(conn, item, new=True)
    lesson.shown_at = NOW
    lessons.record(conn, lesson, lesson.hu, sched, NOW)                  # kert: met
    conn.execute("UPDATE vocab SET known=1 WHERE key='orvos'")           # orvos: Known
    assert "kert" in generator.allowed_words(conn, top_up=False)         # a conversation's
    known = generator.known_words(conn)
    assert "orvos" in known and "kert" not in known
    assert generator.familiar_vocabulary(conn, top_up=False, learning=False) == [
        ("orvos", "doctor")]
    assert generator.known_count(conn) == 1
    conn.execute("UPDATE items SET fsrs_state=json_set(fsrs_state, '$.stability', 30) "
                 "WHERE id=?", (item,))                                  # kert: remembered
    assert "kert" in generator.known_words(conn) and generator.known_count(conn) == 2


@needs_hunspell
def test_a_question_on_a_word_not_known_waits_until_it_is(conn, tmp_path):
    from dateacher.grammar import factory
    seed(conn, tmp_path, known=True)
    conn.execute("UPDATE vocab SET known=0 WHERE key='orvos'")
    item = add_ready(conn, "vowel_harmony")              # Az orvos a kórházban dolgozik.
    f = factory.Factory(lambda: factory.Settings("", 1))
    assert f._recheck(conn, 7) is True
    p = json.loads(conn.execute("SELECT payload FROM exercises").fetchone()[0])
    assert p["waits_for"] == ["orvos"]
    assert selector.ready_exercise(conn, item) is None and factory.ready_count(conn) == 0
    assert f._recheck(conn, 7) is False                   # nothing changed: not again
    conn.execute("UPDATE vocab SET known=1 WHERE key='orvos'")           # now it's known
    assert f._recheck(conn, 7) is True
    p = json.loads(conn.execute("SELECT payload FROM exercises").fetchone()[0])
    assert "waits_for" not in p and selector.ready_exercise(conn, item) is not None
    assert factory.ready_count(conn) == 1


def test_the_writer_waits_for_enough_known_words_and_says_so(conn, tmp_path, monkeypatch):
    from dateacher.grammar import factory
    seed(conn, tmp_path)                                    # six words, none known
    wrote = []
    monkeypatch.setattr(factory, "generate", lambda *a, **k: wrote.append(1))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    assert f.step(conn) == factory.IDLE_WAIT and not wrote
    assert "nouns and verbs you know: 0 so far, they start at 5" in f.status


def test_a_word_being_learned_and_got_right_is_one_to_build_on(conn, tmp_path):
    """The writer built only on words marked Known or remembered a week. A word whose
    last three answers were right, past its first day, counts too; a miss takes it out."""
    seed(conn, tmp_path)
    item, vocab = conn.execute("SELECT i.id, i.ref_id FROM items i JOIN vocab v ON v.id=i.ref_id "
                               "WHERE v.key='kert' AND i.direction='hu_en'").fetchone()
    conn.execute("UPDATE items SET fsrs_state='{\"stability\": 2.0}' WHERE id=?", (item,))

    def answered(result, hint=0):
        conn.execute("INSERT INTO reviews(item_id, shown_at, answered_at, result, hint_used) "
                     "VALUES(?, 'x', 'x', ?, ?)", (item, result, hint))

    for _ in range(2):
        answered("correct")
    assert "kert" not in generator.known_words(conn)             # two right: not yet
    before = factory_stamp(conn)
    answered("correct")
    assert "kert" in generator.known_words(conn) and generator.known_count(conn) == 1
    assert generator.known_nouns_and_verbs(conn) == 1
    assert factory_stamp(conn) != before                         # the checks are run again
    answered("correct", hint=1)                                   # with a hint: not unaided
    assert "kert" not in generator.known_words(conn)
    for _ in range(3):
        answered("correct")
    assert "kert" in generator.known_words(conn)
    answered("wrong")
    assert "kert" not in generator.known_words(conn)
    for _ in range(3):
        answered("correct")
    conn.execute("UPDATE items SET fsrs_state='{\"stability\": 0.3}' WHERE id=?", (item,))
    assert "kert" not in generator.known_words(conn)             # still in its first day


def factory_stamp(conn):
    from dateacher.grammar import factory
    return factory.known_stamp(conn, 7)


def test_greetings_known_dont_start_the_writer_nouns_and_verbs_do(conn, tmp_path, monkeypatch):
    """With the first greetings marked Known and nothing else, the writer began: 19 of
    its 20 sentences opened Igen, Nem, Bocsánat, Szia or Köszönöm ("Bocsánat, mi nem
    vagyunk Anna és Péter")."""
    from dateacher.grammar import factory
    seed(conn, tmp_path)
    in_trouble(conn)                                        # a point to write for
    wrote = []
    monkeypatch.setattr(factory, "generate", lambda conn_, point, model, **k: wrote.append(
        1) or generator.Generated("cloze_suffix", cloze(grammar_id=point.key), model))
    for n, (hu, pos) in enumerate([("Szia!", ""), ("Igen.", ""), ("Nem.", ""), ("Köszönöm.", ""),
                                   ("Bocsánat!", ""), ("három", "numeral"), ("és", "conjunction"),
                                   ("szép", "adjective")]):
        conn.execute("INSERT INTO vocab(key, hu, en, pos, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', ?, 1, 'x', 'x')", (f"k{n}", hu, pos))
    assert generator.known_count(conn) == 8 and generator.known_nouns_and_verbs(conn) == 0
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    assert f.step(conn) == factory.IDLE_WAIT and not wrote
    assert "0 so far" in f.status
    conn.execute("UPDATE vocab SET known=1 WHERE key IN ('ház', 'kert', 'lakik', 'orvos')")
    conn.execute("UPDATE vocab SET pos='verb' WHERE key='lakik'")
    assert generator.known_nouns_and_verbs(conn) == 4      # no part of speech: they count
    f.step(conn)
    assert not wrote and "4 so far" in f.status
    conn.execute("UPDATE vocab SET known=1, pos='noun' WHERE key='kórház'")
    f.step(conn)
    assert wrote


@needs_hunspell
def test_a_participle_is_known_by_its_verb_on_the_point_that_teaches_them():
    h = morph.checker()
    known = generator.known_lemmas(h, generator.FUNCTION_WORDS | {"asztal", "fekszik",
                                                                   "könyv", "lakik"})
    sentence = "Az asztalon fekvő könyv az enyém."
    assert morph.unknown_words(h, sentence, known) == ["fekvő"]
    assert morph.unknown_words(h, sentence, known, participles_ok=True) == []
    # Only participles: lakás (flat) is a word of its own, not lakik (live).
    assert morph.unknown_words(h, "A lakás nagy.", known, participles_ok=True) == ["lakás"]
    p = {"type": "translation", "full_sentence_hu": sentence, "grammar_id": "participles"}
    assert generator.strangers(p, set(), h, known) == []
    assert generator.strangers(p | {"grammar_id": "past_tense"}, set(), h, known) == ["fekvő"]


def test_an_exercise_answered_wrong_comes_back_then_retires(conn, tmp_path):
    """Asked again the next time its point is due, first in line, to try the sentence
    whose answer was shown; retired after RETRIES misses, or at once when right."""
    seed(conn, tmp_path, known=True)
    item = add_ready(conn, "vowel_harmony")
    first = conn.execute("SELECT id FROM exercises").fetchone()[0]
    add_ready(conn, "vowel_harmony")                         # another, written later
    sched = srs.make_scheduler(fuzz=False)

    def answer(text):
        lesson = lessons.build(conn, item)
        lesson.shown_at = NOW
        lessons.record(conn, lesson, text, sched, NOW)
        return lesson.exercise_id

    def status(eid):
        return conn.execute("SELECT status FROM exercises WHERE id=?", (eid,)).fetchone()[0]

    assert answer("rossz") == first and status(first) == "ready"        # back
    assert selector.ready_exercise(conn, item) == first                 # first in line
    assert answer("rossz") == first and status(first) == "ready"        # once more
    assert answer("rossz") == first and status(first) == "used"         # retired
    second = selector.ready_exercise(conn, item)
    assert second != first and answer("kórházban") == second
    assert status(second) == "used"                                     # right: retired


def test_a_successful_retry_retires_help_but_does_not_count_as_recall(conn, tmp_path):
    seed(conn, tmp_path)
    sched = srs.make_scheduler(fuzz=False)
    item = add_ready(conn, "vowel_harmony")
    first = lessons.build(conn, item)
    lessons.record(conn, first, "rossz", sched, NOW)
    retry = lessons.build(conn, item)
    assert retry.reminder and retry.assisted
    lessons.record(conn, retry, retry.answer_first, sched, NOW)
    assert conn.execute("SELECT hint_used FROM reviews ORDER BY id DESC").fetchone()[0]
    assert "vowel_harmony" not in selector.recalled_points(conn)
    # A later return to this exact sentence is now a test of recall.
    later = lessons.build(conn, item, exercise_id=first.exercise_id)
    assert not later.assisted
    lessons.record(conn, later, later.answer_first, sched, NOW)
    assert "vowel_harmony" in selector.recalled_points(conn)


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_feedback_checks_the_word_in_the_blank_and_both_present_tables(conn):
    points = syllabus.load()
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    cards = {}
    for item, eid in conn.execute("SELECT item_id, id FROM exercises WHERE type='cloze_verb'"):
        lesson = lessons.build(conn, item, exercise_id=eid)
        cards[lesson.answer_first] = lesson

    def note(expected, typed):
        return lessons.ending_note(cards[expected], typed, conn)

    assert not note("tanulok", "tanulni")
    assert not note("tanulok", "-ni")
    assert not note("tanulok", "tanulxyzok")
    assert not note("beszélsz", "beszéltek")  # both present and past
    assert "Ettem: -tem is for I" in note("ettünk", "Este pizzát ettem.")
    assert not note("ettünk", "Este ettem valamit.")
    assert "with 'the'" not in note("Látok", "látunk")
    assert "For I (én): Látok" in note("Látok", "látunk")
    assert "Here it's the present tense: Látok" in note("Látok", "látom")
    assert "Here it's the present tense with 'the': Látom" in note("Látom", "látok")


def a_dictionary(idle=300.0):
    """A dictionary server of the test's own, and a way to move its clock on: no test
    waits out an idle time. Its answers are waited for as long as they take (the app's
    50 ms is for the GUI thread)."""
    from dateacher.grammar import feedback
    now = [1000.0]
    server = feedback.Server(idle=idle, limit=10, clock=lambda: now[0])

    def later(seconds):
        now[0] += seconds
        with server._cv:                    # as its wait running out would
            server._cv.notify_all()

    return server, later


@needs_hunspell
def test_the_form_dictionary_goes_one_idle_time_after_its_last_use(monkeypatch):
    """Loaded only around lessons: one idle time after its last use (not two) its memory
    goes back, and the next question that needs it loads it again."""
    released = []
    real = morph.release
    monkeypatch.setattr(morph, "release", lambda: (released.append(1), real()))
    server, later = a_dictionary(idle=300)
    assert server.released.is_set() and not server.ready.is_set()      # not before a lesson
    assert server.start().wait(10)
    assert "PRES_INDIC_INDEF_PL_3" in server.check(("számolnak",))[0][0]
    later(299)
    assert server.check(("számolnak",)) and not released                # there, and a use
    later(299)
    assert server.check(("számolnak",)) and not released                # 299 s after that one
    later(300)
    assert server.released.wait(10) and not server.ready.is_set() and released == [1]
    assert server.check(("számolnak",)) is None                         # gone: asked for again
    assert server.ready.wait(10) and server.check(("számolnak",))
    later(300)
    assert server.released.wait(10)                                     # and goes again


@needs_hunspell
def test_an_open_question_keeps_the_form_dictionary():
    server, later = a_dictionary(idle=300)
    window = object()
    server.hold(window)
    assert server.ready.wait(10)
    later(3600)                                                         # left open for an hour
    assert server.check(("számolnak",)) and not server.released.is_set()
    server.drop(window)                                                 # answered: idle from now
    later(299)
    assert server.check(("számolnak",))
    later(300)
    assert server.released.wait(10) and not server.ready.is_set()
    server.drop(window)                                                 # twice does no harm
    assert not server.ready.is_set()


@needs_hunspell
def test_a_question_left_open_is_still_explained(conn, tmp_path, monkeypatch):
    """A pop-up left open past the idle time lost its note on the first wrong answer: the
    dictionary had gone while the question was still there."""
    from dateacher.grammar import feedback
    server, later = a_dictionary(idle=300)
    monkeypatch.setattr(feedback, "_server", server)
    seed(conn, tmp_path)
    count = card(conn, "present_indefinite", present("számolnak", "számol", "A gyerekek ___."))
    window = object()
    lessons.question_open(window, count)
    assert server.ready.wait(10)
    later(3600)
    assert lessons.ending_note(count, "számolnál", conn).startswith(
        "Számolnál: -nál is for you (te) in the 'would' forms.")
    lessons.question_open(window, None)
    later(300)
    assert server.released.wait(10)


def heard(conn, lesson):
    """The exercise as a dictation: its sentence heard and typed whole."""
    conn.execute("UPDATE items SET fsrs_state='{}' WHERE id=?", (lesson.item_id,))
    conn.execute("UPDATE exercises SET audio_hash='clip.wav' WHERE id=?", (lesson.exercise_id,))
    dictation = lessons.build(conn, lesson.item_id, exercise_id=lesson.exercise_id, listen=True)
    assert dictation.mode == "listen"
    return dictation


WOULD_WAIT = ("Várnál: -nál is for you (te) in the 'would' forms. Here it's the present "
              "tense, for they (ők): várnak.")
WOULD_COUNT = ("Számolnál: -nál is for you (te) in the 'would' forms. Here it's the present "
               "tense, for they (ők): számolnak.")
WOULD_WILL = ("Fognál: -nál is for you (te) in the 'would' forms. Fog makes the future with "
              "the endings of the present tense, for they (ők): fognak.")
INTO_THE_HOSPITAL = "Kórházba means 'into' (-ba/-be); for 'in', it's kórházban (-ban/-ben)."


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_a_verbs_ending_is_never_explained_as_a_nouns(conn, tmp_path):
    """számolnál for számolnak was told "means 'at (someone's)' ... for 'to, for
    (someone)'": -nál and -nak read as a noun's endings. A verb's gap gets its form from
    the dictionary and the tables of endings, or nothing; a noun's gap keeps its note."""
    seed(conn, tmp_path)
    count = card(conn, "present_indefinite", present("számolnak", "számol", "A gyerekek ___."))
    assert lessons.ending_note(count, "számolnál", conn) == WOULD_COUNT
    # A verb point with no table of its own: still a verb, named from the other tables.
    will = card(conn, "future", present("fognak", "fog", "Ők ___ jönni."))
    assert lessons.ending_note(will, "fognál", conn) == WOULD_WILL
    # A copy of the syllabus without the tables: nothing, never a noun's ending.
    conn.execute("UPDATE grammar_points SET reminder='[]'")
    for lesson, typed in ((count, "számolnál"), (count, "A gyerekek számolnál."),
                          (will, "fognál")):
        assert lessons.ending_note(lesson, typed, conn) == ""
    # A noun's gap is still told what its ending says, typed whole or as the ending.
    hospital = card(conn, "case_inessive", cloze())
    assert lessons.ending_note(hospital, "kórházba", conn) == INTO_THE_HOSPITAL
    assert lessons.ending_note(hospital, "-ba", conn) == INTO_THE_HOSPITAL
    assert lessons.ending_note(hospital, "-ba") == INTO_THE_HOSPITAL      # no dictionary needed
    # With no database to ask about the point, the exercise's own type says it's a verb.
    assert lessons.ending_note(replace(count, exercise_type="cloze_verb"), "számolnál") == ""


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_dictation_explains_a_verb_as_the_written_exercise_does(conn, tmp_path, monkeypatch):
    """The same sentence heard and typed gave the noun's note, with the shipped
    syllabus: the dictation knew nothing of the word. It asks the dictionary now."""
    seed(conn, tmp_path)
    count = card(conn, "present_indefinite", present("számolnak", "számol", "A gyerekek ___."))
    assert lessons.ending_note(count, "számolnál", conn) == WOULD_COUNT
    dictation = heard(conn, count)
    assert dictation.point == "present_indefinite"
    assert lessons.ending_note(dictation, "A gyerekek számolnál.", conn) == WOULD_COUNT
    # várnak is also 'for the castle': it's the word the exercise practises, so the
    # lesson's point says it's the verb. With no point to go by, nothing is said.
    wait = heard(conn, card(conn, "present_indefinite",
                            present("várnak", "vár", "Ők is ___.")))
    assert wait.practises == "vár"
    assert lessons.ending_note(wait, "Ők is várnál.", conn) == WOULD_WAIT
    assert lessons.ending_note(replace(wait, point=""), "Ők is várnál.", conn) == ""
    # A noun in a dictation is still told what its ending says.
    park = heard(conn, card(conn, "present_indefinite",
                            present("számolnak", "számol", "A gyerekek a parkban ___.")))
    into = "Parkba means 'into' (-ba/-be); for 'in', it's parkban (-ban/-ben)."
    assert lessons.ending_note(park, "A gyerekek a parkba számolnak.", conn) == into
    # No dictionary to tell a verb from a noun: nothing, in either case.
    monkeypatch.setattr(lessons.feedback, "lookup", lambda *args, **kwargs: None)
    assert lessons.ending_note(dictation, "A gyerekek számolnál.", conn) == ""
    assert lessons.ending_note(park, "A gyerekek a parkba számolnak.", conn) == ""


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_a_word_read_two_ways_is_explained_only_where_the_exercise_practises_it(conn, tmp_path):
    """A parkban várnál for A parkban várnak, in a lesson on -ban/-ben, was told "Várnál
    means 'at (someone's)' ... for 'to, for (someone)', it's várnak": the lesson teaches
    a noun's endings, so the word was taken for a noun. Várnak is 'they wait' and 'for
    the castle'; the lesson's point settles that only for the word it practises."""
    seed(conn, tmp_path)
    in_the_park = heard(conn, card(conn, "case_inessive",
                                   present("parkban", "park", "A ___ várnak.")))
    assert in_the_park.practises == "park" and in_the_park.point == "case_inessive"
    assert lessons.ending_note(in_the_park, "A parkban várnál.", conn) == ""
    # Its own word is still explained, and so is the verb where the verb is practised.
    assert lessons.ending_note(in_the_park, "A parkba várnak.", conn) == (
        "Parkba means 'into' (-ba/-be); for 'in', it's parkban (-ban/-ben).")
    waiting = heard(conn, card(conn, "present_indefinite",
                               present("várnak", "vár", "A parkban ___.")))
    assert lessons.ending_note(waiting, "A parkban várnál.", conn) == WOULD_WAIT
    # A verb lesson's sentence that practises another word says nothing of várnak either,
    # and a castle is a noun where the castle is practised.
    count = heard(conn, card(conn, "present_indefinite",
                             present("számolnak", "számol", "Ők ___ és várnak.")))
    assert lessons.ending_note(count, "Ők számolnak és várnál.", conn) == ""
    castle = heard(conn, card(conn, "case_inessive", present("várnak", "vár", "A ___ adom.")))
    assert lessons.ending_note(castle, "A várnál adom.", conn) == (
        "Várnál means 'at (someone's)' (-nál/-nél); for 'to, for (someone)', it's várnak "
        "(-nak/-nek).")
    # A várnál várnak (they're waiting at the castle) has vár twice, the castle and the
    # verb. The practised word is the one where the gap was, not any word from vár.
    at_the_castle = heard(conn, card(conn, "proximity_cases",
                                     present("várnál", "vár", "A ___ várnak.")))
    assert (at_the_castle.practises, at_the_castle.practised_at) == ("vár", 1)
    assert lessons.ending_note(at_the_castle, "A várnál várnál.", conn) == ""
    assert lessons.ending_note(at_the_castle, "A várnak várnak.", conn) == (
        "Várnak means 'to, for (someone)' (-nak/-nek); for 'at (someone's)', it's várnál "
        "(-nál/-nél).")
    # With a word too many, nothing says which word stands where: no note on either.
    assert lessons.ending_note(at_the_castle, "A várnál most várnál.", conn) == ""


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_a_word_that_only_ends_like_a_nouns_ending_gets_no_note(conn, tmp_path):
    """Nagyra for nagyon in Péter kertje nagyon szép was told "Nagyra means 'onto' ...
    for 'on', it's nagyon": nagyon is 'very' there. A noun's note needs the dictionary
    to read both words as one word with those two endings, and no other way."""
    seed(conn, tmp_path)
    garden = heard(conn, card(conn, "possessive_sg",
                              present("kertje", "kert", "Péter ___ nagyon szép.")))
    assert lessons.ending_note(garden, "Péter kertje nagyra szép.", conn) == ""
    # Szépen is 'nicely' before it's 'on the nice one'.
    nicely = heard(conn, card(conn, "present_indefinite",
                              present("beszélsz", "beszél", "Szépen ___ magyarul.")))
    assert lessons.ending_note(nicely, "Szépre beszélsz magyarul.", conn) == ""
    # Not a word at all, as far as the dictionary knows: nothing either.
    assert lessons.ending_note(nicely, "Szépen beszélsz magyarulban.", conn) == ""


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
@pytest.mark.parametrize("sentence, typed, note", [
    ("Budapesten lakom.", "Budapestre lakom.",
     "Budapestre means 'to Budapest' (-ra/-re); for 'in Budapest', it's Budapesten "
     "(-on/-en/-ön/-n)."),
    ("Budapestről beszélünk.", "Budapestre beszélünk.",
     "Budapestre means 'to Budapest' (-ra/-re); for 'about Budapest', it's Budapestről "
     "(-ról/-ről)."),
    ("Budapestről jövök.", "Budapestre jövök.",
     "Budapestre means 'to Budapest' (-ra/-re); for 'from Budapest', it's Budapestről "
     "(-ról/-ről)."),
    ("Évának adom.", "Évánál adom.",
     "Évánál means 'at (someone's)' (-nál/-nél); for 'to, for (someone)', it's Évának "
     "(-nak/-nek)."),
    ("Ez Annának jó.", "Ez annánál jó.",              # typed without its capital
     "Annánál means 'at (someone's)' (-nál/-nél); for 'to, for (someone)', it's Annának "
     "(-nak/-nek)."),
    ("Ott vagyok Péternél.", "Ott vagyok Péternek.",
     "Péternek means 'to, for (someone)' (-nak/-nek); for 'at (someone's)', it's Péternél "
     "(-nál/-nél)."),
    ("Holnap Bécsbe megyek.", "Holnap Bécsben megyek.",
     "Bécsben means 'in' (-ban/-ben); for 'into', it's Bécsbe (-ba/-be)."),
    ("Kórházban dolgozik.", "kórházba dolgozik.",     # a capital that only starts a sentence
     "Kórházba means 'into' (-ba/-be); for 'in', it's Kórházban (-ban/-ben)."),
])
def test_a_names_ending_is_explained_in_a_dictation(conn, tmp_path, sentence, typed, note):
    """Budapestre for Budapesten got no note: the words were asked in small letters, and
    the dictionary knows a name only with its capital."""
    seed(conn, tmp_path)
    lesson = heard(conn, card(conn, "present_indefinite",
                              present("számolnak", "számol", "A gyerekek ___.")))
    lesson = replace(lesson, accepted=[sentence])
    assert lessons.ending_note(lesson, typed, conn) == note


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_dictation_explains_an_owners_ending_as_the_written_exercise_does(conn, tmp_path):
    """Kávéd for kávém was explained in the written exercise and not when the sentence
    was heard: only a verb's form was looked for in a whole answer."""
    seed(conn, tmp_path)
    yours = "Kávéd: -d is for your (te). For my: kávém."
    coffee = card(conn, "possessive_sg", present("kávém", "kávé", "Ez az én ___."))
    assert lessons.ending_note(coffee, "kávéd", conn) == yours
    assert lessons.ending_note(heard(conn, coffee), "Ez az én kávéd.", conn) == yours
    shoe = card(conn, "possessive_sg", present("cipőd", "cipő", "Hol van a ___?"))
    mine = lessons.ending_note(shoe, "cipőm", conn)
    assert mine.startswith("Cipőm: -m is for my") and mine.endswith(": cipőd.")
    assert lessons.ending_note(heard(conn, shoe), "Hol van a cipőm?", conn) == mine


@needs_hunspell
@pytest.mark.usefixtures("form_dictionary")
def test_the_futures_helper_isnt_called_the_present_tense(conn, tmp_path):
    """Fognám for fogom in Meg fogom kérdezni (I'll ask him) was told "Here it's the
    present tense with 'the': fogom", in a sentence about the future. Fog's forms are
    the present tense's, and what they make is the future: the note says both."""
    seed(conn, tmp_path)
    ask = card(conn, "future", present("fogom", "fog", "Meg ___ kérdezni."))
    will = ("Fognám: -nám is for I (én) in the 'would' forms. Fog makes the future with "
            "the endings of the present tense with 'the': fogom.")
    assert lessons.ending_note(ask, "fognám", conn) == will
    assert lessons.ending_note(heard(conn, ask), "Meg fognám kérdezni.", conn) == will
    assert lessons.ending_note(ask, "fogok", conn) == (
        "Fogok: -ok is for I (én) in the present tense. Fog makes the future with the "
        "endings of the present tense with 'the': fogom.")
    # The future said with the present (Holnap indulok) is the present tense, as taught.
    leave = card(conn, "future", present("indulok", "indul", "Holnap ___."))
    assert lessons.ending_note(leave, "indulnék", conn).endswith(
        "Here it's the present tense: indulok.")
    # In another lesson's sentence fog may be 'hold' as well as 'will': no tense is named.
    other = heard(conn, card(conn, "present_indefinite",
                             present("számolok", "számol", "Én ___, és meg fogom kérdezni.")))
    assert lessons.ending_note(other, "Én számolok, és meg fognám kérdezni.", conn) == ""
    # The shipped syllabus names the helper, and only with what it makes.
    future = next(p for p in syllabus.load() if p.key == "future")
    assert (future.reminder_helper, future.reminder_name) == ("fog", "the future")


def test_a_helper_needs_what_it_makes(tmp_path):
    path = tmp_path / "syllabus.yaml"
    path.write_text("- id: future\n  rule: fog and the -ni form\n  reminder_helper: fog\n",
                    "utf-8")
    with pytest.raises(syllabus.SyllabusError, match="reminder_helper needs a reminder_name"):
        syllabus.load(path)


def test_every_ending_explained_has_its_name_in_the_dictionary():
    """The dictionary's name for each of the endings the notes explain (feedback.CASES)
    is that ending's first form in endings.ENDINGS: neither list has one the other lacks."""
    from dateacher import endings
    from dateacher.grammar import feedback
    assert sorted(feedback.CASES.values()) == sorted(forms[0] for forms, _ in endings.ENDINGS)
    assert endings.ending("kertben") == "ban" and endings.ending("Évának") == "nak"
    assert endings.ending("kert") is None


@needs_hunspell
@pytest.mark.parametrize("word, read", [
    ("parkban", {"case:ban"}), ("Budapesten", {"case:on"}), ("számolnak", {"verb"}),
    ("kávém", {"owner"}), ("orvosnál", {"case:nál"}), ("betegnek", {"case:nak"}),
    ("várnak", {"verb", "case:nak"}), ("nagyon", {"other", "case:on"}),
    ("szépen", {"other", "case:on"}), ("magyarul", {"other"}), ("budapesten", set()),
])
def test_the_ways_the_dictionary_reads_a_word(word, read):
    """One way, and its ending can be explained; two, and nothing in the word says which."""
    from dateacher.grammar import feedback
    assert feedback.kinds(morph.checker().analyze(word)) == read


def test_a_missing_dictionary_never_guesses_the_form(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path)
    lesson = card(conn, "present_indefinite", present("tanulok", "tanul", "Én ___."))
    monkeypatch.setattr(lessons.feedback, "check", lambda *args: None)
    assert not lessons.ending_note(lesson, "tanulni", conn)
