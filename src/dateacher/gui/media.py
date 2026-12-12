# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Playing a word's recordings and finding (or fetching) its pictures."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, Qt, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

from .. import db, paths
from ..anki import importer
from ..anki.mapping import is_remote

log = logging.getLogger(__name__)


_devices: QMediaDevices | None = None


def devices() -> QMediaDevices:
    """The one watcher of the system's sound devices (made when sound is first used)."""
    global _devices
    if _devices is None:
        _devices = QMediaDevices()
    return _devices


def to_default(output: QAudioOutput | None) -> None:
    """Point an output at the system's default device as it is now. An output keeps the
    device it was made with, so without this, switching the default (to headphones, say)
    left the app playing on the old one."""
    if output is None:
        return
    device = QMediaDevices.defaultAudioOutput()
    if not device.isNull() and output.device() != device:
        output.setDevice(device)


class _Follower(QObject):
    """Moves an output to the default device whenever the devices change (also while
    something plays). A child of the output's owner: gone with it, and so is the call."""

    def __init__(self, owner: QObject, output: QAudioOutput):
        super().__init__(owner)
        self.output = output
        devices().audioOutputsChanged.connect(self.update)

    def update(self) -> None:
        to_default(self.output)


def follow_default(owner: QObject, output: QAudioOutput) -> None:
    """Keep `output` on the default device: now, and whenever it changes."""
    to_default(output)
    _Follower(owner, output)


def stop_playback(player: QMediaPlayer) -> None:
    """Stop synchronously, with the Python interpreter lock released. PySide's
    player.stop() holds it while Qt disconnects the renderer. The audio thread
    can need the same lock to finish disconnecting, deadlocking the GUI."""
    QMetaObject.invokeMethod(player, "stop", Qt.ConnectionType.DirectConnection)


def segment(name: str) -> tuple[str, int, int]:
    """'story.mp3#12.34-15.8' -> ('story.mp3', 12340, 15800): one sentence of a longer
    recording. A plain name plays whole (0, 0)."""
    base, _, part = name.partition("#")
    try:
        start, end = (int(float(x) * 1000) for x in part.split("-"))
    except ValueError:
        return base, 0, 0
    return base, start, end


class AudioPlayer(QObject):
    """Plays one of a word's recordings: replay() the same one again, play_next() the
    next (round again after the last), add() one made since (another speaker). A name
    with #start-end plays just that part (a sentence of a story)."""

    started = Signal(str)                  # the recording (its media name) now playing

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        # Made when something is first played: a player starts Qt's sound backend (some
        # 14 MB and three threads), which an app sitting in the tray doesn't need yet.
        self._player: QMediaPlayer | None = None
        self._output: QAudioOutput | None = None
        self.rate = 1.0
        self.files: list[str] = []
        self.index = -1
        self.start_ms = self.end_ms = 0
        # A stretch waiting for its file to open. Only the "loaded" that follows setSource
        # may start it: Qt says "loaded" after every stop too, and playing then replays the
        # sentence (and can freeze the next stop for good).
        self.opening = False

    @property
    def player(self) -> QMediaPlayer:
        return self._make() if self._player is None else self._player

    @property
    def output(self) -> QAudioOutput:
        if self._output is None:
            self._make()
        return self._output

    def _make(self) -> QMediaPlayer:
        if self._player is None:
            self._output = QAudioOutput(self)
            follow_default(self, self._output)
            player = QMediaPlayer(self)
            player.setAudioOutput(self._output)
            player.setPlaybackRate(self.rate)
            player.mediaStatusChanged.connect(self._status)
            player.positionChanged.connect(self._position)
            self._player = player
        return self._player

    def playing(self) -> bool:
        return (self._player is not None and self._player.playbackState()
                == QMediaPlayer.PlaybackState.PlayingState)

    def load(self, names: list[str]) -> None:
        self.stop()
        self.files = [n for n in names if (paths.media_dir() / segment(n)[0]).is_file()]
        self.index = -1

    def has_audio(self) -> bool:
        return bool(self.files)

    def set_rate(self, rate: float) -> None:
        self.rate = rate
        if self._player is not None:
            self._player.setPlaybackRate(rate)

    def play_next(self) -> None:
        if self.files:
            self._play((self.index + 1) % len(self.files))

    def replay(self) -> None:
        """The same recording again (the first, if none has played yet)."""
        if self.files:
            self._play(max(self.index, 0))

    def add(self, name: str) -> bool:
        """A recording made since (another voice): kept with the others, and played."""
        if name not in self.files:
            if not (paths.media_dir() / segment(name)[0]).is_file():
                return False
            self.files.append(name)
        self._play(self.files.index(name))
        return True

    def play_aside(self, name: str) -> None:
        """Another word's recording (one to compare with): played, not one of these."""
        if (paths.media_dir() / segment(name)[0]).is_file():
            self._start(name)

    def current(self) -> str:
        return self.files[self.index] if 0 <= self.index < len(self.files) else ""

    def _play(self, index: int) -> None:
        self.index = index
        self._start(self.files[index])

    def _start(self, file: str) -> None:
        name, start_ms, end_ms = segment(file)
        self.play_file(paths.media_dir() / name, start_ms, end_ms)
        self.started.emit(name)

    def play_file(self, path: Path, start_ms: int = 0, end_ms: int = 0) -> None:
        player = self.player
        to_default(self.output)
        self.start_ms, self.end_ms = start_ms, end_ms
        source = QUrl.fromLocalFile(str(path))
        self.opening = False
        if self.start_ms and player.source() == source:
            if player.mediaStatus() == QMediaPlayer.MediaStatus.LoadingMedia:
                self.opening = True                      # still opening: _status plays it
                return
            player.setPosition(self.start_ms)            # the same story: just seek
        elif self.start_ms:
            self.opening = True
            player.setSource(source)                     # plays once open (_status)
            return
        else:
            player.setSource(source)
        player.play()

    def _status(self, status) -> None:
        # Seeking only works once the file is open; playing before it would let the
        # story's start be heard.
        if self.opening and status == QMediaPlayer.MediaStatus.LoadedMedia:
            self.opening = False
            self.player.setPosition(self.start_ms)
            self.player.play()

    def _position(self, ms: int) -> None:
        if self.end_ms and ms >= self.end_ms:
            self.player.pause()

    def stop(self) -> None:
        self.opening = False
        self.start_ms = self.end_ms = 0
        # Once is enough: a stop waits on Qt's audio thread, and a second one in the same
        # turn (Next stops, then loads the next lesson) has nothing left to stop.
        if (self._player is not None and self._player.playbackState()
                != QMediaPlayer.PlaybackState.StoppedState):
            stop_playback(self._player)

    def release(self) -> None:
        """Let go of the file, so no decoder thread is left working on it at exit."""
        self.stop()
        if self._player is not None:
            self._player.setSource(QUrl())


