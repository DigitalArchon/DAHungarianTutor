# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import wave
from pathlib import Path

from dateacher import db, selector
from dateacher.gui.alphabet_window import AlphabetWindow, letters


def test_every_letter_has_a_guide_and_bundled_audio():
    cards = letters()
    alphabet = ("a á b c cs d dz dzs e é f g gy h i í j k l ly m n ny o ó ö ő p q r s sz "
                "t ty u ú ü ű v w x y z zs")
    assert " ".join(card.spelling for card in cards) == alphabet
    for card in cards:
        assert card.guide and card.name and card.meaning and card.spelling in card.word.lower()
        for recording in (card.name_audio, card.word_audio):
            assert recording.is_file()
            if recording.suffix == ".wav":
                with wave.open(str(recording), "rb") as wav:
                    assert wav.getnframes() > wav.getframerate() / 10
                    assert any(wav.readframes(wav.getnframes()))


def test_alphabet_cards_can_be_revealed_replayed_and_revisited(qtbot):
    w = AlphabetWindow()
    qtbot.addWidget(w)
    w.show()
    assert w.card.spelling == "a" and not w.previous.isEnabled()
    w.list.setCurrentRow(7)
    assert w.card.spelling == "dzs" and not w.guide.isVisible()
    w.reveal.click()
    assert "dzsessz" in w.example.text() and w.guide.isVisible()
    w.name_button.click()
    assert Path(w.audio.player.source().toLocalFile()) == w.card.name_audio
    w.example_button.click()
    assert Path(w.audio.player.source().toLocalFile()) == w.card.word_audio
    w.next.click()
    assert w.card.spelling == "e" and not w.example.isVisible()
    w.previous.click()
    assert w.card.spelling == "dzs"
    w.list.setCurrentRow(len(w.cards) - 1)
    assert not w.next.isEnabled()
    w.close()
    assert w.audio.player.source().isEmpty()


def test_an_old_alphabet_review_stays_out_of_timed_lessons(conn):
    vid = conn.execute("INSERT INTO vocab(key, hu, en, kind, created_at, updated_at) "
                       "VALUES('letter:i i', 'I i', 'short ee', 'letter', 'x', 'x')").lastrowid
    conn.execute("INSERT INTO items(kind, ref_id, direction, fsrs_state, due_at) "
                 "VALUES('vocab', ?, 'hu_en', '{}', '2000-01-01')", (vid,))
    assert selector.due_now(conn, db.now()) == 0
    assert selector.next_item(conn, db.now(), selector.Mix()) is None


def test_an_old_alphabet_review_is_not_counted_as_due_or_learning(conn):
    from dateacher import stats
    before = stats.summary(conn, db.now().astimezone())
    vid = conn.execute("INSERT INTO vocab(key, hu, en, kind, created_at, updated_at) "
                       "VALUES('letter:i i', 'I i', 'short ee', 'letter', 'x', 'x')").lastrowid
    conn.execute("INSERT INTO items(kind, ref_id, direction, fsrs_state, due_at) "
                 "VALUES('vocab', ?, 'hu_en', '{}', '2000-01-01')", (vid,))
    after = stats.summary(conn, db.now().astimezone())
    assert after.learning == before.learning and after.forecast == before.forecast


def test_a_test_round_brings_back_the_letters_not_known_yet(qtbot):
    w = AlphabetWindow()
    qtbot.addWidget(w)
    w.show()
    w.rng.seed(4)
    w.start_test([0, 1, 2, 3, 4])                     # a, á, b, c, cs
    assert w.testing and not w.list.isVisible() and w.stop_button.isVisible()
    # No answer yet: the name's button keeps its place, but waits for the sound.
    assert not w.knew.isVisible() and w.name_button.isVisible()
    assert not w.name_button.isEnabled() and "show the sound first" in w.name_button.toolTip()
    assert w.audio.player.source().isEmpty()          # and the name isn't said: it's the answer
    first = w.card.spelling
    w.reveal.click()
    assert w.knew.isVisible() and w.guide.isVisible() and w.name_button.isEnabled()
    assert Path(w.audio.player.source().toLocalFile()) == w.card.name_audio  # heard
    w.not_yet.click()
    seen = []
    while w.stack.currentIndex() == 0:
        seen.append(w.card.spelling)
        assert not w.guide.isVisible()                # each card starts hidden
        w.reveal.click()
        w.knew.click()
    assert seen.index(first) == 3                     # back three cards later
    assert len(seen) == 5 and set(seen) == {"a", "á", "b", "c", "cs"}
    assert "All 5 letters done: 4 known the first time" in w.summary_text.text()
    assert first.capitalize() in w.summary_text.text() and w.again_button.isVisible()
    w.again_button.click()                            # only the missed one
    assert w.card.spelling == first and w.round_size == 1
    w.reveal.click()
    w.knew.click()
    assert "1 known the first time" in w.summary_text.text()
    assert not w.again_button.isVisible()
    w.end_test()
    assert not w.testing and w.list.isVisible() and not w.knew.isVisible()


