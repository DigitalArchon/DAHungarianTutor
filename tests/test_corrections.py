# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Corrections to words: kept over re-imports, undoable, applied from an AI review."""
import json

import pytest

from conftest import easy, fsi, magyarok, top2000
from dateacher import corrections, lessons
from dateacher.anki import importer


class NoMedia:
    def media_bytes(self, name):
        return None


def notes():
    return [fsi(1, "apam apja", "father"), magyarok(2, "képviselő", "~k", "representing",
                                                   "A képviselő beszél.<br>The MP speaks."),
            top2000(3, "notes", "jegyzet")]


def vid(conn, key):
    return conn.execute("SELECT id FROM vocab WHERE key=?", (key,)).fetchone()[0]


def deck(conn, key):
    """The deck a test's word is in (each of these words is in one)."""
    return conn.execute("SELECT deck FROM vocab WHERE key=?", (key,)).fetchone()[0]


def get(conn, key):
    return corrections.get(conn, deck(conn, key), key)


WORDS = "Words"          # one deck: a misspelt word joins the real word only in its own deck


def test_corrections_survive_a_reimport_and_undo_restores(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    v = vid(conn, "képviselő")
    corrections.set_fields(conn, v, {"en": "representative", "note": "Also an MP."}, "user")
    row = conn.execute("SELECT en, meanings, note FROM vocab WHERE id=?", (v,)).fetchone()
    assert row["en"] == "representative" and "representative" in json.loads(row["meanings"])
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    row = conn.execute("SELECT en, note FROM vocab WHERE id=?", (v,)).fetchone()
    assert tuple(row) == ("representative", "Also an MP.")
    lesson = lessons.build(conn, conn.execute(
        "SELECT id FROM items WHERE ref_id=? AND kind='vocab' AND direction='hu_en'",
        (v,)).fetchone()[0])
    assert "Also an MP." in lesson.explanation
    assert corrections.undo(conn, v)
    assert conn.execute("SELECT en, note FROM vocab WHERE id=?", (v,)).fetchone()[:] == (
        "representing", "")
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    assert conn.execute("SELECT en FROM vocab WHERE id=?", (v,)).fetchone()[0] == "representing"


def test_answers_the_grader_accepted_survive_reimports_and_undo(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    v = vid(conn, "képviselő")
    corrections.accept_answer(conn, v, "MP", english=True)
    corrections.accept_answer(conn, v, "képviselőnő", english=False)
    corrections.accept_answer(conn, v, "mp", english=True)        # already there
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    row = conn.execute("SELECT meanings, hu_variants FROM vocab WHERE id=?", (v,)).fetchone()
    # An English answer counts as right but isn't shown as a meaning.
    assert "MP" not in json.loads(row["meanings"])
    assert corrections.grader_meanings(conn, deck(conn, "képviselő"), "képviselő") == ["MP"]
    assert "képviselőnő" in json.loads(row["hu_variants"])
    assert not corrections.corrected(get(conn, "képviselő"))
    assert not corrections.undo(conn, v)                          # nothing to undo
    corrections.set_fields(conn, v, {"en": "representative"}, "user")
    assert corrections.undo(conn, v)
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    row = conn.execute("SELECT en, meanings FROM vocab WHERE id=?", (v,)).fetchone()
    assert row["en"] == "representing" and "MP" not in json.loads(row["meanings"])
    hu_en = conn.execute("SELECT id FROM items WHERE ref_id=? AND kind='vocab' AND "
                         "direction='hu_en'", (v,)).fetchone()[0]
    assert "MP" in lessons.build(conn, hu_en).accepted


def test_apply_findings_dry_run_then_for_real(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    findings = [
        {"id": vid(conn, "apam apja"), "severity": "wrong", "issue": "misspelt",
         "hu": "apám apja", "en": "my father's father", "meanings": ["my father's father",
                                                                  "my grandfather"],
         "examples": [], "note": ""},
        {"id": vid(conn, "képviselő"), "severity": "poor", "issue": "participle sense",
         "hu": "képviselő", "en": "representative", "meanings": ["representative", "MP"],
         "examples": [{"index": 0, "hu": "A képviselő beszél.", "en": "The MP is speaking."}],
         "note": "As a noun, often an MP."},
        {"id": vid(conn, "jegyzet"), "severity": "minor", "issue": "plural", "hu": "jegyzet",
         "en": "note", "meanings": ["note"], "examples": [], "note": ""},
    ]
    would = corrections.apply_findings(conn, findings, ("wrong", "poor"), dry_run=True)
    assert len(would) == 2
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0
    done = corrections.apply_findings(conn, findings, ("wrong", "poor"))
    assert len(done) == 2
    apa = conn.execute("SELECT hu, en FROM vocab WHERE key='apam apja'").fetchone()
    assert tuple(apa) == ("apám apja", "my father's father")
    kep = conn.execute("SELECT examples, note FROM vocab WHERE key='képviselő'").fetchone()
    assert json.loads(kep["examples"])[0]["en"] == "The MP is speaking."
    assert kep["note"] == "As a noun, often an MP."
    assert conn.execute("SELECT en FROM vocab WHERE key='jegyzet'").fetchone()[0] == "notes"
    assert get(conn, "képviselő")["source"] == "ai-review"
    # Applying again changes nothing more.
    assert corrections.apply_findings(conn, findings, ("wrong", "poor")) == []


def test_a_finding_for_another_word_with_the_same_id_is_skipped(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    word = vid(conn, "jegyzet")
    finding = {"id": word, "key": "jegyzet", "severity": "wrong", "en": "notebook entry"}
    assert corrections.apply_findings(conn, [dict(finding, key="kutya")], ("wrong",)) == []
    assert corrections.apply_findings(conn, [finding], ("wrong",)) == [
        (word, {"en": "notebook entry"})]


def test_word_list_edit_dialog(qapp, conn, tmp_path, monkeypatch):
    from dateacher.gui.word_list import EditWordDialog, WordListWindow
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    v = conn.execute("SELECT * FROM vocab WHERE key='jegyzet'").fetchone()
    d = EditWordDialog(v)
    d.en.setText("note")
    d.note.setText("Plural jegyzetek: notes.")
    assert d.values() == {"en": "note", "note": "Plural jegyzetek: notes."}

    from dateacher.gui.media import PictureFetcher
    fetched = []           # the word's picture is only a link: asked for, never fetched here
    monkeypatch.setattr(PictureFetcher, "_fetch", lambda self, url, done: fetched.append(url))
    w = WordListWindow(conn, PictureFetcher(conn))
    w.refresh()
    w.detail.show_word(v["id"])
    assert fetched and fetched[0].startswith("https://example.org/")
    assert w.detail.edit_button.isEnabled() and w.detail.undo_button.isHidden()
    corrections.set_fields(conn, v["id"], d.values(), "user")
    w.detail.show_word(v["id"])
    assert not w.detail.undo_button.isHidden() and "Corrected by you" in w.detail.body.text()


# -- one word, not two -----------------------------------------------------------------------

def test_forms_after_a_comma_key_as_the_headword(conn, tmp_path):
    from dateacher.anki.mapping import split_forms
    assert split_forms("híd, hidat, hídja") == ("híd", "hidat, hídja")
    assert split_forms("paradicsom, -ja") == ("paradicsom", "-ja")
    assert split_forms("eper, epret") == ("eper", "epret")
    assert split_forms("Igen, nagy.")[1] == "" and split_forms("alma, körte")[1] == ""
    importer.import_notes(conn, [fsi(1, "híd, hidat, hídja", "bridge", deck=WORDS),
                                 top2000(2, "bridge", "híd", deck=WORDS)], NoMedia(), tmp_path)
    rows = conn.execute("SELECT key, hu FROM vocab WHERE key LIKE 'híd%'").fetchall()
    assert [tuple(r) for r in rows] == [("híd", "híd")]


def test_a_corrected_typo_joins_the_real_word_with_its_history(conn, tmp_path):
    deck = [fsi(1, "viz", "water", deck=WORDS), top2000(2, "water", "víz", deck=WORDS)]
    importer.import_notes(conn, deck, NoMedia(), tmp_path)
    typo, real = vid(conn, "viz"), vid(conn, "víz")
    item = conn.execute("SELECT id FROM items WHERE ref_id=? AND kind='vocab' AND "
                        "direction='hu_en'", (typo,)).fetchone()[0]
    conn.execute("UPDATE items SET fsrs_state='{}', due_at='2026-12-05T00:00:00+00:00', "
                 "introduced_at='2026-12-01T00:00:00+00:00' WHERE id=?", (item,))
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, "
                 "'2026-12-01T00:00:00+00:00', 'correct')", (item,))
    conn.execute("UPDATE vocab SET known=1 WHERE id=?", (typo,))
    corrections.set_fields(conn, typo, {"hu": "víz"}, "ai-review")   # the review's fix
    for _ in range(2):                                   # and it stays one word
        importer.import_notes(conn, deck, NoMedia(), tmp_path)
        assert [r[0] for r in conn.execute(
            "SELECT id FROM vocab WHERE key IN ('viz', 'víz')")] == [real]
    moved = conn.execute("SELECT ref_id FROM items WHERE id=?", (item,)).fetchone()
    assert moved[0] == real                              # the history came along
    assert conn.execute("SELECT count(*) FROM reviews WHERE item_id=?", (item,)).fetchone()[0]
    assert conn.execute("SELECT known FROM vocab WHERE id=?", (real,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM vocab_sources WHERE vocab_id=?",
                        (real,)).fetchone()[0] == 2
    assert conn.execute("SELECT hu FROM vocab WHERE id=?", (real,)).fetchone()[0] == "víz"


def test_apply_corrections_says_plainly_when_the_file_isnt_there(tmp_path, capsys,
                                                                monkeypatch):
    from dateacher.__main__ import main
    monkeypatch.chdir(tmp_path)
    assert main(["apply-corrections", "name-fixes.jsonl", "--yes"]) == 2
    err = capsys.readouterr().err
    assert "No file" in err and "name-fixes.jsonl" in err and "Traceback" not in err
    (tmp_path / "bad.jsonl").write_text("{not json\n")
    assert main(["apply-corrections", "bad.jsonl"]) == 2
    assert "Can't read bad.jsonl" in capsys.readouterr().err
    for line in ('[1, 2]', '"text"', '{"alias": "viz"}', '{"key": "x", "fields": "y"}'):
        (tmp_path / "odd.jsonl").write_text('{"key": "kutya", "severity": "wrong"}\n\n'
                                            + line + "\n")
        assert main(["apply-corrections", "odd.jsonl", "--yes"]) == 2
        err = capsys.readouterr().err
        assert "line 3 isn't a correction" in err and "Traceback" not in err


def test_corrections_move_to_a_fresh_profile_and_wait_for_their_words(conn, tmp_path):
    from dateacher import db
    deck = [*notes(), fsi(4, "viz", "water", deck=WORDS), top2000(5, "water", "víz", deck=WORDS)]
    importer.import_notes(conn, deck, NoMedia(), tmp_path)
    corrections.set_fields(conn, vid(conn, "képviselő"), {"en": "representative"},
                           "ai-review")
    corrections.set_fields(conn, vid(conn, "viz"), {"hu": "víz"}, "ai-review")
    importer.import_notes(conn, deck, NoMedia(), tmp_path)      # viz joins víz
    rows = corrections.export_rows(conn)
    assert {"alias": "viz", "target": "víz", "hu": "víz"} in rows

    fresh = db.connect(tmp_path / "fresh.db")
    # képviselő's correction and the spelling link (viz's own correction went with it)
    assert corrections.store_rows(fresh, rows, dry_run=True) == (1, 0, 1)
    assert fresh.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0
    assert corrections.store_rows(fresh, rows) == (1, 0, 1)      # no words yet: they wait
    assert corrections.store_rows(fresh, rows) == (0, 0, 0)      # and only once
    importer.import_notes(fresh, deck, NoMedia(), tmp_path / "fresh-media")
    assert fresh.execute("SELECT en FROM vocab WHERE key='képviselő'").fetchone()[0] == \
        "representative"
    assert [r[0] for r in fresh.execute(
        "SELECT hu FROM vocab WHERE key IN ('viz', 'víz')")] == ["víz"]   # one word
    fresh.close()


def test_moved_corrections_apply_now_and_yours_win(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    corrections.set_fields(conn, vid(conn, "jegyzet"), {"en": "my note"}, "user")
    rows = [{"deck": deck(conn, "képviselő"), "key": "képviselő",
             "fields": {"en": "representative", "note": "An MP too."}, "source": "ai-review"},
            {"deck": deck(conn, "jegyzet"), "key": "jegyzet",
             "fields": {"en": "a note", "note": "Plural jegyzetek."}, "source": "ai-review"}]
    assert corrections.store_rows(conn, rows) == (2, 2, 0)
    kep = conn.execute("SELECT en, note FROM vocab WHERE key='képviselő'").fetchone()
    assert tuple(kep) == ("representative", "An MP too.")              # at once
    jegyzet = conn.execute("SELECT en, note FROM vocab WHERE key='jegyzet'").fetchone()
    assert tuple(jegyzet) == ("my note", "Plural jegyzetek.")          # yours stays
    assert get(conn, "jegyzet")["source"] == "user"


def test_a_finding_from_another_profile_finds_its_word_by_key(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    word = vid(conn, "jegyzet")
    finding = {"id": word + 100, "key": "jegyzet", "severity": "wrong", "en": "a note"}
    assert corrections.apply_findings(conn, [finding], ("wrong",)) == [
        (word, {"en": "a note"})]


def test_a_finding_never_overwrites_your_own_correction(conn, tmp_path):
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    word = vid(conn, "jegyzet")
    corrections.set_fields(conn, word, {"en": "my note"}, "user")
    finding = {"key": "jegyzet", "severity": "minor", "en": "a note", "note": "Plural."}
    assert corrections.apply_findings(conn, [finding], ("minor",)) == [
        (word, {"note": "Plural."})]                            # only what you left alone
    importer.import_notes(conn, notes(), NoMedia(), tmp_path)
    row = conn.execute("SELECT en, note FROM vocab WHERE id=?", (word,)).fetchone()
    assert tuple(row) == ("my note", "Plural.")
    assert get(conn, "jegyzet")["fields"]["en"] == "my note"


def test_correcting_only_the_english_drops_the_old_gloss_from_the_answers(conn, tmp_path):
    importer.import_notes(conn, [easy(1, "ló", "hors"), easy(2, "lovas", "rider")], NoMedia(),
                          tmp_path)
    corrections.set_fields(conn, vid(conn, "ló"), {"en": "horse"}, "user")
    for _ in range(2):                                   # now, and after a re-import
        row = conn.execute("SELECT en, meanings FROM vocab WHERE key='ló'").fetchone()
        assert (row["en"], json.loads(row["meanings"])) == ("horse", ["horse"])
        importer.import_notes(conn, [], NoMedia(), tmp_path)


def test_a_spelling_link_is_saved_with_its_import_and_goes_with_its_correction(conn, tmp_path):
    deck = [fsi(1, "viz", "water", deck=WORDS), top2000(2, "water", "víz", deck=WORDS)]
    importer.import_notes(conn, deck, NoMedia(), tmp_path)
    corrections.set_fields(conn, vid(conn, "viz"), {"hu": "víz"}, "user")
    with pytest.raises(importer.Cancel):                 # a cancelled import saves nothing
        importer.import_notes(conn, deck, NoMedia(), tmp_path, cancelled=lambda: True)
    assert conn.execute("SELECT count(*) FROM vocab_aliases").fetchone()[0] == 0
    importer.import_notes(conn, deck, NoMedia(), tmp_path)
    assert [r[0] for r in conn.execute("SELECT key FROM vocab_aliases")] == ["viz"]
    assert [r[0] for r in conn.execute("SELECT key FROM vocab")] == ["víz"]
    assert corrections.undo(conn, vid(conn, "víz"))      # the decks' version back
    assert conn.execute("SELECT count(*) FROM vocab_aliases").fetchone()[0] == 0
    importer.import_notes(conn, deck, NoMedia(), tmp_path)
    assert sorted(r[0] for r in conn.execute("SELECT key FROM vocab")) == ["viz", "víz"]
