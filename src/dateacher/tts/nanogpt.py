# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""NanoGPT's speech (optional): Microsoft's MAI-Voice Hungarian voices, through the
NanoGPT key already used for the AI (Settings › AI). MAI-Voice 2.1 Flash costs about
$0.026 per 1000 characters (roughly a tenth of a cent a sentence); MAI-Voice 2.1
sounds a little fuller for $0.037. Each sentence is spoken once and kept, like
Piper's.

Requests go over https with a time limit, from worker threads.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from .. import netpolicy, paths
from ..ai import keys
from ..ai.client import PROVIDERS
from .piper import TTSError

MODEL = "microsoft/mai-voice-2.1-flash"
FULLER = "microsoft/mai-voice-2.1"
VOICES = {                                   # name: (label, gender)
    "hu-HU-Lilla:MAI-Voice-2.1-Flash": ("Lilla", "female"),
    "hu-HU-Reka:MAI-Voice-2.1-Flash": ("Réka", "female"),
    "hu-HU-Bence:MAI-Voice-2.1-Flash": ("Bence", "male"),
    "hu-HU-Levente:MAI-Voice-2.1-Flash": ("Levente", "male"),
    "hu-HU-Reka:MAI-Voice-2.1": ("Réka, fuller (2.1)", "female"),
    "hu-HU-Levente:MAI-Voice-2.1": ("Levente, fuller (2.1)", "male"),
}


def model_for(voice: str) -> str:
    """The model a voice belongs to: its name ends with it."""
    return FULLER if voice.endswith(":MAI-Voice-2.1") else MODEL
TIMEOUT = 30.0


def render(text: str, voice: str, target: Path, timeout: float = TIMEOUT) -> Path:
    """Speak `text` into a WAV file. (MAI-Voice has no speed setting: to hear it
    slower, play it slower.) Never unlocks the keyring: speech is made in the
    background too."""
    key = keys.get("nanogpt")
    if not key:
        raise TTSError("no NanoGPT key (Settings › AI)")
    problem = netpolicy.key_problem(key, "NanoGPT")
    if problem:
        raise TTSError(problem)
    body = {"model": model_for(voice), "input": text, "voice": voice,
            "response_format": "wav"}
    url = netpolicy.check_url(PROVIDERS["nanogpt"].base_url.rstrip("/") + "/audio/speech")
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {key}",
                                              "Content-Type": "application/json",
                                              "User-Agent": netpolicy.USER_AGENT})
    deadline = time.monotonic() + timeout
    try:
        with netpolicy.urlopen(request, timeout=timeout) as response:
            data = netpolicy.read_all(response, deadline, 20 << 20)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(netpolicy.error_body(exc, deadline, 4096))["error"]["message"]
            why = str(detail).replace(key, "[redacted]")[:200]
        except (ValueError, KeyError, TypeError, OSError, RecursionError,
                http.client.HTTPException):
            why = ""
        raise TTSError(f"NanoGPT speech: HTTP {exc.code} {why}".strip()) from None
    except netpolicy.InsecureURL as exc:            # a redirect, refused
        raise TTSError(str(exc)) from exc
    except http.client.IncompleteRead as exc:
        raise TTSError("NanoGPT's audio was cut off") from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise TTSError(f"can't reach NanoGPT: {exc}") from exc
    if not data.startswith(b"RIFF"):
        raise TTSError("NanoGPT didn't send audio")
    paths.atomic_write(target, data, mode=0o600)
    return target
