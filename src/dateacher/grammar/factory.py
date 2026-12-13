# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The exercise factory (design doc §7.1): keeps checked exercises ready.

A background thread with its own database connection. It writes extra questions for
the grammar points the learner has met in a grammar lesson, to check they still have
them: first for the points they're having trouble with (troubled_points), then one for
each of the others. Up to queue_target of them are kept ready, so a lesson never waits
on an API call. It never writes for a point not met yet, and a grammar lesson asks only
its own questions: grammar is taught by what was written and checked by hand, and what
the AI writes can't be checked as well. With no key, no network or no AI configured it
backs off and tries again later; the lessons' own questions need no AI.

The thread is a daemon and checks its stop flag between calls: quitting
never waits for it, and an exercise it finishes after a stop isn't saved.
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .. import db, deck, decks, frequency, fsi, textnorm
from ..ai.client import AIAnswerError, AIError, AITimeout, AIUnreachable, KeyringLocked, NoKey
from ..tts import cache as tts_cache
from . import generator, morph, syllabus, validator
from .generator import generate

log = logging.getLogger(__name__)

# The status while taking out the add-ons our deck replaces (decks.retire_add_ons).
RETIRING = "taking out the add-ons our own cards replace"

IDLE_WAIT = 120.0          # nothing to do: look again in this long (or when poked)
ERROR_WAIT = 300.0         # after a failed call; doubled after each failure in a row
MAX_WAIT = 3600.0          # ...up to this
RUN_LIMIT = 6              # this many calls in a row that may have been paid for and gave
                           # nothing usable: no more calls until tomorrow
MIN_STOP = timedelta(hours=6)    # "until tomorrow" is at least this long
MAX_FAILURES = 3           # an item whose exercises keep failing checks is left for now,
FAILURE_PAUSE = timedelta(hours=12)   # then tried once more (remembered across restarts)
VALIDATOR_TRIES = 2        # unusable or timed-out answers from the validator before a
                           # person decides
WORD_SPEECH_AHEAD = timedelta(days=1)  # words without a recording, due this soon, get
WORD_SPEECH_NEW = 20                   # Piper's voice ahead of time; so do the next new
                                       # ones and the phrases
COURSE_EVERY = 1800.0      # how often course coverage and gap-fills are brought up to date
MERGE_EVERY = 300.0        # how often the WAL is written back into the database file
READY_DUE = 2              # ready exercises wanted for each point in trouble
READY_MET = 1              # and for each other point met
TROUBLE_WINDOW = 5         # a point is in trouble while one of its last answers was a miss
MIN_KNOWN_WORDS = 5        # known nouns and verbs before exercises are written from the
                           # words known (greetings don't make sentences; the common
                           # ones, megy, jön, van..., are free: FUNCTION_WORDS)
FIRST_STEPS = "('respond', 'situation')"   # phrase cards: their own rule (payload "needs")
# A question built on a word the learner doesn't know yet: kept, not asked (_recheck).
WAITING = "json_type(e.payload, '$.waits_for') IS NOT NULL"


@dataclass
class Settings:
    generator: str
    queue_target: int
    validator: str = ""            # empty: no cross-check (exercises go straight to ready)
    speech: object = None          # tts.cache.Engine, or None: no audio rendered
    known_days: float = 7          # learning.known_vocab_stability_days
    off_reason: str = ""           # said when there is no generator


