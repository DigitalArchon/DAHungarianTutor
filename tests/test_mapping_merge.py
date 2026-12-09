# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
from conftest import core100, easy, fsi, magyarok, note, top2000
from dateacher.anki.mapping import (
    candidate_from_note,
    orient_ambiguous,
    parse_examples,
    split_headword,
    split_meanings,
)
from dateacher.anki.merge import merge


def cand(n):
    c = candidate_from_note(n)
    assert c is not None
    return c


def test_named_fields_magyarok():
    c = cand(magyarok(1, "krumpli (burgonya)", "~k, ~t, ~ja", "potato",
                      "Fél kiló krumplit veszek.<br>I'm buying half a kilo of potatoes."))
    assert (c.hu, c.key, c.en, c.pos, c.forms) == (
        "krumpli (burgonya)", "krumpli", "potato", "noun", "~k, ~t, ~ja")
    assert "burgonya" in c.hu_variants
    assert c.examples == [{"hu": "Fél kiló krumplit veszek.",
                           "en": "I'm buying half a kilo of potatoes."}]
    assert c.audio == ["hypertts-abc.mp3"]


def test_english_on_front_is_detected_and_pos_marker_kept():
    c = cand(top2000(2, "negotiation", "tárgyalás"))
    assert c.swapped and c.hu == "tárgyalás" and c.en == "negotiation" and c.pos == "noun"
    assert c.images == ["https://example.org/thumb/2_192square.jpg"]


def test_mixed_orientation_within_one_deck():
    a, b = cand(core100(3, "bor", "wine")), cand(core100(4, "szakács", "cook", swapped=True))
    assert (a.hu, a.en, a.swapped) == ("bor", "wine", False)
    assert (b.hu, b.en, b.swapped) == ("szakács", "cook", True)


def test_ambiguous_notes_follow_their_note_type():
    notes = [easy(10, "Ház", "House"), easy(11, "Mert", "Because"),
             easy(12, "Köszönöm", "Thank you")]
    cands = [cand(n) for n in notes]
    assert not cands[1].decided
    orient_ambiguous(cands)
    assert cands[1].hu == "Mert" and cands[1].en == "Because"


def test_alphabet_card_is_a_letter():
    n = note(20, "Basic+", "Hungarian Alphabet",
             {"Front": "I i",
              "Back": "[sound:I i.mp3]<div>Sounds like:</div><div>i in “pit”</div>"})
    c = cand(n)
    assert c.kind == "letter" and c.hu == "I i" and c.key == "letter:i i"


def test_scene_heading_in_brackets_is_kept():
    c = cand(fsi(21, "(Az állomáson.)", "(At the station.)"))
    assert c.key == "az állomáson" and c.kind == "phrase"


def test_split_headword_cases():
    assert split_headword("báty(a)") == ("báty", ["bátya", "báty(a)"])
    assert split_headword("imád valamit/valakit") == ("imád", ["imád valamit/valakit"])
    assert split_headword("gondolkodik (valamin)") == ("gondolkodik", ["gondolkodik (valamin)"])


def test_split_meanings():
    assert split_meanings("little, small") == ["little", "small"]
    assert split_meanings("you speak; he/she speaks") == ["you speak", "he/she speaks"]
    assert split_meanings("Finnish (adj.) / Finn (person)") == [
        "Finnish (adj.)", "Finn (person)"]
    assert split_meanings("Hello (Good day, formal)") == ["Hello (Good day, formal)"]
    # Not split: sentences, phrases, and pieces that would be a lone pronoun.
    assert split_meanings("Hello, Mr. Johnson! How are you?") == [
        "Hello, Mr. Johnson! How are you?"]
    assert split_meanings("Where are you hurrying, Madam?", phrase=True) == [
        "Where are you hurrying, Madam?"]
    assert split_meanings("your, his wife") == ["your, his wife"]
    assert split_meanings("you speak; he, she speaks") == ["you speak", "he, she speaks"]
    assert split_meanings("Mr., sir, gentleman") == ["Mr.", "sir", "gentleman"]


def test_examples_italic_style():
    raw = ("<br><br>A ló barna.<br><i>The horse is brown.</i><br><br>"
           "A barna kabát meleg.<br><i>The brown coat is warm.</i><br><br>")
    assert [e["hu"] for e in parse_examples(raw)] == [
        "A ló barna.", "A barna kabát meleg."]


def test_merge_keeps_one_word_and_prefers_the_consensus_definition():
    notes = [fsi(30, "köszönöm", "I thank"), easy(31, "Köszönöm", "Thank you"),
             core100(32, "köszönöm", "Thank you!"), top2000(33, "thank you", "köszönöm")]
    words = merge([cand(n) for n in notes])
    assert len(words) == 1
    w = words[0]
    assert w.hu == "köszönöm"            # not the capitalised "Köszönöm"
    assert w.en.casefold().startswith("thank you")
    assert "I thank" in w.meanings       # still accepted as an answer
    assert len(w.sources) == 4


