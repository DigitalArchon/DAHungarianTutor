# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Before importing an add-on it recognises, DAHungarianTutor says how many fixes it has
for its cards and asks: with them, or the add-on as it is."""
import hashlib

import pytest

from dateacher import addons, db, fsi
from dateacher.__main__ import main
from dateacher.courses import catchbudapest
from test_addons import make_apkg


@pytest.fixture
def folder(tmp_path, monkeypatch):
    f = tmp_path / "Hungarian"
    f.mkdir()
    make_apkg(f / "stories.apkg", {"Hungarian Short Stories": [("kutya", "dog"),
                                                                ("macska", "cat")]})
    monkeypatch.setattr(addons, "_FIXES", [
        {"key": "kutya", "fields": {"note": "Our fix for kutya."}, "for": ["shortstories"],
         "source": "ai-review"}])
    monkeypatch.setattr(addons, "fixes", lambda: addons._FIXES)
    monkeypatch.setattr(catchbudapest, "identify", lambda path, workdir: None)
    return f


def emitted(monkeypatch):
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    return out


def test_a_folder_scan_says_which_add_ons_have_fixes_and_imports_nothing(folder, monkeypatch):
    out = emitted(monkeypatch)
    assert main(["import-folder", str(folder), "--scan-only", "--no-pictures"]) == 0
    assert {"recognised": [{"addon": "shortstories",
                            "name": addons.by_id("shortstories").name,
                            "fixes": 1}]} in out
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM vocab").fetchone()[0] == 0


def test_an_add_on_already_in_and_unchanged_isnt_asked_about_again(folder, monkeypatch):
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    out = emitted(monkeypatch)
    assert main(["import-folder", str(folder), "--scan-only", "--no-pictures"]) == 0
    assert {"recognised": []} in out


def test_the_fsi_course_in_the_add_ons_folder_is_said_to_be_built_in(folder, monkeypatch):
    make_apkg(folder / "fsi.apkg", {"Hungarian FSI I Vocab and Basic Sentences":
                                    [("Jó napot!", "Good day!")]})
    out = emitted(monkeypatch)
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    notes = [m["note"] for m in out if "note" in m]
    assert len(notes) == 1 and notes[0].startswith("fsi.apkg is the FSI course")
    with db.connect() as conn:                              # and nothing of it imported
        assert conn.execute("SELECT count(*) FROM vocab WHERE key='jó napot!'"
                            ).fetchone()[0] == 0


def test_an_add_on_imported_as_is_gets_none_of_our_fixes(folder, monkeypatch):
    assert main(["import-folder", str(folder), "--no-pictures", "--as-is", "shortstories"]) == 0
    conn = db.connect()
    assert conn.execute("SELECT note FROM vocab WHERE key='kutya'").fetchone()[0] == ""
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0
    conn.close()


def test_with_the_fixes_they_are_its_decks_own(folder, monkeypatch):
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    conn = db.connect()
    row = conn.execute("SELECT deck, note FROM vocab WHERE key='kutya'").fetchone()
    assert tuple(row) == ("Hungarian Short Stories", "Our fix for kutya.")
    assert [tuple(r) for r in conn.execute("SELECT deck, key FROM vocab_overrides")] == [
        ("Hungarian Short Stories", "kutya")]
    conn.close()


def test_inspect_names_a_files_add_ons_and_refuses_the_fsi_course(folder, monkeypatch,
                                                                    tmp_path):
    out = emitted(monkeypatch)
    assert main(["import-anki", "--file", str(folder / "stories.apkg"), "--inspect"]) == 0
    assert out[0]["recognised"][0]["addon"] == "shortstories"
    fake = make_apkg(tmp_path / "fsi.apkg", {"Hungarian FSI I Vocab and Basic Sentences":
                                             [("Jó napot!", "Good day!")]})
    monkeypatch.setattr(fsi, "_original", lambda: {
        "apkg_sha256": hashlib.sha256(fake.read_bytes()).hexdigest(), "notes": {}})
    out.clear()
    assert main(["import-anki", "--file", str(fake), "--inspect"]) == 0
    assert out[0] == {"refused": fsi.REFUSED}
    out.clear()
    assert main(["import-anki", "--file", str(fake), "--no-pictures"]) == 0    # nor imported
    assert out[0] == {"refused": fsi.REFUSED}


def test_a_retired_add_on_is_refused_with_its_reason(folder, monkeypatch, tmp_path):
    """MagyarOK's deck: no longer imported (we wrote our own cards for its words),
    by any way in, and said why; a collection's other decks still come in."""
    why = addons.by_id("magyarok").retired
    # Said as it is: our own cards for its words, not something taken from it.
    for retired in ("magyarok", "verbs"):
        assert "we wrote our own" in addons.by_id(retired).retired
    mok = make_apkg(tmp_path / "mok.apkg", {"MagyarOK+": [("egér", "mouse")]})
    out = emitted(monkeypatch)
    assert main(["import-anki", "--file", str(mok), "--inspect"]) == 0
    assert out == [{"refused": why}, {"done": True}]
    out.clear()
    assert main(["import-anki", "--file", str(mok), "--no-pictures"]) == 0
    assert out == [{"stage": "read", "done": 0, "total": 1},
                   {"stage": "read", "done": 1, "total": 1}, {"refused": why}, {"done": True}]
    both = make_apkg(tmp_path / "both.colpkg", {"MagyarOK+": [("egér", "mouse")],
                                                "My own deck": [("ló", "horse")]})
    out.clear()
    assert main(["import-anki", "--file", str(both), "--no-pictures"]) == 0
    assert {"refused": why} in out
    (folder / "mok.apkg").write_bytes(mok.read_bytes())
    out.clear()
    assert main(["import-folder", str(folder), "--no-pictures"]) == 0
    assert {"note": f"mok.apkg: {why}"} in out
    with db.connect() as conn:
        assert {r[0] for r in conn.execute("SELECT key FROM vocab")} == {"kutya", "macska",
                                                                       "ló"}


