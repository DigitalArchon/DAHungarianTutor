# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask a model for JSON: Claude through the Anthropic SDK, everything else through
an OpenAI-compatible /chat/completions endpoint (NanoGPT, OpenRouter).

A model is named "provider:model", for example "anthropic:claude-opus-5-5" or
"nanogpt:openai/gpt-6.2-astra". Every call has a time limit for the whole answer,
and nothing here runs on the GUI thread (the factory, the grader, Explain and
conversations call it from workers).

Thinking and effort are set on every request, as the model takes them (ai/models.py):
adaptive thinking where the model has it, and the effort asked for moved to the
nearest level the model lists, or none for a model that takes none. The room for an
answer (max_tokens) covers its thinking too, and unused room costs nothing.
"""

from __future__ import annotations

import http.client
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from .. import netpolicy, no_telemetry
from . import keys, models, usage

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Provider:
    name: str
    kind: str          # anthropic | openai
    base_url: str
    label: str


PROVIDERS: dict[str, Provider] = {
    p.name: p for p in (
        Provider("anthropic", "anthropic", "https://api.anthropic.com", "Anthropic (Claude)"),
        Provider("nanogpt", "openai", "https://nano-gpt.com/api/v1", "NanoGPT"),
        Provider("openrouter", "openai", "https://openrouter.ai/api/v1", "OpenRouter"),
    )
}

ROOM = 16_000              # max_tokens, thinking included
MAX_REPLY = 32 << 20       # an answer larger than this isn't one
MAX_ERROR = 64 << 10       # nor an error body larger than this


class AIError(Exception):
    pass


class AIAnswerError(AIError):
    """The model answered (and the call is billed), but the answer can't be used:
    the wrong shape, not JSON, cut off, or declined. Trying the same thing again
    usually fails the same way."""


class AITimeout(AIError):
    """No (whole) answer in time. The call may still be billed."""


class NoKey(AIError):
    """No key is stored for the provider: nothing was sent."""


class KeyringLocked(AIError):
    """The key couldn't be read (the keyring is locked, or didn't answer): nothing was
    sent. Not the same as no key: it may be there once the keyring is unlocked."""


class AIUnreachable(AIError):
    """The provider couldn't be reached at all: nothing was answered, nothing billed."""


@dataclass(frozen=True)
class ModelRef:
    provider: str
    model: str

    @classmethod
    def parse(cls, text: str) -> ModelRef:
        provider, sep, model = text.strip().partition(":")
        if not sep or not model or provider not in PROVIDERS:
            raise AIError(f"{text!r} isn't provider:model (providers: {', '.join(PROVIDERS)})")
        return cls(provider, model)

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass
class Reply:
    data: Any
    model: str
    seconds: float
    usage: dict = field(default_factory=dict)


# Claude models that accept server-side refusal fallbacks (see _anthropic).
FALLBACK_MODELS = ("claude-fable-5", "claude-opus-5", "claude-sonnet-5-5")

# Anthropic's SDK traces each call through OpenTelemetry unless told not to (since
# 1.14), and sends the trace context with the request ("propagation"). Neither, and
# whatever ANTHROPIC_OPEN_TELEMETRY* in the environment say: an option given is the
# whole option, and the SDK then reads none of them.
TRACING_OFF = {"traces": {"enabled": False}, "propagation": False}
# A trace's context, which a tracer would put on a request (none does: see TRACING_OFF).
TRACE_CONTEXT = ("traceparent", "tracestate", "baggage")


class _NoFingerprints:
    """The SDK's HTTP transport, sending each request without the headers with which the
    SDK describes this computer and itself (no_telemetry.strip_fingerprints: X-Stainless-*,
    naming the operating system, the processor, Python and their versions, the SDK's, its
    time limit and retry count) or a trace's context, and with the app's own User-Agent
    (netpolicy.USER_AGENT), not the SDK's "Anthropic/Python x.y". On a copy of the request:
    the SDK's own is left as it was, for what it reads back once the request is sent."""

    def __init__(self, inner):
        self.inner = inner

    def _wire(self, request):
        headers = type(request.headers)(request.headers)
        no_telemetry.strip_fingerprints(headers, netpolicy.USER_AGENT)
        for name in TRACE_CONTEXT:
            headers.pop(name, None)
        return type(request)(request.method, request.url, headers=headers,
                             stream=request.stream, extensions=request.extensions)

    def handle_request(self, request):
        return self.inner.handle_request(self._wire(request))

    def close(self) -> None:
        self.inner.close()

    def __enter__(self):
        self.inner.__enter__()
        return self

    def __exit__(self, *exc) -> None:
        self.inner.__exit__(*exc)


