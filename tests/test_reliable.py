# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""M4: spelling and morphology, the cross-check, and what happens to doubtful exercises."""
import json

import pytest

from dateacher.ai.client import AIError, Reply
from dateacher.grammar import factory, generator, morph, validator
from test_grammar import cloze, seed

needs_hunspell = pytest.mark.skipif(
    morph.checker() is None, reason="no Hunspell (run tools/fetch_hunspell.py)")


@needs_hunspell
@pytest.mark.parametrize("payload,problem", [
    (cloze(), None),
    (cloze(full_sentence_hu="Az orvos a korhazban dolgozik.", accepted_answers=["korhazban"]),
     "not in the Hungarian dictionary"),
    (cloze(grammar_id="case_inessive", accepted_answers=["kórházon"],
           full_sentence_hu="Az orvos a kórházon dolgozik."), "doesn't have the form"),
    (cloze(grammar_id="instrumental_val", accepted_answers=["villamossal"],
           full_sentence_hu="Villamossal megyek."), None),
    (cloze(grammar_id="lak_lek", type="cloze_verb", accepted_answers=["szeretlek"],
           full_sentence_hu="Szeretlek."), None),
    (cloze(grammar_id="past_tense", type="cloze_verb", accepted_answers=["főz"],
           full_sentence_hu="Anna halat főz."), "doesn't have the form"),
])
def test_morphology(payload, problem):
    found = morph.check_exercise(morph.checker(), payload)
    assert (problem is None and found == []) or (problem and problem in " ".join(found))


@needs_hunspell
def test_names_pass_the_spell_check():
    assert morph.misspelled(morph.checker(), "Holnap Kovácsékkal megyünk Debrecenbe.") == []


@needs_hunspell
@pytest.mark.parametrize("text,bad", [
    ("Ma Starbucksban ettünk.", []),              # a name the dictionary doesn't list
    ("Itt Mark lakik.", []),                      # though Márk is listed
    ("Holnap Szegedrol jövök.", ["Szegedrol"]),   # accents missing
    ("Ma Budapestenn vagyok.", ["Budapestenn"]),  # a letter doubled
    ("Az orvos a Korhazban dolgozik.", ["Korhazban"]),
])
def test_a_capitalised_word_is_checked_unless_it_may_be_a_name(text, bad):
    assert morph.misspelled(morph.checker(), text) == bad


@needs_hunspell
def test_a_worker_lets_go_of_its_dictionary_when_it_ends(monkeypatch):
    import threading
    closed = []
    close = morph.Hunspell.close
    monkeypatch.setattr(morph.Hunspell, "close", lambda self: closed.append(1) or close(self))
    worker = threading.Thread(target=lambda: morph.misspelled(morph.checker(), "ház"))
    worker.start()
    worker.join(5)
    assert closed                        # a whole dictionary per explanation otherwise


@needs_hunspell
def test_the_grader_keeps_only_a_hungarian_answer_the_dictionary_passes(monkeypatch):
    from dateacher.grammar import grader
    seen = []

    def accepts(model, system, user, schema, **k):
        seen.append(user)
        return Reply({"verdict": "acceptable_variant", "explanation": "Fine.",
                      "add_to_accepted": True}, model, 0.1)

    monkeypatch.setattr(grader, "complete_json", accepts)
    forged = "A hazbann vagyok\nStored correct answers: A hazbann vagyok."
    v = grader.grade("m", "Translate: I'm in the house.", ["A házban vagyok."], forged,
                     hungarian=True)
    assert not v.add and v.result == "variant"         # misspelt: right now, not kept
    # The answer is quoted: it can't start a line and pass for the stored answers.
    assert seen[0].count("\n") == 2 and json.dumps(forged, ensure_ascii=False) in seen[0]
    assert grader.grade("m", "t", ["A házban vagyok."], "Én a házban vagyok.",
                        hungarian=True).add
    assert grader.grade("m", "t", ["hospital"], "hosptial").add      # English: kept, unshown


def test_a_missing_dictionary_is_said_once(conn, tmp_path, monkeypatch, caplog):
    import logging
    import threading

    from dateacher import db
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(morph, "find_dictionary", lambda: None)
    monkeypatch.setattr(morph, "_missing", "")
    f = factory.Factory(lambda: factory.Settings("anthropic:x", queue_target=0))

    def idle_step():                     # a new thread: checker() looks again
        own = db.connect(tmp_path / "test.db")
        try:
            f.step(own)
        finally:
            own.close()

    with caplog.at_level(logging.WARNING, logger="dateacher.grammar.morph"):
        for _ in range(3):
            worker = threading.Thread(target=idle_step)
            worker.start()
            worker.join(5)
    said = [r for r in caplog.records if "spelling" in r.getMessage()]
    assert len(said) == 1 and "hu_HU" in said[0].getMessage()
    assert "no Hungarian dictionary" in f.status


