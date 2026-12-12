# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The shipped deck's English -> Hungarian cards each ask for one word: no two cards
show the same English (Szia! and Sziasztok! used to), and a bracket that tells a card
apart is only a hint, never needed in an answer."""
from __future__ import annotations

import collections
import json
import re
from pathlib import Path

from dateacher.grader import grade
from dateacher.textnorm import normalize_answer

RESOURCES = Path(__file__).resolve().parents[1] / "src" / "dateacher" / "resources"


def deck_rows() -> list[dict]:
    return [json.loads(line) for line in
            (RESOURCES / "deck.jsonl").read_text("utf-8").splitlines()[1:]]


def prompt(en: str) -> tuple[str, ...]:
    """As tools/build_deck.py compares them: case and end punctuation aside."""
    parts = [p for p in re.split(r"\s*[/;]\s*", en) if p.strip()]
    return tuple(sorted({normalize_answer(p).rstrip(".!?…") for p in parts}))


def test_no_two_cards_show_the_same_english():
    shown = collections.defaultdict(list)
    for row in deck_rows():
        shown[prompt(row["en"])].append(row["hu"])
    assert [words for words in shown.values() if len(words) > 1] == []


def test_the_greetings_say_who_they_are_for():
    by_hu = {row["hu"]: row for row in deck_rows()}
    assert "one person" in by_hu["Szia!"]["en"]
    assert "several people" in by_hu["Sziasztok!"]["en"]
    assert "colleagues" in by_hu["Helló!"]["note"] and "older people" in by_hu["Helló!"]["note"]
    assert "I wish" in by_hu["Jó napot kívánok!"]["note"]          # what kívánok means


def test_a_bracket_is_a_hint_not_part_of_the_answer():
    for row in deck_rows():
        bare = re.sub(r"\s*\([^)]*\)", "", row["en"])
        # Each meaning it shows, typed without the bracket ("Hi! / Bye!": Hi, Bye).
        for part in re.split(r"\s*;\s*|\s+/\s+", bare):
            if part.strip():
                got = grade(part, [row["en"], *row["meanings"]], english=True)
                assert got.result == "correct", (row["hu"], row["en"], part)
        assert all("(" not in m for m in row["meanings"] if row["id"].startswith("step-"))


def test_the_first_steps_open_with_an_exchange():
    """Greet, ask for a coffee, take it, thank, yes and no, (not) understanding: not
    twelve ways of greeting first."""
    steps = [r["hu"] for r in deck_rows() if r["id"].startswith("step-")]
    assert steps[:10] == ["Szia!", "Jó napot!", "Egy kávét kérek.", "Tessék!", "Köszönöm.",
                          "Szívesen.", "Igen.", "Nem.", "Értem.", "Nem értem."]
    assert steps.index("Jó napot!") < steps.index("Jó napot kívánok!")
    assert steps.index("Hol van a mosdó?") - steps.index("Hol?") == 1
    assert steps.index("Mennyibe kerül?") < steps.index("egy")      # numbers after buying


def test_a_first_steps_id_is_its_words():
    for row in deck_rows():
        if row["id"].startswith("step-"):
            assert row["id"] == "step-" + normalize_answer(row["hu"])


def test_what_a_first_steps_card_teaches_counts_as_an_answer():
    by_hu = {r["hu"]: r for r in deck_rows()}
    assert "Where are you from?" in by_hu["Honnan jöttél?"]["meanings"]
    assert "I came from England." in by_hu["Angliából jöttem."]["meanings"]
    # A goodbye's example doesn't use what the steps teach as a greeting.
    assert not any("Jó estét" in e["hu"] for e in by_hu["Viszontlátásra!"]["examples"])


def test_first_steps_accept_the_english_used_in_notes_examples_and_conversations():
    steps = {r["hu"]: r for r in deck_rows() if r["id"].startswith("step-")}
    for hu, alternatives in {
        "Szia!": ["Hello", "Goodbye"],
        "Jó napot!": ["Good afternoon"],
        "Egy kávét kérek.": ["One coffee, please", "I'd like a coffee", "A coffee please",
                             "I would like a coffee please"],
        "Köszönöm.": ["Thanks"],
        "Nem.": ["not"],
        "Értem.": ["I see"],
        "Nem tudom.": ["I don't know it"],
        "Lassabban, kérem.": ["Slower, please"],
        "Köszönöm szépen.": ["Thank you so much"],
        "Jól vagyok, köszönöm.": ["I'm well, thanks", "I am fine thank you"],
        "Megvagyok.": ["I'm OK"],
        "Hol van a mosdó?": ["Where's the washroom?", "Where is the restroom?"],
        "Mennyibe kerül?": ["How much is it?"],
        "Egy pillanat!": ["Just a moment"],
        "egy": ["a", "an"],
        "hét": ["week"],
        "Rendben.": ["OK", "Agreed"],
        "Helló!": ["Hi"],
        "Egészségére!": ["Enjoy!"],
    }.items():
        for answer in alternatives:
            assert grade(answer, steps[hu]["meanings"], english=True).result == "correct", hu
    assert grade("I see", steps["Nem értem."]["meanings"], english=True).result == "wrong"


def test_first_steps_install_with_working_fill_in_questions(conn, monkeypatch):
    from dateacher import deck, frequency, lessons

    monkeypatch.setattr(deck, "cards_file", lambda: RESOURCES / "deck.jsonl")
    head, rows = deck.load()
    steps = [r for r in rows if r["id"].startswith("step-")]
    monkeypatch.setattr(deck, "load", lambda: (head, steps))
    deck.install(conn)
    for step in frequency.first_steps():
        if not step["frame"]:
            continue
        item = conn.execute(
            "SELECT i.id FROM items i JOIN vocab v ON v.id=i.ref_id "
            "WHERE i.kind='vocab' AND i.direction='en_hu' AND v.hu=?", (step["hu"],)
        ).fetchone()
        assert item is not None, step["hu"]
        lesson = lessons.build(conn, item["id"])
        assert step["frame"] in lesson.instruction, step["hu"]
        assert step["frame"].replace("___", lesson.accepted[0]) == step["hu"]
        assert lessons.grade_answer(lesson, step["hu"]).result == "correct"


def test_a_word_spelt_like_another_gives_every_meaning_on_its_card():
    """fél is "to be afraid" and "half": one card with both (tools/build_meanings.py), so
    the learner who meets the other meaning isn't thrown."""
    by_hu = {row["hu"]: row for row in deck_rows()}
    for hu, both in {"fél": ("to be afraid", "half"), "vár": ("to wait", "castle"),
                     "fog": ("to hold", "tooth"), "áll": ("to stand", "chin"),
                     "hét": ("seven", "week"), "nap": ("day", "sun")}.items():
        said = {normalize_answer(m) for m in [by_hu[hu]["en"], *by_hu[hu]["meanings"]]}
        assert {normalize_answer(m) for m in both} <= said, hu
