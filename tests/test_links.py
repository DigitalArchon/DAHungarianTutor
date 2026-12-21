# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Links the app opens for the learner go to their own browser with their own environment,
not the one the app sealed for itself: their OTEL_ settings for their own tools stay theirs,
and what the AppImage set for the app alone stays out."""
from __future__ import annotations

import json
import os
import stat
import sys
import time

import pytest

from dateacher import no_telemetry
from dateacher.gui import links

pytestmark = pytest.mark.skipif(os.name != "posix" or sys.platform == "darwin",
                                reason="xdg-open is Linux's opener")

MOUNT = "/tmp/.mount_DAHungTest"


def _learners(**more) -> dict[str, str]:
    """The environment as it was before the seal, as the AppImage left it."""
    return {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/home/x"),
            "OTEL_EXPORTER_OTLP_ENDPOINT": "https://collector.example:4318",
            "OTEL_SERVICE_NAME": "their-own-tools", "LANG": "hu_HU.UTF-8",
            "APPIMAGE": "/home/x/DAHungarianTutor.AppImage", "APPDIR": MOUNT, "ARGV0": "x",
            "OWD": "/home/x", "LD_LIBRARY_PATH": f"{MOUNT}/usr/lib/x11:/opt/their/lib",
            "DATEACHER_HUNSPELL_LIB": f"{MOUNT}/usr/lib/hunspell/libhunspell-1.7.so.0",
            "DATEACHER_HUNSPELL_DICT": f"{MOUNT}/usr/share/hunspell/hu_HU", **more}


def test_the_learners_environment_keeps_their_settings_and_drops_the_appimages(monkeypatch):
    monkeypatch.setattr(no_telemetry, "_BEFORE", _learners())
    env = links.user_environment()
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://collector.example:4318"
    assert env["OTEL_SERVICE_NAME"] == "their-own-tools" and env["LANG"] == "hu_HU.UTF-8"
    assert env["LD_LIBRARY_PATH"] == "/opt/their/lib"
    for gone in (*links.APPIMAGE_VARS, *links.APPRUN_VARS):
        assert gone not in env
    assert "DO_NOT_TRACK" not in env                    # the app's off switches are its own


def test_only_the_appimages_libraries_go_from_the_library_path(monkeypatch):
    monkeypatch.setattr(no_telemetry, "_BEFORE", _learners(LD_LIBRARY_PATH=f"{MOUNT}/usr/lib/x11"))
    assert "LD_LIBRARY_PATH" not in links.user_environment()
    monkeypatch.setattr(no_telemetry, "_BEFORE", {"PATH": "/usr/bin",
                                                  "LD_LIBRARY_PATH": "/opt/a:/opt/b"})
    assert links.user_environment()["LD_LIBRARY_PATH"] == "/opt/a:/opt/b"


def _fake_opener(folder, monkeypatch):
    """An xdg-open that writes down its arguments and environment, first on the PATH."""
    seen = folder / "seen.json"
    opener = folder / "xdg-open"
    opener.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                      f"open({str(seen)!r} + '.part', 'w').write(json.dumps("
                      "[sys.argv[1:], dict(os.environ)]))\n"
                      f"os.replace({str(seen)!r} + '.part', {str(seen)!r})\n")
    opener.chmod(opener.stat().st_mode | stat.S_IXUSR)
    path = f"{folder}{os.pathsep}{os.environ['PATH']}"
    monkeypatch.setenv("PATH", path)
    return seen, path


def test_a_link_opens_with_the_learners_environment(tmp_path, monkeypatch):
    seen, path = _fake_opener(tmp_path, monkeypatch)
    monkeypatch.setattr(no_telemetry, "_BEFORE", _learners(PATH=path))
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")   # not the learner's
    assert links.open_link("https://mnyi.eu/en")
    deadline = time.monotonic() + 15
    while not seen.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    args, env = json.loads(seen.read_text())
    assert args == ["https://mnyi.eu/en"]
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://collector.example:4318"
    assert env["OTEL_SERVICE_NAME"] == "their-own-tools"
    assert "APPDIR" not in env and "DATEACHER_HUNSPELL_LIB" not in env
    assert env["LD_LIBRARY_PATH"] == "/opt/their/lib"


@pytest.mark.parametrize("url", ["http://example.com/", "file:///etc/passwd",
                                 "javascript:alert(1)"])
def test_a_link_to_an_address_netpolicy_refuses_isnt_opened(url, monkeypatch):
    def started(*_args):
        raise AssertionError("an opener was started")
    monkeypatch.setattr(links.QProcess, "startDetached", started)
    monkeypatch.setattr(links.QDesktopServices, "openUrl", started)
    assert links.open_link(url) is False


def test_the_add_ons_links_open_through_it(qapp, conn, monkeypatch):
    from dateacher import addons
    from dateacher.gui.addons_panel import AddonImport, AddonsPanel
    opened = []
    monkeypatch.setattr(links, "open_link", opened.append)
    panel = AddonsPanel(conn, AddonImport())
    labels = [w for w in panel.findChildren(type(panel.others)) if 'href="' in w.text()]
    linked = [a for a in addons.offered() if a.url]
    assert labels and len(labels) == len(linked)
    for label in labels:
        assert not label.openExternalLinks()
    labels[0].linkActivated.emit(linked[0].url)
    assert opened == [linked[0].url]
