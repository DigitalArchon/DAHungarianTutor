# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Playing one sentence of a longer recording (file#start-end), as course sentences do."""
from __future__ import annotations

import multiprocessing
import struct
import time

import pytest
from PySide6.QtMultimedia import QMediaPlayer

from dateacher import paths
from dateacher.gui.media import AudioPlayer

State = QMediaPlayer.PlaybackState
Status = QMediaPlayer.MediaStatus


def _silence(seconds: float) -> bytes:
    rate = 16000
    pcm = b"\0\0" * int(rate * seconds)
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(pcm)) + pcm)


@pytest.fixture
def player(qapp):
    paths.ensure_dir(paths.media_dir())
    (paths.media_dir() / "story.wav").write_bytes(_silence(3))
    a = AudioPlayer()
    a.output.setVolume(0.0)
    yield a
    a.release()


def test_a_stopped_sentence_stays_stopped(player, qtbot):
    statuses = []
    player.player.mediaStatusChanged.connect(statuses.append)
    player.load(["story.wav#1.0-1.2"])
    player.play_next()
    qtbot.waitUntil(lambda: player.player.playbackState() == State.PausedState, timeout=5000)
    assert player.player.position() >= 1000                  # the sentence, not the start
    statuses.clear()
    player.stop()
    # Qt says "loaded" after a stop: that must not start the sentence again.
    qtbot.waitUntil(lambda: Status.LoadedMedia in statuses, timeout=5000)
    qtbot.wait(50)
    assert player.player.playbackState() == State.StoppedState
    # Next stops, then loads the next lesson (which stops again): the second is at once.
    started = time.monotonic()
    player.load([])
    assert time.monotonic() - started < 0.5
    assert player.player.playbackState() == State.StoppedState


def test_a_sentence_stopped_while_its_file_opens_never_plays(player, qtbot):
    statuses = []
    player.player.mediaStatusChanged.connect(statuses.append)
    player.load(["story.wav#1.0-1.2"])
    player.play_next()                          # opening: plays once it's loaded
    player.stop()
    qtbot.waitUntil(lambda: Status.LoadedMedia in statuses, timeout=5000)
    qtbot.wait(50)
    assert player.player.playbackState() == State.StoppedState


def test_the_next_sentence_of_the_same_recording_plays_from_its_start(player, qtbot):
    player.load(["story.wav#1.0-1.2"])
    player.play_next()
    qtbot.waitUntil(lambda: player.player.playbackState() == State.PausedState, timeout=5000)
    player.stop()
    player.load(["story.wav#2.0-2.2"])           # the course window: another sentence
    player.play_next()
    qtbot.waitUntil(lambda: player.player.playbackState() == State.PausedState
                    and player.player.position() >= 2000, timeout=5000)


def _stop_with_audio_callback(path):
    from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, Slot

    class Listener(QObject):
        heard = False

        @Slot()
        def stopped(self):
            self.heard = True

    app = QCoreApplication([])
    audio = AudioPlayer()
    audio.player.playbackStateChanged.connect(app.quit)
    audio.play_file(path)
    if audio.player.playbackState() != State.PlayingState:
        app.exec()
    assert audio.player.playbackState() == State.PlayingState

    # Native audio cleanup can call back into Python on the renderer thread.
    # Force that ordering on every run by making Stop wait for this receiver.
    thread = QThread()
    listener = Listener()
    listener.moveToThread(thread)
    thread.start()
    try:
        audio.player.playbackStateChanged.connect(listener.stopped,
                                                 Qt.ConnectionType.BlockingQueuedConnection)
        audio.stop()
        assert listener.heard and audio.player.playbackState() == State.StoppedState
    finally:
        thread.quit()
        assert thread.wait(2000)
    audio.release()


def test_stopping_allows_audio_thread_to_finish(tmp_path):
    path = tmp_path / "story.wav"
    path.write_bytes(_silence(3))
    child = multiprocessing.get_context("spawn").Process(target=_stop_with_audio_callback,
                                                        args=(path,))
    child.start()
    try:
        child.join(10)
        assert child.exitcode == 0, "playback must stop even when the audio thread needs Python"
    finally:
        if child.is_alive():
            child.kill()
            child.join(2)
        child.close()


