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
    assert not w.knew.isVisible() and not w.name_button.isVisible()   # no answer yet
    first = w.card.spelling
    w.reveal.click()
    assert w.knew.isVisible() and w.guide.isVisible()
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