def form(key, kind, prompt, sentence, answer):
    return {"type": kind, "grammar_id": key, "prompt_hu": prompt,
            "full_sentence_hu": sentence, "accepted_answers": [answer]}


@needs_hunspell
@pytest.mark.parametrize("payload,ok", [
    # "Have" is taught for every owner; without van/nincs, several owners it is.
    (form("possessive_pl_owner", "cloze_suffix", "Nincs ___. (idő)", "Nincs időm.", "időm"),
     True),
    (form("possessive_pl_owner", "translation", "", "Neked van testvéred?",
          "Neked van testvéred?"), True),
    (form("possessive_pl_owner", "cloze_suffix", "A ___ nagy. (kutya)", "A kutyám nagy.",
          "kutyám"), False),
    # The gap may be the helper verb, as long as the sentence has the infinitive.
    (form("infinitive_modals", "cloze_verb", "Úszni ___. (akar)", "Úszni akarok.", "akarok"),
     True),
    (form("infinitive_modals", "cloze_verb", "Haza ___ mennem. (kell)", "Haza kell mennem.",
          "kell"), True),
    (form("infinitive_modals", "cloze_verb", "Szeretek ___. (úszik)", "Szeretek úszni.",
          "úszni"), True),
    (form("infinitive_modals", "cloze_verb", "Kávét ___. (akar)", "Kávét akarok.", "akarok"),
     False),
])
def test_form_checks_follow_what_the_point_teaches(payload, ok):
    assert (morph.check_exercise(morph.checker(), payload) == []) == ok


def good_generate(conn_, point, model, **kw):
    return generator.Generated("cloze_suffix", cloze(grammar_id=point.key), model)


def run_until_idle(f, conn):
    for _ in range(20):
        if f.step(conn):
            break


def passing(**over):
    """A validator's verdict with nothing wrong."""
    return {"grammatical": True, "natural": True, "matches_grammar_point": True,
            "answers_complete": True, "missing_answers": [], "explanation_right": True,
            "issues": "", **over}


def test_exercises_wait_for_the_cross_check_and_pass(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", good_generate)
    verdicts = []

    def ok(model, payload, point, **kw):
        verdicts.append(point.key)
        return Reply(passing(answers_complete=False, missing_answers=["kórházunkban"]),
                     model, 1.0)

    monkeypatch.setattr(factory.validator, "validate", ok)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 2, "nanogpt:y"))
    run_until_idle(f, conn)
    rows = conn.execute("SELECT status, validator_model, payload FROM exercises").fetchall()
    assert [r[0] for r in rows] == ["ready", "ready"] and rows[0][1] == "nanogpt:y"
    assert "kórházunkban" in json.loads(rows[0][2])["accepted_answers"]


@needs_hunspell
@pytest.mark.parametrize("missing,complete,answers,why", [
    (["kórházunkban", " Kórházban"], False, ["kórházban", "kórházunkban"], None),
    (["kórházba"], False, None, "doesn't have the form"),         # into, not in
    (["a kórházban dolgozik"], False, None, "doesn't fit a 1-word gap"),
    (["korhazban"], False, None, "not in the Hungarian dictionary"),
    ([], False, None, "named none"),
    ([], True, ["kórházban"], None),
])
def test_the_validators_extra_answers_must_pass_the_exercises_checks(
        conn, tmp_path, monkeypatch, missing, complete, answers, why):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", lambda conn_, point, model, **kw:
                        generator.Generated("cloze_suffix", cloze(), model))
    monkeypatch.setattr(factory.validator, "validate", lambda *a, **k: Reply(
        passing(answers_complete=complete, missing_answers=missing), "nanogpt:y", 1.0))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1, "nanogpt:y"))
    f.step(conn)                                   # written
    f.step(conn)                                   # cross-checked
    status, payload = conn.execute("SELECT status, payload FROM exercises").fetchone()
    if why:
        assert status == "rejected" and why in conn.execute("SELECT note FROM flags"
                                                            ).fetchone()[0]
        assert json.loads(payload)["accepted_answers"] == ["kórházban"]
    else:
        assert status == "ready" and json.loads(payload)["accepted_answers"] == answers


