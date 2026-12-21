# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Speech to text, through an OpenAI-compatible /audio/transcriptions endpoint
(NanoGPT: Whisper and others). The conversation window sends the learner's
recording here; nothing else does. A model is named as elsewhere, provider:model,
for example "nanogpt:Whisper-Large-V3". Worker threads only; every call has a time
limit.

A transcriber is built to find the words the speaker meant, so it quietly corrects
pronunciation: what comes back says what you said, not how you said it.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
import uuid

from .. import netpolicy
from . import usage
from .client import MAX_ERROR, PROVIDERS, AIError, AITimeout, AIUnreachable, ModelRef, key_for

TIMEOUT = 30.0


def _multipart(fields: dict[str, str], wav: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                     f"{value}\r\n".encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 f'filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
                 + wav + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def transcribe(ref: ModelRef | str, wav: bytes, language: str = "", prompt: str = "",
               timeout: float = TIMEOUT, unlock: bool = True) -> str:
    """The words in `wav`. `language` ("hu", "en") tells the model what it will hear;
    `prompt` (the conversation so far) helps it with names and context. Something the
    user did, so a locked keyring may ask for its password (`unlock`)."""
    ref = ModelRef.parse(ref) if isinstance(ref, str) else ref
    provider = PROVIDERS[ref.provider]
    if provider.kind != "openai":
        raise AIError(f"{provider.label} doesn't transcribe speech: choose a NanoGPT model "
                      "(Settings › AI)")
    key = key_for(ref.provider, unlock)
    fields = {"model": ref.model, "response_format": "json"}
    if language:
        fields["language"] = language
    if prompt:
        fields["prompt"] = prompt[-800:]
    body, content_type = _multipart(fields, wav)
    deadline = time.monotonic() + timeout
    try:
        url = netpolicy.check_url(provider.base_url.rstrip("/") + "/audio/transcriptions")
        request = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": content_type, "Authorization": f"Bearer {key}",
            "User-Agent": netpolicy.USER_AGENT})
        with netpolicy.urlopen(request, timeout=timeout) as response:
            data = json.loads(netpolicy.read_all(response, deadline, 1 << 20))
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(netpolicy.error_body(exc, deadline, MAX_ERROR)).get("error", "")
            detail = (error.get("message") if isinstance(error, dict) else error) or ""
        except (ValueError, OSError, AttributeError, RecursionError,
                http.client.HTTPException):
            detail = ""
        detail = " ".join(str(detail).replace(key, "[redacted]").split())[:200]
        raise AIError(f"{provider.label} couldn't transcribe: HTTP {exc.code} {detail}"
                      .strip()) from None
    except TimeoutError as exc:
        raise AITimeout(f"no transcription in {timeout:g} s") from exc
    except urllib.error.URLError as exc:
        # urllib wraps only what failed while connecting and sending: nothing was asked.
        if isinstance(exc.reason, TimeoutError):
            raise AIUnreachable(f"no connection to {provider.label} in {timeout:g} s"
                                ) from exc
        raise AIUnreachable(f"can't reach {provider.label}: {exc.reason}") from exc
    except netpolicy.InsecureURL as exc:
        raise AIError(str(exc)) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise AIError(f"lost the connection to {provider.label}: {type(exc).__name__}"
                      ) from exc
    except (ValueError, RecursionError) as exc:
        raise AIError("the transcription wasn't JSON") from exc
    usage.record(str(ref), None, None)
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str):
        raise AIError(f"{provider.label} sent no transcription")
    return text.strip()
