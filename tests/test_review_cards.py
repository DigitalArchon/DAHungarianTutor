# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The card review's corrections (tools/review_cards.py), with invented cards."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import review_cards  # noqa: E402


def deck_row(**kw):
    row = {"id": "word-ló", "kind": "word", "hu": "ló", "en": "horse", "meanings": ["horse"],
           "pos": "noun", "forms": "lovak, lovat", "note": "",
           "examples": [{"hu": "A ló a réten áll.", "en": "The horse stands in the meadow.",
                         "source": "tatoeba:11+22"},
                        {"hu": "Van egy lovam.", "en": "I have a horse.", "source": "own"}],
           "level": "A1", "images": ["emoji_u1f40e.png"]}
    row.update(kw)
    return row


def test_a_deck_correction_applies_to_the_card_it_was_made_for(tmp_path, monkeypatch):
    rows = [deck_row()]
    card = review_cards.deck_cards(rows)[0]
    assert "HORSE" in card.shown["picture"]
    fixes = {"word-ló": {"hash": card.hash, "set": {
        "examples": [{"hu": "A ló a réten legel.", "en": "The horse grazes in the meadow."},
                     {"hu": "A lovak gyorsan futnak.", "en": "Horses run fast."}],
        "remove_picture": True}}}
    assert review_cards.apply_deck(rows, fixes) == (1, [])
    examples = rows[0]["examples"]
    # Made from the Tatoeba sentence: still credited to it, marked changed; new: our own.
    assert examples[0]["source"] == "tatoeba:11+22 (changed)"
    assert examples[1]["source"] == "own"
    assert "images" not in rows[0]


def test_a_correction_for_a_card_that_changed_since_is_skipped():
    rows = [deck_row()]
    card = review_cards.deck_cards(rows)[0]
    rows[0]["note"] = "Changed since the review."
    fixes = {"word-ló": {"hash": card.hash, "set": {"en": "steed"}}}
    assert review_cards.apply_deck(rows, fixes) == (0, ["word-ló"])
    assert rows[0]["en"] == "horse"


def test_fsi_and_add_on_fix_corrections_change_only_what_they_name():
    fsi = [{"id": 7, "fields": {"Expression": "Jó napot!", "Meaning": "Hello",
                                "Audio": "[sound:x.mp3]"}}]
    shown = {"hu": "Jó napot!", "en": "Hello", "about": review_cards.FSI_ABOUT}
    fix = {"7": {"hash": review_cards._hash(shown), "set": {"en": "Good day!"}}}
    assert review_cards.apply_fsi(fsi, fix) == (1, [])
    # Into its card: the course's own text, under its recording, stays.
    assert fsi[0]["fields"] == {"Expression": "Jó napot!", "Meaning": "Hello",
                                "Audio": "[sound:x.mp3]"}
    assert fsi[0]["card"] == {"en": "Good day!"}

    rows = [{"key": "ló", "source": "ai-review", "fields": {"en": "hrose", "note": "x"}},
            {"alias": "lo", "target": "ló", "hu": "ló"}]
    shown = {"word": "ló", "about": "a correction laid over this word's card from an add-on "
             "deck: these fields replace the deck's", "en": "hrose", "note": "x"}
    fixes = {"ló": {"hash": review_cards._hash(shown), "set": {"en": "horse", "note": ""}}}
    assert review_cards.apply_fixes(rows, fixes) == (1, [])
    assert rows[0]["fields"] == {"en": "horse"}


def test_corrections_are_read_by_kind(tmp_path, monkeypatch):
    path = tmp_path / "cards_reviewed.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in [
        {"kind": "deck", "id": "word-ló", "hash": "h", "set": {"en": "horse"}},
        {"kind": "fsi", "id": "7", "hash": "h", "set": {"en": "Good day!"}}]))
    monkeypatch.setattr(review_cards, "REVIEWED", path)
    assert set(review_cards.corrections("deck")) == {"word-ló"}
    assert set(review_cards.corrections("fsi")) == {"7"}


def test_an_answer_that_changes_what_it_may_not_or_misses_the_word_is_refused():
    card = review_cards.deck_cards([deck_row()])[0]
    fsi = review_cards.Card("fsi", "7", {"hu": "Jó napot!", "en": "Hello"}, ["en"], "Jó napot!")
    assert "can't change" in review_cards._parse(
        fsi, {"verdict": "fix", "set": [{"field": "hu", "value": "Jó reggelt!"}]})[1]
    assert review_cards._parse(card, {"verdict": "fix", "set": []})[1]
    assert "list" in review_cards._parse(
        card, {"verdict": "fix", "set": [{"field": "meanings", "value": "horse"}]})[1]
    from dateacher.grammar import morph
    h = morph.checker()
    missing = {"verdict": "fix", "problem": "", "set": [{"field": "examples", "value": json.dumps(
        [{"hu": "A kutya ugat.", "en": "The dog barks."}])}]}
    assert "doesn't use" in review_cards._problem(h, card, missing, None, [])
    good = {"verdict": "fix", "problem": "", "set": [{"field": "examples", "value": json.dumps(
        [{"hu": "A ló gyorsan fut.", "en": "The horse runs fast."}])}]}
    assert review_cards._problem(h, card, good, None, []) == ""