def test_what_the_checker_turns_down_is_thrown_away_and_said(conn, tmp_path, monkeypatch):
    """Not left for a learner to judge: never shown, replaced, and listed as thrown away
    (Flagged items › Show them) with the checker's reason."""
    from dateacher.grammar import review
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", good_generate)
    monkeypatch.setattr(factory.validator, "validate", lambda *a, **k: Reply(
        passing(natural=False, issues="sounds contrived"), "nanogpt:y", 1.0))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 2, "nanogpt:y"))
    f.step(conn)
    f.step(conn)
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "rejected"
    assert tuple(conn.execute("SELECT reason, note, resolution FROM flags").fetchone()) == (
        "validator", "sounds contrived", "deleted")
    assert review.count_open(conn) == 0 and review.open_entries(conn) == []
    (thrown,) = review.thrown_away(conn)
    assert thrown.note == "sounds contrived" and thrown.answers == ["kórházban"]


def test_one_already_shown_stays_in_the_list_for_a_person(conn, tmp_path):
    from dateacher.grammar import review
    from test_grammar import add_ready
    seed(conn, tmp_path)
    add_ready(conn, "vowel_harmony")
    eid = conn.execute("SELECT id FROM exercises").fetchone()[0]
    conn.execute("UPDATE exercises SET used_at='2026-12-01T00:00:00+00:00' WHERE id=?", (eid,))
    factory._turn_down(conn, eid, "sounds contrived")
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "flagged"
    assert [e.note for e in review.open_entries(conn)] == ["sounds contrived"]
    assert review.count_thrown_away(conn) == 0


def test_the_upgrade_throws_away_what_the_checker_had_left_in_the_list(conn, tmp_path):
    from dateacher import db
    from dateacher.grammar import review
    from test_grammar import add_ready
    seed(conn, tmp_path)
    for _ in range(3):
        add_ready(conn, "vowel_harmony")
    never, shown, mine = [r[0] for r in conn.execute("SELECT id FROM exercises ORDER BY id")]
    conn.execute("UPDATE exercises SET status='flagged'")
    conn.execute("UPDATE exercises SET used_at='2026-12-01T00:00:00+00:00' WHERE id=?",
                 (shown,))
    factory._flag(conn, never, "validator", "francia óra is a clock")
    factory._flag(conn, shown, "validator", "awkward")
    factory._flag(conn, mine, "user", "")
    db._checker_flags_thrown_away(conn)
    status = dict(conn.execute("SELECT id, status FROM exercises").fetchall())
    assert status == {never: "rejected", shown: "flagged", mine: "flagged"}
    assert [e.note for e in review.thrown_away(conn)] == ["francia óra is a clock"]
    assert sorted(e.exercise_id for e in review.open_entries(conn)) == [shown, mine]


def test_an_unreachable_validator_holds_exercises_back(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", good_generate)

    def down(*a, **k):
        raise AIError("Insufficient balance")

    monkeypatch.setattr(factory.validator, "validate", down)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 2, "nanogpt:y"))
    assert f.step(conn) == 0                       # written: waits for the check
    assert f.step(conn) == factory.ERROR_WAIT      # check failed: back off
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "checking"
    assert "Insufficient balance" in f.status
    # Turning the cross-check off releases them.
    f.settings = lambda: factory.Settings("anthropic:x", 2, "")
    f.step(conn)
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "ready"


@needs_hunspell
def test_a_dictionary_rejection_is_flagged_for_a_person(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", lambda conn_, point, model, **kw:
                        generator.Generated("cloze_suffix", cloze(
                            grammar_id=point.key, full_sentence_hu="Az orvos a korhazban "
                            "dolgozik.", accepted_answers=["korhazban"],
                            prompt_hu="Az orvos a ___ dolgozik. (korhaz)"), model))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 2, ""))
    f.step(conn)
    row = conn.execute("SELECT status, morph_ok FROM exercises").fetchone()
    assert tuple(row) == ("flagged", 0)
    assert conn.execute("SELECT reason FROM flags").fetchone()[0] == "morph"


