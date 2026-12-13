# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Answers that are nearly right: an ending's other form (-hoz for -höz) is the wrong
ending, not an accent; a word said to someone else is not "another word that means it
too"; and a typing slip on a word card is asked again once."""
import json

import pytest

from conftest import easy
from dateacher import lessons
from dateacher.anki import importer
from dateacher.grammar import course, syllabus
from test_gui import ctl  # noqa: F401 - the lesson controller fixture


class NoMedia:
    def media_bytes(self, name):
        return None


@pytest.fixture
def synced(conn):
    points = syllabus.load()
    syllabus.sync(conn, points)
    syllabus.sync_examples(conn, points)
    return conn


def _question(conn, point, answer):
    item = course.item_for(conn, point)
    for eid, payload in conn.execute("SELECT id, payload FROM exercises WHERE item_id=?",
                                     (item,)):
        if json.loads(payload)["accepted_answers"][0] == answer:
            return lessons.build(conn, item, exercise_id=eid)
    raise LookupError(answer)


@pytest.mark.parametrize("point, right, typed", [
    ("vowel_harmony", "hölgyhöz", "hölgyhoz"),
    ("vowel_harmony", "hölgyhöz", "hoz"),                  # just the ending
    ("vowel_harmony", "hölgyhöz", "Megyek a hölgyhoz."),   # the whole sentence
    ("vowel_harmony", "tanárnőhöz", "tanárnőhoz"),
    ("plural_k", "sörök", "sörok"),
    ("present_indefinite", "ülök", "ülok"),
    ("present_indefinite", "ültök", "-tok"),
    ("case_elative", "liftből", "liftból"),
    ("case_elative", "boltból", "boltből"),
])
def test_an_endings_other_form_is_wrong_not_an_accent(synced, point, right, typed):
    """hölgyhoz was "Accents: hölgyhöz" and scheduled as remembered, while hölgyhez was
    wrong: both are the wrong form of the ending the question asks for."""
    lesson = _question(synced, point, right)
    g = lessons.grade_answer(lesson, typed)
    assert g.result == "wrong" and right in g.expected
    note = lessons.ending_note(lesson, typed, synced)
    assert note.startswith("You typed -") and "not just an accent" in note
    assert f"it's -{lessons.other_form(lesson, typed)[1]}:" in note


@pytest.mark.parametrize("point, right, typed", [
    ("vowel_harmony", "hölgyhöz", "holgyhoz"),        # no accents anywhere: says nothing
    ("vowel_harmony", "kerítéshez", "keriteshez"),
    ("case_elative", "liftből", "liftbol"),           # neither form of the ending
    ("case_elative", "boltból", "boltbol"),
    ("case_inessive", "szobában", "szobaban"),
    ("present_indefinite", "várok", "varok"),
])
def test_accents_left_off_are_still_an_accent_slip(synced, point, right, typed):
    lesson = _question(synced, point, right)
    assert lessons.grade_answer(lesson, typed).result == "accent"
    assert lessons.other_form(lesson, typed) is None


def test_the_right_form_and_another_ending_are_graded_as_before(synced):
    lesson = _question(synced, "vowel_harmony", "hölgyhöz")
    assert lessons.grade_answer(lesson, "hölgyhöz").result == "correct"
    assert lessons.grade_answer(lesson, "höz").result == "correct"
    assert lessons.grade_answer(lesson, "hölgyhez").result == "wrong"
    assert "not just an accent" not in lessons.ending_note(lesson, "hölgyhez", synced)


def test_the_two_choices_end_in_their_own_marks(synced):
    """Not "Hogy vagy? or Hogy van??"."""
    tasks = [json.loads(p)["task_en"] for (p,) in synced.execute(
        "SELECT payload FROM exercises WHERE type='situation'")]
    assert tasks and all(t.startswith("Which would you say: ") for t in tasks)
    assert not [t for t in tasks if t.endswith(("??", "!?", ".?"))]
    assert "Which would you say: Hogy vagy? or Hogy van?" in tasks


