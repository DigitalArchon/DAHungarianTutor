# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Refuse a build with telemetry code in it.

  python no_telemetry_check.py SITE_PACKAGES

Exits 1, naming them, if any distribution installed in SITE_PACKAGES, or any module
folder in it, is one telemetry-packages.txt lists; 0 otherwise. The standard library
only: it runs with the AppImage's own Python, isolated, before the trimming.
"""
from __future__ import annotations

import fnmatch
import re
import sys
from importlib.metadata import distributions
from pathlib import Path

LIST = Path(__file__).resolve().parent / "telemetry-packages.txt"


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def denied(path: Path = LIST) -> list[tuple[str, str]]:
    """(distribution glob, module folder or "") for each line of the list."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split("#", 1)[0].split()
        if fields:
            out.append((normalise(fields[0]), fields[1] if len(fields) > 1 else ""))
    return out


def is_denied(name: str, rules: list[tuple[str, str]] | None = None) -> bool:
    """Whether the distribution `name` is one the list names."""
    return any(fnmatch.fnmatchcase(normalise(name), glob) for glob, _ in rules or denied())


def found(site: Path) -> list[str]:
    """What of the list is installed in `site`."""
    rules = denied()
    out = sorted({f"{d.metadata['Name']} {d.version}" for d in distributions(path=[str(site)])
                  if is_denied(d.metadata["Name"] or "", rules)})
    for _, module in rules:
        if module and ((site / module).is_dir() or (site / f"{module}.py").is_file()):
            out.append(f"{module} (a module folder)")
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not Path(argv[1]).is_dir():
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    bad = found(Path(argv[1]))
    if bad:
        print("telemetry code is installed, and the build stops: " + ", ".join(bad),
              file=sys.stderr)
        return 1
    print("  no telemetry packages")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