def _without_fingerprints(client):
    """`client` (the SDK's httpx2 client), every transport it sends through wrapped in
    _NoFingerprints: its own, and each one a proxy is reached by (its mounts)."""
    client._transport = _NoFingerprints(client._transport)
    client._mounts = {pattern: t if t is None else _NoFingerprints(t)
                      for pattern, t in client._mounts.items()}
    return client


def key_for(provider: str, unlock: bool = False) -> str:
    """The provider's key, checked that a header can carry it. Raises NoKey,
    KeyringLocked, or AIError for a key no header can carry. `unlock`: only for
    something the user did (keys.lookup)."""
    label = PROVIDERS[provider].label if provider in PROVIDERS else provider
    key, found = keys.lookup(provider, unlock)
    if not key:
        if found == keys.NONE:
            raise NoKey(f"no API key for {label} (Settings › AI)")
        if found == keys.LOCKED:
            raise KeyringLocked(f"the keyring is locked, so the {label} key can't be read")
        raise KeyringLocked(f"the keyring didn't answer, so the {label} key can't be read")
    problem = netpolicy.key_problem(key, label)
    if problem:
        raise AIError(problem)
    return key


def complete_json(ref: ModelRef | str, system: str, user: str, schema: dict,
                  effort: str | None = None, timeout: float = 60.0,
                  max_tokens: int = ROOM, unlock: bool = False,
                  key: str | None = None) -> Reply:
    """One call, its answer checked against `schema`. `unlock`: the user asked for this
    (a lesson, Explain, a conversation), so a locked keyring may ask for its password.
    `key`: this key instead of the stored one (Settings' Test)."""
    ref = ModelRef.parse(ref) if isinstance(ref, str) else ref
    provider = PROVIDERS[ref.provider]
    if key is None:
        key = key_for(ref.provider, unlock)
    else:
        problem = netpolicy.key_problem(key, provider.label)
        if problem:
            raise AIError(problem)
    started = time.monotonic()
    if provider.kind == "anthropic":
        data, tokens = _anthropic(ref.model, key, system, user, schema, effort, timeout,
                                  max_tokens)
        served = tokens.pop("model", ref.model)
        if served != ref.model:
            ref = ModelRef(ref.provider, served)      # a fallback model answered
    else:
        data, tokens = _openai(provider, ref.model, key, system, user, schema, effort,
                               timeout, max_tokens)
    problems = check_shape(data, schema)
    if problems:
        raise AIAnswerError(f"{ref} answered in the wrong shape: {'; '.join(problems[:5])}")
    return Reply(data, str(ref), time.monotonic() - started, tokens)