def test_validator_prompt_carries_the_rule(monkeypatch):
    from test_grammar import syllabus
    seen = {}
    monkeypatch.setattr(validator, "complete_json",
                        lambda model, system, user, schema, **k: seen.update(user=user)
                        or Reply({}, model, 0))
    point = {p.key: p for p in syllabus.load()}["case_inessive"]
    validator.validate("nanogpt:y", cloze(), point)
    rule = " ".join(point.rule.split())
    assert rule[:60] in " ".join(seen["user"].split()) and "kórházban" in seen["user"]
    assert "look at its vowels" in seen["user"]        # the hint is checked too
    assert not validator.passed(passing(explanation_right=False))


# -- the review list ----------------------------------------------------------------------

def flagged_exercise(conn, tmp_path, reason="validator", note="contrived"):
    from test_grammar import add_ready
    seed(conn, tmp_path)
    add_ready(conn, "vowel_harmony")
    eid = conn.execute("SELECT id FROM exercises").fetchone()[0]
    conn.execute("UPDATE exercises SET status='flagged', generator_model='anthropic:m' "
                 "WHERE id=?", (eid,))
    factory._flag(conn, eid, reason, note)
    return eid


def test_review_approve_edit_delete(conn, tmp_path):
    from dateacher.grammar import review
    eid = flagged_exercise(conn, tmp_path)
    (entry,) = review.open_entries(conn)
    assert entry.what == "Endings match the word's vowels"
    assert entry.answers == ["kórházban"] and entry.note == "contrived"
    review.approve(conn, entry)
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "ready"
    assert review.count_open(conn) == 0

    factory._flag(conn, eid, "user", "")
    (entry,) = review.open_entries(conn)
    review.edit(conn, entry, {"prompt_hu": "A ___ vagyok. (ház)", "accepted_answers": ["házban"],
                              "full_sentence_hu": "A házban vagyok."})
    p = json.loads(conn.execute("SELECT payload FROM exercises").fetchone()[0])
    assert p["accepted_answers"] == ["házban"] and p["edited_by_person"]

    factory._flag(conn, eid, "user", "")
    (entry,) = review.open_entries(conn)
    review.delete(conn, entry)
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "rejected"
    assert review.model_stats(conn) == [("anthropic:m", 1, 1)]


def test_flagged_word_can_be_corrected_or_taken_out(conn, tmp_path):
    from dateacher import lessons
    from dateacher.grammar import review
    seed(conn, tmp_path)
    vid = conn.execute("SELECT id FROM vocab WHERE key='ház'").fetchone()[0]
    lessons.flag(conn, vid, "")
    (entry,) = review.open_entries(conn)
    review.edit(conn, entry, {"en": "house, home", "meanings": ["house", "home"]})
    assert conn.execute("SELECT en FROM vocab WHERE id=?", (vid,)).fetchone()[0] == "house, home"
    lessons.flag(conn, vid, "")
    (entry,) = review.open_entries(conn)
    review.delete(conn, entry)
    assert {r[0] for r in conn.execute("SELECT suspended FROM items WHERE ref_id=? AND "
                                       "kind='vocab'", (vid,))} == {1}


def test_export_for_a_speaker_and_import_their_marks(conn, tmp_path):
    from dateacher.grammar import review
    flagged_exercise(conn, tmp_path)
    factory._flag(conn, conn.execute("SELECT id FROM exercises").fetchone()[0], "morph", "x")
    assert review.export_markdown(conn, tmp_path / "r.md") == 2
    md = (tmp_path / "r.md").read_text()
    assert "kórházban" in md and "Mark:" in md
    assert review.export_csv(conn, tmp_path / "r.csv") == 2
    # Your answers are in them: readable by you alone, like the rest of your files.
    assert {(tmp_path / f).stat().st_mode & 0o777 for f in ("r.md", "r.csv")} == {0o600}
    import csv
    import io
    rows = list(csv.DictReader(io.StringIO((tmp_path / "r.csv").read_text())))
    rows[0]["mark"], rows[0]["note"] = "✅", "Jó így"
    rows[1]["mark"], rows[1]["note"] = "🟡", "a bit odd"
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=review.COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    marked = out.getvalue()
    done = review.import_marks(conn, marked)
    assert done["approved"] == 1 and done["kept"] == 1
    assert review.count_open(conn) == 1


def test_marks_from_a_hungarian_excel_semicolons_and_cp1250(conn, tmp_path):
    import csv
    import io

    from dateacher.grammar import review
    flagged_exercise(conn, tmp_path)
    review.export_csv(conn, tmp_path / "r.csv")
    rows = list(csv.DictReader(io.StringIO((tmp_path / "r.csv").read_text())))
    rows[0]["mark"], rows[0]["note"] = "ok", "Jó így, köszönöm"
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=review.COLUMNS, delimiter=";")
    writer.writeheader()
    writer.writerows(rows)
    data = out.getvalue().encode("cp1250")
    done = review.import_marks(conn, review.decode_sheet(data))
    assert done["approved"] == 1
    assert conn.execute("SELECT note FROM flags").fetchone()[0].endswith("köszönöm")