def test_merge_orders_audio_people_first_and_keeps_all():
    notes = [magyarok(40, "bor", "~ok", "wine", audio="hypertts-bor.mp3"),
             core100(41, "bor", "wine")]
    w = merge([cand(n) for n in notes])[0]
    assert w.audio == ["41.mp3", "hypertts-bor.mp3"]
    assert w.images == ["41_96square.jpg"]


def test_merge_intro_order_words_in_more_decks_first_phrases_last():
    notes = [magyarok(50, "alma", "~k", "apple"), fsi(51, "Jó napot kívánok!", "Good day!"),
             magyarok(52, "kutya", "~k", "dog"), core100(53, "kutya", "dog")]
    order = [w.hu for w in sorted(merge([cand(n) for n in notes]), key=lambda w: w.intro_order)]
    assert order == ["kutya", "alma", "Jó napot kívánok!"]


def test_seeds_take_the_card_with_most_reviews_per_direction():
    reviews = [(1_700_000_000_000, 3, 0, -600), (1_700_100_000_000, 3, 1, 3)]
    notes = [fsi(60, "ház", "house", reviews=reviews[:1]),
             core100(61, "ház", "house", reviews=reviews),
             top2000(62, "house", "ház", reviews=reviews[:1])]
    w = merge([cand(n) for n in notes])[0]
    assert len(w.seeds["hu_en"]) == 2     # Core 100 card, HU on the front
    assert len(w.seeds["en_hu"]) == 1     # top 2000 card, EN on the front


def test_a_card_anki_shows_as_new_is_new_whatever_its_log():
    reviews = [(1_700_000_000_000, 3, 0, -600), (1_700_100_000_000, 3, 1, 3)]
    reset = core100(61, "ház", "house", reviews=reviews, ctype=0)   # "Forget", or a
    w = merge([cand(reset)])[0]                                     # shared deck's author
    assert not w.seeds and not w.seed_ivl



def test_homographs_stay_apart():
    notes = [magyarok(70, "hat valamire/valakire", "hatni, hatott", "to affect", pos="i"),
             fsi(71, "hat", "six"), top2000(72, "six", "hat", pos="num")]
    words = {w.key: w for w in merge([cand(n) for n in notes])}
    assert set(words) == {"hat", "hat#verb"}
    assert words["hat"].en.casefold() == "six" and len(words["hat"].sources) == 2
    assert words["hat#verb"].en == "to affect" and words["hat#verb"].hu.startswith("hat vala")


def test_homographs_stay_apart_when_other_decks_have_both():
    # A dictionary deck's "hat = affect" (no part of speech) and a frequency deck's
    # verb join the framed verb, not "six".
    notes = [magyarok(75, "hat valamire/valakire", "hatni, hatott", "to affect", pos="i"),
             fsi(76, "hat", "six"),
             note(77, "Basic (and reversed card) import", "The Hungarian Dictionary",
                  {"Front": "hat", "Back": "affect", "Audio": "[sound:hat_0.mp3]"}),
             wiktionary_style(78, "hat", "hat\nsix\n", pos="numeral"),
             wiktionary_style(79, "hat", "hat\naffect, have influence\n", pos="verb")]
    words = {w.key: w for w in merge([cand(n) for n in notes])}
    assert set(words) == {"hat", "hat#verb"}
    assert words["hat"].en.casefold() == "six" and len(words["hat"].sources) == 2
    assert len(words["hat#verb"].sources) == 3


def test_one_odd_gloss_or_a_short_word_does_not_split_a_verb():
    notes = [magyarok(80, "aggódik valamin", "aggódni", "to worry over sth", pos="i"),
             top2000(81, "worry", "aggódik", pos="v"),
             note(82, "Basic (and reversed card) import", "The Hungarian Dictionary",
                  {"Front": "aggódik", "Back": "be anxious", "Audio": ""})]
    assert len(merge([cand(n) for n in notes])) == 1
    notes = [magyarok(83, "megy valahova", "menni, ment", "to go somewhere", pos="i"),
             fsi(84, "megy", "you go; he, she, it goes"), core100(85, "megy", "go")]
    assert len(merge([cand(n) for n in notes])) == 1


def test_same_family_still_merges():
    notes = [magyarok(73, "imád valamit/valakit", "imádni", "to adore", pos="i"),
             top2000(74, "adore", "imád", pos="v")]
    assert len(merge([cand(n) for n in notes])) == 1


def test_the_bare_headword_is_an_accepted_answer():
    c = candidate_from_note(magyarok(1, "hoz valamit", "", "to bring sth"))
    assert c.key == "hoz" and "hoz" in c.hu_variants


def test_cloze_notes_and_words_without_english_are_left_out():
    assert candidate_from_note(note(2, "Cloze", "Deck", {"Text": "Ez egy {{c1::ház}}.",
                                                          "Extra": ""})) is None
    blank = candidate_from_note(magyarok(3, "üres", "", ""))
    assert blank is None or merge([blank]) == []


def test_turning_a_note_round_never_leaves_it_without_a_word():
    notes = [note(n, "Mixed", "Deck", {"A": en, "B": hu}) for n, (en, hu) in enumerate(
        [("the house", "a ház"), ("the dog", "a kutya"), ("the cat", "a macska")], 10)]
    odd = note(20, "Mixed", "Deck", {"A": "", "B": "taxi"})
    cands = [c for c in map(candidate_from_note, notes + [odd]) if c]
    orient_ambiguous(cands)
    assert all(c.key for c in cands)


