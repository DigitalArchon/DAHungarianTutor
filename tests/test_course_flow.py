# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A course in the app: stored, opened by the words you know, taught sentence by
sentence, questions after, gap-fills from its notes. Made-up text only (copyright)."""
import json
import random
from datetime import UTC, datetime

import pytest

from dateacher import lessons, paths, selector, srs
from dateacher.courses import gapfill, progress, store
from dateacher.courses.catchbudapest import Course, Gloss, Question, Sentence, Text
from dateacher.grammar import morph
from test_grammar import seed

NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
needs_hunspell = pytest.mark.skipif(morph.checker() is None, reason="no Hunspell")


def course(tmp_path, hu0="Az orvos a kórházban dolgozik."):
    mp3 = tmp_path / "chapter.mp3"
    mp3.write_bytes(b"ID3 not really audio")
    start = hu0.index("ban")
    sentences = [
        Sentence(hu0, "The doctor the hospital-in works.", "The doctor works in the hospital.",
                 [Gloss(start, start + 3, "suffix", "-ban / meaning: in")]),
        Sentence("A kert nagy.", "The garden big.", "The garden is big."),
        Sentence("A pilóta repül.", "The pilot flies.", "The pilot flies."),
    ]
    text = Text("made-up/1.1", "Made-up Stories", "story", "Az orvos – 1. fejezet", 1,
                sentences, {"normal": mp3},
                [Question("Hol dolgozik az orvos?", "Where does the doctor work?",
                          "A kórházban.")])
    return Course("Made-up Stories", [text])


def test_saving_again_keeps_ids_and_resets_a_changed_sentence(conn, tmp_path):
    with conn:
        counts = store.save(conn, course(tmp_path), paths.media_dir())
    assert counts == {"texts": 1, "sentences": 3, "questions": 1, "recordings": 1}
    assert conn.execute("SELECT count(*) FROM items WHERE kind='sentence'").fetchone()[0] == 6
    first = conn.execute("SELECT id FROM sentences WHERE idx=0").fetchone()[0]
    store.set_spans(conn, "normal", [(first, 0.5, 2.25)])
    todo = store.texts_to_align(conn)
    assert len(todo) == 1 and len(todo[0][3]) == 3            # the others aren't placed yet
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    assert json.loads(conn.execute("SELECT spans FROM sentences WHERE id=?",
                                   (first,)).fetchone()[0]) == {"normal": [0.5, 2.25]}
    with conn:
        store.save(conn, course(tmp_path, "Az orvos a kórházban van."), paths.media_dir())
    assert conn.execute("SELECT id, spans FROM sentences WHERE idx=0").fetchone()[:] == (
        first, "{}")
    assert progress.sentence_audio(conn, first) == []


@needs_hunspell
def test_a_text_opens_by_known_words_then_teaches_in_order(conn, tmp_path):
    seed(conn, tmp_path)                    # ház, kert, lakik, orvos, dolgozik, kórház
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    progress.update_coverage(conn)
    coverage = conn.execute("SELECT coverage FROM texts").fetchone()[0]
    assert coverage == 0                            # imported isn't met
    conn.execute("UPDATE items SET fsrs_state='{}' WHERE kind='vocab'")
    progress.update_coverage(conn)
    coverage = conn.execute("SELECT coverage FROM texts").fetchone()[0]
    # Az orvos a kórházban dolgozik. A kert nagy. A pilóta repül.  The articles aren't
    # counted; nagy (a beginner's word the exercise writer may use) isn't assumed.
    assert coverage == pytest.approx(4 / 7)
    assert progress.next_new(conn) is None          # not open yet
    conn.execute("UPDATE texts SET coverage=0.9")
    mix = selector.Mix(course_ratio=1.0, new_sentences_per_day=2)
    choice = selector.next_item(conn, NOW, mix, rng=random.Random(1))
    assert (choice.kind, choice.new) == ("course", True)
    lesson = lessons.build(conn, choice.item_id, new=True)
    assert lesson.mode == "read" and lesson.prompt == "Az orvos a kórházban dolgozik."
    assert "hospital-in" in lesson.explanation and lesson.en.startswith("The doctor")
    lesson.shown_at = NOW
    lessons.record(conn, lesson, lesson.hu, srs.make_scheduler(fuzz=False), NOW)
    listen = conn.execute("SELECT fsrs_state FROM items WHERE kind='sentence' AND "
                          "direction='listen' AND ref_id=(SELECT id FROM sentences WHERE idx=0)"
                          ).fetchone()[0]
    assert listen                                    # dictation starts with it
    second = progress.next_new(conn)
    assert lessons.build(conn, second, new=True).prompt == "A kert nagy."
    gloss = lessons.build(conn, choice.item_id)
    assert gloss.mode == "hu_en" and gloss.ai_task and gloss.translation
    assert "kórházban: -ban / meaning: in" in gloss.more   # one line: nothing to split


def test_dictation_plays_the_sentence_at_the_speed_it_needs(conn, tmp_path):
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    sid = conn.execute("SELECT id FROM sentences WHERE idx=0").fetchone()[0]
    conn.execute("UPDATE texts SET audio=?", (json.dumps(
        {"slow": "s.mp3", "medium": "m.mp3", "normal": "n.mp3"}),))
    store.set_spans(conn, "slow", [(sid, 1, 4)])
    store.set_spans(conn, "normal", [(sid, 0.5, 2)])
    assert progress.sentence_audio(conn, sid, stability=1) == ["s.mp3#1-4"]
    assert progress.sentence_audio(conn, sid, stability=30) == ["n.mp3#0.5-2"]
    from dateacher.gui.media import segment
    assert segment("n.mp3#0.5-2") == ("n.mp3", 500, 2000) and segment("x.mp3")[1:] == (0, 0)


def test_questions_come_once_every_sentence_is_met(conn, tmp_path):
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    conn.execute("UPDATE texts SET coverage=1")
    for _ in range(3):
        item = progress.next_new(conn)
        conn.execute("UPDATE items SET fsrs_state='{}', introduced_at=? WHERE id=?",
                     (NOW.isoformat(), item))
    q = progress.next_new(conn)
    lesson = lessons.build(conn, q, new=True)
    assert lesson.mode == "question" and lesson.accepted == ["A kórházban."]
    assert "The book's answer: A kórházban." in lesson.ai_task and lesson.translation


@needs_hunspell
def test_gap_fills_from_the_books_notes_only_in_known_sentences(conn, tmp_path):
    seed(conn, tmp_path)
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    assert gapfill.make(conn) == 0                   # its words aren't known yet
    conn.execute("UPDATE vocab SET known=1")
    assert gapfill.make(conn) == 1                   # the doctor sentence; not the pilot's
    e = conn.execute("SELECT e.payload, e.status, g.key FROM exercises e JOIN items i ON "
                     "i.id=e.item_id JOIN grammar_points g ON g.id=i.ref_id").fetchone()
    p = json.loads(e[0])
    assert e[1] == "ready" and e[2] == "case_inessive"
    assert p["prompt_hu"] == "Az orvos a ___ dolgozik. (kórház)"
    assert p["accepted_answers"] == ["kórházban"] and p["explanation"].startswith("-ban")
    assert gapfill.make(conn) == 0                   # one per sentence, once


def test_a_question_without_an_answer_key_is_graded_from_the_text(conn, tmp_path):
    c = course(tmp_path)
    c.texts[0].questions = [Question("Ki repül?", "Who flies?", "")]
    with conn:
        store.save(conn, c, paths.media_dir())
    q = conn.execute("SELECT id FROM items WHERE kind='question'").fetchone()[0]
    lesson = lessons.build(conn, q)
    assert lesson.accepted == [] and "The text: Az orvos" in lesson.ai_task
    assert "A pilóta repül." in lesson.ai_task


def test_a_books_own_words_are_a_deck_of_their_own_and_stay_on_a_reimport(conn, tmp_path):
    from conftest import core100
    from dateacher.__main__ import _NoMedia, course_notes
    from dateacher.anki import importer
    c = course(tmp_path)
    c.words = [("kimegy", "to go out"), ("kutya", "dog")]
    importer.import_notes(conn, [core100(1, "kutya", "dog")], _NoMedia(), tmp_path)
    importer.import_notes(conn, course_notes(c), _NoMedia(), tmp_path, builtin=True)
    assert course_notes(c)[0].note_id == course_notes(c)[0].note_id < 0     # stable
    rows = conn.execute("SELECT v.key, count(*) FROM vocab v JOIN vocab_sources s ON "
                        "s.vocab_id=v.id GROUP BY v.id ORDER BY v.key").fetchall()
    # The book and the other deck each supply a source for the same card.
    assert conn.execute("SELECT count(*) FROM study_vocab WHERE key='kutya'").fetchone()[0] == 1
    assert [tuple(r) for r in rows] == [("kimegy", 1), ("kutya", 1), ("kutya", 1)]
    importer.import_notes(conn, [core100(1, "kutya", "dog")], _NoMedia(), tmp_path)
    assert conn.execute("SELECT 1 FROM vocab WHERE key='kimegy'").fetchone()   # kept


def test_the_stories_window_lists_texts_and_shows_sentences(conn, tmp_path, qtbot):
    from dateacher.gui.course_window import BLOCK, CourseWindow
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    w = CourseWindow(conn)
    qtbot.addWidget(w)
    w.refresh()
    assert w.empty.isHidden() and w.texts.topLevelItemCount() == 1
    top = w.texts.topLevelItem(0)
    assert top.text(0) == "Made-up Stories" and top.isExpanded()
    text = top.child(0)                     # a story of one chapter isn't a group of its own
    assert text.text(0) == "Az orvos – 1. fejezet" and text.text(1) == "–"
    assert text.icon(1).isNull()
    assert "Not checked yet" in text.toolTip(1)
    w.texts.setCurrentItem(text)
    assert w.title.text() == "Az orvos – 1. fejezet" and not w.audio_controls.isHidden()
    assert w.sentences.count() == 3 and "The doctor works" in w.sentences.item(0).text()
    assert "hospital-in" not in w.sentences.item(0).data(BLOCK)
    w.literal.setChecked(True)
    assert "hospital-in" in w.sentences.item(0).text()
    assert "hospital-in" in w.sentences.item(0).data(BLOCK)
    assert w.sentences.item(2).data(BLOCK).count("The pilot flies.") == 1   # not twice
    assert [w.speed.itemData(i) for i in range(w.speed.count())] == [0.75, 1.0]
    conn.execute("UPDATE texts SET coverage=0.9")
    w.refresh()                             # stays on the open text
    text = w.texts.topLevelItem(0).child(0)
    assert w.texts.currentItem() is text and text.text(1) == "90%"
    assert not text.icon(1).isNull()                    # a drawn tick: in the lessons
    assert "In your lessons" in w.status.text()


def test_a_storys_chapters_are_grouped_and_stay_as_the_learner_left_them(conn, tmp_path,
                                                                         qtbot):
    from dateacher.gui.course_window import CourseWindow, split_title
    assert split_title("A Sziget – 2. fejezet") == ("A Sziget", "2. fejezet")
    assert split_title("Conversation 2") == ("", "Conversation 2")
    c = course(tmp_path)
    second = Text("made-up/1.2", "Made-up Stories", "story", "Az orvos – 2. fejezet", 2,
                  [Sentence("Az orvos fáradt.", "The doctor tired.", "The doctor is tired.")],
                  {})
    c.texts.append(second)
    with conn:
        store.save(conn, c, paths.media_dir())
    w = CourseWindow(conn)
    qtbot.addWidget(w)
    w.refresh()
    story = w.texts.topLevelItem(0).child(0)
    assert story.text(0) == "Az orvos" and not story.isExpanded()
    assert [story.child(i).text(0) for i in range(2)] == ["1. fejezet", "2. fejezet"]
    w.texts.setCurrentItem(story)                 # a group is not a text: nothing opens
    assert w.text is None
    w._toggle(story, 0)                           # a click opens it
    assert story.isExpanded()
    w.texts.setCurrentItem(story.child(1))
    assert w.text["title"] == "Az orvos – 2. fejezet"
    assert w.audio_controls.isHidden() and "No recording" in w.status.text()
    w.texts.topLevelItem(0).setExpanded(False)
    w.refresh()
    assert not w.texts.topLevelItem(0).isExpanded()
    assert w.texts.topLevelItem(0).child(0).isExpanded()


def test_sentence_blocks_set_headings_speakers_and_introductions_apart():
    from dateacher.gui.course_window import sentence_html
    row = {"hu": "Első Fejezet", "speaker": "", "literal": "", "en": "Chapter One"}
    assert "font-weight:600" in sentence_html(row, "story", True, False)
    said = {"hu": "Kész, vége!", "speaker": "Anikó", "literal": "Ready, end!",
            "en": "That's it!"}
    block = sentence_html(said, "conversation", True, True)
    assert "Anikó</span>" in block and "Ready, end!" in block and "That&#x27;s it!" in block
    assert "That's" not in sentence_html(said, "conversation", False, True)
    intro = {"hu": "Judit és Anikó beszélgetnek.", "speaker": "", "literal": "", "en": ""}
    assert "font-style:italic" in sentence_html(intro, "conversation", True, False)
    assert "font-style:italic" not in sentence_html(intro, "story", True, False)


def test_a_conversations_introduction_is_not_placed_in_its_recording(conn, tmp_path):
    c = course(tmp_path)
    t = c.texts[0]
    t.kind = "conversation"
    t.sentences[0].speaker = ""
    for s in t.sentences[1:]:
        s.speaker = "ANNA"
    with conn:
        store.save(conn, c, paths.media_dir())
    (_tid, _speed, _name, sentences), = store.texts_to_align(conn)
    assert [hu for _, hu in sentences] == ["A kert nagy.", "A pilóta repül."]
    assert progress.speed_for(30, ["slow", "medium"]) == "medium"
    assert progress.speed_for(1, ["medium", "normal"]) == "medium"



def test_titles_intros_and_long_sentences_are_kept_for_reading(conn, tmp_path):
    c = course(tmp_path)
    t = c.texts[0]
    long_one = ("Az orvos minden reggel korán a kórházba megy, mert sok beteg vár rá, és "
                "délután is ott marad, amíg mindenki haza nem megy.")
    t.sentences = [Sentence("Az orvos – 1. fejezet", "", "The doctor – chapter 1"),
                   Sentence(long_one, "", "A long one."), *t.sentences]
    with conn:
        store.save(conn, c, paths.media_dir())
    conn.execute("UPDATE texts SET coverage=1")
    first = progress.next_new(conn)
    lesson = lessons.build(conn, first, new=True)
    assert lesson.prompt == long_one                      # the heading is skipped
    lesson.shown_at = NOW
    lessons.record(conn, lesson, lesson.hu, srs.make_scheduler(fuzz=False), NOW)
    rows = dict(conn.execute("SELECT direction, suspended || '/' || (fsrs_state IS NOT NULL) "
                             "FROM items WHERE kind='sentence' AND ref_id=(SELECT ref_id FROM "
                             "items WHERE id=?)", (first,)).fetchall())
    assert rows == {"hu_en": "1/1", "listen": "0/0"}      # read once, no dictation
    assert progress.teachable("conversation", "Szia!", "") is False
    assert progress.teachable("conversation", "Szia!", "ANNA") is True


def test_course_gap_fills_dont_stop_the_writer(conn, tmp_path):
    from dateacher.grammar import factory
    seed(conn, tmp_path, known=True)
    item = conn.execute("SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE g.key='case_inessive'").fetchone()[0]
    for _ in range(30):
        conn.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                     "created_at) VALUES(?, 'cloze_suffix', '{}', 'ready', 'course:x', 'x')",
                     (item,))
    assert factory.ready_count(conn) == 30 and factory.ready_count(conn, written=True) == 0
    f = factory.Factory(lambda: None)
    assert f.next_task(conn, queue_target=25) is not None     # the queue is still empty


def test_a_course_moves_on_to_its_second_text(conn, tmp_path):
    # Each text has a heading (never taught) and a long sentence suspended before it was
    # met: neither may hold the text open once its sentences and question are done.
    def text(n):
        return Text(f"made-up/1.{n}", "Made-up Stories", "story", f"Chapter {n}", n,
                    [Sentence(f"Az orvos – {n}. fejezet", "", f"The doctor – chapter {n}"),
                     Sentence(f"A kert nagy {n}.", "", "The garden is big."),
                     Sentence(f"A pilóta repül {n}.", "", "The pilot flies.")],
                    {}, [Question("Hol dolgozik az orvos?", "Where?", "A kórházban.")])
    with conn:
        store.save(conn, Course("Made-up Stories", [text(1), text(2)]), paths.media_dir())
    conn.execute("UPDATE texts SET coverage=0.9")
    conn.execute("UPDATE items SET suspended=1 WHERE kind='sentence' AND ref_id=(SELECT id "
                 "FROM sentences WHERE hu='A pilóta repül 1.')")
    sched = srs.make_scheduler(fuzz=False)
    met = []
    for _ in range(3):
        item = progress.next_new(conn)
        kind = conn.execute("SELECT kind FROM items WHERE id=?", (item,)).fetchone()[0]
        lesson = lessons.build(conn, item, new=kind == "sentence")
        lesson.shown_at = NOW
        lessons.record(conn, lesson, lesson.hu, sched, NOW,
                       result="correct" if kind == "question" else None)
        met.append(lesson.prompt)
    assert met == ["A kert nagy 1.", "Hol dolgozik az orvos?", "A kert nagy 2."]
    assert [t["ord"] for t in progress.current_texts(conn)] == [2]


def test_a_dictation_waits_until_its_sentence_can_be_heard(conn, tmp_path):
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    conn.execute("UPDATE texts SET coverage=1")
    item = progress.next_new(conn)
    lesson = lessons.build(conn, item, new=True)
    lesson.shown_at = NOW
    lessons.record(conn, lesson, lesson.hu, srs.make_scheduler(fuzz=False), NOW)
    listen, sid = conn.execute("SELECT id, ref_id FROM items WHERE kind='sentence' AND "
                               "direction='listen' AND fsrs_state IS NOT NULL").fetchone()
    later = NOW.replace(hour=13)
    mix = selector.Mix(course_ratio=1.0, new_sentences_per_day=0, new_words_per_day=0)
    # The recording isn't placed yet (or couldn't be): nothing to hear, so no dictation.
    picked = {selector.next_item(conn, later, mix, rng=random.Random(n)).item_id
              for n in range(8)}
    assert picked == {item} and selector.counts(conn, later)["due"] == 1
    store.set_spans(conn, "normal", [(sid, 0.5, 2.0)])
    picked = {selector.next_item(conn, later, mix, rng=random.Random(n)).item_id
              for n in range(8)}
    assert listen in picked and selector.counts(conn, later)["due"] == 2


def test_new_sentences_dont_use_up_the_days_new_words(conn, tmp_path):
    from conftest import easy
    from dateacher.anki import importer

    class NoMedia:
        def media_bytes(self, name):
            return None

    importer.import_notes(conn, [easy(1, "kutya", "dog")], NoMedia(), tmp_path / "m")
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    conn.execute("UPDATE texts SET coverage=1")
    lesson = lessons.build(conn, progress.next_new(conn), new=True)
    lesson.shown_at = NOW
    lessons.record(conn, lesson, lesson.hu, srs.make_scheduler(fuzz=False), NOW)
    assert selector.introduced_today(conn, NOW) == 0
    mix = selector.Mix(new_words_per_day=1, course_ratio=0, grammar_ratio=0)
    choice = selector.next_item(conn, NOW, mix, exclude=lesson.item_id, rng=random.Random(1))
    assert (choice.kind, choice.new) == ("vocab", True)


def test_a_story_s_sentence_plays_from_the_keyboard(conn, tmp_path, qtbot):
    from PySide6.QtCore import Qt

    from dateacher.gui.course_window import CourseWindow
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    w = CourseWindow(conn)
    qtbot.addWidget(w)
    w.refresh()
    w.texts.setCurrentItem(w.texts.topLevelItem(0).child(0))
    played = []
    w._play_sentence = played.append
    w.sentences.setCurrentRow(1)
    qtbot.keyClick(w.sentences, Qt.Key.Key_Return)
    qtbot.keyClick(w.sentences, Qt.Key.Key_Space)
    assert played == [w.sentences.item(1)] * 2
    assert w.play.text().replace("&", "").endswith("Play all")    # Alt+P


def _link_point(w, row, link):
    """Where a link of a row is drawn, in the list's viewport."""
    from PySide6.QtCore import QPoint
    rect = w.sentences.visualItemRect(w.sentences.item(row))
    delegate = w.sentences.itemDelegate()
    for y in range(rect.top(), rect.bottom(), 2):
        for x in range(rect.left(), rect.right(), 2):
            if delegate.link_at(w.sentences, QPoint(x, y))[:2] == (row, link):
                return QPoint(x, y)
    raise AssertionError(f"no {link} in row {row}")