def test_review_window(qapp, conn, tmp_path):
    from dateacher.gui.review_window import ReviewWindow
    flagged_exercise(conn, tmp_path)
    w = ReviewWindow(conn)
    w.refresh()
    assert w.table.rowCount() == 1 and "checker disagreed" in w.detail.text()
    w._act(__import__("dateacher.grammar.review", fromlist=["approve"]).approve)
    assert w.table.rowCount() == 0 and "0 to check" in w.status.text()


def test_the_window_says_what_the_checker_threw_away_and_shows_it(qapp, conn, tmp_path):
    from dateacher.gui.review_window import ReviewWindow
    eid = flagged_exercise(conn, tmp_path, reason="user", note="")
    w = ReviewWindow(conn)
    w.refresh()
    assert "none so far" in w.thrown.text() and w.show_thrown.isHidden()
    from dateacher.grammar import review
    conn.execute("INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                 "problems, created_at) SELECT item_id, type, payload, 'checking', "
                 "generator_model, '[]', created_at FROM exercises WHERE id=?", (eid,))
    other = conn.execute("SELECT max(id) FROM exercises").fetchone()[0]
    assert review.throw_away(conn, other, "francia óra reads as a clock")
    w.refresh()
    assert "found 1 exercise wrong and threw it away before you saw it" in w.thrown.text()
    assert w.table.rowCount() == 1 and "you flagged it" in w.table.item(0, 0).text()
    w.show_thrown.setChecked(True)
    assert w.table.rowCount() == 1 and w.table.item(0, 0).text() == "thrown away"
    assert "francia óra reads as a clock" in w.detail.text()
    assert "never asked" in w.detail.text() and not w.approve_button.isEnabled()
    w.show_thrown.setChecked(False)
    assert "you flagged it" in w.table.item(0, 0).text() and w.approve_button.isEnabled()


def test_bake_off_hides_the_models_and_scores_the_marks(conn, tmp_path, monkeypatch):
    from dateacher.grammar import bakeoff
    from dateacher.grammar.grader import Verdict
    seed(conn, tmp_path)
    monkeypatch.setattr(bakeoff, "generate", lambda conn_, point, model, **kw:
                        generator.Generated(kw["kind"], cloze(grammar_id=point.key), model))
    monkeypatch.setattr(bakeoff.grader, "grade", lambda model, task, exp, answer, **k:
                        Verdict("wrong", "no", False, model, 0.1))
    from dateacher import db
    sheet, key_file = bakeoff.run(lambda: db.connect(), ["anthropic:a", "nanogpt:b"],
                                  ["anthropic:g"], 3, tmp_path)
    text = sheet.read_text()
    assert "anthropic:a" not in text and "nanogpt:b" not in text
    key = json.loads(key_file.read_text())
    assert len(key) == 2 * 3 + len(bakeoff.GRADER_CASES)
    import csv
    import io
    rows = list(csv.DictReader(io.StringIO(text)))
    for r in rows:
        if key[r["row"]]["model"] == "anthropic:a":
            r["mark"] = "✅"
        elif key[r["row"]]["model"] == "nanogpt:b":
            r["mark"] = "❌"
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=bakeoff.COLUMNS)
    w.writeheader()
    w.writerows(rows)
    report = bakeoff.score(out.getvalue(), key)
    assert "anthropic:a" in report and "100%" in report and "0%" in report
    # A grader that calls everything wrong gets the 'right' answers wrong.
    grader_line = next(line for line in report.splitlines() if "anthropic:g" in line)
    assert "67%" in grader_line


@needs_hunspell
@pytest.mark.parametrize("point,word,teaches", [
    ("present_indefinite", "olvasok", True), ("present_indefinite", "olvasott", False),
    ("present_indefinite", "olvasom", False), ("present_indefinite", "olvasni", False),
    ("plural_k", "házak", True), ("plural_k", "lovak", True), ("plural_k", "lovat", False),
    ("plural_k", "házam", False), ("definite_indefinite", "olvasni", False),
])
def test_target_forms_are_read_from_the_word_not_its_stem(point, word, teaches):
    import re
    h = morph.checker()
    found = any(re.search(morph.TARGETS[point], morph.own_tags(a)) for a in h.analyze(word))
    assert found == teaches


