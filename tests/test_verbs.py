# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every verb, person and accepted spelling, including the ones shown as hints."""
import pytest

from dateacher.grammar import morph
from dateacher.grammar.verbs import (
    NONE,
    TEACHING,
    TITLES,
    feedback,
    forms,
    pair,
    stage_forms,
    table,
)


def find(word, stage=None):
    return next(f for f in forms() if f.word == word and (stage is None or f.stage == stage))


def test_tables_and_stages():
    assert len(TITLES) == len(TEACHING) == 17
    assert len({f.base for f in forms() if f.stage <= 8}) >= 30
    for stage in range(1, 18):
        assert stage_forms(stage)
    assert all(f.person == 0 for f in stage_forms(1))
    assert {f.person for f in stage_forms(2)} == {1, 2}
    assert {f.person for f in stage_forms(3)} == {3, 4, 5}
    for f in stage_forms(10):
        assert pair(pair(f)) == f
        assert pair(f).word != f.word
    for f in forms():
        assert f.gap.count("___") == 1
        assert "___" not in f.sentence
        assert f.english and not any(token in f.english for token in ("@", "+", "^", " BE "))
        assert [x.person for x in table(f)] == ([0] if f.stage == 11 else list(range(6)))
        for tail, word in zip(f.tails, f.words, strict=True):
            assert f.accepts(word.upper())
            assert f.accepts(tail or NONE)
        assert f.accepts(f.ending)
        assert not f.accepts("")
        assert not f.accepts("-")
        for other in table(f):
            if other != f:
                assert not f.accepts(other.word)


def test_dictionary_agrees_with_person_and_verb():
    h = morph.checker()
    if not h:
        pytest.skip("Hungarian dictionary unavailable")
    for f in forms():
        person = ("SG_" if f.person < 3 else "PL_") + str(f.person % 3 + 1)
        for word in f.words:
            assert any(person in a and f"st:{f.base} " in a for a in h.analyze(word)), word


@pytest.mark.parametrize("word, english", [
    ("találsz", "Can't you find a taxi?"), ("találtok", "Can't you all find a taxi?"),
    ("találod", "Can't you find the taxi?"), ("találjátok", "Can't you all find the taxi?"),
    ("repülsz", "Are you flying to London tomorrow?"),
    ("repültök", "Are you all flying to London tomorrow?"),
])
def test_asking_about_the_listeners_plans_or_taxi(word, english):
    f = find(word)
    assert f.english == english and f.sentence.endswith("?")
    assert {row.person for row in table(f) if row.gap.endswith("?")} == {1, 4}


def test_feedback_and_variants():
    assert find("tanul").accepts(NONE)
    assert find("lakom").accepts("lakok")
    assert find("lakom").accepts("-ok")
    assert not find("megyek").accepts("-ek")
    assert find("olvassa").accepts("sa")
    assert find("olvasom").english == "I read the book."
    assert find("tanuljunk").english == "Let's learn Hungarian!"
    # Balra kerülök ("I end up on the left", given as "I go around to the left") is not
    # something anyone says: a sentence to practise on is one a learner could use.
    assert "kerül" not in {f.base for f in forms()}
    # Nor these, which two models agreed nobody says: Egy kulcsot találok (I find a key),
    # Gyorsan felelek (felel is mostly a pupil answering in class), Magasan repülök.
    sentences = {f.sentence for f in forms()}
    assert not {"Egy kulcsot találok.", "A kulcsot találom.", "Gyorsan felelek.",
                "Magasan repülök.", "Valamit mondok."} & sentences
    assert "felel" not in {f.base for f in forms()}
    taxi = find("találok")
    assert (taxi.sentence, taxi.english) == ("Nem találok taxit.", "I can't find a taxi.")
    assert (pair(taxi).sentence, pair(taxi).english) == ("Nem találom a taxit.",
                                                         "I can't find the taxi.")
    assert find("repül", 2).english == "She is flying to London tomorrow."
    assert find("mondasz").sentence == "Nem mondasz semmit."
    assert find("mond", 7).english == "She is not saying anything."
    assert len([f for f in forms() if f.stage == 1 and f.tails == ("ök",)]) >= 4
    # On its own the I form asks: "Let me learn" would need hadd (Hadd tanuljak!).
    shall = find("tanuljak")
    assert (shall.sentence, shall.english) == ("Tanuljak magyarul?", "Shall I learn Hungarian?")
    assert all(f.gap.endswith("?") and f.english.endswith("?") == (f.person == 0)
               for f in forms() if f.stage == 15 and f.person == 0)
    assert find("tanulj").sentence == "Tanulj magyarul!"
    assert find("üljön").english == "Let her sit here!"
    assert find("ülnöm").english == "I must sit here."
    f = find("beszélünk")
    assert not f.accepts("unk")
    assert feedback(f, "unk")[0] == "vowel"
    reason, note = feedback(f, "nek")
    assert reason == "person" and "beszélnek" in note and "they" in note
    assert feedback(find("látok"), "om")[0] == "set"
    assert feedback(find("láttad"), "tál")[0] == "set"
    assert feedback(find("mentem"), "megytem")[0] == "form"


def test_additional_contexts_share_the_checked_answers():
    from dateacher.grammar.verbs import contexts

    assert len(contexts()) == 12 * 6
    for f in contexts():
        assert pair(f).person == f.person
        assert f.word == table(f)[f.person].word
        assert "___" in f.gap and f.english
        assert feedback(f, pair(f).word)[0] == "set"