class Factory(threading.Thread):
    def __init__(self, settings: Callable[[], Settings], db_path: Path | None = None,
                 on_change: Callable[[str], None] | None = None,
                 rng: random.Random | None = None, error_wait: float = ERROR_WAIT):
        super().__init__(name="dateacher-factory", daemon=True)
        self.settings = settings
        self.db_path = db_path
        self.on_change = on_change or (lambda _s: None)
        self.rng = rng or random.Random()
        self.error_wait = error_wait
        self.stopping = threading.Event()
        self.wake = threading.Event()
        self.validator_failures: dict[int, tuple[int, str]] = {}   # tries, last error
        self.failures = 0                      # failed calls in a row (the back-off)
        self.costly = 0                        # ...of them, ones that may have been paid for
        self.stopped_until: datetime | None = None   # no calls until then (the wall clock:
                                                     # a suspended laptop's night counts)
        self.unsaved: tuple | None = None      # a paid result the database was too busy for
        self.unspeakable: set[str] = set()     # words Piper failed on (this session)
        self.words_paused_until = 0.0          # after a failure: monotonic time
        self.courses_due = 0.0                 # monotonic time of the next course update
        self.courses_for: tuple | None = None  # what the last course update was made from
        self.status = "starting"
        self.merge_due = 0.0                   # monotonic time of the next WAL merge
        self.known_stamp: tuple | None = None  # the known words the checks below were for
        self.own_freed = False                 # the syllabus's own questions wait no more
        self.rechecked: set[int] = set()       # ready exercises checked against them

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()

    def poke(self) -> None:
        self.wake.set()

    def resume(self) -> None:
        """The user changed the settings: whatever stopped the calls, try again now."""
        self.failures = self.costly = 0
        self.stopped_until = None
        self.wake.set()

    def stopped(self) -> bool:
        """Whether calls are stopped until tomorrow after a run of failures."""
        until = self.stopped_until
        return until is not None and datetime.now().astimezone() < until

    def _set_status(self, text: str) -> None:
        self.status = text
        self.on_change(text)

    def _wait(self, seconds: float) -> None:
        self.wake.wait(seconds)
        self.wake.clear()

    def run(self) -> None:
        conn = db.connect(self.db_path, timeout=5.0)
        try:
            while not self.stopping.is_set():
                try:
                    wait = self.step(conn)
                except sqlite3.OperationalError as exc:      # the database is busy
                    log.info("factory: %s", exc)
                    wait = 30.0
                except Exception:
                    # Never end the thread: no more exercises, cross-checks or audio
                    # for the rest of the session would be worse than a pause.
                    log.exception("factory step failed")
                    self._set_status("something went wrong; trying again later")
                    wait = self.error_wait
                if wait:
                    self._wait(wait)
        finally:
            conn.close()

    # -- failed calls ------------------------------------------------------------------

    def _failed(self, why: str, error: Exception | None = None, at_once: bool = False) -> float:
        """A call that gave nothing usable. Waits longer after each in a row; after
        RUN_LIMIT that may have been paid for (a timeout may be billed too), no more
        calls until tomorrow. A missing key or a locked keyring isn't the model's
        failure and costs nothing: it is only waited out. `at_once`: the first of a
        run goes on without waiting (an exercise that failed a check)."""
        self._set_status(why)
        if isinstance(error, (NoKey, KeyringLocked)):
            return self.error_wait
        self.failures += 1
        if not isinstance(error, AIUnreachable):
            self.costly += 1
        if self.costly >= RUN_LIMIT:
            now = datetime.now().astimezone()
            tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0,
                                                         microsecond=0)
            self.stopped_until = max(tomorrow, now + MIN_STOP)
            self._set_status(f"stopped until tomorrow after {self.costly} failed tries in a "
                             f"row ({why})")
            return IDLE_WAIT              # and looks at the clock again, not at a timer
        if at_once and self.failures == 1:
            return 0
        return min(self.error_wait * 2 ** (self.failures - 1), MAX_WAIT)

    def _succeeded(self) -> None:
        self.failures = self.costly = 0

    # -- one step -------------------------------------------------------------------------

    def step(self, conn: sqlite3.Connection) -> float:
        """Do one piece of work. Returns how long to wait (0: go on at once)."""
        s = self.settings()
        # New or corrected words (an import, a conversation's): put them in order first,
        # so the next new word is the right one. Half a second, and only after a change.
        try:
            if deck.needs_install(conn):
                self._set_status("adding DAHungarianTutor's own cards")
                deck.install(conn)
            if fsi.needs_install(conn):
                self._set_status("adding the FSI course's words and sentences")
                fsi.install(conn)
            if decks.retire_due(conn):
                self._set_status(RETIRING)
                decks.retire_add_ons(conn)
                self.on_change(RETIRING)            # done: the app says what went
            if frequency.needs_reorder(conn):
                self._set_status("putting new words in order")
                frequency.reorder(conn)
        except sqlite3.OperationalError:
            pass                                    # an import holds the database
        if time.monotonic() >= self.merge_due:
            self.merge_due = time.monotonic() + MERGE_EVERY
            self._merge_wal(conn)
        # Questions built on a word the learner doesn't know (yet, or any more) wait;
        # quick, and only for what changed. Before anything else, so none is asked.
        if self._recheck(conn, s.known_days):
            return 0
        # Speech for the words coming up: quick, needs no AI, and a lesson won't wait for it.
        if self._speak_word(conn, s.speech):
            return 0
        if time.monotonic() >= self.courses_due:
            self.courses_due = time.monotonic() + COURSE_EVERY
            stamp = courses_stamp(conn, s.known_days)
            # A few seconds of work for a whole course: only when something it reads
            # changed (not every half hour of a day left in the tray).
            if stamp != self.courses_for and conn.execute(
                    "SELECT 1 FROM texts LIMIT 1").fetchone():
                self.courses_for = stamp
                from ..courses import gapfill, progress
                self._set_status("updating your courses")
                progress.update_coverage(conn)
                if gapfill.make(conn, s.known_days):
                    self.on_change(self.status)
                return 0
        if self.unsaved is not None:
            # Paid for, and the database was busy: saved now (or raises again, and waits).
            kind, *args = self.unsaved
            if kind == "exercise":
                return self._store(conn, *args)
            return self._store_check(conn, *args)
        if not s.generator:
            self._set_status(s.off_reason
                             or "extra grammar exercises are off (no model writes them)")
            return IDLE_WAIT
        known = generator.known_nouns_and_verbs(conn, s.known_days)
        if known < MIN_KNOWN_WORDS:
            # Exercises are built from known words only: with too few, each would fail
            # the check (and be paid for), and with only greetings known every sentence
            # is one. The grammar lessons' own questions still come.
            self._set_status(f"extra grammar exercises are written from the nouns and "
                             f"verbs you know: {known} so far, they start at "
                             f"{MIN_KNOWN_WORDS}")
            return IDLE_WAIT
        if self.stopped_until is not None:
            if self.stopped():
                return IDLE_WAIT                  # the status says why and until when
            self.stopped_until = None
            self._succeeded()
        # Exercises waiting for the cross-check come first.
        waiting = conn.execute("SELECT id FROM exercises WHERE status='checking' ORDER BY id "
                               "LIMIT 1").fetchone()
        if waiting:
            if not s.validator:
                conn.execute("UPDATE exercises SET status='ready' WHERE status='checking'")
                return 0
            return self._cross_check(conn, waiting[0], s.validator)
        task = self.next_task(conn, s.queue_target)
        if task is None:
            if self._speak_one(conn, s.speech):
                return 0                  # idle time: give older exercises a voice
            # Without the dictionary, the status (shown in the tray) says so instead.
            self._set_status(f"{ready_count(conn)} exercises ready" if morph.checker() else
                             "spelling isn't checked: no Hungarian dictionary")
            return IDLE_WAIT
        item_id = task
        point = syllabus.point_for_item(conn, item_id)
        self._set_status(f"writing an exercise for {point.title}")
        result = generate(conn, point, s.generator, register=self._register(conn),
                          rng=self.rng, recent_errors=recent_errors(conn, item_id),
                          known_days=s.known_days)
        if self.stopping.is_set():
            return 0
        if result.error is not None or (result.problems
                                        and result.problems[0].startswith("generator:")):
            return self._failed(result.problems[0] if result.problems
                                else f"writer: {result.error}", result.error)
        return self._store(conn, item_id, point.key, result, bool(s.validator))

    def _store(self, conn: sqlite3.Connection, item_id: int, point_key: str, result,
               checked: bool) -> float:
        """Save a written exercise, all of it or nothing. A busy database leaves it in
        self.unsaved, saved by a later step: it has been paid for."""
        status, morph_ok, flag_note = "rejected", None, ""
        problems = list(result.problems)
        if result.ok:
            h = morph.checker()
            morph_problems = morph.check_exercise(h, result.payload) if h else []
            morph_ok = None if h is None else int(not morph_problems)
            if morph_problems:
                # The dictionary disagrees: a person decides (review list).
                status, flag_note = "flagged", "; ".join(morph_problems)
                problems += morph_problems
            else:
                status = "checking" if checked else "ready"
        self.unsaved = ("exercise", item_id, point_key, result, checked)
        with db.transaction(conn):           # a flagged exercise is listed, or not stored
            exercise_id = conn.execute(
                "INSERT INTO exercises(item_id, type, payload, status, generator_model, "
                "problems, morph_ok, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (item_id, result.type, db.dumps(result.payload), status, result.model,
                 db.dumps(problems), morph_ok, db.iso(db.now()))).lastrowid
            if status == "ready":
                clear_failures(conn, item_id)
            elif status == "rejected":
                note_failure(conn, item_id)
            elif status == "flagged":
                note_failure(conn, item_id)
                _flag(conn, exercise_id, "morph", flag_note)
        self.unsaved = None
        self.on_change(self.status)
        if status in ("rejected", "flagged"):
            log.info("exercise for %s %s: %s", point_key, status, "; ".join(problems))
            return self._failed("the last exercise written didn't pass the checks",
                                at_once=True)
        if status == "ready":
            # Only a ready exercise ends a run of failures: one waiting for the checker
            # may still be turned down.
            self._succeeded()
            self._speak(conn, exercise_id, result.payload, self.settings().speech)
        return 0

    def _merge_wal(self, conn: sqlite3.Connection) -> None:
        """Write what's in the WAL back into the database file, now and then, here off
        the GUI thread: SQLite does it by itself only after a commit, and a long session
        left the file hours behind (a copy of it alone was missing a morning's work).
        PASSIVE: it waits for no one; what a reader still needs is merged next time."""
        try:
            busy, frames, merged = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        except sqlite3.Error as exc:
            log.info("merging the WAL: %s", exc)
            return
        if merged < frames:
            log.info("merging the WAL: %d of %d changes merged (a reader still needs "
                     "the rest)", merged, frames)

    def _recheck(self, conn: sqlite3.Connection, known_days: float) -> bool:
        """Every written question waiting to be asked is checked against the words the
        learner knows now (generator.strangers, as when it was written): one built on a
        word they don't know waits (payload "waits_for", which the selector skips) until
        they do. Again whenever the words known change; True if any was looked at.

        Not the syllabus's own questions: each gives its word with its English and says
        what the sentence means, and its grammar lesson has taught it. They used to wait
        too, so a beginner who had taken a lesson never met its grammar again in the
        usual lessons: every one of its questions was waiting for a word."""
        if not self.own_freed:
            try:
                conn.execute(
                    "UPDATE exercises SET payload=json_remove(payload, '$.waits_for') "
                    f"WHERE generator_model='{syllabus.FROM_EXAMPLES}' AND "
                    "json_type(payload, '$.waits_for') IS NOT NULL")
                self.own_freed = True
            except sqlite3.OperationalError:
                pass                        # an import holds the database: next time
        stamp = known_stamp(conn, known_days), generator.point_met(conn, "verb_prefixes")
        if stamp != self.known_stamp:
            self.known_stamp, self.rechecked = stamp, set()
        rows = [r for r in conn.execute(
            "SELECT e.id, e.payload, g.key FROM exercises e JOIN items i ON i.id=e.item_id "
            "JOIN grammar_points g ON g.id=i.ref_id WHERE i.kind='grammar' AND "
            f"e.status='ready' AND e.type NOT IN {FIRST_STEPS} AND "
            f"coalesce(e.generator_model, '') != '{syllabus.FROM_EXAMPLES}'").fetchall()
            if r[0] not in self.rechecked]
        if not rows:
            return False
        self._set_status("checking the questions against the words you know")
        allowed = generator.known_words(conn, known_days)
        h = morph.checker()
        known = generator.known_lemmas(h, allowed) if h else None
        prefixes: dict[str, bool] = {}
        for exercise_id, raw, key in rows:
            if self.stopping.is_set():
                return True
            payload = json.loads(raw)
            if key not in prefixes:
                prefixes[key] = generator.prefixes_allowed(conn, key)
            unknown = generator.strangers(payload, allowed, h, known, prefixes[key])
            if unknown != payload.get("waits_for", []):
                if unknown:
                    payload["waits_for"] = unknown
                else:
                    payload.pop("waits_for", None)
                conn.execute("UPDATE exercises SET payload=? WHERE id=?",
                             (db.dumps(payload), exercise_id))
            self.rechecked.add(exercise_id)
        self.on_change(self.status)
        return True

    def _cross_check(self, conn: sqlite3.Connection, exercise_id: int, model: str) -> float:
        row = conn.execute("SELECT item_id, payload FROM exercises WHERE id=?",
                           (exercise_id,)).fetchone()
        point = syllabus.point_for_item(conn, row["item_id"])
        payload = json.loads(row["payload"])
        if self.validator_failures.get(exercise_id, (0, ""))[0] >= VALIDATOR_TRIES:
            return self._give_up_check(conn, exercise_id, row["item_id"], model)
        self._set_status(f"double-checking an exercise for {point.title}")
        try:
            reply = validator.validate(model, payload, point)
        except (AIAnswerError, AITimeout) as exc:
            # Paid for (or may be) but unusable (cut off, wrong shape, too slow): don't
            # keep paying for the same exercise. After a second time a person decides
            # (review list), and the queue moves on.
            tries = self.validator_failures.get(exercise_id, (0, ""))[0] + 1
            self.validator_failures[exercise_id] = (tries, str(exc))
            wait = self._failed(f"validator: {exc}", exc)
            if tries >= VALIDATOR_TRIES:
                self._give_up_check(conn, exercise_id, row["item_id"], model)
            return wait
        except AIError as exc:
            # Unchecked exercises never reach the learner: they wait and are tried again.
            return self._failed(f"validator: {exc}", exc)
        if self.stopping.is_set():
            return 0
        return self._store_check(conn, exercise_id, row["item_id"], payload, reply)

    def _give_up_check(self, conn: sqlite3.Connection, exercise_id: int, item_id: int,
                       model: str) -> float:
        """The checker couldn't check it, twice: thrown away like one it found wrong (a
        learner can't judge it either), and the point gets a new one."""
        why = self.validator_failures.get(exercise_id, (0, ""))[1]
        with db.transaction(conn):
            conn.execute("UPDATE exercises SET validator_model=? WHERE id=?",
                         (model, exercise_id))
            _turn_down(conn, exercise_id, f"the checker couldn't check it: {why}")
            note_failure(conn, item_id)
        self.validator_failures.pop(exercise_id, None)
        return 0

    def _store_check(self, conn: sqlite3.Connection, exercise_id: int, item_id: int,
                     payload: dict, reply) -> float:
        """Save the checker's verdict; a busy database leaves it in self.unsaved."""
        result = reply.data
        named = [a.strip() for a in result.get("missing_answers", []) if a.strip()]
        have = {textnorm.normalize_answer(a) for a in payload["accepted_answers"]}
        added = list(dict.fromkeys(a for a in named if textnorm.normalize_answer(a) not in have))
        # The validator's additions must pass the exercise's own checks: a right word in
        # the wrong case (kórházba for "in") or a phrase in a one-word gap would teach
        # the learner something wrong.
        wrong = answer_problems(payload, added)
        if not validator.passed(result):
            why = result.get("issues") or "the validator disagreed"
        elif wrong:
            why = "answers the validator says are missing don't pass the checks: " + \
                "; ".join(wrong)
        elif not result.get("answers_complete") and not named:
            why = "the validator says answers are missing but named none"
        else:
            why = ""
        passed = not why
        if passed and added:
            payload["accepted_answers"] += added
            payload.setdefault("validator_added", []).extend(added)
        self.unsaved = ("check", exercise_id, item_id, payload, reply)
        with db.transaction(conn):           # both writes or neither: a flag is listed
            if passed:
                conn.execute("UPDATE exercises SET status='ready', payload=?, "
                             "validator_model=?, validator_result=? WHERE id=?",
                             (db.dumps(payload), reply.model, db.dumps(result), exercise_id))
                clear_failures(conn, item_id)
            else:
                conn.execute("UPDATE exercises SET validator_model=?, validator_result=? "
                             "WHERE id=?", (reply.model, db.dumps(result), exercise_id))
                _turn_down(conn, exercise_id, why)
                note_failure(conn, item_id)
        self.unsaved = None
        self.on_change(self.status)
        if not passed:
            return self._failed("the checker found a problem in the last exercise",
                                at_once=True)
        self._succeeded()
        self._speak(conn, exercise_id, payload, self.settings().speech)
        return 0

    def _speak(self, conn: sqlite3.Connection, exercise_id: int, payload: dict,
               speech) -> bool:
        if speech is None:
            return False
        try:
            name = tts_cache.speak(conn, payload.get("full_sentence_hu", ""), speech)
        except (tts_cache.TTSError, OSError) as exc:     # OSError: Piper couldn't start
            log.info("speech: %s", exc)
            return False
        if name:
            conn.execute("UPDATE exercises SET audio_hash=? WHERE id=?", (name, exercise_id))
        return bool(name)

    def _speak_one(self, conn: sqlite3.Connection, speech) -> bool:
        if speech is None or not tts_cache.available_voices(speech):
            return False
        row = conn.execute("SELECT id, payload FROM exercises WHERE status='ready' AND "
                           "audio_hash IS NULL ORDER BY id LIMIT 1").fetchone()
        if not row:
            return False
        if not self._speak(conn, row[0], json.loads(row[1]), speech):
            # Not again and again: one sentence that can't be spoken mustn't hold up
            # the rest ('' = tried; it still gets audio if it's edited).
            conn.execute("UPDATE exercises SET audio_hash='' WHERE id=?", (row[0],))
        return True

    def _speak_word(self, conn: sqlite3.Connection, speech) -> bool:
        """Give the next word that needs it Piper's voice. False: nothing was done."""
        if (speech is None or time.monotonic() < self.words_paused_until
                or not tts_cache.available_voices(speech)):
            return False
        for text in words_needing_speech(conn):
            if text in self.unspeakable:
                continue
            try:
                tts_cache.speak(conn, text, speech)
            except (tts_cache.TTSError, OSError) as exc:
                log.info("speech for %r: %s", text, exc)
                self.unspeakable.add(text)
                self.words_paused_until = time.monotonic() + self.error_wait  # Piper may
                                                                              # be broken
                return False
            return True
        return False

    def _register(self, conn: sqlite3.Connection) -> str:
        formal = generator.point_met(conn, "formal_address")
        return "ön" if formal and self.rng.random() < 0.3 else "te"

    def next_task(self, conn: sqlite3.Connection, queue_target: int) -> int | None:
        """The grammar item most in need of an exercise, or None if enough are ready:
        a point the learner is having trouble with (troubled_points), the latest miss
        first, with fewer than READY_DUE written for it; then any other point met, the
        soonest due first, with fewer than READY_MET. Never a point not met yet."""
        # A course's gap-fills are extras: they don't fill the writer's queue (they only
        # cover some points, and the writer's exercises go round every person and tense).
        ready = dict(conn.execute(
            "SELECT item_id, count(*) FROM exercises e WHERE status IN ('ready','checking') "
            "AND generator_model NOT LIKE 'course:%' AND generator_model != 'syllabus' "
            f"AND NOT {WAITING} GROUP BY item_id").fetchall())
        # Only what's ready for points met fills the queue: questions an earlier version
        # wrote ahead, for points not met yet, mustn't hold up the ones needed now.
        met = [r[0] for r in conn.execute(
            "SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE "
            "i.kind='grammar' AND i.suspended=0 AND g.known=0 AND g.in_syllabus=1 "
            "AND i.fsrs_state IS NOT NULL ORDER BY i.due_at, i.id")]
        if sum(n for item, n in ready.items() if item in met) >= queue_target:
            return None
        # No writing for Known points or those made only from examples (situations).
        unwritable = {r[0] for r in conn.execute(
            "SELECT i.id, g.exercise_types, g.known FROM items i "
            "JOIN grammar_points g ON g.id=i.ref_id "
            "WHERE i.kind='grammar'")
            if r[2] or not set(json.loads(r[1])) & set(syllabus.WRITTEN_TYPES)}
        for pool, want in ((troubled_points(conn), READY_DUE), (met, READY_MET)):
            for item in pool:
                if paused(conn, item) or item in unwritable:
                    continue
                if ready.get(item, 0) < want:
                    return item
        return None