def test_a_reply_cards_explanation_names_no_choice_that_wasnt_offered():
    why = "A greeting gets the same greeting back. Viszontlátásra! is for leaving."
    others = ["Viszontlátásra!", "Szívesen.", "Nem tudom.", "Igen."]
    assert lessons._about_shown(why, "Viszontlátásra!", others) == why
    assert lessons._about_shown(why, "Igen.", others) == "A greeting gets the same greeting back."
    plain = "Thanks gets Szívesen: 'gladly', the usual 'you're welcome'."
    assert lessons._about_shown(plain, "Igen.", ["Nem tudom.", "Igen."]) == plain


# -- another word, said to someone else ----------------------------------------------------

def _greetings(conn, tmp_path):
    importer.import_notes(conn, [
        easy(10, "Szia!", "Hi!"), easy(11, "Sziasztok!", "Hi!"),
        easy(12, "Viszontlátásra!", "Goodbye!"), easy(13, "Viszlát!", "Bye!"),
        easy(14, "Köszönöm szépen.", "Thank you very much.")], NoMedia(), tmp_path / "m")
    for key, en, meanings in (
            ("szia", "Hi! / Bye! (informal, to one person)", ["Hello!", "Goodbye!"]),
            ("sziasztok", "Hi! / Bye! (informal, to several people)", ["Hello!", "Goodbye!"]),
            ("viszontlátásra", "Goodbye! (polite)", ["Bye!"]),
            ("viszlát", "Bye! (casual)", ["Goodbye!"])):
        conn.execute("UPDATE vocab SET en=?, meanings=? WHERE key=?",
                     (en, json.dumps(meanings), key))
    conn.commit()


def _card(conn, key, direction="en_hu"):
    item = conn.execute("SELECT id FROM items WHERE direction=? AND ref_id="
                        "(SELECT id FROM vocab WHERE key=?)", (direction, key)).fetchone()[0]
    return lessons.build(conn, item)


def test_a_word_said_to_someone_else_doesnt_mean_that_too(conn, tmp_path):
    """Viszontlátásra! typed for "Hi! / Bye! (informal, to several people)" was told it
    "means that too": it's a polite goodbye. Nor does Szia!, said to one person."""
    _greetings(conn, tmp_path)
    several = _card(conn, "sziasztok")
    assert lessons.rival(conn, several, "Viszontlátásra!") is None
    assert lessons.rival(conn, several, "Szia!") is None
    assert lessons.rival(conn, _card(conn, "szia"), "Viszlát!") == "Viszlát!"      # both casual
    assert lessons.rival(conn, _card(conn, "viszontlátásra"), "Viszlát!") is None


# -- a typing slip ---------------------------------------------------------------------------

def test_one_keystroke_from_right_is_a_typing_slip(conn, tmp_path):
    _greetings(conn, tmp_path)
    several = _card(conn, "sziasztok")
    for typed in ("Szisztok!", "Sziaasztok", "Sziastzok!", "sziasztk", "szisztok"):
        assert lessons.typing_slip(conn, several, typed), typed
    for typed in ("Sziasztok!", "Szia!", "Sziasztek", "Szaztok", "kutya", ""):
        assert not lessons.typing_slip(conn, several, typed), typed
    english = _card(conn, "köszönöm szépen", "hu_en")
    assert lessons.typing_slip(conn, english, "thnak you very much")
    assert lessons.typing_slip(conn, english, "Thank yuo very much.")
    assert not lessons.typing_slip(conn, english, "thanks")
    assert not lessons.typing_slip(conn, _card(conn, "szia"), "Sza!")       # too short a word


def test_a_grammar_question_has_no_typing_slips(synced):
    lesson = _question(synced, "vowel_harmony", "kerítéshez")
    assert not lessons.typing_slip(synced, lesson, "kerítéshe")


@pytest.fixture
def greeted(ctl, tmp_path):  # noqa: F811
    _greetings(ctl.conn, tmp_path)
    return ctl


