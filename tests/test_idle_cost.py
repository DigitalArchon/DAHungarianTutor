# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The app sits in the tray all day: what it does while nobody uses it stays small."""
import json
import linecache
import signal
import sys

import pytest
from PySide6.QtMultimedia import QMediaPlayer

from conftest import easy
from dateacher import deck, frequency, fsi, lessons, paths
from dateacher.anki import importer
from dateacher.courses import gapfill, progress, store
from dateacher.grammar import factory
from dateacher.gui import app as gui_app
from dateacher.gui import stall_guard
from dateacher.gui.media import AudioPlayer
from test_course_flow import course
from test_grammar import seed


class NoMedia:
    def media_bytes(self, name):
        return None


def word_id(conn, hu):
    return conn.execute("SELECT id FROM vocab WHERE hu=?", (hu,)).fetchone()[0]


def test_ticking_known_doesnt_put_every_word_in_order_again(conn, tmp_path):
    importer.import_notes(conn, [easy(1, "kutya", "dog"), easy(2, "macska", "cat")],
                          NoMedia(), tmp_path)
    # Imported a while ago: a change now is a later second than any before.
    conn.execute("UPDATE vocab SET updated_at='2026-01-01T00:00:00+00:00'")
    frequency.reorder(conn)
    assert not frequency.needs_reorder(conn)
    stamp = factory.known_stamp(conn, 7)
    lessons.set_known(conn, word_id(conn, "kutya"), True)
    assert not frequency.needs_reorder(conn)            # was: every word, 1.6 s, each tick
    marked = factory.known_stamp(conn, 7)
    assert marked != stamp                              # the grammar writer still sees it
    lessons.set_known(conn, word_id(conn, "kutya"), False)
    lessons.set_known(conn, word_id(conn, "macska"), True)
    assert factory.known_stamp(conn, 7) not in (stamp, marked)
    importer.import_notes(conn, [easy(3, "ló", "horse")], NoMedia(), tmp_path)
    assert frequency.needs_reorder(conn)                # a new word is put in order


def test_the_ranking_tables_go_once_the_words_are_in_order(conn, tmp_path):
    importer.import_notes(conn, [easy(1, "kutya", "dog")], NoMedia(), tmp_path)
    frequency.reorder(conn)
    assert all(t.cache_info().currsize == 0
               for t in (frequency.ranks, frequency.levels, frequency.form_ranks))


@pytest.mark.parametrize("module, file, state", [(deck, "cards_file", "deck_version"),
                                                 (fsi, "data_file", "fsi_version")])
def test_the_shipped_decks_version_is_read_from_its_first_line_only(
        conn, tmp_path, monkeypatch, module, file, state):
    path = tmp_path / "shipped.jsonl"
    # Asked at every step of the background work: the cards aren't read (this would fail).
    path.write_text('{"deck": "D", "version": "v2"}\nnot json at all\n', encoding="utf-8")
    monkeypatch.setattr(module, file, lambda: path)
    assert module.needs_install(conn)
    conn.execute("INSERT OR REPLACE INTO state(key, value) VALUES(?, 'v2')", (state,))
    assert not module.needs_install(conn)
    path.write_text("", encoding="utf-8")
    assert not module.needs_install(conn)


def test_a_course_is_brought_up_to_date_only_when_something_it_reads_changed(
        conn, tmp_path, monkeypatch):
    seed(conn, tmp_path)
    with conn:
        store.save(conn, course(tmp_path), paths.media_dir())
    runs = []
    monkeypatch.setattr(progress, "update_coverage", lambda c: runs.append("coverage"))
    monkeypatch.setattr(gapfill, "make", lambda c, days: 0)
    f = factory.Factory(lambda: factory.Settings("", 5))

    def half_an_hour_later():
        f.courses_due = 0.0
        f.step(conn)

    half_an_hour_later()
    half_an_hour_later()
    assert runs == ["coverage"]                       # was: every half hour, all day
    lessons.set_known(conn, word_id(conn, "kert"), True)
    half_an_hour_later()
    assert runs == ["coverage"] * 2


def test_the_stall_guard_beats_once_a_second_for_the_apps_ten_seconds(qapp):
    assert stall_guard.StallGuard(limit_s=stall_guard.PROFILE_LIMIT_S).beat_ms == 1000
    assert stall_guard.StallGuard(limit_s=0.5).beat_ms == 50      # a test's short limit


def test_a_signal_wakes_the_app_through_a_socket_not_a_timer(qapp):
    notifier = gui_app._signal_wakeup(qapp)
    try:
        theirs = notifier.ends[1]
        assert signal.set_wakeup_fd(-1) == theirs.fileno()
        signal.set_wakeup_fd(theirs.fileno())
        assert notifier.isEnabled()
    finally:
        signal.set_wakeup_fd(-1)
        notifier.setEnabled(False)
        notifier.deleteLater()


def test_a_player_starts_the_sound_backend_only_when_something_plays(qapp):
    audio = AudioPlayer()
    audio.set_rate(0.8)
    audio.load([])
    audio.stop()
    audio.release()
    assert not audio.playing() and not audio.findChildren(QMediaPlayer)
    audio.output.setVolume(0.0)                       # made on first use, with the rate
    assert audio.findChildren(QMediaPlayer) == [audio.player]
    assert audio.player.playbackRate() == pytest.approx(0.8)
    audio.release()


def test_module_sources_read_by_pyside_are_not_kept(tmp_path, monkeypatch):
    mod = tmp_path / "idle_cost_probe_module.py"
    mod.write_text("VALUE = 1\n" + "# padding\n" * 2000, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    gui_app._forget_module_sources()
    __import__("idle_cost_probe_module")
    assert str(mod) not in linecache.cache
    monkeypatch.delitem(sys.modules, "idle_cost_probe_module")


def test_known_stamp_rows_are_plain_values(conn, tmp_path):
    seed(conn, tmp_path, known=True)
    stamp = factory.courses_stamp(conn, 7)
    assert stamp == factory.courses_stamp(conn, 7)
    json.dumps(stamp)                                  # values, not sqlite rows