def _anthropic(model, key, system, user, schema, effort, timeout, max_tokens):
    import anthropic

    output_config: dict = {"format": {"type": "json_schema", "schema": schema}}
    level = models.nearest(effort, models.claude_efforts(model)) if effort else None
    if level:
        output_config["effort"] = level
    request = dict(model=model, max_tokens=max_tokens, system=system,
                   messages=[{"role": "user", "content": user}], output_config=output_config)
    if models.claude_adaptive(model):
        request["thinking"] = {"type": "adaptive"}
    # The address is given, not left to ANTHROPIC_BASE_URL (which another tool may have
    # set to its own gateway, plain http even), and no redirect is followed: the key
    # and the prompt would go along. No automatic retries: a timed-out call may still
    # be billed, and every caller decides for itself when to try again. What goes out
    # says nothing of this computer (_NoFingerprints).
    http = _without_fingerprints(anthropic.DefaultHttpxClient(follow_redirects=False))
    try:
        with anthropic.Anthropic(api_key=key, base_url=PROVIDERS["anthropic"].base_url,
                                 timeout=timeout, max_retries=0, http_client=http,
                                 open_telemetry=TRACING_OFF) as client:
            # Nor any header ANTHROPIC_CUSTOM_HEADERS holds for another tool.
            client._custom_headers = {}
            if model.startswith(FALLBACK_MODELS):
                # If a safety classifier declines (unlikely for language lessons), the API
                # retries on a fallback model within the same call.
                response = client.beta.messages.create(
                    **request, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            else:
                response = client.messages.create(**request)
    except anthropic.APITimeoutError as exc:
        if _never_connected(exc):
            raise AIUnreachable(f"no connection to Anthropic in {timeout:g} s") from exc
        usage.record(f"anthropic:{model}", None, None, timed_out=True)
        raise AITimeout(f"{model} didn't answer in {timeout:g} s") from exc
    except anthropic.AuthenticationError:
        raise AIError("Anthropic refused the API key") from None
    except anthropic.RateLimitError:
        raise AIError("Anthropic: rate limited; try again later") from None
    except anthropic.APIStatusError as exc:
        if 300 <= exc.status_code < 400:
            raise AIError("Anthropic answered with a redirect elsewhere; it isn't followed, "
                          "as the request carries your key") from None
        raise _refused(exc.status_code, json.dumps(exc.body).encode()
                       if exc.body is not None else b"", "Anthropic", key) from None
    except anthropic.APIConnectionError as exc:
        raise AIUnreachable(f"can't reach Anthropic: {exc}") from exc
    try:
        served = getattr(response, "model", None) or model
        tokens = {"input": response.usage.input_tokens, "output": response.usage.output_tokens,
                  "model": served}
        usage.record(f"anthropic:{served}", tokens["input"], tokens["output"])
        stop = response.stop_reason
        # After a fallback, the declined model's partial text comes first, then a
        # "fallback" block, then the answer: read only what follows the last switch.
        blocks = list(response.content)
        start = max((i + 1 for i, b in enumerate(blocks) if b.type == "fallback"), default=0)
        text = "".join(b.text for b in blocks[start:] if b.type == "text")
    except (AttributeError, TypeError) as exc:
        raise AIError("Anthropic sent something that isn't an answer") from exc
    if stop == "refusal":
        raise AIAnswerError(f"{model} declined the request")
    if stop in ("max_tokens", "model_context_window_exceeded"):
        raise AIAnswerError(f"{model} ran out of room before finishing")
    return _loads(text, model), tokens


def _openai(provider: Provider, model, key, system, user, schema, effort, timeout, max_tokens):
    url = netpolicy.check_url(provider.base_url.rstrip("/") + "/chat/completions")
    deadline = time.monotonic() + timeout
    body: dict = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system + "\n\nAnswer with one JSON object only."},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "result", "schema": schema}},
    }
    level = models.nearest(effort, models.gateway_efforts(model)) if effort else None
    if level:
        body["reasoning_effort"] = level
    try:
        data = _post(url, key, body, deadline, provider.label, f"{provider.name}:{model}")
    except _Refused as exc:
        if not exc.about_format:
            raise
        # A model without json_schema: ask for a JSON object, and say its shape in words
        # (otherwise the model guesses the field names, and each guess is billed).
        body["response_format"] = {"type": "json_object"}
        body["messages"][0]["content"] = (system + "\n\nAnswer with one JSON object only, "
                                          "in this shape (a JSON Schema): "
                                          + json.dumps(schema, ensure_ascii=False))
        data = _post(url, key, body, deadline, provider.label, f"{provider.name}:{model}")
    if not isinstance(data, dict):
        raise AIError(f"{provider.label} sent something that isn't an answer")
    tokens = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    usage.record(f"{provider.name}:{model}", tokens.get("prompt_tokens"),
                 tokens.get("completion_tokens"))
    try:
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIError(f"{provider.label} sent no answer") from exc
    if isinstance(content, list):          # content as a list of parts
        content = "".join(p.get("text") or "" for p in content
                          if isinstance(p, dict) and isinstance(p.get("text"), str))
    if not isinstance(content, str):
        content = ""
    if isinstance(choice, dict) and choice.get("finish_reason") == "length":
        raise AIAnswerError(f"{model} ran out of room before finishing")
    return _loads(content, model), {"input": tokens.get("prompt_tokens"),
                                    "output": tokens.get("completion_tokens")}


def _never_connected(exc: BaseException) -> bool:
    """Whether an SDK timeout came before the request was made (connecting): then
    nothing was asked, and nothing can be billed."""
    cause = exc.__cause__ or exc.__context__
    return type(cause).__name__ in ("ConnectTimeout", "PoolTimeout")


class _Refused(AIError):
    """The provider answered with an error."""

    def __init__(self, text: str, status: int, detail: str):
        super().__init__(text)
        self.status = status
        about = detail.lower()
        self.about_format = status in (400, 422) and ("response_format" in about
                                                      or "json_schema" in about)


