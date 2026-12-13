# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The built-in deck supplies the study card even when imports came first."""
import json
from pathlib import Path

import pytest

from conftest import fsi, magyarok, top2000
from dateacher import corrections, db, deck
from dateacher.anki import importer


class Media:
    def media_bytes(self, name):
        return b"ID3 audio"


def write_deck(path, version, en_haz="house, home"):
    rows = [{"deck": "DATeacher", "version": version, "licence": "CC BY-SA 4.0"},
            {"id": "step-001", "kind": "phrase", "hu": "Szia!", "en": "Hi! / Bye!",
             "meanings": ["Hi!", "Bye!"], "pos": "", "forms": "",
             "note": "Informal, to one person.", "examples": []},
            {"id": "word-ház", "kind": "word", "hu": "ház", "en": en_haz,
             "meanings": ["house", "home"], "pos": "noun", "forms": "házak, házat",
             "note": "Also: a building.", "examples": [
                 {"hu": "A ház nagy.", "en": "The house is big.", "source": "own"}]},
            {"id": "word-kutya", "kind": "word", "hu": "kutya", "en": "dog",
             "meanings": ["dog"], "pos": "noun", "forms": "kutyák, kutyát", "note": "",
             "examples": []}]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8")


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    path = tmp_path / "deck.jsonl"
    monkeypatch.setattr(deck, "cards_file", lambda: path)
    write_deck(path, "v1")
    return path


def word(conn, key):
    """The word in our deck if it is there, else in the deck that has it."""
    return conn.execute("SELECT * FROM vocab WHERE key=? ORDER BY deck != ?, id",
                        (key, db.OUR_DECK)).fetchone()


def theirs(conn, key):
    return conn.execute("SELECT * FROM vocab WHERE key=? AND deck != ?",
                        (key, db.OUR_DECK)).fetchone()


def test_our_card_takes_priority_over_an_earlier_import(conn, tmp_path, shipped):
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)",
                                          audio="hypertts-haz.mp3")], Media(), tmp_path / "m")
    assert deck.needs_install(conn)
    assert deck.install(conn) == 3 and not deck.needs_install(conn)
    haz = word(conn, "ház")
    assert haz["deck"] == db.OUR_DECK
    assert (haz["en"], haz["forms"], haz["note"]) == ("house, home", "házak, házat",
                                                     "Also: a building.")
    assert json.loads(haz["examples"])[0]["hu"] == "A ház nagy."
    assert json.loads(haz["audio"]) == []                   # ours has no recording here
    assert [r[0] for r in conn.execute(
        "SELECT deck FROM vocab_sources WHERE vocab_id=?", (haz["id"],))] == ["DATeacher"]
    mok = theirs(conn, "ház")                               # MagyarOK's stays as it was
    assert (mok["deck"], mok["en"], mok["forms"]) == ("MagyarOK+", "house (building)", "~ak")
    assert len(json.loads(mok["audio"])) == 1
    assert [tuple(r) for r in conn.execute(
        "SELECT id, audio FROM study_vocab WHERE key='ház'")] == [(haz["id"], mok["audio"])]
    kutya = word(conn, "kutya")                                      # only in our deck
    assert kutya["en"] == "dog" and conn.execute(
        "SELECT count(*) FROM items WHERE kind='vocab' AND ref_id=?", (kutya["id"],)
    ).fetchone()[0] == 2
    assert word(conn, "szia")["note"] == "Informal, to one person."


def test_a_later_import_keeps_the_decks_card_and_yours_wins(conn, tmp_path, shipped):
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)")], Media(),
                          tmp_path / "m")
    deck.install(conn)
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)")], Media(),
                          tmp_path / "m")                           # Anki again
    assert word(conn, "ház")["en"] == "house, home"
    corrections.set_fields(conn, word(conn, "ház")["id"], {"en": "my house"}, "user")
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)")], Media(),
                          tmp_path / "m")
    assert word(conn, "ház")["en"] == "my house"                     # your correction
    write_deck(shipped, "v2", en_haz="house")                        # a new deck ships
    assert deck.needs_install(conn)
    deck.install(conn)
    haz = word(conn, "ház")
    assert haz["en"] == "my house" and haz["forms"] == "házak, házat"
    assert db.get_state(conn, "deck_version") == "v2"