def test_adverts_and_grammar_labels_in_brackets_are_not_answers():
    ad = note(30, "Basic-2e165", "Some words", {
        "Front": "<img src='1.jpg'><br><br>chicken",
        "Back": "csirke[sound:1.mp3]<br><br>(<a href=\"http://x.example\">More free "
                "lessons at x.example</a>)"})
    c = candidate_from_note(ad)
    assert c.hu == "csirke" and c.hu_variants == []
    head, variants = split_headword("cigarettát (accusative)")
    assert head == "cigarettát" and "accusative" not in variants
    assert split_headword("krumpli (burgonya)")[1][0] == "burgonya"


def test_a_thousands_comma_never_splits_a_meaning():
    assert split_meanings("1,500 forints.") == ["1,500 forints."]
    assert split_meanings("house, home") == ["house", "home"]


def test_an_abbreviation_is_not_the_word_it_looks_like():
    abbr = candidate_from_note(magyarok(40, "de. (délelőtt)", "", "AM"))
    but = candidate_from_note(magyarok(41, "de", "", "but"))
    yes = candidate_from_note(magyarok(42, "Igen.", "", "Yes."))
    assert abbr.key != but.key and yes.key == candidate_from_note(
        magyarok(43, "igen", "", "yes")).key


def test_ways_of_saying_one_thing_are_all_answers():
    c = cand(note(1, "Short Stories", "Hungarian Short Stories", {
        "Hungarian": "jó reggelt / jó reggelt kívánok", "English": "good morning",
        "Audio": "[sound:x.mp3]"}))
    assert (c.key, c.hu, c.hu_variants) == ("jó reggelt", "jó reggelt",
                                            ["jó reggelt kívánok"])
    pair = cand(note(2, "Short Stories", "Hungarian Short Stories", {
        "Hungarian": "alkohol / alkoholista", "English": "alcohol / alcoholic",
        "Audio": "[sound:y.mp3]"}))
    assert pair.hu == "alkohol / alkoholista" and pair.meanings == ["alcohol", "alcoholic"]


def wiktionary_style(nid, word, answer, pos="noun", ipa="IPA: [x]"):
    return note(nid, "Simple Model", "A Wiktionary-based deck",
                {"Question": word, "IPA": ipa, "POS": pos, "Audio": f"[sound:{word}.mp3]",
                 "Answer": answer, "Example": ""})


def test_a_wiktionary_style_deck_gives_its_senses_not_its_pronunciation():
    c = cand(wiktionary_style(1, "hasznos", "hasznos (comparative hasznosabb, superlative "
                                   "leghasznosabb)\n\nuseful (having a practical use)\n",
                     pos="adjective", ipa="IPA: [ˈhɒsnoʃ]"))
    assert (c.hu, c.en, c.meanings, c.pos) == ("hasznos", "useful", ["useful"], "adjective")
    assert c.audio == ["hasznos.mp3"]
    c = cand(wiktionary_style(2, "is", "is (not comparable)\n\nalso, too, as well\neven\n"
                              "(after an interrogative word) again", pos="adverb"))
    assert c.en == "also, too, as well"
    assert c.meanings == ["also", "too", "as well", "even", "again"]
    c = cand(wiktionary_style(3, "hogy", "hogy\nthat\nso, so that; Specifying the aim or "
                                         "goal of an action. The verb that follows is in "
                                         "the subjunctive.\n",
                     pos="conjunction"))
    assert c.meanings == ["that", "so", "so that"]
    assert cand(wiktionary_style(4, "utazás", "utazás (plural utazások)\n\ntravelling, travel (act "
                                     "of travel(l)ing)\njourney, trip\n")).meanings == [
        "travelling", "travel", "journey", "trip"]


def test_a_note_that_is_only_another_words_form_is_left_out():
    for word, answer in [("lehetőséget", "lehetőséget\naccusative singular of lehetőség\n"),
                         ("elmúlt", "elmúlt\nthird-person singular past of elmúlik\n"),
                         ("legfontosabb", "legfontosabb\nsuperlative degree of fontos\n")]:
        assert candidate_from_note(wiktionary_style(5, word, answer)) is None
    letter = "s\nThe thirty-first letter of the Hungarian alphabet, written in the Latin script."
    assert candidate_from_note(wiktionary_style(8, "s", letter, pos="letter")) is None


def test_a_wiktionary_definition_shows_which_side_is_english():
    # The definition repeats the word and its forms, so it can look the more Hungarian.
    c = cand(wiktionary_style(6, "polgármester", "polgármester (plural polgármesterek)\n\nmayor\n"))
    assert (c.hu, c.en, c.swapped) == ("polgármester", "mayor", False)
    turned = note(7, "Simple Model", "d", {"Front": "lakás (plural lakások)\n\nflat, home",
                                           "Back": "lakás"})
    c = cand(turned)
    assert (c.hu, c.en, c.swapped) == ("lakás", "flat, home", True)