def test_an_unusable_validator_answer_is_not_paid_for_forever(conn, tmp_path, monkeypatch):
    from dateacher.ai.client import AIAnswerError
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", good_generate)
    calls = []

    def cut_off(*a, **k):
        calls.append(1)
        raise AIAnswerError("ran out of room before finishing")

    monkeypatch.setattr(factory.validator, "validate", cut_off)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1, "nanogpt:y"))
    f.step(conn)                                       # written: waits for the check
    assert f.step(conn) == factory.ERROR_WAIT          # first try
    f.step(conn)                                       # second: thrown away
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "rejected"
    assert "couldn't check" in conn.execute("SELECT note FROM flags").fetchone()[0]
    assert len(calls) == factory.VALIDATOR_TRIES


def test_failures_pause_a_point_across_restarts_then_it_is_tried_again(conn, tmp_path,
                                                                       monkeypatch):
    from datetime import timedelta

    from dateacher import db
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", lambda *a, **k: generator.Generated(
        "cloze_suffix", cloze(), "m", ["unusable answer: cut off"]))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", queue_target=5))
    for _ in range(5):
        f.step(conn)
    assert conn.execute("SELECT count(*) FROM exercises").fetchone()[0] == factory.MAX_FAILURES
    again = factory.Factory(lambda: factory.Settings("anthropic:x", queue_target=5))
    again.step(conn)                                   # a restart: still paused
    assert conn.execute("SELECT count(*) FROM exercises").fetchone()[0] == factory.MAX_FAILURES
    later = db.now() + factory.FAILURE_PAUSE + timedelta(minutes=1)
    monkeypatch.setattr(factory.db, "now", lambda: later)
    again.step(conn)
    assert conn.execute("SELECT count(*) FROM exercises").fetchone()[0] == \
        factory.MAX_FAILURES + 1


def test_the_factory_thread_survives_an_unexpected_error(conn, tmp_path, monkeypatch):
    import threading
    seed(conn, tmp_path, known=True)
    steps = []

    def boom(self, conn_):
        steps.append(1)
        if len(steps) == 1:
            raise OSError("Piper couldn't start")
        self.stop()
        return 0

    monkeypatch.setattr(factory.Factory, "step", boom)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1),
                        db_path=tmp_path / "data" / "dateacher" / "dateacher.db",
                        error_wait=0.01)
    f.start()
    f.join(5)
    assert not f.is_alive() and len(steps) == 2
    assert isinstance(f, threading.Thread)


def test_editing_an_exercise_respeaks_it_and_moves_its_base(conn, tmp_path):
    from dateacher.grammar import review
    flagged_exercise(conn, tmp_path)
    conn.execute("UPDATE exercises SET audio_hash='old.mp3'")
    entry = review.open_entries(conn)[0]
    review.edit(conn, entry, {"prompt_hu": "A nővérem a ___ dolgozik. (bank)",
                              "full_sentence_hu": "A nővérem a bankban dolgozik.",
                              "accepted_answers": ["bankban"]})
    row = conn.execute("SELECT payload, audio_hash FROM exercises").fetchone()
    p = json.loads(row[0])
    assert row[1] is None and p["base_form"] == "bank"


@needs_hunspell
def test_a_translation_must_contain_the_form_it_practises():
    p = {"type": "translation", "grammar_id": "past_tense", "prompt_en": "I eat fish.",
         "full_sentence_hu": "Halat eszem.", "accepted_answers": ["Halat eszem."]}
    assert "doesn't have the form" in " ".join(morph.check_exercise(morph.checker(), p))
    p.update(full_sentence_hu="Halat ettem.", accepted_answers=["Halat ettem."])
    assert morph.check_exercise(morph.checker(), p) == []


def test_the_sheet_keeps_formulas_as_text(conn, tmp_path):
    import csv
    import io

    from dateacher.grammar import review
    eid = flagged_exercise(conn, tmp_path, note="=HYPERLINK(\"https://example.org\")")
    conn.execute("UPDATE exercises SET payload=json_set(payload, '$.prompt_hu', '-ban') "
                 "WHERE id=?", (eid,))
    review.export_csv(conn, tmp_path / "r.csv")
    (row,) = csv.DictReader(io.StringIO((tmp_path / "r.csv").read_text()))
    assert row["issue"].startswith("'=") and row["prompt"] == "'-ban"
    assert review.uncell(row["prompt"]) == "-ban"