def test_no_deck_shipped_does_nothing(conn):
    assert not deck.needs_install(conn) and deck.install(conn) == 0


def test_the_deck_beats_an_ai_reviews_correction_but_keeps_its_answers(conn, tmp_path,
                                                                        shipped):
    deck.install(conn)
    corrections.set_fields(conn, word(conn, "ház")["id"],
                           {"en": "house (building)", "meanings": ["house (building)",
                                                                   "building"],
                            "note": "The review's note."}, "ai-review")
    haz = word(conn, "ház")
    assert (haz["en"], haz["note"]) == ("house, home", "Also: a building.")
    assert json.loads(haz["meanings"]) == ["house", "home", "house (building)", "building"]
    write_deck(shipped, "v2")
    deck.install(conn)                                              # and again on install
    assert word(conn, "ház")["note"] == "Also: a building."


def test_a_review_correction_still_fixes_a_word_the_deck_lacks(conn, tmp_path, shipped):
    importer.import_notes(conn, [magyarok(1, "alma", "~k", "apple tree")], Media(),
                          tmp_path / "m")
    corrections.set_fields(conn, word(conn, "alma")["id"], {"en": "apple"}, "ai-review")
    deck.install(conn)
    importer.import_notes(conn, [magyarok(1, "alma", "~k", "apple tree")], Media(),
                          tmp_path / "m")
    assert word(conn, "alma")["en"] == "apple"


def test_a_review_approved_over_your_correction_leaves_the_word_yours(conn, tmp_path,
                                                                      shipped):
    deck.install(conn)
    vid = word(conn, "ház")["id"]
    corrections.set_fields(conn, vid, {"en": "my house"}, "user")
    corrections.set_fields(conn, vid, {"note": "The review's note."}, "ai-review")
    write_deck(shipped, "v2")
    deck.install(conn)
    haz = word(conn, "ház")
    assert (haz["en"], haz["note"]) == ("my house", "The review's note.")


def test_the_decks_card_stays_with_its_meaning_when_a_word_splits_later(conn, tmp_path,
                                                                         shipped, qapp):
    from dateacher import lessons
    from dateacher.gui.word_list import WordModel

    # vár is "to wait" and "castle". Our deck has the verb; more of our own notes (the FSI
    # course, say) bring the castle and a framed verb, and the verb becomes vár#verb: the
    # card goes with it.
    rows = [{"deck": "DATeacher", "version": "v1"},
            {"id": "word-vár", "kind": "word", "hu": "vár", "en": "to wait",
             "meanings": ["to wait", "to expect"], "pos": "verb", "forms": "várt, várni",
             "note": "Vár valakire: to wait for someone.", "examples": []}]
    shipped.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
    deck.install(conn)
    importer.import_notes(conn, [magyarok(1, "vár valakire", "várni", "to wait for sb",
                                          pos="i", deck="DATeacher"),
                                 fsi(2, "vár", "castle, fort"),
                                 top2000(3, "castle", "vár", pos="n", deck="DATeacher")],
                          Media(), tmp_path / "m", builtin=True)
    castle, verb = word(conn, "vár"), word(conn, "vár#verb")
    assert castle["en"] == "castle, fort" and castle["note"] == ""
    assert (verb["en"], verb["note"]) == ("to wait", "Vár valakire: to wait for someone.")
    # The shipped card follows its note even though deck_cards still has its old key.
    assert [r[0] for r in conn.execute("SELECT id FROM study_vocab")] == [verb["id"]]
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id=?",
                        (verb["id"],)).fetchone()[0]
    assert {"castle", "to wait"} <= set(lessons.build(conn, item).accepted)
    importer.import_notes(conn, [top2000(4, "another version", "vár")], Media(), tmp_path / "m")
    model = WordModel(conn)
    model.reload()
    card, = model.rows
    assert "castle" in card["search"] and "another version" not in card["search"]


