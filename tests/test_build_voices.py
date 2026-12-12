# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The deck's computer voices (tools/build_voices.py): what is recorded, in which
voice, and when a sentence heard back counts as said right."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_voices  # noqa: E402


def _deck(tmp_path, monkeypatch, rows, fsi=()):
    deck = tmp_path / "deck.jsonl"
    deck.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                            for r in [{"deck": "x", "version": "v"}, *rows]), "utf-8")
    fsi_file = tmp_path / "fsi.jsonl"
    fsi_file.write_text("".join(json.dumps({"hu": hu}) + "\n" for hu in fsi), "utf-8")
    monkeypatch.setattr(build_voices, "DECK", deck)
    monkeypatch.setattr(build_voices, "FSI", fsi_file)


def test_words_without_a_persons_recording_get_both_voices_examples_one(tmp_path,
                                                                      monkeypatch):
    shared = {"hu": "A ház nagy.", "en": "The house is big."}
    _deck(tmp_path, monkeypatch, [
        {"id": "word-ház", "hu": "ház", "audio": ["wikt-0000000000000001.mp3"],
         "examples": [shared]},
        {"id": "word-kutya", "hu": "kutya", "examples": [{"hu": "A kutya ugat."}, shared]},
        {"id": "word-macska", "hu": "macska", "examples": []},       # FSI has it
        {"id": "word-kb.", "hu": "kb.", "examples": []}],
        fsi=["Macska"])
    jobs = [(j["kind"], j["text"], j["voice"]) for j in build_voices.plan()]
    assert ("word", "ház", "reka") not in jobs                   # a person said it
    assert {j for j in jobs if j[1] == "kutya"} == {("word", "kutya", "reka"),
                                                    ("word", "kutya", "levente")}
    assert not [j for j in jobs if j[1] == "macska"]
    assert ("word", "körülbelül", "reka") in jobs               # said in full
    # The examples: the voices take turns card by card, and a sentence is said once
    # for each voice it is asked in.
    assert ("example", "A ház nagy.", "reka") in jobs
    assert ("example", "A kutya ugat.", "levente") in jobs
    assert ("example", "A ház nagy.", "levente") in jobs
    assert len(jobs) == len(set(jobs))


def test_a_sentence_heard_back_counts_case_and_punctuation_aside():
    assert build_voices.heard_ratio("Szia! Hogy vagy?", "szia, hogy vagy") == 1.0
    assert build_voices.heard_ratio("Egy kávét kérek.", "Egy kávét kérek!") == 1.0
    assert build_voices.heard_ratio("Holnap megyünk.", "Holnap mentünk.") < build_voices.GOOD
    # A number in figures is the number said.
    assert build_voices.heard_ratio("Elmúltam tizennyolc.", "Elmúltam 18.") == 1.0
    assert build_voices.heard_ratio("Negyvenen voltak jelen.", "40-en voltak jelen.") == 1.0
    # An abbreviation is said in full.
    assert build_voices.spoken("A bolt 100 m-re van.") == "A bolt 100 méterre van."
    assert build_voices.spoken("Kérek 500 g kenyeret.") == "Kérek 500 gramm kenyeret."
    assert build_voices.spoken("tv") == "tévé" and build_voices.spoken("Ma meg.") == "Ma meg."
    assert build_voices.clip_name("reka", "ház").startswith("tts-reka-")
    assert build_voices.clip_name("reka", "ház") != build_voices.clip_name("levente", "ház")


def test_a_take_a_person_listened_to_is_ok_or_to_record_again(tmp_path, monkeypatch):
    checked = tmp_path / "checked.tsv"
    checked.write_text("# voice, text, verdict\nreka\tSzia!\tok\nlevente\tÉn is.\tredo\n",
                       "utf-8")
    monkeypatch.setattr(build_voices, "CHECKED", checked)
    assert build_voices.checked() == {("reka", "Szia!"): "ok", ("levente", "Én is."): "redo"}