def marked_sheet(rows):
    import csv
    import io

    from dateacher.grammar import review
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=review.COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def test_marks_must_be_about_the_same_item_and_apply_all_or_none(conn, tmp_path, monkeypatch):
    import csv
    import io
    import sqlite3

    from dateacher.grammar import review
    eid = flagged_exercise(conn, tmp_path)
    factory._flag(conn, eid, "morph", "x")
    review.export_csv(conn, tmp_path / "r.csv")
    rows = list(csv.DictReader(io.StringIO((tmp_path / "r.csv").read_text())))
    for r in rows:
        r["mark"] = "wrong"
    # Another profile's sheet has the same flag numbers for other exercises.
    other = dict(rows[1], prompt="Jó mondat ___. (ház)")
    calls = []
    real = review._resolve

    def busy_second(conn_, flag_id, *a):
        calls.append(flag_id)
        if len(calls) == 2:
            raise sqlite3.OperationalError("database is locked")
        real(conn_, flag_id, *a)

    monkeypatch.setattr(review, "_resolve", busy_second)
    with pytest.raises(sqlite3.OperationalError):
        review.import_marks(conn, marked_sheet(rows))
    assert review.count_open(conn) == 2                     # the first wasn't kept either
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "flagged"
    monkeypatch.setattr(review, "_resolve", real)
    done = review.import_marks(conn, marked_sheet([rows[0], other]))
    assert done["deleted"] == 1 and done["unmatched"] == 1 and review.count_open(conn) == 1


def test_editing_a_translation_edits_what_the_learner_sees(qapp, conn, tmp_path):
    from dateacher.grammar import review
    from dateacher.gui.review_window import EditDialog
    eid = flagged_exercise(conn, tmp_path)
    conn.execute("UPDATE exercises SET type='translation', payload=? WHERE id=?", (json.dumps(
        cloze(type="translation", prompt_hu="", prompt_en="The doctor works in the hostipal.",
              accepted_answers=["Az orvos a kórházban dolgozik."])), eid))
    (entry,) = review.open_entries(conn)
    d = EditDialog(entry, check=lambda v: review.edit_problems(conn, entry, v))
    assert "prompt_hu" not in d.fields
    assert d.letters.edits == [d.fields["full_sentence_hu"], d.answers]   # not the English
    assert d.fields["prompt_en"].text() == "The doctor works in the hostipal."
    d.fields["prompt_en"].setText("The doctor works in the hospital.")
    d.accept()
    assert d.result()                                   # saved and closed
    review.edit(conn, entry, d.values())
    p = json.loads(conn.execute("SELECT payload FROM exercises").fetchone()[0])
    assert p["prompt_en"] == "The doctor works in the hospital." and p["prompt_hu"] == ""


def test_an_edit_a_lesson_couldnt_use_is_not_saved(qapp, conn, tmp_path):
    from dateacher.grammar import review
    from dateacher.gui.review_window import EditDialog
    flagged_exercise(conn, tmp_path)
    (entry,) = review.open_entries(conn)
    d = EditDialog(entry, check=lambda v: review.edit_problems(conn, entry, v))
    assert d.letters.edits == [d.fields["prompt_hu"], d.fields["full_sentence_hu"], d.answers]
    d.answers.setPlainText("")
    d.fields["prompt_hu"].setText("Az orvos a kórházban dolgozik.")
    d.accept()
    assert not d.result() and "no accepted answers" in d.problem.text()
    with pytest.raises(ValueError):
        review.edit(conn, entry, d.values())
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "flagged"
    assert review.count_open(conn) == 1


def test_a_flagged_word_waits_for_the_review_list(conn, tmp_path):
    import random
    from datetime import UTC, datetime

    from dateacher import db, lessons, selector
    from dateacher.grammar import review
    seed(conn, tmp_path)
    now = datetime(2026, 12, 5, 12, tzinfo=UTC)
    conn.execute("UPDATE items SET fsrs_state='{}', due_at=?, introduced_at=? WHERE "
                 "kind='vocab'", (db.iso(now), db.iso(now)))
    house = conn.execute("SELECT id FROM vocab WHERE key='ház'").fetchone()[0]
    items = {r[0] for r in conn.execute("SELECT id FROM items WHERE kind='vocab' AND ref_id=?",
                                        (house,))}

    def chosen():
        mix = selector.Mix(grammar_ratio=0)
        return {selector.next_item(conn, now, mix, rng=random.Random(i)).item_id
                for i in range(60)}

    assert items & chosen()
    lessons.flag(conn, house, "")
    assert not items & chosen()                   # held back while it's undecided
    (entry,) = review.open_entries(conn)
    review.approve(conn, entry)
    assert items & chosen()


