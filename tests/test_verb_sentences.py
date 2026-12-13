# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import threading
from pathlib import Path

from conftest import in_trouble
from dateacher import config
from dateacher.ai import roles
from dateacher.ai.client import Reply
from dateacher.grammar import syllabus, validator, verb_sentences
from dateacher.grammar.verbs import stage_forms


def test_new_context_respects_the_form_vocabulary_and_checker(conn, monkeypatch):
    cfg = config.Config()
    path = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    f = stage_forms(1)[0]
    stop = threading.Event()

    def generate():
        return verb_sentences.write(path, cfg, f, ["vowel choice"], stop)

    syllabus.sync(conn, syllabus.load())
    assert "Grammar lessons" in generate()
    in_trouble(conn, f.point)
    monkeypatch.setattr(roles, "key_state", lambda p: True)
    # The trainer's own verb needs no gloss: it is on the screen with its meaning, and
    # most of its verbs aren't among a beginner's words.
    p = {"prompt_hu": "Most ___. (tanul)", "base_form": "tanul", "base_gloss": "learn",
         "accepted_answers": ["tanulok"], "full_sentence_hu": "Most tanulok.",
         "prompt_en": "I'm learning now.", "task_en": "Use tanul for I.",
         "new_words": [], "content_words": ["tanul"]}
    calls = []
    monkeypatch.setattr(verb_sentences, "complete_json", lambda *a, **k: calls.append(1))
    # Like the other exercises, a sentence waits for nouns and verbs to build it from:
    # nothing is asked (or paid for) before.
    assert "0 so far, they start at 5" in generate() and not calls
    for n, word in enumerate(("ház", "kert", "orvos", "bolt", "város")):
        conn.execute("INSERT INTO vocab(key, hu, en, pos, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', 'noun', 1, 'x', 'x')", (f"k{n}", word))

    def writer(model, system, prompt, schema, **options):
        calls.append(prompt)
        return Reply(p, model, 1)

    passed = dict(grammatical=True, natural=True, matches_grammar_point=True,
                  explanation_right=True)
    monkeypatch.setattr(verb_sentences, "complete_json", writer)
    monkeypatch.setattr(validator, "validate", lambda *a, **k: Reply(passed, "other", 1))
    assert generate() == verb_sentences.Sentence("Most ___.", p["prompt_en"], "Most tanulok.",
                                                 True)
    assert "vowel choice" in calls[0] and "must be tanulok" in calls[0]
    assert "Leave out the subject pronoun" in calls[0] and "really say" in calls[0]
    passed["explanation_right"] = False         # the trainer never shows the explanation
    assert isinstance(generate(), verb_sentences.Sentence)
    passed["natural"] = False
    assert generate() == verb_sentences.REJECTED
    cfg.ai.validator = ""
    assert not generate().checked
    p["accepted_answers"] = ["tanulok", "tanulsz"]          # another person fits too
    assert generate() == verb_sentences.REJECTED
    # A spelling the trainer doesn't teach (mégy beside mész) doesn't lose the sentence,
    # and neither does a long explanation, which the trainer never shows.
    p.update(accepted_answers=["tanulok", "tanulók"], explanation="word " * 60)
    assert isinstance(generate(), verb_sentences.Sentence)
    p.pop("explanation")
    p.update(accepted_answers=["tanulok"], prompt_hu="A parkban ___. (tanul)",
             full_sentence_hu="A parkban tanulok.", content_words=["park", "tanul"])
    assert generate() == verb_sentences.REJECTED
    stop.set()
    assert not generate()
    assert len(calls) == 7