def _error_text(data: Any) -> str:
    """What an error body says, whatever its shape: {"error": {"message": ...}},
    {"error": "..."}, {"message": ...}, {"detail": ...} or plain text."""
    if isinstance(data, dict):
        for name in ("error", "message", "detail"):
            value = data.get(name)
            if isinstance(value, dict):
                return _error_text(value) or json.dumps(value)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, list) and value:
                return json.dumps(value, ensure_ascii=False)
        return ""
    if isinstance(data, str):
        return "" if data.lstrip().startswith("<") else data.strip()      # not a web page
    return ""


def _refused(status: int, raw: bytes, label: str, key: str) -> _Refused:
    try:
        detail = _error_text(json.loads(raw))
    except (ValueError, RecursionError):
        detail = "" if raw.lstrip()[:1] in (b"<", b"") else raw.decode("utf-8", "replace")
    detail = " ".join(detail.replace(key, "[redacted]").split())[:300] if key else ""
    if status in (401, 403):
        text = f"{label} refused the API key" + (f" ({detail})" if detail else "")
    elif status == 429:
        text = f"{label}: rate limited; try again later"
    elif status == 404:
        text = f"{label}: {detail or 'not found'} (is the model's name right?)"
    else:
        text = f"{label}: HTTP {status}" + (f": {detail}" if detail else "")
    return _Refused(text, status, detail)


def _post(url: str, key: str, body: dict, deadline: float, label: str, model: str) -> Any:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                 "User-Agent": netpolicy.USER_AGENT})
    timeout = deadline - time.monotonic()
    try:
        with netpolicy.urlopen(request, timeout=max(0.1, timeout)) as response:
            raw = netpolicy.read_all(response, deadline, MAX_REPLY)
    except urllib.error.HTTPError as exc:
        raw = netpolicy.error_body(exc, deadline, MAX_ERROR)
        raise _refused(exc.code, raw, label, key) from None
    except TimeoutError as exc:
        usage.record(model, None, None, timed_out=True)
        raise AITimeout(f"no answer in {max(1, round(timeout))} s") from exc
    except urllib.error.URLError as exc:
        # urllib wraps only what failed while connecting and sending: nothing was asked.
        if isinstance(exc.reason, TimeoutError):
            raise AIUnreachable(f"no connection to {label} in {max(1, round(timeout))} s"
                                ) from exc
        raise AIUnreachable(f"can't reach {label}: {exc.reason}") from exc
    except netpolicy.InsecureURL as exc:            # a redirect, refused
        raise AIError(str(exc)) from exc
    except netpolicy.TooLarge as exc:
        raise AIError(f"{label}: {exc}") from exc
    except (OSError, http.client.HTTPException) as exc:
        # The connection dropped mid-reply (RemoteDisconnected, a reset, IncompleteRead).
        raise AIError(f"lost the connection to {label}: {type(exc).__name__}") from exc
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise AIError(f"{label}'s answer wasn't JSON") from exc
    if isinstance(data, dict) and data.get("error") and not data.get("choices"):
        raise _refused(200, raw, label, key)          # an error, said with a 200
    return data


def _loads(text: str, model: str) -> Any:
    text = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                return json.loads(text[start:end + 1])
            except (ValueError, RecursionError):
                pass
    raise AIAnswerError(f"{model} didn't answer with JSON: {text[:120]!r}")


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool,
          "integer": int, "number": (int, float)}


def check_shape(value: Any, schema: dict, path: str = "$") -> list[str]:
    """The subset of JSON Schema the prompts use: type, required, properties,
    items, enum. Returns what doesn't fit."""
    problems: list[str] = []
    kind = schema.get("type")
    if kind:
        expected = _TYPES[kind]
        if not isinstance(value, expected) or (kind in ("integer", "number")
                                               and isinstance(value, bool)):
            return [f"{path} should be {kind}"]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path} should be one of {schema['enum']}")
    if kind == "object":
        for name in schema.get("required", []):
            if name not in value:
                problems.append(f"{path}.{name} is missing")
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                problems += check_shape(value[name], sub, f"{path}.{name}")
    if kind == "array" and "items" in schema:
        for i, item in enumerate(value):
            problems += check_shape(item, schema["items"], f"{path}[{i}]")
    return problems
