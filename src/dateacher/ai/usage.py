# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A running tally of the AI calls made and the tokens they used, per model, as the
providers report them (Settings › AI shows it). Kept in ai-usage.json in the data
folder, and written by the worker thread that made the call, never the GUI's: the
GUI only reads what is in memory.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path

from .. import db, locking, paths

log = logging.getLogger(__name__)


def _default_path() -> Path:
    return paths.data_dir() / "ai-usage.json"


class Tally:
    def __init__(self, path: Callable[[], Path] = _default_path):
        self.path = path
        self.lock = threading.Lock()
        self.loaded_from: Path | None = None
        self.models: dict[str, dict] = {}
        self.since = ""

    def _read(self, path: Path) -> tuple[str, dict[str, dict]]:
        """What the file at `path` holds (disk I/O: never with the lock held)."""
        try:
            data = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return "", {}
        except (OSError, ValueError) as exc:
            log.info("AI usage: can't read %s (%s); counting afresh", path, exc)
            return "", {}
        if not (isinstance(data, dict) and isinstance(data.get("models"), dict)):
            return "", {}
        models = {str(m): {k: int(v) for k, v in row.items()
                           if isinstance(v, int) and not isinstance(v, bool)}
                  for m, row in data["models"].items() if isinstance(row, dict)}
        return str(data.get("since") or ""), models

    def load(self) -> None:
        """Read what was counted before, once per path (worker threads: it is disk I/O).
        The lock is held only to take it in, so snapshot() never waits on the disk."""
        path = self.path()
        with self.lock:
            if self.loaded_from == path:
                return
        since, models = self._read(path)
        with self.lock:
            if self.loaded_from != path:
                self.loaded_from, self.since, self.models = path, since, models

    def record(self, model: str, tokens_in: int | None, tokens_out: int | None,
               timed_out: bool = False) -> None:
        """One call to `model`. A timed-out call is counted too: it may be billed."""
        path = self.path()
        try:
            paths.ensure_dir(path.parent)
            with path.with_suffix(".lock").open("a") as guard:
                locking.acquire(guard.fileno(), exclusive=True, wait=True)
                since, models = self._read(path)
                since = since or db.iso(db.now())[:10]
                row = models.setdefault(model, {})
                row["calls"] = row.get("calls", 0) + 1
                row["input"] = row.get("input", 0) + _count(tokens_in)
                row["output"] = row.get("output", 0) + _count(tokens_out)
                if timed_out:
                    row["timed_out"] = row.get("timed_out", 0) + 1
                data = json.dumps({"since": since, "models": models}, indent=1)
                paths.atomic_write(path, data.encode("utf-8"))
                with self.lock:
                    self.loaded_from, self.since, self.models = path, since, models
        except OSError as exc:
            log.info("AI usage: can't save %s (%s)", path, exc)

    def snapshot(self) -> tuple[str, dict[str, dict]]:
        """(the date counting began, {model: {calls, input, output, timed_out}}), from
        memory: never waits on the disk."""
        with self.lock:
            return self.since, {m: dict(row) for m, row in self.models.items()}


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


TALLY = Tally()


def record(model: str, tokens_in: int | None, tokens_out: int | None,
           timed_out: bool = False) -> None:
    TALLY.record(model, tokens_in, tokens_out, timed_out)


def summary(tally: Tally = TALLY) -> str:
    """The tally in a few lines of plain text, busiest model first; "" before any call."""
    since, models = tally.snapshot()
    if not models:
        return ""
    lines = []
    for model, row in sorted(models.items(), key=lambda kv: -kv[1].get("calls", 0)):
        calls = row.get("calls", 0)
        line = (f"{model}: {calls} call{'s' if calls != 1 else ''}, "
                f"{row.get('input', 0):,} tokens in, {row.get('output', 0):,} out")
        if row.get("timed_out"):
            line += f" ({row['timed_out']} timed out)"
        lines.append(line)
    return (f"Since {since}:\n" if since else "") + "\n".join(lines)
