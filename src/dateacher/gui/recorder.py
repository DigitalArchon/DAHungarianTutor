# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recording yourself, to hear how you sound next to the native speaker.

The recording is kept in memory only: never written to disk, and never sent
anywhere unless a caller does so on purpose (the conversation window sends it to
be transcribed). It ends by itself after MAX_SECONDS, and the silence before and
after the voice is cut off, so playing it back starts with you speaking.
"""

from __future__ import annotations

import array
import logging
import struct

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtMultimedia import (
    QAudio,
    QAudioFormat,
    QAudioOutput,
    QAudioSource,
    QMediaDevices,
    QMediaPlayer,
)
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from . import icons
from .media import follow_default, stop_playback, to_default

log = logging.getLogger(__name__)

MAX_SECONDS = 15.0
SILENCE = 0.04          # of full scale: quieter than this, at either end, is cut
MARGIN = 0.15           # seconds of quiet kept around the voice

# (array typecode, WAV format tag, bits) per Qt sample format
_SAMPLES = {
    QAudioFormat.SampleFormat.Int16: ("h", 1, 16),
    QAudioFormat.SampleFormat.Int32: ("i", 1, 32),
    QAudioFormat.SampleFormat.Float: ("f", 3, 32),
    QAudioFormat.SampleFormat.UInt8: ("B", 1, 8),
}
_FULL_SCALE = {"h": 32768.0, "i": 2147483648.0, "f": 1.0, "B": 128.0}


def wav_bytes(pcm: bytes, rate: int, channels: int, sample_format) -> bytes:
    """PCM samples as a .wav file (16- or 32-bit integers, 32-bit float, or 8-bit)."""
    _code, tag, bits = _SAMPLES[sample_format]
    block = channels * bits // 8
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, tag, channels, rate, rate * block,
                                    block, bits)
    return header + b"data" + struct.pack("<I", len(pcm)) + pcm


def _amplitudes(pcm: bytes, sample_format) -> list[float]:
    code = _SAMPLES[sample_format][0]
    samples = array.array(code)
    samples.frombytes(pcm[:len(pcm) - len(pcm) % samples.itemsize])
    full = _FULL_SCALE[code]
    if code == "B":
        return [abs(s - 128) / full for s in samples]
    return [abs(s) / full for s in samples]


def peak(pcm: bytes, sample_format) -> float:
    """The loudest sample, 0..1."""
    return min(1.0, max(_amplitudes(pcm, sample_format), default=0.0))


def trim(pcm: bytes, rate: int, channels: int, sample_format) -> bytes:
    """The recording without the quiet before and after the voice (a little kept)."""
    width = _SAMPLES[sample_format][2] // 8 * channels
    frames = len(pcm) // width
    if not frames:
        return b""
    amps = _amplitudes(pcm[:frames * width], sample_format)
    loud = [i // channels for i, a in enumerate(amps) if a >= SILENCE]
    if not loud:
        return pcm[:frames * width]          # all quiet: leave it as it is
    keep = int(MARGIN * rate)
    first, last = max(0, loud[0] - keep), min(frames, loud[-1] + keep + 1)
    return pcm[first * width:last * width]


class Recorder(QObject):
    """The microphone into memory, and that recording played back."""
    started = Signal()
    stopped = Signal()            # recording ended: has_recording() says if it caught any
    level = Signal(float)         # 0..1, while recording
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None, max_seconds: float = MAX_SECONDS):
        super().__init__(parent)
        self.max_seconds = max_seconds
        self.source: QAudioSource | None = None
        self.io: QIODevice | None = None
        self.format = QAudioFormat()
        self.pcm = b""
        self._incoming = bytearray()
        self.limit = QTimer(self, singleShot=True)
        self.limit.timeout.connect(self.stop)
        # Made when you're first played back, not before: building an audio output asks
        # the sound server, which may be slow or gone, and a window must open without it.
        self._player: QMediaPlayer | None = None
        self._playing: QBuffer | None = None

    @property
    def player(self) -> QMediaPlayer:
        if self._player is None:
            self.output = QAudioOutput(self)
            follow_default(self, self.output)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self.output)
        return self._player

    @staticmethod
    def available() -> bool:
        return not QMediaDevices.defaultAudioInput().isNull()

    def recording(self) -> bool:
        return self.source is not None

    def has_recording(self) -> bool:
        return bool(self.pcm)

    def start(self) -> None:
        if self.source is not None:
            return
        self.stop_playing()
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            self.failed.emit("No microphone found")
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
        if fmt.sampleFormat() not in _SAMPLES:
            self.failed.emit("The microphone records in a format DAHungarianTutor can't use")
            return
        self.format = fmt
        self._incoming = bytearray()
        self.source = QAudioSource(device, fmt, self)
        self.source.stateChanged.connect(self._state)
        self.io = self.source.start()
        if self.io is None:
            self._drop_source()
            self.failed.emit("The microphone couldn't be opened")
            return
        self.io.readyRead.connect(self._read)
        self.limit.start(int(self.max_seconds * 1000))
        self.started.emit()

    def _read(self) -> None:
        if self.io is None:
            return
        chunk = bytes(self.io.readAll())
        if chunk:
            self._incoming += chunk
            self.level.emit(peak(chunk, self.format.sampleFormat()))

    def _state(self, state) -> None:
        if (self.source is not None and state == QAudio.State.StoppedState
                and self.source.error() != QAudio.Error.NoError):
            error = self.source.error()
            self._drop_source()
            self.failed.emit(f"The microphone stopped ({error.name})")

    def stop(self) -> None:
        """Stop recording and keep what was heard."""
        if self.source is None:
            return
        self.limit.stop()
        self._read()
        self._drop_source()
        self.take(bytes(self._incoming))

    def take(self, pcm: bytes) -> None:
        """Keep `pcm` (in self.format) as the recording, trimmed, and say it's ready."""
        fmt = self.format
        self.pcm = trim(pcm, fmt.sampleRate(), fmt.channelCount(), fmt.sampleFormat()) \
            if pcm else b""
        self._incoming = bytearray()
        self.stopped.emit()

    def _drop_source(self) -> None:
        source, self.source, self.io = self.source, None, None
        if source is not None:
            source.stop()
            source.deleteLater()

    def wav(self) -> bytes:
        fmt = self.format
        return wav_bytes(self.pcm, fmt.sampleRate(), fmt.channelCount(), fmt.sampleFormat())

    def seconds(self) -> float:
        fmt = self.format
        frame = fmt.bytesPerFrame() or 1
        return len(self.pcm) / frame / (fmt.sampleRate() or 1)

    def play(self) -> None:
        if not self.pcm or self.source is not None:
            return
        stop_playback(self.player)
        buffer = QBuffer(self)
        buffer.setData(QByteArray(self.wav()))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(buffer, QUrl("yours.wav"))
        if self._playing is not None:
            self._playing.deleteLater()
        self._playing = buffer
        to_default(self.output)
        self.player.play()

    def stop_playing(self) -> None:
        if self._player is not None:
            stop_playback(self._player)

    def release(self) -> None:
        """Stop everything and forget the recording (closing, or quitting)."""
        self.limit.stop()
        self._drop_source()
        if self._player is not None:
            stop_playback(self._player)
            self._player.setSource(QUrl())
        self.pcm = b""


