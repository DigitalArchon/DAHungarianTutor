# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Refuse a build with telemetry code in it.

  python no_telemetry_check.py SITE_PACKAGES

Exits 1, naming them, if any distribution installed in SITE_PACKAGES is one that exists to
send telemetry, or any of its modules is there under another distribution's name; 0
otherwise. Both lists are the app's own no_telemetry module's (DENIED_DISTRIBUTIONS through
denied(), and TELEMETRY_MODULES), read from the copy installed in SITE_PACKAGES: what ships
is checked by what ships. The standard library only: it runs with the AppImage's own Python,
isolated, before the trimming.
"""
from __future__ import annotations

import importlib.util
import sys
from importlib.metadata import distributions
from pathlib import Path

MODULE = Path("dateacher") / "no_telemetry.py"


def load(path: Path):
    """The no_telemetry module at `path`, by itself (its package, which seals, isn't run)."""
    spec = importlib.util.spec_from_file_location("no_telemetry_checked", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def found(site: Path, module_path: Path | None = None) -> list[str]:
    """What of the module's lists is installed in `site`."""
    rules = load(module_path or site / MODULE)
    names = {d.metadata["Name"]: d.version for d in distributions(path=[str(site)])
             if d.metadata["Name"]}
    out = [f"{name} {names[name]}" for name in rules.denied(names)]
    for dotted in rules.TELEMETRY_MODULES:
        where = site.joinpath(*dotted.split("."))
        if where.is_dir() or where.with_suffix(".py").is_file():
            out.append(f"{dotted} (a module)")
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not (Path(argv[1]) / MODULE).is_file():
        print(__doc__.strip().splitlines()[2] + "\n(the app installed in it, with "
              f"{MODULE})", file=sys.stderr)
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
