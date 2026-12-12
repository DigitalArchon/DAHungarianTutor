# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the build tools share (tools/buildtools.py): another cache, a cap on AI calls,
and downloads that stay on https."""
from __future__ import annotations

import json
import sys
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import buildtools  # noqa: E402


def test_another_cache_moves_every_cached_path_and_nothing_else(tmp_path, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    namespace = {"CACHE": old, "OUT": old / "deck", "LIST": old / "levels" / "1.json",
                 "DECK": tmp_path / "repo" / "deck.jsonl", "N": 3}
    buildtools.relocate(namespace, old, new)
    assert namespace == {"CACHE": new, "OUT": new / "deck", "LIST": new / "levels" / "1.json",
                         "DECK": tmp_path / "repo" / "deck.jsonl", "N": 3}
    assert str(new) in capsys.readouterr().out


def test_the_cache_is_the_environments_or_the_users(monkeypatch, tmp_path):
    monkeypatch.setenv("DATEACHER_BUILD_CACHE", str(tmp_path))
    assert buildtools.default_cache() == tmp_path
    monkeypatch.delenv("DATEACHER_BUILD_CACHE")
    assert buildtools.default_cache() == Path.home() / ".cache" / "dateacher-build"


def test_ai_calls_stop_at_the_limit(monkeypatch):
    from dateacher.ai import client
    calls = []
    monkeypatch.setattr(client, "complete_json", lambda *a, **kw: calls.append(a) or "reply")
    monkeypatch.setattr(buildtools, "budget", buildtools._Budget())
    buildtools.budget.limit = 2
    assert buildtools.complete_json("m", "system", "user", {}) == "reply"
    assert buildtools.complete_json("m", "system", "user", {}) == "reply"
    with pytest.raises(buildtools.CallLimit, match="limit of 2 AI calls"):
        buildtools.complete_json("m", "system", "user", {})
    assert len(calls) == 2                        # the third was never made


def test_downloads_are_https_and_stay_https_through_a_redirect():
    with pytest.raises(ValueError, match="not https"):
        buildtools.https_open("http://example.org/file", timeout=1)
    handler = buildtools._HttpsOnly()
    request = urllib.request.Request("https://example.org/file")
    with pytest.raises(urllib.error.URLError, match="away from https"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.org/file")
    follow = handler.redirect_request(request, None, 302, "Found", {},
                                      "https://mirror.example.org/file")
    assert follow.full_url == "https://mirror.example.org/file"


def test_export_preserves_reviewed_phrasebook_cards_even_with_an_empty_cache(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import build_phrasebook_fixes as builder

    from dateacher.courses import phrasebook

    shipped = phrasebook.fixes()
    keys = ["2058c36c2cafb970", "8dbf8ad5debaeb24", "7bbc06ab88688d86", "759716cbd3062782"]
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    monkeypatch.setattr(builder, "OUT", tmp_path)
    monkeypatch.setattr(builder, "WRITTEN", tmp_path / "empty")
    monkeypatch.setattr(builder, "FIXES", tmp_path / "fixes.jsonl")
    builder.export([SimpleNamespace(key=k, n=n, hu="", en="") for n, k in enumerate(keys)])
    _, *rows = map(json.loads, builder.FIXES.read_text().splitlines())
    assert rows == [shipped[k] for k in keys]
    assert rows[0]["cards"][0]["hu"] == "Nyitvatartás"
    assert all(r["reverse"] for r in rows[1:])


def _export_one(tmp_path, monkeypatch, card: dict):
    """Export an invented row, with `card` as the model wrote it; the fixes written."""
    import json

    import build_phrasebook_fixes as builder

    from dateacher.courses import phrasebook

    row = phrasebook.Row(0, 1, "A bagoly a bal ágon alszik.",
                         "The owl sleeps on the high/low branch.")
    written = tmp_path / "written.jsonl"
    written.write_text(json.dumps({"n": 0, "drop": False, "problems": [],
                                   "cards": [{"forms": [row.hu], "note": "", **card}]}) + "\n")
    (tmp_path / "reviewed.jsonl").write_text("")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    monkeypatch.setattr(builder, "OUT", tmp_path)
    monkeypatch.setattr(builder, "WRITTEN", written)
    monkeypatch.setattr(builder, "REVIEWED", tmp_path / "reviewed.jsonl")
    monkeypatch.setattr(builder, "FIXES", tmp_path / "fixes.jsonl")
    builder.export([row])
    _, fix = map(json.loads, builder.FIXES.read_text().splitlines())
    return row, fix["cards"][0]


def test_phrasebook_export_keeps_the_books_words_as_their_places(tmp_path, monkeypatch):
    from dateacher.courses import phrasebook

    row, card = _export_one(tmp_path, monkeypatch,
                            {"en": "The owl sleeps on the high branch."})
    assert "en" not in card and "owl sleeps" not in json_text(card)
    assert phrasebook.cards([row], {row.key: {"row": row.key, "cards": [card]}})[0]["en"] \
        == "The owl sleeps on the high branch."
    # An English of DATeacher's own ships as it is.
    _, card = _export_one(tmp_path, monkeypatch, {"en": "The owl naps on a branch."})
    assert card["en"] == "The owl naps on a branch." and "en_parts" not in card


def test_phrasebook_export_refuses_own_words_that_repeat_the_book(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="row 0: note"):
        _export_one(tmp_path, monkeypatch,
                    {"en": "", "note": "As in: the owl sleeps on the branch."})
    assert not (tmp_path / "fixes.jsonl").exists()


def json_text(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False)


def test_phrasebook_export_matches_a_numeric_suffix_with_either_pdf_spacing():
    import build_phrasebook_fixes as builder
    for form in ("A 87-es robog.", "A 87 -es robog."):
        assert builder.positions("A 87 -es robog.", form) == [0, 1, 2, 3]
        assert builder.positions("A 87-es robog.", form) == [0, 1, 2]
    assert builder.positions("A 87-es robog.", "A 87 robog.") is None


def _published(*lines: str):
    import build_addon_fixes as fixes
    out = fixes.Published()
    for line in lines:
        out.add(fixes.norm(line))
        words = fixes.norm(line).split()
        out.runs.update(tuple(words[i:i + fixes.RUN_WORDS])
                        for i in range(len(words) - fixes.RUN_WORDS + 1))
    return out


def test_an_add_on_fix_that_copies_a_deck_lightly_changed_is_caught():
    import build_addon_fixes as fixes
    # An invented deck line, with an English that runs on after its sentence.
    published = _published("A kék hajó lassan úszik a csendes tavon.",
                           "The blue boat floats slowly across the quiet lake at dawn")
    assert fixes.copied({"hu": "A kék hajó lassan úszik a csendes tavon.", "en": "x"},
                        published)
    # One word changed: still six words in a row of the deck's.
    assert fixes.copied({"hu": "Egy kék hajó lassan úszik a csendes tavon.",
                         "en": "A boat."}, published)
    assert fixes.copied({"hu": "Reggel a hajó a tavon van.",
                         "en": "The blue boat floats slowly across the quiet lake."},
                        published)
    assert not fixes.copied({"hu": "A piros autó gyorsan megy az úton.",
                             "en": "The red car goes fast on the road."}, published)


def test_a_paid_decks_words_two_or_more_in_a_row_are_matched_single_words_never():
    import build_addon_fixes as fixes
    published = _published("outing / to go on an outing (colloq.)", "chop the green peppers")
    assert fixes.matches("to go on an outing (colloq.)", published)
    assert fixes.matches("Chop the green peppers!", published)
    assert not fixes.matches("date", published)
    assert not fixes.matches("to go out with someone", published)


def test_matches_with_a_paid_deck_are_kept_as_language_or_written_anew_never_dropped(
        tmp_path, monkeypatch):
    import build_addon_fixes as fixes
    monkeypatch.setattr(fixes, "COPIES", tmp_path / "copies.json")
    # Invented deck text and a fix that repeats some of it.
    published = _published("to wander off somewhere far away from home",
                           "Cats wander off at night when the moon is full.")
    rows = [{"key": "elkóborol", "source": "ai-review", "fields": {
        "meanings": ["to wander off somewhere far away from home", "to roam"],
        "note": "Cats wander off at night when the moon is full."}}]
    calls = []

    def fake(model, system, user, schema, **kwargs):
        items = json.loads(user)
        calls.append((system, items))
        if system == fixes.JUDGE_REVIEW:
            flags = [{"id": i["id"], "problem": "distinctive wording"}
                     for i in items if i["kind"] == "meaning" and i["decision"] == "kept"]
            return types.SimpleNamespace(data={"issues": flags})
        out = []
        for i in items:
            if i["kind"] == "note":
                out.append({"id": i["id"], "keep": False, "hu": "", "en": "",
                            "text": "Said of a pet that goes missing for a while."})
            elif i.get("must_replace"):
                out.append({"id": i["id"], "keep": False, "hu": "", "en": "",
                            "text": "to stray far from home"})
            else:
                out.append({"id": i["id"], "keep": True, "hu": "", "en": "", "text": ""})
        return types.SimpleNamespace(data={"items": out})

    monkeypatch.setattr(fixes, "complete_json", fake)
    counts = fixes.review_copies(rows, published, "m", "r")
    assert counts == {"kept": 0, "written anew": 2, "no good rewording": 0}
    assert rows[0]["fields"] == {
        "meanings": ["to stray far from home", "to roam"],
        "note": "Said of a pet that goes missing for a while."}
    assert [c[0] for c in calls] == [fixes.JUDGE, fixes.JUDGE_REVIEW, fixes.JUDGE]

    # Decided once: a rebuild asks no model and gives the same.
    again = [{"key": "elkóborol", "source": "ai-review", "fields": {
        "meanings": ["to wander off somewhere far away from home", "to roam"],
        "note": "Cats wander off at night when the moon is full."}}]
    calls.clear()
    fixes.review_copies(again, published, "m", "r")
    assert calls == [] and again == rows


def test_a_meaning_written_anew_as_one_the_word_has_is_given_once(tmp_path, monkeypatch):
    import build_addon_fixes as fixes
    monkeypatch.setattr(fixes, "COPIES", tmp_path / "copies.json")
    published = _published("Do not even get me going on that!")      # invented deck text
    rows = [{"key": "ne is mondd", "source": "ai-review", "fields": {
        "en": "Tell me about it!", "meanings": ["Tell me about it!",
                                                "Do not even get me going on that!"]}}]
    item, = [i for i in fixes._copy_items(rows, published) if i["kind"] == "meaning"]
    # Decided before (a rebuild asks no model): written anew as the first meaning.
    fixes.COPIES.write_text(json_text({fixes._cache_key(item): {"text": "Tell me about it!"}}),
                            "utf-8")
    monkeypatch.setattr(fixes, "complete_json", lambda *a, **k: pytest.fail("asked a model"))
    fixes.review_copies(rows, published, "m", "r")
    assert rows[0]["fields"]["meanings"] == ["Tell me about it!"]


def test_unresolved_copy_decisions_preserve_the_output_and_retry(tmp_path, monkeypatch):
    import build_addon_fixes as fixes
    note = "Our little owl hides its spoons."
    meaning = "to hide the spoons under the bed"
    rows = [{"key": "rejt", "fields": {"note": note, "meanings": [meaning, "to hide"]}}]
    output = tmp_path / "fixes.jsonl"
    original = json_text(rows[0]) + "\n"
    output.write_text(original, "utf-8")
    published = _published(note, meaning)
    note_item = next(i for i in fixes._copy_items(rows, published) if i["kind"] == "note")
    cache = tmp_path / "copies.json"
    cache.write_text(json_text({fixes._cache_key(note_item): None}), "utf-8")
    monkeypatch.setattr(fixes, "OUT", output)
    monkeypatch.setattr(fixes, "COPIES", cache)
    monkeypatch.setattr(fixes, "published_sentences", lambda *_: published)
    monkeypatch.setattr(sys, "argv", ["build", "--copies", "--paid", str(tmp_path)])
    submitted = []
    replacement = ""

    def fake(model, system, user, schema, **kwargs):
        if system == fixes.JUDGE_REVIEW:
            return types.SimpleNamespace(data={"issues": []})
        items = json.loads(user)
        submitted.extend(item["kind"] for item in items)
        return types.SimpleNamespace(data={"items": [
            {"id": item["id"], "keep": item["kind"] == "meaning", "text": replacement}
            for item in items]})

    monkeypatch.setattr(fixes, "complete_json", fake)
    with pytest.raises(SystemExit, match=r"rejt \(note\)"):
        fixes.main()
    assert output.read_text("utf-8") == original
    submitted.clear()
    replacement = "Use this for putting something out of sight."
    assert fixes.main() == 0
    assert submitted == ["note"]
    assert json.loads(output.read_text("utf-8"))["fields"] == {
        "note": replacement, "meanings": [meaning, "to hide"]}


def test_unresolved_profile_example_preserves_the_output_and_retries(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    import build_addon_fixes as fixes
    original = {"hu": "A kis csiga dobot vesz.", "en": "The little snail buys a drum."}
    new = {"hu": "A csiga az úton van.", "en": "The snail is on the road."}
    db = tmp_path / "profile.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE vocab_overrides (key, fields, source)")
        conn.execute("CREATE TABLE vocab_aliases (key, target, hu)")
        conn.execute("INSERT INTO vocab_overrides VALUES (?, ?, 'user')",
                     ("csiga", json_text({"examples": [original]})))
        conn.commit()
    output = tmp_path / "fixes.jsonl"
    output.write_text('{"key": "last successful build"}\n', "utf-8")
    cache = tmp_path / "reword.json"
    cache.write_text(json_text({original["hu"]: None}), "utf-8")
    monkeypatch.setattr(fixes, "CACHE", cache)
    monkeypatch.setattr(fixes, "OUT", output)
    monkeypatch.setattr(fixes, "ROOT", tmp_path)
    monkeypatch.setattr(fixes, "published_sentences", lambda *_: _published(original["hu"]))
    monkeypatch.setattr(fixes, "importable_keys", lambda *_: {"csiga": {"magyarok"}})
    monkeypatch.setattr(sys, "argv", ["build", "--profile", str(db), "--decks", str(tmp_path)])
    answer = original

    def fake(model, system, user, schema, **kwargs):
        if system == fixes.REVIEW:
            return types.SimpleNamespace(data={"issues": []})
        return types.SimpleNamespace(data={"items": [{"id": "0", **answer}]})

    monkeypatch.setattr(fixes, "complete_json", fake)
    with pytest.raises(SystemExit, match="csiga"):
        fixes.main()
    assert output.read_text("utf-8") == '{"key": "last successful build"}\n'
    answer = new
    assert fixes.main() == 0
    assert json.loads(output.read_text("utf-8"))["fields"]["examples"] == [new]


def test_selected_card_fronts_round_trip_through_export_and_import(tmp_path, monkeypatch):
    import build_addon_fixes as fixes

    from dateacher import addons
    from dateacher.anki.colpkg import Package
    from test_addons import make_apkg

    key = "a csiga neve lili"
    source = {"key": key, "source": "ai-review", "fields": {"hu": "A csiga neve Lili."}}
    other = {"key": "csiga", "source": "ai-review", "fields": {"en": "snail"}}
    sense = {"key": key + "#noun", "source": "ai-review", "fields": {"note": "A pet."}}
    rows = [source, other, sense, {"alias": "csiiga", "target": "csiga", "hu": "csiga"}]
    digest = addons.fix_key_hash(key)
    monkeypatch.setattr(fixes, "HASHED_HEADWORDS", {digest})
    output = tmp_path / "fixes.jsonl"
    monkeypatch.setattr(fixes, "OUT", output)
    monkeypatch.setattr(sys, "argv", ["build", "--copies", "--paid", str(tmp_path)])
    deck = make_apkg(tmp_path / "sample.apkg", {"Smart Hungarian Audio Course": [
        ("A csiga neve Lili.", "The snail is called Lili.")]})
    output.write_text("".join(json_text(r) + "\n" for r in rows), "utf-8")
    assert fixes.main() == 0
    packed = output.read_text("utf-8")
    assert key not in packed.casefold()
    assert fixes.main() == 0 and output.read_text("utf-8") == packed
    shipped = list(map(json.loads, packed.splitlines()))
    monkeypatch.setattr(addons, "fixes", lambda: shipped)
    with Package(deck) as package:
        assert addons.note_fixes(list(package.notes())) == [source, sense]
    assert addons.fixes_for({key, "csiga", "csiiga"}) == rows
    assert addons.fixes_for({key + "x"}) == []
    assert output.read_text("utf-8") == packed


def test_a_copy_check_requires_its_deck_inputs(tmp_path):
    import build_addon_fixes as fixes
    with pytest.raises(SystemExit, match="No Anki packages"):
        fixes.published_sentences([tmp_path], None)
    (tmp_path / "unreadable.apkg").write_bytes(b"unfinished download")
    with pytest.raises(SystemExit, match="unreadable.apkg"):
        fixes.published_sentences([tmp_path], None)


def test_reviewed_examples_replace_only_the_recorded_pair_on_its_own_card(tmp_path, monkeypatch):
    import hashlib

    import build_addon_fixes as fixes
    old = {"hu": "Festek.", "en": "I fish."}
    new = {"hu": "Kéket festek.", "en": "I'm painting with blue."}
    correct = {"hu": old["hu"], "en": "I paint."}
    digest = hashlib.sha256((old["hu"] + "\0" + old["en"]).encode()).hexdigest()
    edits = tmp_path / "reviewed.jsonl"
    edits.write_text(json_text({"key": "fest", "replaces": [digest], **new}), "utf-8")
    monkeypatch.setattr(fixes, "REVIEWED_EXAMPLES", edits)
    rows = [{"key": "fest", "fields": {"examples": [old, correct]}},
            {"key": "más", "fields": {"examples": [old]}}]
    fixes.apply_reviewed_examples(rows)
    fixes.apply_reviewed_examples(rows)
    assert rows[0]["fields"]["examples"] == [new, correct]
    assert rows[1]["fields"]["examples"] == [old]


def test_tatoeba_credit_distinguishes_renaming_from_rewording():
    import build_deck
    pair = {"hu": "Tom fut.", "en": "Tom runs.", "authors": ["A", "B"]}
    for hu, en, label in [
        ("Péter fut.", "Péter runs.", "names changed"),
        ("Péter most fut.", "Péter is running now.", "changed"),
        ("Péter fut.", "Péter is running.", "changed"),
    ]:
        example = {"hu": hu, "en": en, "source": "tatoeba:1+2 (names changed)"}
        credit, problem = build_deck.tatoeba_credit(example, {"1+2": pair})
        assert not problem
        assert example["source"] == f"tatoeba:1+2 ({label})"
        assert f"(A & B) ({label})" in credit


def test_only_fixes_an_import_can_use_are_shipped():
    import build_addon_fixes as fixes

    from dateacher import addons
    rows = [{"key": "ló", "fields": {"en": "horse"}},
            {"key": "ló#noun", "fields": {"en": "horse"}},
            {"key": "zebra", "fields": {"en": "zebra"}},            # only another deck has it
            {"key_hash": addons.fix_key_hash("kis ló / nagy ló"), "fields": {"en": "x"}},
            {"key_hash": addons.fix_key_hash("nincs ilyen"), "fields": {"en": "y"}},
            {"alias": "lo", "target": "ló", "hu": "ló"},
            {"alias": "zebr", "target": "zebra", "hu": "zebra"}]
    kept, gone = fixes.importable_only(rows, {"ló": {"magyarok"}, "lo": {"magyarok"},
                                              "kis ló / nagy ló": {"shac", "magyarok"}})
    assert gone == 3
    assert [r.get("key") or r.get("alias") or "hashed" for r in kept] == [
        "ló", "ló#noun", "hashed", "lo"]
    assert [r["for"] for r in kept] == [["magyarok"], ["magyarok"], ["magyarok", "shac"],
                                        ["magyarok"]]
