# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate the Windows build recipe offline."""
import re
import runpy
import sys
from pathlib import Path


def test_windows_payload(monkeypatch):
    root = Path(__file__).parents[1]
    monkeypatch.setattr(sys, "path", sys.path.copy())
    build = runpy.run_path(str(root / "packaging/windows/build.py"))
    files = dict(build["archives"]())
    for url, digest in files.items():
        assert url.startswith("https://")
        assert re.fullmatch(r"[a-f0-9]{64}", digest)
    names = {url.rsplit("/", 1)[1] for url in files}
    for package in ("pywin32_ctypes", "pyside6_essentials", "pyside6_addons", "fsrs", "zstandard"):
        assert any(n.startswith(package + "-") for n in names)
    assert not any("linux" in n or "secretstorage" in n for n in names)
    keep = build["keep"]
    for path in ("PySide6/Qt6Multimedia.dll", "PySide6/plugins/platforms/qwindows.dll",
                 "PySide6/QtNetwork.pyd", "PySide6/plugins/multimedia/ffmpegmediaplugin.dll",
                 "PySide6/plugins/imageformats/qsvg.dll", "PySide6/avcodec-61.dll"):
        assert keep(path)
    assert not keep("PySide6/Qt6WebEngineCore.dll")