def test_the_verbs_pdf_is_refused_with_its_reason(tmp_path, monkeypatch):
    why = addons.by_id("verbs").retired
    pdf = tmp_path / "verbs.pdf"
    pdf.write_bytes(b"%PDF")
    monkeypatch.setattr(catchbudapest, "identify", lambda path, workdir: catchbudapest.VERBS)
    out = emitted(monkeypatch)
    assert main(["import-course", str(pdf), "--inspect"]) == 0
    assert out == [{"refused": why}, {"done": True}]
    out.clear()
    assert main(["import-course", str(pdf), "--no-pictures"]) == 0
    assert out == [{"refused": why}, {"done": True}]


def test_the_question_ticks_each_add_on_and_unticked_means_as_is(qapp):
    from dateacher.gui import fixes_question
    q = fixes_question.FixesQuestion([{"addon": "magyarok", "name": "MagyarOK", "fixes": 676},
                                      {"addon": "shac", "name": "Audio Course", "fixes": 400}])
    assert all(box.isChecked() for box in q.boxes.values())
    assert "676 recommended fixes" in q.boxes["magyarok"].text()
    q.boxes["shac"].setChecked(False)
    assert q.as_is() == ["shac"]
    # An "&" in a name is shown, not taken for a shortcut letter.
    amp = fixes_question.FixesQuestion([{"addon": "magyarok", "name": "A1+ & A2+", "fixes": 1}])
    assert amp.boxes["magyarok"].text().startswith("A1+ && A2+")
    assert amp.boxes["magyarok"].shortcut().isEmpty()
    assert fixes_question.ask([]) == []                     # nothing to ask


def test_the_add_ons_panel_asks_after_the_scan_and_imports_with_the_answer(qapp):
    from PySide6.QtCore import QProcess

    from dateacher.gui.addons_panel import AddonImport
    runner = AddonImport()
    asked, started, results = [], [], []
    runner.ask.connect(asked.append)
    runner.finished.connect(lambda text, mark: results.append(text))
    runner.start = lambda folder, as_is=None: started.append((folder, as_is))

    class Done:
        def readAllStandardOutput(self):
            return b""

    found = [{"addon": "magyarok", "name": "MagyarOK", "fixes": 676}]
    runner.folder, runner.phase, runner.proc = "/f", "scan", Done()
    runner.result = {"imported": [], "warnings": [], "done": True, "recognised": found}
    runner._finished(0, QProcess.ExitStatus.NormalExit)
    assert asked == [found] and not started and not results
    runner.answer(["magyarok"])
    assert started == [("/f", ["magyarok"])]
    runner.answer(None)                                     # cancelled: nothing changes
    assert results == ["Import cancelled. Nothing was changed."]
    # The import itself: a note (the FSI course is built in) is said, not as a problem.
    results.clear()
    runner.folder, runner.phase, runner.proc = "/f", "import", Done()
    runner.result = {"imported": [], "warnings": [], "done": True,
                     "notes": ["fsi.apkg is the FSI course."]}
    runner._finished(0, QProcess.ExitStatus.NormalExit)
    assert results == ["Nothing new to import: everything found is already in. "
                       "fsi.apkg is the FSI course."]


def test_the_import_dialog_asks_then_imports_with_the_answer(qapp, monkeypatch):
    from PySide6.QtCore import QProcess

    from dateacher import config
    from dateacher.gui import fixes_question
    from dateacher.gui.import_dialog import ImportDialog
    d = ImportDialog(config.load())
    runs = []
    d._run = runs.append

    class Done:
        def readAllStandardOutput(self):
            return b""

    monkeypatch.setattr(fixes_question, "ask", lambda found, parent=None: ["magyarok"])
    d.proc, d._phase = Done(), "inspect"
    d._args = ["-I", "-m", "dateacher", "import-anki", "--file", "x.apkg", "--no-pictures"]
    d.summary = {"recognised": [{"addon": "magyarok", "name": "MagyarOK", "fixes": 2}]}
    d._finished(0, QProcess.ExitStatus.NormalExit)
    assert runs == [d._args + ["--as-is", "magyarok"]]
    # The FSI course: said, and nothing is imported.
    runs.clear()
    d.proc, d._phase, d.summary = Done(), "inspect", {"refused": fsi.REFUSED}
    d._finished(0, QProcess.ExitStatus.NormalExit)
    assert runs == [] and d.said == fsi.REFUSED