def test_a_removed_card_leaves_the_deck():
    rows = [deck_row(), deck_row(id="word-csiga", hu="csiga", en="snail", meanings=["snail"])]
    card = review_cards.deck_cards(rows)[0]
    assert review_cards.apply_deck(rows, {"word-ló": {"hash": card.hash,
                                                      "set": {"remove": True}}}) == (1, [])
    assert [r["id"] for r in rows] == ["word-csiga"]


def test_apply_writes_corrections_and_removals_into_the_shipped_deck(tmp_path, monkeypatch):
    rows = [deck_row(), deck_row(id="word-csiga", hu="csiga", en="snial", meanings=["snail"],
                                 images=[])]
    deck = tmp_path / "deck.jsonl"
    deck.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                            for r in [{"deck": "t", "version": "v"}, *rows]), "utf-8")
    cards = {c.id: c for c in review_cards.deck_cards(rows)}
    reviewed = tmp_path / "cards_reviewed.jsonl"
    reviewed.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in [
        {"kind": "deck", "id": "word-ló", "hash": cards["word-ló"].hash, "set": {"remove": True}},
        {"kind": "deck", "id": "word-csiga", "hash": cards["word-csiga"].hash,
         "set": {"en": "snail"}}]), "utf-8")
    pictures = tmp_path / "pictures"
    pictures.mkdir()
    (pictures / "emoji_u1f40e.png").write_bytes(b"png")
    (pictures / "credits.txt").write_text("header\nemoji_u1f40e.png: horse\n", "utf-8")
    for name, value in (("DECK", deck), ("REVIEWED", reviewed), ("PICTURES", pictures),
                        ("FSI", tmp_path / "missing-fsi"), ("FIXES", tmp_path / "fixes.jsonl")):
        monkeypatch.setattr(review_cards, name, value)
    (tmp_path / "missing-fsi").write_text('{"deck": "f", "version": "v"}\n', "utf-8")
    (tmp_path / "fixes.jsonl").write_text("", "utf-8")
    monkeypatch.setattr(review_cards, "RESOURCES", tmp_path)
    (tmp_path / "deck_credits.txt").write_text("header\n", "utf-8")
    import build_deck
    monkeypatch.setattr(build_deck, "tatoeba_pairs", lambda: [
        {"ids": ["11", "22"], "hu": "A ló a réten áll.",
         "en": "The horse stands in the meadow.", "authors": ["anna", "bela"]}])
    review_cards.apply(None, None)
    head, *shipped = [json.loads(x) for x in deck.read_text("utf-8").splitlines()]
    assert [r["id"] for r in shipped] == ["word-csiga"] and shipped[0]["en"] == "snail"
    assert head["version"] != "v"
    assert not (pictures / "emoji_u1f40e.png").exists()
    assert "horse" not in (pictures / "credits.txt").read_text("utf-8")
    assert "(anna & bela): A ló a réten áll." in (tmp_path / "deck_credits.txt").read_text()


def test_reviewing_the_corrected_files_again_keeps_the_corrections(tmp_path, monkeypatch):
    reviewed = tmp_path / "cards_reviewed.jsonl"
    reviewed.write_text(json.dumps({"kind": "deck", "id": "word-ló", "hash": "before",
                                    "set": {"en": "horse"}}) + "\n" + json.dumps(
        {"kind": "deck", "id": "word-gone", "hash": "x", "set": {"en": "y"}}) + "\n" + json.dumps(
        {"kind": "deck", "id": "word-removed", "hash": "z", "set": {"remove": True}}) + "\n",
        "utf-8")
    monkeypatch.setattr(review_cards, "REVIEWED", reviewed)
    cards = review_cards.deck_cards([deck_row()])          # as corrected: not yet decided
    assert review_cards.write_reviewed(cards, {}) == (2, [])
    kept = [json.loads(x) for x in reviewed.read_text("utf-8").splitlines()]
    assert [(e["id"], e["hash"]) for e in kept] == [("word-ló", "before"), ("word-removed", "z")]
