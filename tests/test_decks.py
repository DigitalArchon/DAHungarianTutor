# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Each deck apart in the word list, and a deck you imported removed again."""
import json

import pytest
from PySide6.QtCore import Qt

from conftest import easy, magyarok
from dateacher import addons, corrections, db, decks, lessons, paths
from dateacher.anki import importer


class NoMedia:
    def media_bytes(self, name):
        return None


def fill(conn, media):
    """Our deck's ház, and MagyarOK's ház and kutya."""
    importer.import_notes(conn, [easy(1, "ház", "house", deck="DATeacher")], NoMedia(), media,
                          builtin=True)
    importer.import_notes(conn, [magyarok(2, "ház", "~ak", "house"),
                                 magyarok(3, "kutya", "~k", "dog")], NoMedia(), media)


@pytest.fixture
def two_decks(conn, tmp_path):
    fill(conn, tmp_path / "m")
    return conn


def word(conn, deck, key):
    return conn.execute("SELECT * FROM vocab WHERE deck=? AND key=?", (deck, key)).fetchone()


def test_a_deck_you_imported_goes_with_everything_of_yours_on_it(two_decks):
    conn = two_decks
    kutya = word(conn, "MagyarOK+", "kutya")["id"]
    lessons.set_known(conn, kutya, True)
    corrections.set_fields(conn, kutya, {"en": "hound"}, "user")
    conn.execute("INSERT INTO flags(vocab_id, reason, created_at) VALUES(?, 'user', 't')",
                 (kutya,))
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND kind='vocab'",
                        (kutya,)).fetchone()[0]
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 't', 'correct')",
                 (item,))
    db.set_state(conn, "addons_files", json.dumps(
        {"/f/mok.apkg": {"magyarok": {"stamp": [1]}, "other": {"stamp": [2]}}}))
    assert decks.listed(conn) == [(db.OUR_DECK, 1), ("MagyarOK+", 2)]
    assert decks.studied(conn, "MagyarOK+") == 1
    assert decks.remove(conn, "MagyarOK+") == 2
    assert decks.listed(conn) == [(db.OUR_DECK, 1)]         # ours stays, its ház too
    for table in ("vocab_sources", "flags", "reviews"):
        assert conn.execute(f"SELECT count(*) FROM {table} WHERE "
                            + ("vocab_id IN (SELECT id FROM vocab WHERE deck='MagyarOK+')"
                               if table != "reviews" else f"item_id={item}")).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM items WHERE kind='vocab' AND ref_id=?",
                        (kutya,)).fetchone()[0] == 0
    # Its file is no longer counted as imported: a folder import brings it back.
    assert addons.imported_files(conn) == {"/f/mok.apkg": {"other": {"stamp": [2]}}}
    with pytest.raises(ValueError):
        decks.remove(conn, db.OUR_DECK)


def test_removing_a_deck_puts_a_copy_of_the_word_list_aside_first(tmp_path, monkeypatch):
    from dateacher.__main__ import main
    with db.connect() as profile:                     # the word list the worker opens
        fill(profile, tmp_path / "m")
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["remove-deck", "MagyarOK+"]) == 0
    assert {"removed": {"deck": "MagyarOK+", "words": 2}} in out
    assert list(paths.backups_dir().glob("dateacher-*.db"))
    assert main(["remove-deck", db.OUR_DECK]) == 2               # ours: refused


