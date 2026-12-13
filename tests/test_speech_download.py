# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading Piper's voices from the app: progress, Cancel, the end announced, and
nothing left behind. The network is a stand-in: no request leaves the machine."""
from __future__ import annotations

import hashlib
import os
import threading
import time

import pytest

from dateacher import config
from dateacher.gui.settings_dialog import SettingsDialog
from dateacher.gui.speech import SpeechProgress, SpeechSetup
from dateacher.tts import piper

MODEL = b"a voice model" * 100
SETTINGS = b"{}"


class Response:
    def __init__(self, data, stuck: threading.Event | None = None):
        self.data, self.stuck = data, stuck
        self.headers = {"Content-Length": str(len(data))}
        self.reading = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read1(self, n):
        self.reading.set()
        if self.stuck is not None:
            self.stuck.wait(10)             # a read the network holds up
        chunk, self.data = self.data[:n], self.data[n:]
        return chunk


@pytest.fixture
def berta(monkeypatch, fake_piper):
    """Piper and two voices are in; Berta is to be fetched, from a stand-in server."""
    v = piper.VOICES["hu_HU-berta-medium"]
    monkeypatch.setitem(piper.VOICES, v.name, piper.Voice(
        v.name, v.label, v.gender, hashlib.sha256(MODEL).hexdigest(),
        hashlib.sha256(SETTINGS).hexdigest()))
    responses = []

    def opened(request, timeout):
        assert request.full_url.startswith("https://") and timeout == piper.DOWNLOAD_TIMEOUT
        r = Response(SETTINGS if request.full_url.endswith(".json") else MODEL,
                     getattr(opened, "stuck", None))
        responses.append(r)
        return r

    monkeypatch.setattr(piper.netpolicy._opener, "open", opened)
    opened.responses = responses
    return opened


def _worker_done():
    return not any(t.name == "dateacher-piper" and t.is_alive() for t in threading.enumerate())


def _part_files():
    return [p for p in piper.home().rglob("*.part")]


def test_a_download_shows_how_far_it_is_and_says_when_it_is_done(qapp, qtbot, berta):
    setup = SpeechSetup()
    window = SpeechProgress(setup)
    window.show()
    seen, percents = [], []
    setup.progress.connect(seen.append)
    setup.percent.connect(percents.append)
    with qtbot.waitSignal(setup.finished, timeout=5000) as ended:
        setup.start(["hu_HU-berta-medium"])
    assert ended.args == [True, "Ready: Anna, Berta, Imre"]
    assert any(t.startswith("Downloading voice Berta") for t in seen) and 100 in percents
    assert not setup.running and piper.voice_file("hu_HU-berta-medium").exists()
    assert window.text.text() == "Hungarian speech is ready."
    assert not window.bar.isVisible() and not window.cancel_button.isVisible()


def test_cancel_gives_control_back_at_once_and_nothing_is_left(qapp, qtbot, berta):
    berta.stuck = threading.Event()
    setup = SpeechSetup()
    window = SpeechProgress(setup)
    window.show()
    ends = []
    setup.finished.connect(lambda ok, text: ends.append((ok, text)))
    setup.start(["hu_HU-berta-medium"])
    qtbot.waitUntil(lambda: bool(berta.responses) and berta.responses[0].reading.is_set(),
                    timeout=5000)
    started = time.monotonic()
    window.cancel_button.click()                # the worker is stuck in a read
    assert time.monotonic() - started < 0.5
    assert ends == [(False, "Download cancelled.")] and not setup.running
    assert window.text.text() == "Download cancelled."
    assert not window.bar.isVisible() and not window.cancel_button.isVisible()
    berta.stuck.set()                           # the read comes back, late
    qtbot.waitUntil(_worker_done, timeout=5000)
    qapp.processEvents()
    assert ends == [(False, "Download cancelled.")]          # its own end isn't used
    assert not _part_files() and not piper.voice_file("hu_HU-berta-medium").exists()


def test_a_new_download_after_a_cancel_is_not_confused_with_the_old_one(qapp, qtbot, berta):
    berta.stuck = threading.Event()
    setup = SpeechSetup()
    setup.start(["hu_HU-berta-medium"])
    qtbot.waitUntil(lambda: bool(berta.responses) and berta.responses[0].reading.is_set(),
                    timeout=5000)
    setup.cancel()
    berta.stuck.set()
    with qtbot.waitSignal(setup.finished, timeout=5000) as ended:
        setup.start(["hu_HU-berta-medium"])
    assert ended.args[0] is True


def test_an_unknown_voice_ends_with_a_message(qapp, qtbot, fake_piper):
    setup = SpeechSetup()
    with qtbot.waitSignal(setup.finished, timeout=5000) as ended:
        setup.start(["hu_HU-nobody-medium"])
    ok, text = ended.args
    assert not ok and "no such Piper voice: hu_HU-nobody-medium" in text
    assert not setup.running


def test_what_a_download_that_died_left_is_swept(tmp_path):
    voices = piper.home() / "voices"
    voices.mkdir(parents=True)
    old_part = piper.home() / ".piper_linux_x86_64.tar.gz.k2j3.part"
    old_voice = voices / ".hu_HU-imre-medium.onnx.x8f.part"
    old_unpack = piper.home() / ".piper-a1b2"
    fresh = voices / ".hu_HU-anna-medium.onnx.q1w.part"
    for p in (old_part, old_voice, fresh):
        p.write_bytes(b"half a file")
    (old_unpack / "piper").mkdir(parents=True)
    now = time.time()
    for p in (old_part, old_voice, old_unpack):
        os.utime(p, (now - 3600, now - 3600))
    piper.sweep(now)
    assert not old_part.exists() and not old_voice.exists() and not old_unpack.exists()
    assert fresh.exists()                       # perhaps still being written


def test_settings_turns_its_download_button_into_cancel(qapp, monkeypatch):
    setup = SpeechSetup()

    def start(voices):
        setup.running = True
        setup.progress.emit("Downloading voice Imre: 3%")

    monkeypatch.setattr(setup, "start", start)
    d = SettingsDialog(config.Config(), speech=setup)
    assert d.download.text() == "Download Piper and the voices"
    d.download.click()
    assert d.download.text() == "Cancel the download"
    assert d.speech_state.text() == "Downloading voice Imre: 3%"
    d.download.click()
    assert not setup.running and setup.cancelled
    assert d.download.text() == "Download Piper and the voices"
    assert d.speech_state.text() == "Download cancelled."


def test_windows_piper_archive(tmp_path, monkeypatch):
    import zipfile
    binary = tmp_path / "engine" / "piper" / "piper.exe"
    monkeypatch.setattr(piper, "binary", lambda: binary)
    monkeypatch.setattr(piper, "PIPER_URL", "https://example.test/piper_windows_amd64.zip")

    def download(url, target, digest, progress, label, stop):
        if url == piper.PIPER_URL:
            with zipfile.ZipFile(target, "w") as archive:
                archive.writestr("piper/piper.exe", b"stand-in")
                archive.writestr("piper/espeak-ng-data/test", b"data")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"voice")

    monkeypatch.setattr(piper, "_download", download)
    piper.install(["hu_HU-anna-medium"])
    assert piper.ready()
    assert (binary.parent / "espeak-ng-data/test").read_bytes() == b"data"
    assert not list(binary.parent.parent.glob("*.zip"))


def test_piper_runtime_path_is_private(monkeypatch):
    from types import SimpleNamespace

    import PySide6

    old = os.environ.get("PATH")
    monkeypatch.setattr(piper, "os", SimpleNamespace(name="nt", pathsep=";", environ=os.environ))
    child = piper._environment()
    assert str(piper.Path(PySide6.__file__).parent) in child["PATH"].split(";")
    assert old == os.environ.get("PATH")
