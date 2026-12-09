# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the exercise factory pays for when calls fail: timeouts count, waits grow, a run
of failures stops it for the day, and a paid result isn't lost to a busy database."""
import sqlite3
from datetime import datetime, timedelta

from dateacher import db
from dateacher.ai.client import AITimeout, NoKey, Reply
from dateacher.grammar import factory, generator, review
from test_grammar import cloze, seed

PASS = {"grammatical": True, "natural": True, "matches_grammar_point": True,
        "explanation_right": True,
        "answers_complete": True, "missing_answers": [], "issues": ""}


def good_generate(conn_, point, model, **kw):
    return generator.Generated("cloze_suffix", cloze(grammar_id=point.key), model)


def timing_out(calls):
    def generate(conn_, point, model, **kw):
        calls.append(point.key)
        error = AITimeout("didn't answer in 90 s")
        return generator.Generated("cloze_suffix", {}, model, [f"generator: {error}"], error)
    return generate


def test_a_writer_that_keeps_timing_out_waits_longer_then_stops_for_the_day(conn, tmp_path,
                                                                             monkeypatch):
    seed(conn, tmp_path, known=True)
    calls = []
    monkeypatch.setattr(factory, "generate", timing_out(calls))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    waits = [f.step(conn) for _ in range(30)]
    assert len(calls) == factory.RUN_LIMIT                 # then no more calls
    assert waits[:3] == [f.error_wait, 2 * f.error_wait, 4 * f.error_wait]
    assert f.stopped() and "until tomorrow" in f.status
    assert f.stopped_until - datetime.now().astimezone() >= factory.MIN_STOP - timedelta(
        minutes=1)
    f.resume()                                            # the user changed Settings
    f.step(conn)
    assert len(calls) == factory.RUN_LIMIT + 1


def test_no_key_is_waited_out_and_never_stops_the_factory(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    calls = []

    def no_key(conn_, point, model, **kw):
        calls.append(1)
        return generator.Generated("cloze_suffix", {}, model, ["generator: no API key"],
                                   NoKey("no API key for Anthropic"))
    monkeypatch.setattr(factory, "generate", no_key)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    assert {f.step(conn) for _ in range(10)} == {f.error_wait}
    assert len(calls) == 10 and f.costly == 0


def test_a_checker_that_turns_everything_down_stops_the_factory_for_the_day(conn, tmp_path,
                                                                            monkeypatch):
    from dateacher.grammar import syllabus
    seed(conn, tmp_path, known=True)
    items = [r[0] for r in conn.execute(        # points the writer writes for
        "SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE "
        "i.kind='grammar' AND g.exercise_types NOT IN ('[\"situation\"]', '[\"respond\"]') "
        "ORDER BY i.id")]
    monkeypatch.setattr(factory, "next_new_points", lambda conn_, n: items[:n])
    monkeypatch.setattr(syllabus, "point_for_item", lambda conn_, item: syllabus.load()[0])
    monkeypatch.setattr(factory, "generate", good_generate)
    checks = []
    monkeypatch.setattr(factory.validator, "validate", lambda model, payload, point, **k: (
        checks.append(1), Reply(dict(PASS, natural=False, issues="odd"), model, 1.0))[1])
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 25, "nanogpt:y"))
    for _ in range(40):
        f.step(conn)
    assert len(checks) == factory.RUN_LIMIT and f.stopped()


def test_the_stop_ends_by_the_clock_even_after_a_suspended_night(conn, tmp_path,
                                                                 monkeypatch):
    seed(conn, tmp_path, known=True)
    calls = []
    monkeypatch.setattr(factory, "generate", timing_out(calls))
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    for _ in range(factory.RUN_LIMIT + 3):
        f.step(conn)
    assert f.stopped() and len(calls) == factory.RUN_LIMIT
    f.stopped_until = datetime.now().astimezone() - timedelta(minutes=1)   # morning came
    f.step(conn)
    assert not f.stopped() and len(calls) == factory.RUN_LIMIT + 1


def test_a_checker_that_keeps_timing_out_has_the_exercise_thrown_away(conn, tmp_path,
                                                                       monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", good_generate)
    calls = []

    def slow(*a, **k):
        calls.append(1)
        raise AITimeout("no answer in 90 s")
    monkeypatch.setattr(factory.validator, "validate", slow)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1, "nanogpt:y"))
    f.step(conn)                                          # written: waits for the check
    f.step(conn)
    f.step(conn)
    assert len(calls) == factory.VALIDATOR_TRIES
    assert conn.execute("SELECT status FROM exercises").fetchone()[0] == "rejected"
    assert "couldn't check" in conn.execute("SELECT note FROM flags").fetchone()[0]
    assert review.count_open(conn) == 0 and review.count_thrown_away(conn) == 1


def test_a_paid_exercise_waits_out_a_busy_database_and_is_saved(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    path = tmp_path / "test.db"
    calls = []

    def generate(conn_, point, model, **kw):
        calls.append(1)
        return good_generate(conn_, point, model)
    monkeypatch.setattr(factory, "generate", generate)
    worker = db.connect(path, timeout=0.1)
    locker = db.connect(path)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 5))
    try:
        locker.execute("BEGIN IMMEDIATE")                 # an import holds the database
        for _ in range(3):
            try:
                f.step(worker)
            except sqlite3.OperationalError:
                pass                                      # Factory.run waits, then steps
        locker.execute("ROLLBACK")
        assert len(calls) == 1                            # paid once, kept
        f.step(worker)
        assert worker.execute("SELECT count(*) FROM exercises").fetchone()[0] == 1
        assert len(calls) == 1 and f.unsaved is None
    finally:
        worker.close()
        locker.close()


def test_a_checked_verdict_waits_out_a_busy_database_too(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", good_generate)
    calls = []
    monkeypatch.setattr(factory.validator, "validate", lambda model, payload, point, **k: (
        calls.append(1), Reply(dict(PASS), model, 1.0))[1])
    path = tmp_path / "test.db"
    worker = db.connect(path, timeout=0.1)
    locker = db.connect(path)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1, "nanogpt:y"))
    try:
        f.step(worker)                                    # written: waits for the check
        locker.execute("BEGIN IMMEDIATE")
        for _ in range(3):
            try:
                f.step(worker)
            except sqlite3.OperationalError:
                pass
        locker.execute("ROLLBACK")
        f.step(worker)
        assert len(calls) == 1
        assert worker.execute("SELECT status FROM exercises").fetchone()[0] == "ready"
    finally:
        worker.close()
        locker.close()


def test_a_good_exercise_clears_its_points_failures(conn, tmp_path, monkeypatch):
    seed(conn, tmp_path, known=True)
    item = factory.next_new_points(conn, 1)[0]
    factory.note_failure(conn, item)
    factory.note_failure(conn, item)
    monkeypatch.setattr(factory, "generate", good_generate)
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1))
    f.step(conn)
    assert str(item) not in factory._failures(conn)
    factory.note_failure(conn, item)                      # one more, long after
    assert not factory.paused(conn, item)