def test_the_word_list_shows_each_word_once_or_every_decks_copy(two_decks, qapp):
    from dateacher.gui import word_list
    from dateacher.gui.media import PictureFetcher
    conn = two_decks
    wl = word_list.WordListWindow(conn, PictureFetcher(conn))
    wl.refresh()
    rows = lambda: [(wl.proxy.index(r, 1).data(), wl.proxy.index(r, 5).data())  # noqa: E731
                    for r in range(wl.proxy.rowCount())]
    assert sorted(rows()) == [("ház", db.OUR_DECK), ("kutya", "MagyarOK+")]
    assert wl.counter.text().startswith("Showing 2 of 2 ·")
    wl.copies.setChecked(True)                                  # each deck's copy
    assert sorted(rows()) == [("ház", db.OUR_DECK), ("ház", "MagyarOK+"),
                              ("kutya", "MagyarOK+")]
    assert wl.counter.text().startswith("Showing 3 of 3 copies (2 words)")
    theirs = next(r for r in range(3) if rows()[r] == ("ház", "MagyarOK+"))
    ours = word(conn, db.OUR_DECK, "ház")["id"]
    wl.table.selectRow(theirs)                                  # a copy shows its card
    assert wl.detail.vocab_id == ours
    # Known on a copy is the word's: every copy of it shows it, and lessons skip it.
    wl.model.setData(wl.proxy.mapToSource(wl.proxy.index(theirs, 0)),
                     Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole)
    assert [r["known"] for r in wl.model.rows if r["card"] == ours] == [1, 1]
    assert conn.execute("SELECT known FROM study_vocab WHERE id=?", (ours,)).fetchone()[0]
    wl.decks.setCurrentIndex(wl.decks.findData("MagyarOK+"))
    assert sorted(rows()) == [("ház", "MagyarOK+"), ("kutya", "MagyarOK+")]
    wl.copies.setChecked(False)
    assert sorted(rows()) == [("ház", db.OUR_DECK), ("kutya", "MagyarOK+")]   # shared ház


def test_the_word_list_shows_one_deck_and_removes_only_one_you_imported(two_decks, qapp,
                                                                       monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from dateacher.gui import word_list
    from dateacher.gui.media import PictureFetcher
    wl = word_list.WordListWindow(two_decks, PictureFetcher(two_decks))
    # The theme's font, as the app's stylesheet gives it: a table has it only once polished.
    wl.setStyleSheet("QTableView { font-size: 16px; }")
    wl.refresh()
    assert [wl.decks.itemText(i) for i in range(wl.decks.count())] == [
        "All decks", "DAHungarianTutor (1)", "MagyarOK+ (2)"]
    assert wl.proxy.rowCount() == 2 and not wl.remove.isEnabled()
    wl.decks.setCurrentIndex(1)                                     # ours: can't remove
    assert wl.proxy.rowCount() == 1 and not wl.remove.isEnabled()
    wl.decks.setCurrentIndex(2)
    assert wl.proxy.rowCount() == 2 and wl.remove.isEnabled()
    assert {wl.proxy.index(r, 5).data() for r in range(2)} == {db.OUR_DECK, "MagyarOK+"}
    wl.decks.setCurrentIndex(0)
    wl.resize(1100, 680)
    wl.show()
    qapp.processEvents()
    metrics = wl.table.fontMetrics()                        # never "DAHu…"
    assert wl.table.columnWidth(5) >= metrics.horizontalAdvance("DAHungarianTutor")
    assert wl.table.columnWidth(2) >= metrics.horizontalAdvance("handkerchief")
    wl.decks.setCurrentIndex(2)
    started = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(word_list.QProcess, "start", lambda self: started.append(
        self.arguments()))
    wl._remove_deck()
    assert started == [["-I", "-m", "dateacher", "remove-deck", "MagyarOK+"]]
    decks.remove(two_decks, "MagyarOK+")                          # what the worker does
    wl._removed("MagyarOK+", 0)
    assert "was removed" in wl.counter.text()
    assert [wl.decks.itemText(i) for i in range(wl.decks.count())] == [
        "All decks", "DAHungarianTutor (1)"]
    assert wl.proxy.rowCount() == 1


def test_removing_the_first_source_keeps_the_shared_schedule(conn, tmp_path):
    for deck in ("A", "B", "C"):
        importer.import_notes(conn, [easy(1, "ház", "house", deck=deck)], NoMedia(), tmp_path)
    vid = word(conn, "A", "ház")["id"]
    lessons.set_known(conn, vid, True)
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                        (vid,)).fetchone()[0]
    conn.execute("UPDATE items SET fsrs_state='{}', due_at='2027' WHERE id=?", (item,))
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 't', 'correct')",
                 (item,))
    for deck in ("A", "B"):
        decks.remove(conn, deck)
        card, = conn.execute("SELECT * FROM study_vocab")
        assert card["known"]
        assert conn.execute("SELECT i.due_at FROM reviews r JOIN items i ON i.id=r.item_id "
                            "WHERE i.ref_id=?", (card["id"],)).fetchone()[0] == "2027"