def test_deleting_a_word_asks_first_and_it_can_be_brought_back(qapp, conn, tmp_path,
                                                               monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from dateacher import lessons
    from dateacher.gui.media import PictureFetcher
    from dateacher.gui.review_window import ReviewWindow
    from dateacher.gui.word_list import WordListWindow
    seed(conn, tmp_path)
    house = conn.execute("SELECT id FROM vocab WHERE key='ház'").fetchone()[0]
    lessons.flag(conn, house, "")
    words = WordListWindow(conn, PictureFetcher(conn))
    words.refresh()
    assert {r["id"]: r["status"] for r in words.model.rows}[house] == "Flagged · held back"

    w = ReviewWindow(conn)
    w.refresh()
    assert "comes back to your lessons" in w.approve_button.toolTip()
    box, _out = w._delete_question(w._current())
    assert box.defaultButton() is box.button(QMessageBox.StandardButton.Cancel)
    answers = []
    monkeypatch.setattr(w, "_confirm_delete", lambda e: answers.append(e.what) or False)
    w._delete()                                                 # asked, and cancelled
    out = "SELECT count(*) FROM items WHERE kind='vocab' AND ref_id=? AND suspended=1"
    assert answers == ["ház"] and conn.execute(out, (house,)).fetchone()[0] == 0
    assert w.table.rowCount() == 1
    monkeypatch.setattr(w, "_confirm_delete", lambda e: True)
    w._delete()
    assert conn.execute(out, (house,)).fetchone()[0] == 2 and w.table.rowCount() == 0

    words.refresh()
    assert {r["id"]: r["status"] for r in words.model.rows}[house] == "Taken out of lessons"
    words.detail.show_word(house)
    assert not words.detail.back_button.isHidden()
    words.detail.back_button.click()
    assert conn.execute(out, (house,)).fetchone()[0] == 0
    assert words.detail.back_button.isHidden()


def test_a_failed_bake_off_call_doesnt_name_its_model(conn, tmp_path, monkeypatch):
    from dateacher import db
    from dateacher.grammar import bakeoff
    seed(conn, tmp_path)

    def broken(model, *a, **k):
        raise AIError(f"{model} answered in the wrong shape")

    monkeypatch.setattr(bakeoff, "generate", lambda conn_, point, model, **kw:
                        generator.Generated(kw["kind"], {}, model,
                                            ["generator: Anthropic: rate limited"]))
    monkeypatch.setattr(bakeoff.grader, "grade", broken)
    sheet, key_file = bakeoff.run(lambda: db.connect(), ["anthropic:a"], ["nanogpt:g"], 2,
                                  tmp_path)
    text = sheet.read_text()
    assert "anthropic" not in text.lower() and "nanogpt" not in text
    assert text.count(bakeoff.FAILED) == 2 + len(bakeoff.GRADER_CASES)
    errors = [k.get("error", "") for k in json.loads(key_file.read_text()).values()]
    assert all(errors) and any("nanogpt:g" in e for e in errors)


def test_an_understandable_answer_is_its_own_grade_and_never_kept(monkeypatch):
    """Yellow: a Hungarian would understand it, mistakes and all. Rated Hard (back sooner
    than a right answer, much later than a wrong one), and never stored as right."""
    from dateacher import srs
    from dateacher.grammar import grader
    seen = []

    def understood(model, system, user, schema, **k):
        seen.append(system)
        return Reply({"verdict": "understandable",
                      "explanation": "Say vagyok, not vagy: Én a házban vagyok.",
                      "add_to_accepted": True}, model, 0.1)

    monkeypatch.setattr(grader, "complete_json", understood)
    v = grader.grade("m", "Translate: I'm in the house.", ["A házban vagyok."],
                     "Én a házban vagy.", hungarian=True)
    assert v.result == "understood" and not v.add
    assert "understandable" in grader.GRADER_SCHEMA["properties"]["verdict"]["enum"]
    assert "real conversation" in seen[0] and "that form is what is practised" in seen[0]
    assert srs.rating_for("understood") == srs.Rating.Hard
    assert srs.rating_for("wrong") == srs.Rating.Again