def test_the_decks_recordings_come_with_its_words(conn, tmp_path, shipped, monkeypatch):
    audio = tmp_path / "deck_audio"
    audio.mkdir()
    (audio / "wikt-0123456789abcdef.mp3").write_bytes(b"ID3 a recording of kutya")
    monkeypatch.setattr(deck, "audio_dir", lambda: audio)
    rows = [{"deck": "DATeacher", "version": "v1"},
            {"id": "word-kutya", "kind": "word", "hu": "kutya", "en": "dog",
             "meanings": ["dog"], "pos": "noun", "forms": "", "note": "", "examples": [],
             "audio": ["wikt-0123456789abcdef.mp3"]},
            {"id": "word-macska", "kind": "word", "hu": "macska", "en": "cat",
             "meanings": ["cat"], "pos": "noun", "forms": "", "note": "", "examples": [],
             "audio": ["../escape.mp3"]}]
    shipped.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
    deck.install(conn)
    (file,) = json.loads(word(conn, "kutya")["audio"])
    media = next((tmp_path / "data").rglob(file))
    assert media.read_bytes() == b"ID3 a recording of kutya"
    assert json.loads(word(conn, "macska")["audio"]) == []          # never outside its folder


def test_the_decks_copies_reach_the_disk_before_it_is_recorded_as_in(conn, tmp_path, shipped,
                                                                    monkeypatch):
    """Its recordings are written without a flush each, and flushed together: before the
    deck's version is recorded, so a crash in between means installing again."""
    from dateacher import paths
    seen = []
    monkeypatch.setattr(paths, "flush_folder", lambda folder: seen.append(
        (folder, db.get_state(conn, "deck_version"))))
    deck.install(conn)
    assert [(folder, bool(version)) for folder, version in seen] == [(paths.media_dir(), False)]
    assert db.get_state(conn, "deck_version")


def test_the_decks_pictures_come_with_its_words(conn, tmp_path, shipped, monkeypatch):
    pictures = tmp_path / "deck_pictures"
    pictures.mkdir()
    (pictures / "emoji_u1f415.png").write_bytes(b"\x89PNG a drawing of a dog")
    monkeypatch.setattr(deck, "pictures_dir", lambda: pictures)
    rows = [{"deck": "DATeacher", "version": "v1"},
            {"id": "word-kutya", "kind": "word", "hu": "kutya", "en": "dog",
             "meanings": ["dog"], "pos": "noun", "forms": "", "note": "", "examples": [],
             "images": ["emoji_u1f415.png"]}]
    shipped.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
    deck.install(conn)
    (file,) = json.loads(word(conn, "kutya")["images"])
    media = next((tmp_path / "data").rglob(file))
    assert media.read_bytes() == b"\x89PNG a drawing of a dog"


def test_a_newer_deck_retires_the_cards_it_no_longer_has(conn, tmp_path, shipped):
    from dateacher import lessons, srs
    importer.import_notes(conn, [magyarok(1, "kutya", "~k", "dog")], Media(), tmp_path / "m")
    deck.install(conn)
    # Studied: Szia! (history) and ház (Known). v2 drops Szia! and kutya's card (MagyarOK
    # still gives kutya) and renames ház's (a card's id comes from its headword).
    item = conn.execute("SELECT i.id FROM items i JOIN vocab v ON v.id=i.ref_id WHERE "
                        "v.key='szia' AND i.direction='hu_en'").fetchone()[0]
    lesson = lessons.build(conn, item, new=True)
    lesson.shown_at = db.now()
    lessons.record(conn, lesson, "Szia!", srs.make_scheduler(fuzz=False))
    lessons.set_known(conn, word(conn, "ház")["id"], True)
    rows = [json.loads(line) for line in shipped.read_text(encoding="utf-8").splitlines()]
    rows[0]["version"] = "v2"
    rows[2]["id"] = "word-ház-noun"
    shipped.write_text(json.dumps(rows[0]) + "\n" + json.dumps(rows[2]) + "\n")
    assert deck.needs_install(conn) and deck.install(conn) == 1
    szia = word(conn, "szia")                      # studied: kept, but no longer asked
    assert szia is not None and {r[0] for r in conn.execute(
        "SELECT suspended FROM items WHERE kind='vocab' AND ref_id=?", (szia["id"],))} == {1}
    haz = word(conn, "ház")                        # the renamed card: the same word
    assert haz["known"] == 1 and haz["en"] == "house, home" and not conn.execute(
        "SELECT 1 FROM items WHERE ref_id=? AND kind='vocab' AND suspended=1",
        (haz["id"],)).fetchone()
    kutya = word(conn, "kutya")                    # another deck still gives it
    assert kutya is not None and not conn.execute(
        "SELECT 1 FROM items WHERE ref_id=? AND kind='vocab' AND suspended=1",
        (kutya["id"],)).fetchone()
    assert [r[0] for r in conn.execute("SELECT deck FROM vocab_sources WHERE vocab_id=?",
                                       (kutya["id"],))] == [
        "MagyarOK+::MagyarOK A1+::MagyarOK A1+: 1. Lecke"]


