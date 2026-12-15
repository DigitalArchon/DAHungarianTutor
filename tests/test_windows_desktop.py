# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows desktop behaviour, with no change to the tester's session."""
import os

import pytest

from dateacher.desktop import probe, windows


@pytest.mark.parametrize("state,idle,covered,choice", [
    (1, 0, False, "wait"), (2, 0, False, "wait"), (3, 0, False, "wait"),
    (4, 0, False, "queue"), (4, 0, True, "wait"), (5, 0, False, "show"),
    (6, 0, False, "queue"), (5, 0, True, "wait"), (5, 900_000, False, "wait"),
])
def test_what_a_windows_state_means_for_a_lesson(state, idle, covered, choice):
    assert probe.decide(windows.activity(state, idle, covered), 5) == choice


def test_shortcuts():
    assert windows.shortcut("Ctrl+Alt+H") == (3, ord("H"))
    assert windows.shortcut("Win + F9") == (8, 0x78)
    for wrong in ("F12", "H", "Ctrl+Ctrl+H", "Ctrl+", "unknown+X"):
        with pytest.raises(ValueError):
            windows.shortcut(wrong)


def test_windows_settings_explain_the_tray_icon(qtbot, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLabel

    from dateacher import config
    from dateacher.gui import settings_dialog

    monkeypatch.setattr(settings_dialog, "os", SimpleNamespace(name="nt"))
    dialog = settings_dialog.SettingsDialog(config.Config())
    qtbot.addWidget(dialog)
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("tutor icon" in text and "lesson now" in text for text in labels)
    assert all("lesson notification" not in text for text in labels)


@pytest.mark.skipif(os.name != "nt", reason="Windows startup")
def test_login_follows_the_last_version_opened_only_when_enabled(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from dateacher.desktop import entries
    folder = tmp_path / "Ágnes Tutor"
    runtime = SimpleNamespace(executable=str(folder / "v1" / "python.exe"))
    monkeypatch.setattr(windows, "sys", runtime)
    entries.refresh_autostart()
    assert not entries.autostart_enabled()
    entries.set_autostart(True)
    assert windows.login_entry() == f'"{folder / "v1" / "pythonw.exe"}" -I -m dateacher'
    runtime.executable = str(folder / "v2" / "pythonw.exe")
    entries.refresh_autostart()
    assert windows.login_entry() == f'"{runtime.executable}" -I -m dateacher'
    entries.set_autostart(False)
    assert not entries.autostart_enabled()


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop")
def test_windows_probe_and_hotkey_filter(qapp):
    assert isinstance(windows.probe(), probe.Activity)
    listener = windows.hotkey_filter(lambda: None)
    try:
        assert listener.bind("") == "off"
    finally:
        listener.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows dictionary")
def test_windows_dictionary_paths(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from dateacher.grammar import morph
    monkeypatch.setattr(morph, "sys", SimpleNamespace(executable=str(tmp_path / "python.exe")))
    monkeypatch.delenv("DATEACHER_HUNSPELL_LIB", raising=False)
    monkeypatch.delenv("DATEACHER_HUNSPELL_DICT", raising=False)
    folder = tmp_path / "hunspell"
    folder.mkdir()
    dll = folder / "libhunspell-1.7-0.dll"
    dll.touch()
    for name in ("hu_HU.dic", "hu_HU.aff"):
        (folder / name).touch()
    assert morph.find_library() == str(dll)
    assert morph.find_dictionary() == folder / "hu_HU"


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcut delivery")
def test_windows_shortcut_message_types(qapp):
    import ctypes
    from ctypes import wintypes

    calls = []
    listener = windows.hotkey_filter(lambda: calls.append(True))
    try:
        # Exercise the filter without taking a real shortcut on the test desktop.
        message = wintypes.MSG()
        message.message = 0x312
        message.wParam = listener.identifier
        listener.registered = True
        for kind in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            assert listener.nativeEventFilter(kind, ctypes.addressof(message))[0]
        assert len(calls) == 2
    finally:
        listener.registered = False
        listener.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows C runtime")
def test_dictionary_reads_accented_paths_and_restores_the_thread_locale(tmp_path):
    import ctypes
    import locale

    from dateacher.grammar import morph

    runtime = ctypes.CDLL("ucrtbase")
    runtime.setlocale.restype = ctypes.c_char_p
    runtime.fopen.restype = ctypes.c_void_p
    runtime.fclose.argtypes = [ctypes.c_void_p]
    before = runtime.setlocale(locale.LC_CTYPE, None)
    path = tmp_path / "ősz ű α.dic"
    path.touch()
    with morph._dictionary_encoding():
        stream = runtime.fopen(str(path).encode(), b"rb")
        assert stream
        runtime.fclose(stream)
    assert runtime.setlocale(locale.LC_CTYPE, None) == before