def test_removing_a_deck_with_both_meanings_passes_progress_to_a_survivor(conn, tmp_path):
    from conftest import top2000

    importer.import_notes(conn, [
        magyarok(1, "vár valakire", "várni", "to wait for", pos="i", deck="A"),
        top2000(2, "castle", "vár", deck="A")], NoMedia(), tmp_path)
    importer.import_notes(conn, [easy(3, "vár", "fortress", deck="B")], NoMedia(), tmp_path)
    (card,), = conn.execute("SELECT id FROM study_vocab")
    lessons.set_known(conn, card, True)
    flag = lessons.flag(conn, card)
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                        (card,)).fetchone()[0]
    conn.execute("UPDATE items SET fsrs_state='{}', due_at='2027' WHERE id=?", (item,))
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 't', 'correct')",
                 (item,))

    assert decks.remove(conn, "A") == 2
    survivor = word(conn, "B", "vár")
    assert survivor["known"]
    assert conn.execute("SELECT vocab_id FROM flags WHERE id=?", (flag,)).fetchone()[0] == \
        survivor["id"]
    assert [tuple(r) for r in conn.execute(
        "SELECT i.ref_id, i.due_at FROM items i JOIN reviews r ON i.id=r.item_id"
    )] == [(survivor["id"], "2027")]


def test_upgrade_combines_progress_once_and_backs_up_the_original():
    import sqlite3

    from dateacher import shared, stats

    path = paths.database_file()
    paths.ensure_dir(path.parent)
    old = sqlite3.connect(path)
    db.migrate(old, target=21)
    for n, (deck, hu) in enumerate([(db.OUR_DECK, "Jó napot!"), ("Other", "jó napot")], 1):
        old.execute("INSERT INTO vocab(id, deck, key, hu, en, known, created_at, updated_at) "
                    "VALUES(?, ?, 'jó napot', ?, 'Good day', ?, 't', 't')", (n, deck, hu, n-1))
        old.execute("INSERT INTO items(id, kind, ref_id, direction, fsrs_state, due_at, suspended) "
                    "VALUES(?, 'vocab', ?, 'hu_en', '{}', ?, ?)", (n, n, f"due-{n}", n-1))
        old.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, ?, 'correct')",
                    (n, f"2026-01-0{n}"))
    old.execute("INSERT INTO flags(vocab_id, reason, created_at) VALUES(2, 'user', 't')")
    old.commit()
    old.close()
    conn = db.connect()
    backup, = paths.backups_dir().glob("dateacher-*.db")
    with sqlite3.connect(backup) as saved:
        assert saved.execute("PRAGMA user_version").fetchone()[0] == 21
        assert saved.execute("SELECT count(DISTINCT item_id) FROM reviews").fetchone()[0] == 2
    assert db.get_state(conn, shared.NOTICE) == "1"
    assert stats.summary(conn, db.now()).known == 1
    assert [tuple(r) for r in conn.execute("SELECT id, hu FROM study_vocab")] == [(1, "Jó napot!")]
    assert [r[0] for r in conn.execute("SELECT item_id FROM reviews")] == [1, 1]
    assert tuple(conn.execute("SELECT due_at, suspended FROM items WHERE id=1").fetchone()) == (
        "due-2", 1)
    assert conn.execute("SELECT vocab_id FROM flags").fetchone()[0] == 1
    assert lessons.build(conn, 2).item_id == 1
    lessons.set_known(conn, 1, False)
    conn.execute("UPDATE items SET suspended=0 WHERE id=1")
    shared.rebuild(conn)
    assert stats.summary(conn, db.now()).known == 0
    assert not conn.execute("SELECT suspended FROM items WHERE id=1").fetchone()[0]
    conn.close()