def test_a_dropped_card_nobody_studied_goes(conn, tmp_path, shipped):
    deck.install(conn)
    rows = [json.loads(line) for line in shipped.read_text(encoding="utf-8").splitlines()]
    rows[0]["version"] = "v2"
    shipped.write_text("".join(json.dumps(r) + "\n" for r in rows[:3]))     # no kutya
    deck.install(conn)
    assert word(conn, "kutya") is None
    assert conn.execute("SELECT count(*) FROM items WHERE kind='vocab' AND ref_id NOT IN "
                        "(SELECT id FROM vocab)").fetchone()[0] == 0


def test_undoing_your_correction_brings_the_decks_card_back(conn, tmp_path, shipped):
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)")], Media(),
                          tmp_path / "m")
    deck.install(conn)
    vid = word(conn, "ház")["id"]
    corrections.set_fields(conn, vid, {"en": "my house", "note": "Mine."}, "user")
    assert corrections.undo(conn, vid)
    haz = word(conn, "ház")
    assert (haz["en"], haz["note"]) == ("house, home", "Also: a building.")
    assert json.loads(haz["meanings"]) == ["house", "home"]


def test_a_reviews_fix_shows_as_it_will_after_the_next_import(conn, tmp_path, shipped):
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)")], Media(),
                          tmp_path / "m")
    deck.install(conn)
    corrections.apply_findings(conn, [{"key": "ház", "severity": "wrong", "en": "dwelling",
                                       "note": "The review's note."}])
    now = word(conn, "ház")
    assert (now["en"], now["note"]) == ("house, home", "Also: a building.")   # the card's
    assert "dwelling" in json.loads(now["meanings"])                          # an answer
    importer.import_notes(conn, [magyarok(1, "ház", "~ak", "house (building)")], Media(),
                          tmp_path / "m")
    later = word(conn, "ház")
    assert (later["en"], later["note"], later["meanings"]) == (now["en"], now["note"],
                                                               now["meanings"])


def test_a_phrase_with_a_frame_is_said_from_english_frame_first(conn, shipped):
    from dateacher import lessons, srs
    rows = [{"deck": "DATeacher", "version": "v1"},
            {"id": "step-egy kávét kérek", "kind": "phrase", "hu": "Egy kávét kérek.",
             "en": "A coffee, please.", "meanings": ["A coffee, please."], "pos": "",
             "forms": "", "note": "", "examples": [], "frame": "Egy ___ kérek."}]
    shipped.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
    deck.install(conn)
    vid = word(conn, "egy kávét kérek")["id"]
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='en_hu'",
                        (vid,)).fetchone()[0]                 # a phrase, said from English
    first = lessons.build(conn, item)
    assert first.instruction == "Fill in the Hungarian: Egy ___ kérek."
    assert lessons.grade_answer(first, "kávét").result == "correct"
    assert lessons.grade_answer(first, "Egy kávét kérek.").result == "correct"
    assert lessons.grade_answer(first, "kávé").result == "wrong"       # the -t is the point
    first.shown_at = db.now()
    lessons.record(conn, first, "kávét", srs.make_scheduler(fuzz=False))
    whole = lessons.build(conn, item)                         # once right: the whole of it
    assert whole.instruction == "Type it in Hungarian" and whole.accepted[0] == "Egy kávét kérek."