class RecordControls(QWidget):
    """The microphone button records (press again to stop) and then plays you back;
    "You" plays you again. `before` runs as recording starts: the owner stops its own
    audio, so the microphone doesn't hear the speakers."""

    def __init__(self, recorder: Recorder, before=None, parent: QWidget | None = None,
                 object_name: str = "iconButton"):
        super().__init__(parent)
        self.recorder = recorder
        self.before = before
        self.record = QPushButton(objectName=object_name)
        self.mine = QPushButton("You", objectName=object_name)
        icons.set_icon(self.mine, "play")
        self.mine.setToolTip("Hear your recording again")
        self.mine.setAccessibleName("Hear your recording again")
        for b in (self.record, self.mine):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.record.clicked.connect(self.toggle)
        self.mine.clicked.connect(recorder.play)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.record)
        lay.addWidget(self.mine)
        recorder.started.connect(self._update)
        recorder.stopped.connect(self._stopped)
        recorder.failed.connect(self._failed)
        recorder.level.connect(self._level)
        self.reset()

    def toggle(self) -> None:
        if self.recorder.recording():
            self.recorder.stop()
        else:
            if self.before:
                self.before()
            self.recorder.start()

    def reset(self) -> None:
        """A new lesson or sentence: the old recording no longer belongs here."""
        if self.recorder.recording():
            self.recorder.stop()
        self.recorder.stop_playing()
        self.recorder.pcm = b""
        self.record.setEnabled(Recorder.available())
        self._update()

    def _style(self, recording: bool, heard: bool) -> None:
        if (self.record.property("recording"), self.record.property("heard")) == (recording,
                                                                                 heard):
            return
        self.record.setProperty("recording", recording)
        self.record.setProperty("heard", heard)
        self.record.style().unpolish(self.record)
        self.record.style().polish(self.record)

    def _update(self) -> None:
        rec = self.recorder.recording()
        icons.set_icon(self.record, "stop" if rec else "mic", size=icons.ICON_ALONE)
        self.record.setAccessibleName("Stop recording" if rec else "Record yourself")
        self._style(rec, False)
        self.record.setToolTip(
            "Stop recording (Ctrl+R)" if rec else
            "Record yourself saying it, then hear yourself (Ctrl+R). Stays on this "
            "computer." if Recorder.available() else "No microphone found")
        self.mine.setVisible(self.recorder.has_recording() and not rec)

    def _stopped(self) -> None:
        self._update()
        if self.recorder.has_recording():
            self.recorder.play()

    def _failed(self, why: str) -> None:
        log.info("recording: %s", why)
        self._update()
        self.record.setToolTip(why)

    def _level(self, value: float) -> None:
        self._style(True, value >= 0.1)          # it hears you: the button lights up