def test_upgrade_joins_previously_split_spellings_without_another_import():
    import sqlite3

    from dateacher import shared

    path = paths.database_file()
    paths.ensure_dir(path.parent)
    with sqlite3.connect(path) as old:
        db.migrate(old, target=23)
        for n, (key, en) in enumerate([("vár", "castle"), ("vár#verb", "to wait")], 1):
            old.execute("INSERT INTO vocab(id, deck, key, hu, en, known, created_at, updated_at) "
                        "VALUES(?, 'A', ?, 'vár', ?, ?, 't', 't')", (n, key, en, n-1))
            old.execute("INSERT INTO items(id, kind, ref_id, direction, fsrs_state, due_at) "
                        "VALUES(?, 'vocab', ?, 'hu_en', '{}', ?)", (n, n, f"due-{n}"))
            old.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, ?, 'correct')",
                        (n, f"2026-01-0{n}"))
    old.close()
    conn = db.connect()
    assert [tuple(r) for r in conn.execute("SELECT id, known FROM study_vocab")] == [(1, 1)]
    assert [r[0] for r in conn.execute("SELECT item_id FROM reviews")] == [1, 1]
    assert conn.execute("SELECT due_at FROM items WHERE id=1").fetchone()[0] == "due-2"
    assert lessons.build(conn, 2).accepted == ["castle", "to wait"]
    assert db.get_state(conn, shared.NOTICE) == "1"
    backup, = paths.backups_dir().glob("dateacher-*.db")
    with sqlite3.connect(backup) as saved:
        assert saved.execute("SELECT count(*) FROM study_vocab").fetchone()[0] == 2
    conn.execute("DELETE FROM state WHERE key=?", (shared.NOTICE,))
    conn.close()
    reopened = db.connect()
    assert not db.get_state(reopened, shared.NOTICE)
    reopened.close()


def _rebuild_steps(words: int) -> int:
    """SQLite's steps for one rebuild of a profile with `words` words in our deck and in
    an imported one (each of ours from the shipped deck, as an upgraded profile has)."""
    import sqlite3

    from dateacher import deck, shared

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.migrate(conn)
    for n in range(words):
        for vid, name in ((2 * n + 1, db.OUR_DECK), (2 * n + 2, "Other")):
            conn.execute("INSERT INTO vocab(id, deck, key, hu, en, created_at, updated_at) "
                         "VALUES(?, ?, ?, ?, 'x', 't', 't')", (vid, name, f"w{n}", f"w{n}"))
            conn.execute("INSERT INTO vocab_sources(vocab_id, origin, anki_note_id, deck, "
                         "notetype, fields, hu, en, imported_at) VALUES(?, ?, ?, ?, '', '{}', "
                         "?, 'x', 't')", (vid, deck.DECK if name == db.OUR_DECK else "anki",
                                          -vid if name == db.OUR_DECK else vid, name, f"w{n}"))
    steps = [0]

    def count() -> int:
        steps[0] += 1
        return 0

    conn.set_progress_handler(count, 100)
    shared.rebuild(conn)
    conn.set_progress_handler(None, 0)
    assert conn.execute("SELECT count(*) FROM card_links").fetchone()[0] == words
    conn.close()
    return steps[0]


def test_combining_spellings_grows_with_the_word_list_not_its_square():
    # An upgrade combines them at startup, which a profile must answer within seconds: with
    # every add-on, a lookup per word through every shipped source took half a minute.
    # Counted in SQLite's steps, not seconds, so a busy machine can't fail it.
    small, large = _rebuild_steps(200), _rebuild_steps(1600)
    assert large < small * 16                 # 8 times the words: about 8 times the work


def test_a_spelling_is_one_card_with_every_meaning_and_accents_matter(conn, tmp_path):
    """vár is "to wait" and "castle": one card that has both, so the learner who meets the
    other meaning isn't thrown; kor and kör are two words."""
    from conftest import note, top2000
    from dateacher import lessons

    def plain(nid, hu, en, name="Mine"):
        return note(nid, "Basic", name, {"Hungarian": hu, "English": en})

    importer.import_notes(conn, [plain(1, "hat", "six"), plain(2, "vár", "to wait"),
                                 plain(3, "kor", "age")], NoMedia(), tmp_path)
    importer.import_notes(conn, [plain(4, "kör", "circle", "B"),
                                 plain(5, "vár", "castle", "B"),
                                 magyarok(6, "hat valamire", "hatni", "to affect", pos="i")],
                          NoMedia(), tmp_path)
    assert {r[0] for r in conn.execute("SELECT en FROM study_vocab")} == {
        "six", "to wait", "age", "circle"}

    def accepted(key):
        card = conn.execute("SELECT id FROM study_vocab WHERE key=?", (key,)).fetchone()[0]
        item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                            (card,)).fetchone()[0]
        lesson = lessons.build(conn, item)
        assert lessons.grade_answer(lesson, lesson.accepted[0]).result == "correct"
        return {m for m in lesson.accepted}, lesson

    meanings, lesson = accepted("vár")
    assert {"to wait", "castle"} <= meanings
    assert any("castle" in line for line in lesson.more)         # shown, not only accepted
    assert lessons.grade_answer(lesson, "castle").result == "correct"
    assert {"six", "to affect"} <= accepted("hat")[0]
    # A deck that split the noun and the verb within itself: both on the one card.
    result = importer.import_notes(conn, [
        magyarok(7, "vár valakire", "várni", "to wait for", pos="i", deck="C"),
        top2000(8, "fortress", "vár", pos="n", deck="C")], NoMedia(), tmp_path)
    assert result.words_new == 0
    assert [r[0] for r in conn.execute(
        "SELECT m.key FROM card_links l JOIN vocab m ON m.id=l.member "
        "JOIN study_vocab v ON v.id=l.card WHERE m.deck='C' AND v.key='vár' "
        "ORDER BY m.key")] == ["vár", "vár#verb"]
    assert "fortress" in accepted("vár")[0]


