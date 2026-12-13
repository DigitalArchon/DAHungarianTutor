# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Short, on-demand pronunciations. Keep recent sounds in memory for instant replays."""
from __future__ import annotations

import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QTimer, QUrl, Signal

from .. import conversation
from ..tts import cache
from .media import AudioPlayer, to_default

NO_VOICE = "Choose a speech voice in Settings › Audio to hear the forms."


def render(text: str, engine: cache.Engine) -> bytes:
    voices = cache.available_voices(engine)
    if not voices:
        return b""
    with tempfile.TemporaryDirectory() as folder:
        voice = cache.pick_voice(text, voices)
        return conversation.speak(text, engine, voice, Path(folder) / "form.wav").read_bytes()


class VerbAudio(AudioPlayer):
    ready = Signal(int, object)
    status = Signal(str)
    failed = Signal()

    def __init__(self, engine: Callable[[], cache.Engine | None], parent):
        super().__init__(parent)
        self.engine = engine
        self.serial = 0
        self.sounds: dict[tuple, bytes] = {}
        self.buffer = QBuffer(self)
        self.ready.connect(self._receive)
        self.waiting: tuple | None = None

    def say(self, text: str) -> None:
        engine = self.engine()
        self.cancel()
        if not engine:
            self.status.emit(NO_VOICE)
            self.failed.emit()
            return
        serial = self.serial
        key = self.waiting = (text, engine.engine, tuple(engine.voices), engine.azure_region)
        if key in self.sounds:
            self._receive(serial, self.sounds[key])
            return
        self.status.emit("Preparing speech…")

        def worker():
            try:
                sound = render(text, engine)
            except Exception:
                sound = b""
            try:
                self.ready.emit(serial, sound)
            except RuntimeError:
                pass  # closed

        threading.Thread(target=worker, daemon=True, name="verb-speech").start()
        QTimer.singleShot(10000, self, lambda: self._receive(serial, b""))

    def _receive(self, serial: int, sound: bytes) -> None:
        if serial != self.serial or self.waiting is None:
            return
        key, self.waiting = self.waiting, None
        if not sound:
            self.status.emit("No sound this time. Check the voice in Settings › Audio.")
            self.failed.emit()
            return
        if len(self.sounds) >= 64 and key not in self.sounds:
            self.sounds.pop(next(iter(self.sounds)))
        self.sounds[key] = sound
        self.status.emit("")
        self.buffer.setData(sound)
        self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        to_default(self.output)
        self.player.setSourceDevice(self.buffer, QUrl("form.wav"))
        self.player.play()

    def cancel(self) -> None:
        self.serial += 1
        self.waiting = None
        self.release()
        self.buffer.close()
        self.status.emit("")
