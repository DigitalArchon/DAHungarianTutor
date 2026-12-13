# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import threading
from pathlib import Path

import pytest

from conftest import in_trouble
from dateacher import config
from dateacher.ai import roles
from dateacher.ai.client import Reply
from dateacher.grammar import syllabus, validator, verb_sentences
from dateacher.grammar.verbs import forms, stage_forms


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
    p.update(accepted_answers=["tanulok", "unlisted"])
    assert generate() == verb_sentences.REJECTED
    p.update(accepted_answers=["tanulok"], explanation="word " * 60)
    assert isinstance(generate(), verb_sentences.Sentence)
    p.pop("explanation")
    p.update(accepted_answers=["tanulok"], prompt_hu="A parkban ___. (tanul)",
             full_sentence_hu="A parkban tanulok.", content_words=["park", "tanul"])
    assert generate() == verb_sentences.REJECTED
    stop.set()
    assert not generate()
    assert len(calls) == 8


@pytest.mark.parametrize("word, extra, missing, ok", [
    ("mész", ["mégy"], [], True),
    ("mész", [], ["Mégy"], True),
    ("mész", [], ["Mész"], True),
    ("tanulok", [], ["tanulsz"], False),
    ("tanulok", [], ["mégy"], False),
    ("találok", [], ["találom"], False),
    ("találok", ["találom"], [], False),
])
def test_checker_sees_the_displayed_cue_and_flags_competing_answers(
        conn, monkeypatch, word, extra, missing, ok):
    f = next(f for f in forms() if f.word == word)
    syllabus.sync(conn, syllabus.load())
    in_trouble(conn, f.point)
    for w in ("ház", "kert", "orvos", "bolt", "város"):
        conn.execute("INSERT INTO vocab(key, hu, en, pos, known, created_at, updated_at) "
                     "VALUES(?, ?, 'x', 'noun', 1, 'x', 'x')", (w, w))
    path = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    prompt, en = {"mész": ("Mikor ___ a boltba?", "When are you going to the shop?"),
                  "tanulok": ("Most ___.", "I'm learning now."),
                  "találok": ("Nem ___ boltot.", "I can't find a shop.")}[word]
    data = dict(prompt_hu=f"{prompt} ({f.base})", base_form=f.base, base_gloss=f.gloss,
                full_sentence_hu=prompt.replace("___", word), prompt_en=en,
                accepted_answers=[word, *extra], new_words=[], content_words=[f.base],
                explanation="hidden explanation", hint="hidden hint")
    monkeypatch.setattr(roles, "key_state", lambda _: True)
    monkeypatch.setattr(verb_sentences, "complete_json", lambda *a, **k: Reply(data, "x", 1))
    seen = []

    def check(model, system, user, schema, **options):
        seen.append(user)
        return Reply(dict(grammatical=True, natural=True, matches_grammar_point=True,
                          explanation_right=False, answers_complete=not missing,
                          missing_answers=missing), model, 1)

    monkeypatch.setattr(validator, "complete_json", check)
    result = verb_sentences.write(path, config.Config(), f, [], threading.Event())
    if extra and not ok:
        assert not seen
    else:
        assert f"{f.time} · {f.base} ({f.gloss}) · {f.who}" in seen[0]
        assert "hidden" not in seen[0] and "mégy" not in seen[0]
    if ok:
        assert result == verb_sentences.Sentence(prompt, en, data["full_sentence_hu"], True)
        assert not f.accepts("mégy")
    else:
        assert result == verb_sentences.REJECTED
