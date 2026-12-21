# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the build tools share: their cache, a cap on AI calls in a run, and downloads
that stay on https.

The cache (--cache, else $DATEACHER_BUILD_CACHE, else ~/.cache/dateacher-build) holds
each tool's downloads, checked by sha256, and every decision an AI model made for it, so
that building again asks no model and gives the same file. The shipped data was built
with its author's cache: with an empty one, a tool downloads what it needs and asks the
models again, and they may decide otherwise.
"""

from __future__ import annotations

import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

CACHE_HELP = ("the build cache: downloads and the AI's decisions, kept between runs "
              "(default $DATEACHER_BUILD_CACHE, else ~/.cache/dateacher-build)")
MAX_CALLS_HELP = ("stop after this many AI calls in this run (each one costs money); "
                  "what was done is kept, and running again goes on from there")


def default_cache() -> Path:
    value = os.environ.get("DATEACHER_BUILD_CACHE", "")
    return Path(value).expanduser() if value else Path.home() / ".cache" / "dateacher-build"


def relocate(namespace: dict, old: Path, new: Path) -> None:
    """Point every path in a tool's module that is under the cache `old` at the same place
    under `new` (the tools name their cached files once, at the top)."""
    for name, value in list(namespace.items()):
        if isinstance(value, Path) and value.is_relative_to(old):
            namespace[name] = new / value.relative_to(old)
    print(f"Build cache: {new}", flush=True)


def need(path: Path, how: str) -> Path:
    """`path`, or a stop that says how to get it."""
    if not path.exists():
        raise SystemExit(f"{path} isn't there: {how}")
    return path


class CallLimit(SystemExit):
    pass


class _Budget:
    def __init__(self) -> None:
        self.limit: int | None = None
        self.made = 0
        self._lock = threading.Lock()

    def take(self) -> None:
        with self._lock:
            if self.limit is not None and self.made >= self.limit:
                raise CallLimit(f"Stopped at the limit of {self.limit} AI calls for this run "
                                "(--max-calls): what was done is kept; run again to go on.")
            self.made += 1


budget = _Budget()


def complete_json(*args, **kwargs):
    """dateacher.ai.client.complete_json, counted against --max-calls."""
    from dateacher.ai.client import complete_json as call
    budget.take()
    return call(*args, **kwargs)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """A redirect is followed only to another https address: urllib would follow one to
    plain http as readily."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise urllib.error.URLError(f"refusing a redirect away from https: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_HttpsOnly)
# A request that names no User-Agent of its own gets this one, not urllib's, which
# names the version of Python.
_opener.addheaders = [("User-agent", "DAHungarianTutor-build-tools")]


def https_open(request: str | urllib.request.Request, timeout: float):
    """urllib's urlopen for an https address, staying on https through any redirect."""
    url = request if isinstance(request, str) else request.full_url
    if not url.lower().startswith("https://"):
        raise ValueError(f"not https: {url}")
    return _opener.open(request, timeout=timeout)
