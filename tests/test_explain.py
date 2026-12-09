# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The AI's fuller explanation of a card: what it's asked, what's kept, how it shows."""
from conftest import magyarok
from dateacher import explain, lessons
from dateacher.ai import client
from dateacher.anki import importer
from test_grammar import needs_hunspell


class NoMedia:
    def media_bytes(self, name):
        return None


def word_lesson(conn, tmp_path):
    importer.import_notes(conn, [magyarok(1, "kutya", "~k", "dog",
                                          "A kutya ugat.<br>The dog barks.")],
                          NoMedia(), tmp_path / "m")
    item = conn.execute("SELECT id FROM items WHERE direction='en_hu'").fetchone()[0]
    return lessons.build(conn, item)


def test_the_prompt_says_what_was_asked_and_what_was_shown(conn, tmp_path):
    lesson = word_lesson(conn, tmp_path)
    prompt = explain.prompt_for(lesson)
    assert "It asked:" in prompt and "The answer: kutya" in prompt
    assert "Forms: ~k" in prompt                 # what the card already showed
    assert explain.key_for(conn, lesson) == f"vocab:{lesson.vocab_id}"


def test_kept_once_per_card_and_shown_escaped(conn, tmp_path):
    lesson = word_lesson(conn, tmp_path)
    key = explain.key_for(conn, lesson)
    assert explain.cached(conn, key) is None
    data = {"meaning": "a <dog>", "structure": "kutya", "examples": [], "watch_out": " "}
    explain.save(conn, key, data, "anthropic:x")
    assert explain.cached(conn, key) == data
    shown = explain.render(data)
    assert "a &lt;dog&gt;" in shown and "Examples" not in shown and "Watch out" not in shown


@needs_hunspell
def test_examples_the_dictionary_rejects_are_left_out(monkeypatch):
    reply = client.Reply({"meaning": "m", "structure": "s", "watch_out": "",
                          "examples": [{"hu": "A kutya ugat.", "en": "The dog barks."},
                                       {"hu": "A kutyya ugatt.", "en": "(misspelt)"}]},
                         "anthropic:x", 1.0)
    monkeypatch.setattr(explain, "complete_json", lambda *a, **k: reply)
    data, model = explain.ask("anthropic:x", "prompt")
    assert [e["hu"] for e in data["examples"]] == ["A kutya ugat."] and model == "anthropic:x"


def closed_objects(schema) -> bool:
    """Every object says additionalProperties: false (Anthropic refuses the schema
    otherwise)."""
    if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
        return False
    subs = list(schema.get("properties", {}).values()) + [schema.get("items", {})]
    return all(closed_objects(s) for s in subs if s)


def test_the_answer_schema_is_one_the_api_accepts():
    assert closed_objects(explain.SCHEMA)


def test_correcting_a_card_drops_its_explanation(conn, tmp_path):
    from dateacher import corrections
    from dateacher.grammar import review
    from test_reliable import flagged_exercise
    lesson = word_lesson(conn, tmp_path)
    key = explain.key_for(conn, lesson)
    data = {"meaning": "kutya means cat.", "structure": "", "examples": [], "watch_out": ""}
    explain.save(conn, key, data, "m")
    corrections.set_fields(conn, lesson.vocab_id, {"en": "dog, hound"}, "user")
    assert explain.cached(conn, key) is None            # the next Explain asks again
    explain.save(conn, key, data, "m")
    corrections.undo(conn, lesson.vocab_id)
    assert explain.cached(conn, key) is None

    eid = flagged_exercise(conn, tmp_path / "e")
    explain.save(conn, f"exercise:{eid}", data, "m")
    (entry,) = review.open_entries(conn)
    review.edit(conn, entry, {"explanation": "Back vowels take -ban."})
    assert explain.cached(conn, f"exercise:{eid}") is None
