# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
from dateacher import textnorm
from dateacher.grader import grade


def test_strip_html_removes_markup_media_and_entities():
    raw = "Ötlet&nbsp;<i>x</i>[sound:a.mp3]<br><div>b</div>"
    assert textnorm.strip_html(raw) == "Ötlet x b"
    assert textnorm.sounds(raw) == ["a.mp3"]


def test_images_any_quote_style():
    raw = "<img src='https://x/y.jpg'><img src=''><img src=\"z.png\"><IMG SRC=w.gif>"
    assert textnorm.images(raw) == ["https://x/y.jpg", "z.png", "w.gif"]


def test_normalize_answer():
    assert textnorm.normalize_answer("  Budapesten   lakom. ") == "budapesten lakom"
    assert textnorm.normalize_answer("Hogy van?") == "hogy van"


def test_exact_answer_is_correct_ignoring_case_space_and_final_punctuation():
    assert grade("  KÖSZÖNÖM! ", ["köszönöm"]).result == "correct"


def test_accent_only_mistake_is_never_correct():
    g = grade("kor", ["kör"])
    assert g.result == "accent"
    assert g.expected == "kör"
    assert g.accent_marks == [1]


def test_different_word_is_wrong():
    assert grade("ház", ["kert"]).result == "wrong"


def test_any_accepted_variant_counts():
    assert grade("burgonya", ["krumpli (burgonya)", "burgonya"]).result == "correct"


def test_english_is_matched_loosely():
    assert grade("speak", ["To speak"], english=True).result == "correct"
    assert grade("the dog", ["dog"], english=True).result == "correct"
    assert grade("hello", ["Hello (Good day)"], english=True).result == "correct"
    assert grade("Good day", ["Hello (Good day)"], english=True).result == "wrong"


def test_english_has_no_accent_grade():
    assert grade("cafe", ["café"], english=True).result == "wrong"


def test_english_courtesy_comma_is_optional_but_words_still_matter():
    assert grade("the bill please", ["The bill, please."], english=True).result == "correct"
    assert grade("the bill", ["The bill, please."], english=True).result == "wrong"
    assert grade("Let's eat Sam", ["Let's eat, Sam."], english=True).result == "wrong"
    assert grade("A számlát kérem", ["A számlát, kérem."]).result == "wrong"
