# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The shipped deck credits what it takes: each Tatoeba example and each recording has
its credit line, and an example that isn't the credited sentence says it was changed."""
from __future__ import annotations

import json
import re
from pathlib import Path

RESOURCES = Path(__file__).resolve().parents[1] / "src" / "dateacher" / "resources"
SOURCE = re.compile(r"tatoeba:(\d+)\+(\d+)(?: \((names changed|changed)\))?")
CREDIT = re.compile(r"tatoeba\.org #(\d+) & #(\d+) \(([^()]+)\)(?: \((names changed|changed)\))?"
                    r": (.+)")


def deck_rows() -> list[dict]:
    return [json.loads(line) for line in
            (RESOURCES / "deck.jsonl").read_text("utf-8").splitlines()[1:]]


def test_every_tatoeba_example_has_its_credit_and_says_if_it_was_changed():
    lines = (RESOURCES / "deck_credits.txt").read_text("utf-8").splitlines()
    credits = {}
    for line in lines[1:]:
        m = CREDIT.fullmatch(line)
        assert m, line
        hu_id, en_id, authors, mark, original = m.groups()
        assert authors.strip(" &"), line
        credits[(hu_id, en_id, mark)] = original
    used = set()
    for row in deck_rows():
        for example in row["examples"]:
            if not example["source"].startswith("tatoeba:"):
                continue
            m = SOURCE.fullmatch(example["source"])
            assert m, (row["id"], example["source"])
            assert m.groups() in credits, (row["id"], example)
            used.add(m.groups())
            if m.group(3) is None:
                assert example["hu"] == credits[m.groups()], (row["id"], example)
    assert used == set(credits)                 # and no credit for what isn't there


def test_every_recording_has_one_credit_line():
    lines = (RESOURCES / "deck_audio_credits.txt").read_text("utf-8").splitlines()
    assert "re-encoded" in lines[0]
    credited = [line.split(":", 1)[0] for line in lines[1:]]
    assert all(re.fullmatch(r"wikt-[0-9a-f]{16}\.mp3", name) for name in credited)
    shipped = sorted(p.name for p in (RESOURCES / "deck_audio").glob("*.mp3"))
    assert sorted(credited) == shipped
    # (só, salt, and the loanword show sound alike: one recording for both)
    people = {a for row in deck_rows() for a in row.get("audio", []) if not a.startswith("tts-")}
    assert sorted(people) == shipped


def test_every_computer_voice_is_one_a_card_or_example_plays_and_is_said_so():
    """deck_voices/: the voices made for the deck (tools/build_voices.py), each used by a
    card or an example, each card's after any person's recording."""
    assert "MAI-Voice 2.1" in (RESOURCES / "deck_voices_credits.txt").read_text("utf-8")
    shipped = {p.name for p in (RESOURCES / "deck_voices").glob("*.mp3")}
    assert all(re.fullmatch(r"tts-(reka|levente)-[0-9a-f]{16}\.mp3", n) for n in shipped)
    used = set()
    for row in deck_rows():
        audio = row.get("audio", [])
        voices = [a for a in audio if a.startswith("tts-")]
        assert audio[len(audio) - len(voices):] == voices, row["id"]     # people first
        assert set(row.get("audio_unsure", [])) <= set(voices), row["id"]
        used.update(voices)
        used.update(e["audio"] for e in row["examples"] if e.get("audio"))
    assert used == shipped
    assert "MAI-Voice" in json.loads((RESOURCES / "deck.jsonl").read_text(
        "utf-8").splitlines()[0])["credits"]


def test_the_fsi_items_name_the_course_they_come_from():
    head = json.loads((RESOURCES / "fsi.jsonl").read_text("utf-8").splitlines()[0])
    assert "Hungarian Basic Course" in head["credits"]
    assert "Foreign Service Institute" in head["credits"]
    assert head["licence"] == "public domain"


def test_every_picture_is_credited_and_comes_with_its_licence():
    folder = RESOURCES / "deck_pictures"
    shipped = sorted(p.name for p in folder.glob("*.png"))
    used = sorted({i for row in deck_rows() for i in row.get("images", [])})
    assert used == shipped
    if not shipped:
        return
    lines = (folder / "credits.txt").read_text("utf-8").splitlines()
    assert "Apache License 2.0" in lines[0] and "Noto Emoji" in lines[0]
    assert sorted(line.split(":", 1)[0] for line in lines[1:]) == shipped
    assert "Apache License" in (folder / "LICENSE").read_text("utf-8")


def test_credits_stay_out_of_included_vocabulary_and_fsi_teaching_text():
    markers = re.compile(r"©|SPDX-|\bCC[ -]BY\b|\btatoeba:\d|tatoeba\.org|"
                         r"creativecommons\.org|\ball rights reserved\b", re.I)
    for row in deck_rows():
        fields = [row.get(k, "") for k in ("hu", "en", "note", "forms", "frame")]
        fields.extend(row["meanings"])
        fields.extend(e[k] for e in row["examples"] for k in ("hu", "en"))
        assert not any(markers.search(text) for text in fields), row["id"]
    for line in (RESOURCES / "fsi.jsonl").read_text("utf-8").splitlines()[1:]:
        row = json.loads(line)
        assert not any(markers.search(row["fields"][k]) for k in ("Expression", "Meaning")), row


def test_the_example_credit_header_identifies_the_corpus_and_licence():
    header = (RESOURCES / "deck_credits.txt").read_text("utf-8").splitlines()[0]
    assert "https://www.manythings.org/anki/" in header
    assert "https://creativecommons.org/licenses/by/2.0/fr/" in header