def test_linked_meanings_are_visible_searchable_and_used_in_both_directions(conn, tmp_path, qapp):
    from dateacher.gui import word_list
    from dateacher.gui.media import PictureFetcher

    importer.import_notes(conn, [easy(1, "vár", "to wait", deck="A"),
                                 easy(2, "kastély", "castle", deck="A")], NoMedia(), tmp_path)
    primary = word(conn, "A", "vár")["id"]
    corrections.accept_answer(conn, primary, "castle", english=True)
    importer.import_notes(conn, [easy(3, "vár", "castle", deck="B")], NoMedia(), tmp_path)
    member = word(conn, "B", "vár")["id"]
    corrections.accept_answer(conn, member, "caslte", english=True)
    corrections.set_fields(conn, member, {"meanings": ["castle", "fortress"]}, "user")
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='hu_en'",
                        (primary,)).fetchone()[0]
    lesson = lessons.build(conn, item)
    assert "Also: castle; fortress" in lesson.more
    assert "caslte" in lesson.accepted and "caslte" not in lesson.explanation
    assert "Also: castle; fortress" in lessons.build_phrase(conn, primary).more
    other = conn.execute("SELECT id FROM items WHERE ref_id=? AND direction='en_hu'",
                         (word(conn, "A", "kastély")["id"],)).fetchone()[0]
    assert lessons.rival(conn, lessons.build(conn, other), "vár") == "vár"

    wl = word_list.WordListWindow(conn, PictureFetcher(conn))
    wl.refresh()
    wl.search.setText("castle")
    assert wl.proxy.rowCount() == 2
    wl.search.setText("fortress")
    assert wl.proxy.rowCount() == 1
    wl.detail.show_word(primary)
    assert "Also accepted: castle; fortress" in wl.detail.body.text()
    decks.remove(conn, "B")
    assert lessons.build(conn, item).accepted == ["to wait", "castle"]
    assert lessons.rival(conn, lessons.build(conn, other), "vár") is None


def test_anki_history_on_a_later_import_can_start_a_shared_word(two_decks, tmp_path):
    conn = two_decks
    primary = word(conn, db.OUR_DECK, "ház")["id"]
    importer.import_notes(conn, [magyarok(2, "ház", "~ak", "house", ivl=10)], NoMedia(), tmp_path)
    item, = conn.execute("SELECT * FROM items WHERE ref_id=? AND fsrs_state IS NOT NULL",
                         (primary,))
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, 't', 'correct')",
                 (item["id"],))
    importer.import_notes(conn, [magyarok(2, "ház", "~ak", "house", ivl=30)], NoMedia(), tmp_path)
    assert conn.execute("SELECT fsrs_state FROM items WHERE id=?", (item["id"],)).fetchone()[0] \
        == item["fsrs_state"]


def _replacing_deck(tmp_path, monkeypatch, conn, replaces=("magyarok", "verbs")):
    """A shipped deck whose first line says which retired add-ons it has replaced,
    installed (its version in the profile)."""
    from dateacher import deck
    path = tmp_path / "deck.jsonl"
    path.write_text(json.dumps({"deck": "DATeacher", "version": "v2",
                                "replaces": list(replaces)}) + "\n", "utf-8")
    monkeypatch.setattr(deck, "cards_file", lambda: path)
    db.set_state(conn, "deck_version", "v2")