def test_a_typing_slip_is_asked_again_once_and_the_answer_not_shown(greeted, monkeypatch):
    from dateacher.gui import app as app_module
    c = greeted
    monkeypatch.setattr(app_module.ai_keys, "peek", lambda provider: False)
    reviews = "SELECT count(*) FROM reviews"
    before = c.conn.execute(reviews).fetchone()[0]
    c._present(_card(c.conn, "sziasztok"))
    c.window.answer.setText("Szisztok!")
    c.window._enter()
    assert not c.window.answered and not c.window.waiting
    assert "typing slip" in c.window.result.text() and "Sziasztok" not in c.window.result.text()
    assert c.conn.execute(reviews).fetchone()[0] == before          # nothing recorded yet
    c.window.answer.setText("Sziasztok!")
    c.window._enter()
    assert c.window.answered and c.window.result.property("grade") == "correct"
    # A second slip on the same card is graded as it is.
    c._close_lesson()
    c._present(_card(c.conn, "sziasztok"))
    c.window.answer.setText("Szisztok!")
    c.window._enter()
    assert not c.window.answered
    c.window.answer.setText("Sziastok!")
    c.window._enter()
    assert c.window.answered and c.window.result.property("grade") == "wrong"


# -- with the AI on ----------------------------------------------------------------------------

def test_a_translations_question_is_the_sentence_alone():
    """The AI wrote 'Translate into Hungarian: "Sorry, Anna isn't in."' as the sentence, and
    the lesson says "Say it in Hungarian" under it."""
    from dateacher.textnorm import sentence_asked
    for written, sentence in [
            ('Translate into Hungarian: "Sorry, Anna isn\'t in. Are you Péter?"',
             "Sorry, Anna isn't in. Are you Péter?"),
            ("Translate: Yes, you (all) are here, Péter isn't here.",
             "Yes, you (all) are here, Péter isn't here."),
            ("Translate into Hungarian: Yes, they say hello too.", "Yes, they say hello too."),
            ("Please translate this to Hungarian - I'm in the shop.", "I'm in the shop."),
            ("I'm in the shop.", "I'm in the shop."),
            ('"Translate" is a verb.', '"Translate" is a verb.'),
            ("'Yes,' she said.", "'Yes,' she said.")]:
        assert sentence_asked(written) == sentence


def test_an_exercise_written_with_its_instruction_is_asked_without_it(synced):
    item = course.item_for(synced, "van_nincs")
    payload = {"type": "translation", "grammar_id": "van_nincs", "prompt_hu": "",
               "prompt_en": "Translate into Hungarian: Yes, they say hello too.",
               "full_sentence_hu": "Igen, ők is köszönnek.", "base_form": "", "task_en": "",
               "accepted_answers": ["Igen, ők is köszönnek."], "new_words": [],
               "content_words": [], "hint": "", "explanation": ""}
    eid = synced.execute(
        "INSERT INTO exercises(item_id, type, payload, status, generator_model, created_at) "
        "VALUES(?, 'translation', ?, 'ready', 'anthropic:x', 'x')",
        (item, json.dumps(payload))).lastrowid
    lesson = lessons.build(synced, item, exercise_id=eid)
    assert lesson.prompt == "Yes, they say hello too." and lesson.en == lesson.prompt
    assert lesson.instruction.endswith("Say it in Hungarian")
    assert "Translate into Hungarian (practising" in lesson.ai_task
    assert lesson.ai_task.endswith(": Yes, they say hello too.")


def test_the_graders_explanation_isnt_said_twice(synced):
    """The app's note on the ending typed, then the AI grader saying the same: "Autóba means
    'into' (-ba/-be); for 'in', it's autóban" twice over."""
    from dateacher import srs
    lesson = _question(synced, "case_inessive", "szobában")
    lesson.shown_at = None
    said = "'Szobába' means into the room. For in the room: szobában."
    lessons.record(synced, lesson, "szobába", srs.make_scheduler(fuzz=False), result="wrong",
                   grader_model="anthropic:x", explanation=said)
    assert lesson.explanation == said
    again = _question(synced, "case_inessive", "szobában")
    lessons.record(synced, again, "szobába", srs.make_scheduler(fuzz=False))    # no grader
    assert again.explanation.startswith("Szobába means 'into'")


def test_a_grader_thinking_aloud_isnt_shown():
    from dateacher.grammar import grader
    aloud = ("Small spelling slip: it's written with one s and two... actually just one "
             "'sz': Viszlát!")
    assert grader.said(aloud) == ""
    assert grader.said("  Small typo: you dropped the 'a' after L.  ") == (
        "Small typo: you dropped the 'a' after L.")
    assert grader.said("Use -ban... and keep the accent.") == "Use -ban... and keep the accent."
    assert "never correct yourself" in grader.SYSTEM