def test_a_card_without_a_frame_is_said_from_english_whole(conn, shipped):
    # deck.install keeps every field: a card with no frame has "frame": null.
    from dateacher import lessons
    deck.install(conn)
    vid = word(conn, "ház")["id"]
    assert json.loads(conn.execute("SELECT fields FROM deck_cards WHERE key='ház'")
                      .fetchone()[0])["frame"] is None
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='en_hu'",
                        (vid,)).fetchone()[0]
    lesson = lessons.build(conn, item)
    assert lesson.instruction == "Type it in Hungarian" and lesson.accepted[0] == "ház"


def test_akkori_grades_the_adjective_in_english(conn, monkeypatch):
    from dateacher import lessons
    path = Path(deck.__file__).parent / "resources/deck.jsonl"
    monkeypatch.setattr(deck, "cards_file", lambda: path)
    head, cards = deck.load()
    card = next(c for c in cards if c["id"] == "word-akkori")
    monkeypatch.setattr(deck, "load", lambda: (head, [card]))
    deck.install(conn)
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en'").fetchone()[0]
    lesson = lessons.build(conn, item)
    assert lessons.grade_answer(lesson, "of that time").result == "correct"
    assert lessons.grade_answer(lesson, "at the time").result == "wrong"


def test_imports_add_media_and_missing_words_to_the_built_in_deck(conn, tmp_path, shipped):
    from conftest import note
    from dateacher import decks, frequency, lessons, stats
    from test_gui import _silent_wav

    class Files:
        def media_bytes(self, name):
            if name == "wave.png":
                return b"\x89PNG\r\n\x1a\n"
            wav = _silent_wav()
            return wav if name == "speaker.wav" else wav[:-2] + b"\x01\0"

    deck.install(conn)
    imported = [
        note(1, "Basic", "A", {"Hungarian": "szia", "English": "Hello",
                               "Audio": "[sound:hypertts-hi.wav]"}),
        note(2, "Basic", "B", {"Hungarian": "SZIA.", "English": "Goodbye",
                               "Audio": "[sound:speaker.wav]", "Picture": '<img src="wave.png">'}),
        note(3, "Basic", "B", {"Hungarian": "szélmalom", "English": "windmill"}),
        note(4, "Basic", db.OUR_DECK, {"Hungarian": "Szia!", "English": "Another version",
                                       "Audio": "[sound:speaker.wav]"})]
    for count in (1, 0):
        result = importer.import_notes(conn, imported, Files(), tmp_path / "m")
        assert result.words_new == count
        assert stats.summary(conn, db.now()).words == 4
        assert len(frequency.order(conn, None)) == 4
        szia, = conn.execute("SELECT * FROM study_vocab WHERE key='szia'")
        assert szia["deck"] == db.OUR_DECK
        item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                            (szia["id"],)).fetchone()[0]
        lesson = lessons.build(conn, item)
        assert (lesson.hu, lesson.en) == ("Szia!", "Hi! / Bye!")
        assert "Informal, to one person." in lesson.explanation
        assert "Another version" not in lesson.accepted
        assert len(lesson.images) == 1
        assert len(lesson.audio) == 2
        assert (tmp_path / "m" / lesson.audio[0]).read_bytes() == _silent_wav()
        assert conn.execute("SELECT en FROM study_vocab WHERE key='szélmalom'").fetchone()[0] \
            == "windmill"
    decks.remove(conn, "B")
    decks.remove(conn, db.OUR_DECK + " (imported)")
    after = lessons.build(conn, item)
    assert after.audio == lesson.audio[1:] and not after.images
    assert stats.summary(conn, db.now()).words == 3