def picture_file(conn: sqlite3.Connection, ref: str) -> Path | None:
    if is_remote(ref):
        row = conn.execute("SELECT file FROM media_remote WHERE url=? AND file IS NOT NULL",
                           (ref,)).fetchone()
        if not row:
            return None
        ref = row[0]
    path = paths.media_dir() / ref
    return path if path.is_file() else None


class PictureFetcher(QObject):
    """Downloads a picture that is only a web link, once, and keeps it.

    It is fetched as an import fetches it (importer.fetch_picture: https, from a host on
    the public internet only), on a thread of its own; the result comes back here
    through `arrived`. Nothing waits for it: a thread still waiting at quit is let go."""

    arrived = Signal(str, object)          # url, the bytes (None: not fetched)

    def __init__(self, conn: sqlite3.Connection, parent: QObject | None = None):
        super().__init__(parent)
        self.conn = conn
        self.pending: dict[str, list[Callable[[QPixmap], None]]] = {}
        self.arrived.connect(self._arrived)

    def picture(self, refs: list[str], done: Callable[[QPixmap], None]) -> QPixmap | None:
        """The first picture on disk now; otherwise fetch the first link and call done()."""
        for ref in refs:
            path = picture_file(self.conn, ref)
            if path:
                pix = QPixmap(str(path))
                if not pix.isNull():
                    return pix
        if db.get_state(self.conn, "web_pictures") == "off":
            return None
        for ref in refs:
            if is_remote(ref):
                self._fetch(ref, done)
                break
        return None

    def _fetch(self, url: str, done: Callable[[QPixmap], None]) -> None:
        try:
            importer.check_picture_url(url)
        except importer.PictureRefused as exc:
            log.info("picture not fetched: %s", exc)
            return
        if url in self.pending:
            self.pending[url].append(done)
            return
        self.pending[url] = [done]
        threading.Thread(target=self._download, args=(url,), name="picture",
                         daemon=True).start()

    def _download(self, url: str) -> None:
        """On the thread: fetch, then hand the result to the GUI thread."""
        try:
            data = importer.fetch_picture(url)
        except Exception as exc:             # whatever it was, the link isn't left pending
            log.info("picture %s: %s", url, exc)
            data = None
        try:
            self.arrived.emit(url, data)
        except RuntimeError:                 # the app has quit meanwhile
            pass

    def _arrived(self, url: str, data: bytes | None) -> None:
        callbacks = self.pending.pop(url, [])
        if data is None:
            return
        suffix = importer.picture_suffix(data)
        if suffix is None or len(data) > importer.MAX_PICTURE_BYTES:
            return
        name = importer.store_media(paths.media_dir(), data, suffix)
        try:
            self.conn.execute(
                "INSERT INTO media_remote(url, file, error, tried_at) VALUES(?, ?, '', ?) "
                "ON CONFLICT(url) DO UPDATE SET file=excluded.file, error='', "
                "tried_at=excluded.tried_at", (url, name, db.iso(db.now())))
        except sqlite3.OperationalError as exc:  # an import holds the lock; fetch again later
            log.info("picture %s not recorded: %s", url, exc)
        pix = QPixmap(str(paths.media_dir() / name))
        if not pix.isNull():
            for cb in callbacks:
                cb(pix)