FAILURES_KEY = "factory_failures"


def _failures(conn: sqlite3.Connection) -> dict:
    try:
        value = json.loads(db.get_state(conn, FAILURES_KEY, "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def note_failure(conn: sqlite3.Connection, item_id: int) -> None:
    f = _failures(conn)
    count = f.get(str(item_id), [0, ""])[0] + 1
    f[str(item_id)] = [count, db.iso(db.now())]
    db.set_state(conn, FAILURES_KEY, db.dumps(f))


def clear_failures(conn: sqlite3.Connection, item_id: int) -> None:
    """A good exercise for the item: its earlier failures no longer count."""
    f = _failures(conn)
    if f.pop(str(item_id), None) is not None:
        db.set_state(conn, FAILURES_KEY, db.dumps(f))


def paused(conn: sqlite3.Connection, item_id: int) -> bool:
    """Failed MAX_FAILURES times: left alone for FAILURE_PAUSE since the last."""
    count, at = _failures(conn).get(str(item_id), [0, ""])
    return count >= MAX_FAILURES and bool(at) and \
        db.parse_iso(at) > db.now() - FAILURE_PAUSE


def words_needing_speech(conn: sqlite3.Connection) -> list[str]:
    """What to say for the words without a recording that lessons will want soon, most
    urgent first: due within WORD_SPEECH_AHEAD, the next new ones, then phrases."""
    soon = db.iso(db.now() + WORD_SPEECH_AHEAD)
    silent = "v.audio='[]' AND v.kind!='letter' AND v.known=0"
    due = conn.execute(
        f"SELECT v.hu FROM study_vocab v JOIN items i ON i.kind='vocab' AND i.ref_id=v.id "
        f"WHERE {silent} AND i.fsrs_state IS NOT NULL AND i.due_at <= ? "
        f"GROUP BY v.id ORDER BY min(i.due_at)", (soon,)).fetchall()
    new = conn.execute(
        f"SELECT v.hu FROM study_vocab v WHERE {silent} AND NOT EXISTS (SELECT 1 FROM items i "
        f"WHERE i.kind='vocab' AND i.ref_id=v.id AND i.fsrs_state IS NOT NULL) "
        f"ORDER BY v.intro_order LIMIT ?", (WORD_SPEECH_NEW,)).fetchall()
    phrases = conn.execute(f"SELECT v.hu FROM study_vocab v WHERE {silent} AND v.kind='phrase' "
                           f"ORDER BY v.intro_order").fetchall()
    spoken = {r[0] for r in conn.execute("SELECT text FROM audio_cache")}
    out: list[str] = []
    for (hu,) in due + new + phrases:
        text = " ".join(tts_cache.word_text(hu).split())
        if text and text not in spoken and text not in out:
            out.append(text)
    return out


def ready_count(conn: sqlite3.Connection, written: bool = False) -> int:
    """Exercises ready; `written`: only those the AI wrote (not a course's gap-fills, nor
    those made from the syllabus's examples). Not those of points taken out of the
    syllabus, nor those waiting for words: they aren't asked."""
    only = (" AND e.generator_model NOT LIKE 'course:%' AND e.generator_model != 'syllabus'"
            if written else "")
    return conn.execute("SELECT count(*) FROM exercises e JOIN items i ON i.id=e.item_id "
                        "JOIN grammar_points g ON g.id=i.ref_id "
                        "WHERE e.status='ready' AND g.known=0 AND i.suspended=0 "
                        f"AND NOT {WAITING}{only}"
                        ).fetchone()[0]


def courses_stamp(conn: sqlite3.Connection, known_days: float) -> tuple:
    """What a course's coverage and gap-fills are made from, in short: the words known and
    met, the grammar begun, the course's sentences and the gap-fills there are."""
    return (known_stamp(conn, known_days),
            *conn.execute("SELECT count(*), total(ref_id) FROM items WHERE kind='vocab' AND "
                          "fsrs_state IS NOT NULL").fetchone(),
            conn.execute("SELECT count(*) FROM items WHERE kind='grammar' AND "
                         "introduced_at IS NOT NULL").fetchone()[0],
            *conn.execute("SELECT count(*), coalesce(max(id), 0) FROM sentences").fetchone(),
            tuple(tuple(r) for r in conn.execute(
                "SELECT status, count(*) FROM exercises WHERE generator_model LIKE 'course:%' "
                "GROUP BY status ORDER BY status")))


def known_stamp(conn: sqlite3.Connection, known_days: float) -> tuple:
    """Which words the learner knows, in short: it changes when one is learned or marked
    Known, or unmarked (a change of the words themselves, an import, changes it too). The
    sums of the ids and of their squares stand for which words they are."""
    stable = ("EXISTS (SELECT 1 FROM items i WHERE i.kind='vocab' AND i.ref_id=v.id AND "
              "json_extract(i.fsrs_state, '$.stability') >= ?)")
    return tuple(conn.execute(
        "SELECT count(*), total(v.id), total(v.id * v.id), max(v.updated_at) FROM study_vocab v "
        f"WHERE v.kind='word' AND (v.known=1 OR {stable} OR ({stable} AND "
        f"{generator.RIGHT_RUN} >= {generator.GOING_WELL}))",
        (known_days, generator.SETTLED_DAYS)).fetchone())


def troubled_points(conn: sqlite3.Connection) -> list[int]:
    """Items of the grammar points the learner is having trouble with, the latest miss
    first: met (in a grammar lesson), not Known, and missed in one of the last
    TROUBLE_WINDOW answers. Not a sentence misheard in a dictation, nor a reply card:
    neither says anything about making the form. The writer writes for these first, and
    more, aimed at the mistakes made (recent_errors)."""
    found = []
    for (item,) in conn.execute(
            "SELECT i.id FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE "
            "i.kind='grammar' AND i.suspended=0 AND g.known=0 AND g.in_syllabus=1 "
            "AND i.fsrs_state IS NOT NULL").fetchall():
        misses = [rid for rid, result in conn.execute(
            "SELECT id, result FROM reviews WHERE item_id=? AND mode NOT IN "
            "('listen', 'respond', 'reply') ORDER BY id DESC LIMIT ?",
            (item, TROUBLE_WINDOW)) if result in ("wrong", "accent")]
        if misses:
            found.append((misses[0], item))
    return [item for _, item in sorted(found, reverse=True)]


def recent_errors(conn: sqlite3.Connection, item_id: int, n: int = 3) -> list[str]:
    """The learner's latest wrong answers on this point, for the writer to target. Not a
    sentence misheard in a listening lesson, nor an empty "I don't know": neither says
    anything about the grammar."""
    rows = conn.execute(
        "SELECT r.user_answer, e.payload FROM reviews r JOIN exercises e ON e.id=r.exercise_id "
        "WHERE r.item_id=? AND r.result IN ('wrong','accent') AND r.mode != 'listen' "
        "AND trim(coalesce(r.user_answer, '')) != '' ORDER BY r.id DESC LIMIT ?",
        (item_id, n)).fetchall()
    out = []
    for answer, payload in rows:
        p = json.loads(payload)
        expected = (p.get("accepted_answers") or ["?"])[0]
        out.append(f"answered {answer!r} where {expected!r} was right")
    return out


def answer_problems(payload: dict, answers: list[str]) -> list[str]:
    """What the exercise's own checks find wrong with answers to be added to it."""
    problems = []
    if payload.get("type") in ("cloze_suffix", "cloze_verb"):
        # A gap takes as many words as its own answers have (one, nearly always).
        most = max((len(a.split()) for a in payload.get("accepted_answers", [])), default=1)
        problems += [f"{a!r} doesn't fit a {most}-word gap" for a in answers
                     if len(a.split()) > most]
    h = morph.checker()
    if h and answers:
        bad = sorted({w for a in answers for w in morph.misspelled(h, a)})
        if bad:
            problems.append(f"not in the Hungarian dictionary: {', '.join(bad)}")
        problems += morph.form_problems(h, payload, answers)
    return problems


def _turn_down(conn: sqlite3.Connection, exercise_id: int, why: str) -> None:
    """The checker's no: thrown away (review.throw_away); listed for a person only if
    the learner has somehow been shown it already."""
    from . import review
    if not review.throw_away(conn, exercise_id, why):
        conn.execute("UPDATE exercises SET status='flagged' WHERE id=?", (exercise_id,))
        _flag(conn, exercise_id, "validator", why)


def _flag(conn: sqlite3.Connection, exercise_id: int, reason: str, note: str) -> None:
    conn.execute("INSERT INTO flags(exercise_id, reason, note, created_at) VALUES(?, ?, ?, ?)",
                 (exercise_id, reason, note[:1000], db.iso(db.now())))