def test_the_books_notes_open_from_their_words_as_in_its_reader(conn, tmp_path, qtbot):
    from PySide6.QtCore import QPoint, Qt

    from dateacher.gui.course_window import BLOCK, NOTES, CourseWindow
    from dateacher.gui.plain_text import row_text
    c = course(tmp_path)
    s = c.texts[0].sentences[0]
    s.glosses.append(Gloss(0, 2, "word", "az\nmeaning: the", "az<br>meaning: <i>the</i>"))
    with conn:
        store.save(conn, c, paths.media_dir())
    w = CourseWindow(conn)
    qtbot.addWidget(w)
    w.resize(900, 600)
    w.refresh()
    w.show()
    qtbot.waitExposed(w)
    w.texts.setCurrentItem(w.texts.topLevelItem(0).child(0))
    item, ban = w.sentences.item(0), f"g{s.hu.index('ban')}-{s.hu.index('ban') + 3}"
    block = item.data(BLOCK)
    assert f'<a href="{ban}"' in block and ">ban</a>" in block and 'href="s"' in block
    notes = item.data(NOTES)
    assert notes["g0-2"].count("meaning: <i>the</i>") == 1               # as the book has it
    assert "<u>-ban / meaning: in</u>" in notes[ban]       # imported before: first line marked
    assert "<i>The doctor the hospital-in works.</i>" in notes["s"]
    assert "The doctor works in the hospital." in notes["s"]
    assert "*" not in row_text(item) and "part of a word" in w.hint.text()
    played = []
    w.sentences.itemClicked.connect(played.append)
    vp = w.sentences.viewport()

    at = _link_point(w, 0, "g0-2")
    qtbot.mouseMove(vp, at)
    assert w.sentences.itemDelegate().hover == (0, "g0-2")
    assert vp.cursor().shape() == Qt.CursorShape.PointingHandCursor
    qtbot.mouseClick(vp, Qt.MouseButton.LeftButton, pos=at)
    assert w.note.isVisible() and "<i>the</i>" in w.note.body.text() and not played
    assert w.note.geometry().top() > at.y()                          # under the word
    qtbot.mouseClick(vp, Qt.MouseButton.LeftButton, pos=at)          # again: closed
    assert not w.note.isVisible()
    qtbot.mouseClick(vp, Qt.MouseButton.LeftButton, pos=_link_point(w, 0, "s"))
    assert "The doctor works in the hospital." in w.note.body.text()
    qtbot.keyClick(w, Qt.Key.Key_Escape)
    assert not w.note.isVisible()
    qtbot.mouseClick(vp, Qt.MouseButton.LeftButton, pos=_link_point(w, 0, ban))
    assert w.note.isVisible()
    # A click on the sentence, not on a link: it's heard, and the note goes.
    rect = w.sentences.visualItemRect(item)
    plain = QPoint(rect.right() - 20, rect.bottom() - 6)
    assert w.sentences.itemDelegate().link_at(w.sentences, plain)[1] == ""
    qtbot.mouseClick(vp, Qt.MouseButton.LeftButton, pos=plain)
    assert played == [item] and not w.note.isVisible()
    w.english.setChecked(False)                                      # drawn again: closed
    assert not w.note.isVisible() and w.sentences.itemDelegate().hover is None


def test_a_sentence_without_notes_has_no_links():
    from dateacher.gui.course_window import sentence_html, sentence_notes
    row = {"hu": "A kert <nagy>.", "speaker": "", "literal": "", "en": "", "glosses":
           json.dumps([{"start": 2, "end": 99, "kind": "word", "note": "x"}])}
    assert sentence_notes(row) == {}                                  # out of range: ignored
    assert "<a " not in sentence_html(row, "story", True, True)
    assert "&lt;nagy&gt;" in sentence_html(row, "story", True, True)
