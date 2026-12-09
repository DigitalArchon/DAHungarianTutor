# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recording yourself: the sound kept, trimmed and played back; the buttons."""
import array
import io
import math
import wave

import pytest
from PySide6.QtMultimedia import QAudioFormat

from dateacher.gui import icons
from dateacher.gui import recorder as rec_mod
from dateacher.gui.recorder import RecordControls, Recorder, trim, wav_bytes

RATE = 16000
INT16 = QAudioFormat.SampleFormat.Int16


def tone(seconds: float, loud: float = 0.5) -> bytes:
    n = int(seconds * RATE)
    return array.array("h", (int(loud * 32767 * math.sin(i / 8)) for i in range(n))).tobytes()


def quiet(seconds: float) -> bytes:
    return bytes(2 * int(seconds * RATE))


def test_a_recording_is_a_wav_without_the_silence_around_it():
    pcm = quiet(1.0) + tone(0.5) + quiet(2.0)
    kept = trim(pcm, RATE, 1, INT16)
    assert len(kept) / 2 / RATE == pytest.approx(0.5 + 2 * rec_mod.MARGIN, abs=0.01)
    with wave.open(io.BytesIO(wav_bytes(kept, RATE, 1, INT16))) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2)
        assert w.readframes(w.getnframes()) == kept
    assert trim(quiet(0.5), RATE, 1, INT16) == quiet(0.5)      # all quiet: left alone
    stereo_float = array.array("f", [0.0, 0.0] * 100 + [0.5, -0.5] * 100).tobytes()
    assert trim(stereo_float, RATE, 2, QAudioFormat.SampleFormat.Float) == stereo_float
    assert wav_bytes(b"", RATE, 2, QAudioFormat.SampleFormat.Float)[20:22] == b"\x03\x00"


def test_record_then_hear_yourself(qtbot, fake_mic):
    r = Recorder()
    silenced = []
    c = RecordControls(r, before=lambda: silenced.append(True))
    qtbot.addWidget(c)
    c.show()
    # Drawn icons, not emoji; the button still says what it does to a screen reader.
    assert icons.shown(c.record) == "mic" and c.record.text() == ""
    assert c.record.accessibleName() == "Record yourself" and not c.mine.isVisible()
    c.toggle()
    assert silenced and r.recording() and icons.shown(c.record) == "stop"
    assert c.record.accessibleName() == "Stop recording"
    r._incoming += quiet(0.6) + tone(1.0) + quiet(0.6)
    c.toggle()
    assert not r.recording() and icons.shown(c.record) == "mic" and c.mine.isVisible()
    assert c.mine.text() == "You" and icons.shown(c.mine) == "play"
    assert fake_mic == [pytest.approx(1.0 + 2 * rec_mod.MARGIN, abs=0.01)]   # heard at once
    c.reset()                                   # a new lesson: the recording goes
    assert not r.has_recording() and not c.mine.isVisible()


def test_a_recording_ends_by_itself(qtbot, fake_mic):
    r = Recorder(max_seconds=0.05)
    c = RecordControls(r)
    qtbot.addWidget(c)
    c.toggle()
    r.limit.start(50)               # the fake microphone doesn't start the real timer
    r._incoming += tone(0.2)
    qtbot.waitUntil(lambda: not r.recording(), timeout=2000)
    assert r.has_recording()