def test_the_decks_computer_voices_and_example_recordings_go_in_with_it(conn, tmp_path,
                                                                       monkeypatch, qapp):
    """A word with no person's recording has the deck's computer voices; an example has
    its recording, put in the media folder as a word's is, and the lesson and the Words
    list each give it a play link."""
    from dateacher import lessons, paths
    from dateacher.gui import lesson_window, unsure, word_list
    from dateacher.gui.media import PictureFetcher
    from test_gui import _silent_wav
    voices = tmp_path / "voices"
    voices.mkdir()
    for name in ("tts-reka-0000000000000001.mp3", "tts-levente-0000000000000002.mp3"):
        (voices / name).write_bytes(_silent_wav() + name.encode())
    monkeypatch.setattr(deck, "voices_dir", lambda: voices)
    path = tmp_path / "deck.jsonl"
    rows = [{"deck": "DATeacher", "version": "v1", "licence": "CC BY-SA 4.0"},
            {"id": "word-ház", "kind": "word", "hu": "ház", "en": "house",
             "meanings": ["house"], "pos": "noun", "forms": "házak, házat", "note": "",
             "audio": ["tts-reka-0000000000000001.mp3"],
             "audio_unsure": ["tts-reka-0000000000000001.mp3"],
             "examples": [{"hu": "A ház nagy.", "en": "The house is big.", "source": "own",
                           "audio": "tts-levente-0000000000000002.mp3",
                           "audio_unsure": True},
                          {"hu": "Ez egy ház.", "en": "This is a house.", "source": "own",
                           "audio": "tts-missing-0000000000000003.mp3"}]}]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8")
    monkeypatch.setattr(deck, "cards_file", lambda: path)
    deck.install(conn)
    v = conn.execute("SELECT * FROM study_vocab WHERE key='ház'").fetchone()
    said, = json.loads(v["audio"])
    assert (paths.media_dir() / said).read_bytes().endswith(b"tts-reka-0000000000000001.mp3")
    first, second = json.loads(v["examples"])
    played = (paths.media_dir() / first["audio"]).read_bytes()
    assert played.endswith(b"tts-levente-0000000000000002.mp3")
    assert "audio" not in second                       # its file isn't there: shown only
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                        (v["id"],)).fetchone()[0]
    lesson = lessons.build(conn, item)
    examples = dict(zip(lesson.more, lesson.more_audio, strict=True))
    assert examples["A ház nagy. — The house is big."] == first["audio"]
    assert examples["Ez egy ház. — This is a house."] == ""
    # Not checked by a person yet (a computer voice heard back unclearly): marked.
    assert lesson.unsure_audio == [said]
    assert dict(zip(lesson.more, lesson.more_unsure, strict=True)) == {
        **dict.fromkeys(lesson.more, False), "A ház nagy. — The house is big.": True}
    shown = lesson_window.more_text(list(zip(lesson.more, lesson.more_audio,
                                             lesson.more_unsure, strict=True)))
    assert shown.count('href="play:') == 1 and f'href="play:{first["audio"]}"' in shown
    assert shown.count('href="unsure:"') == 1
    w = lesson_window.LessonWindow()
    heard = []
    w.play_example.connect(heard.append)
    w.more.linkActivated.emit(f"play:{first['audio']}")
    w.more.linkActivated.emit("unsure:")                     # says why, plays nothing
    assert heard == [first["audio"]]
    w.show_unsure(True)
    assert not w.unsure_mark.isHidden() and "no person has checked" in w.unsure_mark.toolTip()
    detail = word_list.WordDetail(conn, PictureFetcher(conn))
    detail.show_word(v["id"])
    assert f'href="play:{first["audio"]}"' in detail.body.text()
    assert 'href="unsure:"' in detail.body.text() and detail.unsure_mark.isHidden()
    detail.audio.started.emit(said)                          # the unchecked one plays
    assert not detail.unsure_mark.isHidden()
    # Clicked (or tapped), the mark says why too, not only when hovered.
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QToolTip
    detail.show()
    QTest.mouseClick(detail.unsure_mark, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert QToolTip.text() == unsure.TEXT
    assert detail.unsure_mark.accessibleDescription() == unsure.TEXT
    detail.show_word(None)                                   # no word: no mark left over
    assert detail.unsure_mark.isHidden()