def test_replay_is_the_same_speaker_and_next_another(player, qtbot):
    (paths.media_dir() / "two.wav").write_bytes(_silence(0.2))
    (paths.media_dir() / "three.wav").write_bytes(_silence(0.2))
    player.load(["story.wav", "two.wav", "missing.wav"])
    assert player.files == ["story.wav", "two.wav"]            # what isn't there is left out
    player.replay()
    assert player.current() == "story.wav"                     # none played yet: the first
    player.play_next()
    player.replay()
    assert player.current() == "two.wav"                       # the same speaker again
    assert player.add("three.wav") and player.current() == "three.wav"
    assert player.files == ["story.wav", "two.wav", "three.wav"]
    assert not player.add("gone.wav") and player.current() == "three.wav"
    player.play_next()
    assert player.current() == "story.wav"                     # round again
    player.stop()


def test_sound_goes_to_the_default_device_as_it_is_now(qapp, monkeypatch):
    """Switching the default output (speakers to headphones) is followed: before each
    sound, and when the devices change while one plays."""
    from PySide6.QtCore import QObject

    from dateacher.gui import media

    class Device:
        def __init__(self, name, null=False):
            self.name, self.null = name, null

        def isNull(self):
            return self.null

        def __eq__(self, other):
            return isinstance(other, Device) and other.name == self.name

    class Output:
        def __init__(self):
            self.dev, self.set = Device("speakers"), []

        def device(self):
            return self.dev

        def setDevice(self, dev):
            self.dev = dev
            self.set.append(dev.name)

    import shiboken6
    from PySide6.QtCore import Signal

    class Devices(QObject):                 # this test's own: the app's players don't hear it
        audioOutputsChanged = Signal()

    watcher = Devices()
    monkeypatch.setattr(media, "_devices", watcher)
    default = {"now": Device("speakers")}
    monkeypatch.setattr(media.QMediaDevices, "defaultAudioOutput",
                        staticmethod(lambda: default["now"]))
    out, owner = Output(), QObject()
    media.follow_default(owner, out)
    assert out.set == []                                   # already there
    default["now"] = Device("headphones")
    watcher.audioOutputsChanged.emit()             # switched while playing
    assert out.set == ["headphones"]
    default["now"] = Device("speakers")
    media.to_default(out)                                  # before the next sound
    assert out.set == ["headphones", "speakers"]
    default["now"] = Device("", null=True)                 # no device at all: left alone
    media.to_default(out)
    assert out.dev.name == "speakers"
    shiboken6.delete(owner)                                # gone: no longer followed
    default["now"] = Device("headphones")
    watcher.audioOutputsChanged.emit()
    assert out.set == ["headphones", "speakers"]


def _switch_with_audio_callback(first, second):
    from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, Slot

    class Listener(QObject):
        heard = False

        @Slot()
        def changed(self):
            self.heard = True

    app = QCoreApplication([])
    audio = AudioPlayer()
    audio.player.playbackStateChanged.connect(app.quit)
    audio.play_file(first)
    if audio.player.playbackState() != State.PlayingState:
        app.exec()
    assert audio.player.playbackState() == State.PlayingState
    audio.player.playbackStateChanged.disconnect(app.quit)

    # As in _stop_with_audio_callback: the switch away from a playing file must not
    # hold Python while the old file's renderer is let go of.
    thread = QThread()
    listener = Listener()
    listener.moveToThread(thread)
    thread.start()
    try:
        audio.player.playbackStateChanged.connect(listener.changed,
                                                 Qt.ConnectionType.BlockingQueuedConnection)
        audio.play_file(second)
        assert listener.heard
        assert audio.player.source().toLocalFile() == str(second)
    finally:
        thread.quit()
        assert thread.wait(2000)
    audio.release()


def test_switching_to_another_file_while_playing_allows_audio_thread_to_finish(tmp_path):
    first, second = tmp_path / "one.wav", tmp_path / "two.wav"
    first.write_bytes(_silence(3))
    second.write_bytes(_silence(3))
    child = multiprocessing.get_context("spawn").Process(
        target=_switch_with_audio_callback, args=(first, second))
    child.start()
    try:
        child.join(10)
        assert child.exitcode == 0, "a new file must play even when the audio thread needs Python"
    finally:
        if child.is_alive():
            child.kill()
            child.join(2)