def _verbs_course(conn):
    from dateacher.courses import catchbudapest as cb
    from dateacher.courses import store
    text = cb.Text("verbs/megy", cb.VERBS, "examples", "Megy", 1, [cb.Sentence("Megyek.")])
    with db.transaction(conn):
        store.save(conn, cb.Course(cb.VERBS, [text]), paths.media_dir())
    importer.import_notes(conn, [easy(9, "kimegy", "to go out", deck=cb.VERBS)], NoMedia(),
                          paths.media_dir())


def test_retired_add_ons_stay_until_our_deck_says_it_replaced_them(two_decks, tmp_path,
                                                                   monkeypatch):
    conn = two_decks
    _replacing_deck(tmp_path, monkeypatch, conn, replaces=())
    assert not decks.retire_due(conn)
    assert decks.retire_add_ons(conn) is None
    assert word(conn, "MagyarOK+", "kutya")                       # still there


def test_retired_add_ons_go_once_our_deck_replaced_them(two_decks, tmp_path, monkeypatch):
    conn = two_decks
    _verbs_course(conn)
    ours, theirs = word(conn, db.OUR_DECK, "ház")["id"], word(conn, "MagyarOK+", "ház")["id"]
    kutya = word(conn, "MagyarOK+", "kutya")["id"]
    for vid in (ours, kutya):                         # ház studied on the shared card
        conn.execute("UPDATE items SET fsrs_state='{}', due_at='2027' WHERE kind='vocab' AND "
                     "ref_id=?", (vid,))
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) SELECT id, 't', 'correct' "
                 "FROM items WHERE kind='vocab' AND ref_id=?", (ours,))
    reviews = conn.execute("SELECT count(*) FROM reviews").fetchone()[0]
    _replacing_deck(tmp_path, monkeypatch, conn)
    assert decks.retire_due(conn)
    note = decks.retire_add_ons(conn)
    assert note["words"] == 3 and note["lost"] == 1 and note["texts"] == 1   # kutya studied
    assert note["addons"] == ["The 10+5 Most Essential Hungarian Verbs",
                              "MagyarOK A1+ & A2+ (with audio)"]
    assert {r[0] for r in conn.execute("SELECT DISTINCT deck FROM vocab")} == {db.OUR_DECK}
    assert conn.execute("SELECT count(*) FROM vocab WHERE id=?", (theirs,)).fetchone()[0] == 0
    # Ours keeps the progress made on the shared card.
    assert conn.execute("SELECT count(*) FROM reviews r JOIN items i ON i.id=r.item_id "
                        "WHERE i.ref_id=?", (ours,)).fetchone()[0] == reviews
    assert conn.execute("SELECT count(*) FROM texts").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM items WHERE kind IN ('sentence', 'question')"
                        ).fetchone()[0] == 0
    saved = list((paths.backups_dir() / "before-retired-add-ons").glob("dateacher-*.db"))
    assert len(saved) == 1 and note["backup"] == str(saved[0])
    assert json.loads(db.get_state(conn, decks.RETIRED_NOTE)) == note
    assert not decks.retire_due(conn)                 # once for this version of our deck



def test_removing_a_deck_counts_a_verb_it_keeps_apart_from_its_noun(conn, qapp, monkeypatch):
    # The deck's vár and vár#verb share one card; both go with the deck.
    from PySide6.QtWidgets import QMessageBox

    from dateacher import shared
    from dateacher.gui import word_list
    from dateacher.gui.media import PictureFetcher
    for n, key in enumerate(["vár", "vár#verb", "kutya"], 1):
        conn.execute("INSERT INTO vocab(id, deck, key, hu, en, created_at, updated_at) "
                     "VALUES(?, 'Other', ?, ?, 'x', 't', 't')", (n, key, key.split("#")[0]))
    shared.rebuild(conn)
    wl = word_list.WordListWindow(conn, PictureFetcher(conn))
    wl.refresh()
    wl.decks.setCurrentIndex(wl.decks.findData("Other"))
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda _w, _t, text, *a: asked.append(
        text) or QMessageBox.StandardButton.Cancel)
    wl._remove_deck()
    assert "You will lose 2 words found only in this deck" in asked[0]
    wl.close()
