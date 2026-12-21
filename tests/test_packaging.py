# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the AppImage is built from agrees with itself: the version in both places, and
packaging/appimage/requirements.txt (what pip installs, by hash) with uv.lock (what the
tests run against)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

import dateacher

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "packaging" / "appimage" / "requirements.txt"


def test_the_package_and_pyproject_name_the_same_version():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    assert dateacher.__version__ == pyproject["project"]["version"]


def test_launch_name_matches_distribution_cli_and_desktop_entry():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["name"] == dateacher.APP_NAME == "DAHungarianTutor"
    assert project["scripts"]["dahungariantutor"] == project["scripts"]["dateacher"]
    desktop = (ROOT / "dateacher.desktop").read_text().splitlines()
    assert f"Name={dateacher.APP_NAME}" in desktop and "Exec=dahungariantutor" in desktop
    assert f"StartupWMClass={dateacher.APP_NAME}" in desktop


def test_version_says_which_dateacher_this_is(capsys):
    from dateacher.__main__ import main
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0
    # In a checkout there is no commit.txt; the AppImage's build writes one.
    assert capsys.readouterr().out.startswith(f"DAHungarianTutor {dateacher.__version__}")


def requirements() -> dict[str, tuple[str, set[str]]]:
    """name -> (version, sha256 hashes) as requirements.txt pins them."""
    text = REQUIREMENTS.read_text("utf-8").replace("\\\n", " ")
    pinned = {}
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        name, version = re.match(r"([A-Za-z0-9._-]+)==(\S+)", line).groups()
        pinned[name.lower()] = (version, set(re.findall(r"--hash=sha256:([0-9a-f]{64})", line)))
    return pinned


def lock() -> dict[str, dict]:
    return {p["name"]: p for p in tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]}


def runtime_closure(packages: dict[str, dict]) -> set[str]:
    """Every package the app needs to run: its dependencies, theirs, and so on (the
    dev and tools groups are not in the AppImage)."""
    todo, seen = ["dahungariantutor"], set()
    while todo:
        package = packages[todo.pop()]
        deps = list(package.get("dependencies", []))
        for dep in list(deps):
            for extra in dep.get("extra", []):
                deps += packages[dep["name"]].get("optional-dependencies", {}).get(extra, [])
        for dep in deps:
            if dep["name"] not in seen:
                seen.add(dep["name"])
                todo.append(dep["name"])
    return seen


def test_requirements_pin_exactly_the_locked_files():
    pinned, packages = requirements(), lock()
    assert set(pinned) == runtime_closure(packages)
    for name, (version, hashes) in pinned.items():
        locked = packages[name]
        files = [locked.get("sdist", {}), *locked.get("wheels", [])]
        assert version == locked["version"], name
        assert hashes == {f["hash"].removeprefix("sha256:") for f in files if f}, name


@pytest.mark.skipif(not shutil.which("uv"), reason="needs uv")
def test_requirements_are_what_lock_sh_writes():
    """lock.sh's export, line for line, after its comment header (offline: --frozen
    reads only uv.lock)."""
    export = subprocess.run(
        ["uv", "export", "--frozen", "--offline", "--no-dev", "--no-emit-project",
         "--no-header", "--format", "requirements-txt", "--project", str(ROOT)],
        capture_output=True, text=True, timeout=60, check=True,
        env={**{k: v for k, v in os.environ.items() if not k.startswith("UV_")},
             "UV_NO_CONFIG": "1"}).stdout
    lines = REQUIREMENTS.read_text("utf-8").splitlines(keepends=True)
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    assert "".join(lines) == export


def test_the_build_requirements_meet_the_build_systems_floor():
    """build-requirements.txt pins what builds the AppImage's own package; pyproject's
    build-system says the least it may be (a release with a known advisory fixed)."""
    from packaging.requirements import Requirement
    floors = {Requirement(r).name: Requirement(r).specifier for r in tomllib.loads(
        (ROOT / "pyproject.toml").read_text("utf-8"))["build-system"]["requires"]}
    pinned = dict(re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)", (
        REQUIREMENTS.parent / "build-requirements.txt").read_text("utf-8"), re.M))
    assert set(pinned) == set(floors) == {"setuptools"}
    for name, version in pinned.items():
        assert floors[name].contains(version), (name, version, floors[name])
    assert not floors["setuptools"].contains("84.0.0")       # GHSA-xmj3-9gf7-h52w


def test_the_lock_meets_every_floor_pyproject_sets():
    """A floor (>=) in pyproject is an advisory fixed in that release: what ships (the lock,
    and requirements.txt from it) is never below it."""
    from packaging.requirements import Requirement
    deps = [Requirement(r) for r in tomllib.loads(
        (ROOT / "pyproject.toml").read_text("utf-8"))["project"]["dependencies"]]
    floors = {d.name: d.specifier for d in deps if any(s.operator == ">=" for s in d.specifier)}
    assert {"httpx2", "httpcore2"} <= set(floors)
    packages, pinned = lock(), requirements()
    for name, specifier in floors.items():
        assert specifier.contains(packages[name]["version"]), (name, specifier)
        assert specifier.contains(pinned[name][0]), (name, specifier)
    assert not floors["httpx2"].contains("2.16.2")       # GHSA-9333-m6rv-gmq9 and two more
