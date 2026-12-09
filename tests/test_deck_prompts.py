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