def test_closing_in_the_middle_of_a_test_opens_on_the_letters(qtbot):
    w = AlphabetWindow()
    qtbot.addWidget(w)
    w.show()
    w.start_test()
    assert w.round_size == 44
    w.close()
    w.show()
    assert not w.testing and w.list.isVisible() and w.stack.currentIndex() == 0


def test_a_letters_name_is_said_when_it_is_chosen_unless_muted(qtbot):
    """Only Hear letter name said it. Choosing a letter says it too; Mute letter names
    stops that (and the name in a test), and the button still plays it."""
    told, played = [], []
    w = AlphabetWindow(on_mute=told.append)
    qtbot.addWidget(w)
    w.audio.play_file = lambda path, *a: played.append(path)
    w.show()
    assert not played and not w.muted                 # nothing said as the window opens
    assert w.mute_button.text() == "Mute letter names"
    w.list.setCurrentRow(7)                           # a click on Dzs
    assert played == [w.cards[7].name_audio]
    w.next.click()                                    # the buttons and arrows choose too
    assert played[1:] == [w.cards[8].name_audio]
    w.mute_button.click()
    assert w.muted and told == [True] and w.mute_button.text() == "Unmute letter names"
    assert "Hear letter name still plays it" not in w.mute_button.toolTip()
    w.list.setCurrentRow(3)
    assert len(played) == 2                           # muted: chosen in silence
    w.name_button.click()                             # asked for: played
    assert played[2:] == [w.cards[3].name_audio]
    w.start_test([5])
    w.reveal.click()
    assert w.knew.isVisible() and len(played) == 3    # nor by itself in a test
    w.end_test()
    assert len(played) == 3                           # back at the letters: nothing said
    w.mute_button.click()
    assert told == [True, False] and "Hear letter name still plays it" in w.mute_button.toolTip()
    w.list.setCurrentRow(4)
    assert played[3:] == [w.cards[4].name_audio]
    w.start_test([6])                                 # unmuted, a test: not as it's shown,
    assert len(played) == 4
    w.reveal.click()                                  # but as its sound is
    assert played[4:] == [w.cards[6].name_audio]
    again = AlphabetWindow(muted=True)                # as it was left
    qtbot.addWidget(again)
    assert again.muted and again.mute_button.text() == "Unmute letter names"


def test_show_sound_opens_one_box_below_itself(qtbot):
    """Its text came above Hear letter name and its example below: the name's button sat
    in the middle of what Show sound opened."""
    w = AlphabetWindow()
    qtbot.addWidget(w)
    w.show()
    assert not w.sound.isVisible() and w.name_button.isVisible() and w.mute_button.isVisible()
    name_at, reveal_at = w.name_button.geometry().top(), w.reveal.geometry().top()
    w.reveal.click()
    assert w.sound.isVisible()
    for inside in (w.guide, w.example, w.example_button):
        assert inside.parent() is w.sound and inside.isVisible()
    # Nothing above the button moved, and all it opened is under it.
    assert (w.name_button.geometry().top(), w.reveal.geometry().top()) == (name_at, reveal_at)
    assert w.name_button.geometry().bottom() < w.reveal.geometry().top()
    assert w.reveal.geometry().bottom() < w.sound.geometry().top()
    assert w.name_button.text() == f"Hear letter name ({w.card.name})"
    w.reveal.click()
    assert not w.sound.isVisible() and w.name_button.geometry().top() == name_at
