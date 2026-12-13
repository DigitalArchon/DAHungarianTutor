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
    p = {"prompt_hu": "Most ___. (tanul)", "base_form": "tanul", "base_gloss": "learn",
         "accepted_answers": ["tanulok"], "full_sentence_hu": "Most tanulok.",
         "prompt_en": "I'm learning now.", "task_en": "Use tanul for I.",
         "new_words": [{"hu": "tanul", "en": "learn"}], "content_words": ["tanul"]}
    calls = []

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
    passed["natural"] = False
    assert generate() == verb_sentences.REJECTED
    cfg.ai.validator = ""
    assert not generate().checked
    p["accepted_answers"] = ["tanulok", "tanulsz"]
    assert generate() == verb_sentences.REJECTED
    p.update(accepted_answers=["tanulok"], prompt_hu="A kertben ___. (tanul)",
             full_sentence_hu="A kertben tanulok.", content_words=["kert", "tanul"])
    assert generate() == verb_sentences.REJECTED
    stop.set()
    assert not generate()
    assert len(calls) == 5
