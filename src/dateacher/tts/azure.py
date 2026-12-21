# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Azure neural voices (optional, design doc §7.3): hu-HU Noémi and Tamás.

The key is in the keyring under "azure" (Settings › Audio), the region in
config.toml. Requests go over https with a time limit, from worker threads.
"""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

from .. import netpolicy, paths
from ..ai import keys
from .piper import TTSError

VOICES = {"hu-HU-NoemiNeural": "female", "hu-HU-TamasNeural": "male"}
TIMEOUT = 15.0


def endpoint(region: str) -> str:
    region = "".join(c for c in region.lower() if c.isalnum())
    if not region:
        raise TTSError("no Azure region set")
    return netpolicy.check_url(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1")


def ssml(text: str, voice: str) -> bytes:
    return (f"<speak version='1.0' xml:lang='hu-HU'><voice name='{voice}'>"
            f"{escape(text)}</voice></speak>").encode()


def render(text: str, voice: str, region: str, target: Path) -> Path:
    key = keys.get("azure")
    if not key:
        raise TTSError("no Azure key (Settings › Audio)")
    problem = netpolicy.key_problem(key, "Azure", "Settings › Audio")
    if problem:
        raise TTSError(problem)
    request = urllib.request.Request(endpoint(region), data=ssml(text, voice), headers={
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
        "User-Agent": netpolicy.USER_AGENT,
    })
    deadline = time.monotonic() + TIMEOUT
    try:
        with netpolicy.urlopen(request, timeout=TIMEOUT) as response:
            data = netpolicy.read_all(response, deadline, 20 << 20)
    except urllib.error.HTTPError as exc:
        raise TTSError(f"Azure: HTTP {exc.code}") from exc
    except netpolicy.InsecureURL as exc:            # a redirect, refused
        raise TTSError(str(exc)) from exc
    except http.client.IncompleteRead as exc:
        raise TTSError("Azure's audio was cut off") from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise TTSError(f"can't reach Azure: {exc}") from exc
    if not data.startswith(b"RIFF"):
        raise TTSError("Azure didn't send audio")
    paths.atomic_write(target, data, mode=0o600)
    return target
