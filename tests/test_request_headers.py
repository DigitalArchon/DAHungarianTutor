# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What every request says about the app and this computer: a fixed User-Agent, the
app's name alone, never Python's ("Python-urllib/3.12") or a library's. Checked on the
wire, against a stub server on 127.0.0.1, for each kind of request the app makes."""
from __future__ import annotations

import io
import json
import re
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from dateacher import netpolicy

SRC = Path(__file__).resolve().parents[1] / "src" / "dateacher"
TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _wav() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 160)
    return out.getvalue()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 5

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append((self.path, list(self.headers.items())))
        if self.path.endswith("/audio/speech") or self.path.endswith("/cognitiveservices/v1"):
            body, kind = _wav(), "audio/wav"
        else:
            if self.path.endswith("/audio/transcriptions"):
                answer = {"text": "szia"}
            elif self.path.endswith("/v1/messages"):
                answer = {"id": "m", "type": "message", "role": "assistant",
                          "model": "claude-opus-5-5", "stop_reason": "end_turn",
                          "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
                          "content": [{"type": "text", "text": '{"hu": "ház"}'}]}
            elif self.path.endswith("/chat/completions"):
                answer = {"choices": [{"message": {"content": '{"hu": "ház"}'},
                                       "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
            else:                                           # AnkiConnect
                answer = {"result": 6, "error": None}
            body, kind = json.dumps(answer).encode(), "application/json"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST


@pytest.fixture
def server():
    stub = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    stub.daemon_threads = True
    stub.seen = []
    threading.Thread(target=stub.serve_forever, args=(0.05,), daemon=True).start()
    stub.url = f"http://127.0.0.1:{stub.server_address[1]}"
    yield stub
    stub.shutdown()
    stub.server_close()


@pytest.fixture
def providers(server, monkeypatch):
    """NanoGPT pointed at the stub, with test keys for NanoGPT and Azure."""
    from dateacher.ai import client
    monkeypatch.setitem(client.PROVIDERS, "nanogpt", client.Provider(
        "nanogpt", "openai", server.url + "/api/v1", "NanoGPT"))
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "sk-nano-test")
    monkeypatch.setenv("DATEACHER_AZURE_API_KEY", "azure-test")
    return server


def _user_agents(server) -> list[str]:
    agents = [v for _, headers in server.seen for k, v in headers if k.lower() == "user-agent"]
    assert len(agents) == len(server.seen), "a request went without a User-Agent"
    return agents


def _says_nothing_of_this_computer(server) -> None:
    assert server.seen
    assert _user_agents(server) == [netpolicy.USER_AGENT] * len(server.seen)
    for _, headers in server.seen:
        for name, value in headers:
            assert not name.lower().startswith("x-stainless"), name
            assert not re.search(r"python|urllib|linux|x86|amd64|windows", value, re.I), \
                f"{name}: {value}"


def test_the_user_agent_is_the_apps_name_alone():
    assert netpolicy.USER_AGENT == "DAHungarianTutor"


def test_ankiconnect_says_nothing_of_python(server):
    # It names no User-Agent of its own: urllib's would have been Python-urllib/3.12.
    from dateacher.anki.connect import AnkiConnect
    assert AnkiConnect(server.url, timeout=5).version() == 6
    _says_nothing_of_this_computer(server)


def test_ai_answers_transcription_and_speech_say_nothing_of_this_computer(providers, tmp_path,
                                                                           monkeypatch):
    from dateacher.ai import client, transcribe
    from dateacher.tts import azure, nanogpt
    client.complete_json("nanogpt:z-ai/glm-5.3", "sys", "user",
                         {"type": "object", "properties": {"hu": {"type": "string"}}})
    assert transcribe.transcribe("nanogpt:openai/whisper-large-v3", _wav(), timeout=5) == "szia"
    nanogpt.render("Szia", "hu-HU-Lilla:MAI-Voice-2.1-Flash", tmp_path / "a.wav", timeout=5)
    monkeypatch.setattr(azure, "endpoint",
                        lambda region: providers.url + "/cognitiveservices/v1")
    azure.render("Szia", "hu-HU-NoemiNeural", "westeurope", tmp_path / "b.wav")
    assert [path.rsplit("/", 1)[-1] for path, _ in providers.seen] == [
        "completions", "transcriptions", "speech", "v1"]
    _says_nothing_of_this_computer(providers)


def test_claude_on_the_wire_says_nothing_of_this_computer(server, monkeypatch):
    """Anthropic's SDK, with its own HTTP client and transport: what reaches the server."""
    from dateacher.ai import client
    monkeypatch.setitem(client.PROVIDERS, "anthropic", client.Provider(
        "anthropic", "anthropic", server.url, "Anthropic (Claude)"))
    monkeypatch.setenv("DATEACHER_ANTHROPIC_API_KEY", "sk-ant-test")
    reply = client.complete_json("anthropic:claude-opus-5-5", "s", "u",
                                 {"type": "object", "properties": {"hu": {"type": "string"}}})
    assert reply.data == {"hu": "ház"}
    assert [path for path, _ in server.seen] == ["/v1/messages"]
    _says_nothing_of_this_computer(server)
    names = {k.lower() for _, headers in server.seen for k, _v in headers}
    assert not {"traceparent", "tracestate", "baggage"} & names


def test_a_request_through_netpolicy_without_headers_gets_the_apps_user_agent(server):
    with netpolicy.urlopen(server.url + "/plain", timeout=5) as response:
        response.read()
    _says_nothing_of_this_computer(server)


def test_every_opener_sends_the_apps_user_agent():
    from dateacher.anki import importer
    for opener in (netpolicy._opener, netpolicy._local_opener, importer._pictures):
        assert opener.addheaders == [("User-agent", netpolicy.USER_AGENT)]


def test_no_code_builds_an_opener_or_opens_a_url_around_netpolicy():
    """Every request goes through an opener plain() made: urllib's own urlopen and a bare
    build_opener would send Python's User-Agent. Nor does the app use another HTTP client
    of its own (Anthropic's SDK, the one that does, is test_ai_client's)."""
    found = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for n, line in enumerate(text.splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"urllib\.request\.urlopen\(|(?<!plain\()urllib\.request\.build_opener\(",
                         code) and path.name != "netpolicy.py":
                found.append(f"{path.relative_to(SRC)}:{n}: {line.strip()}")
            if re.search(r"^\s*(import|from)\s+(requests|httpx|httpx2|aiohttp|urllib3|openai)\b",
                         code):
                found.append(f"{path.relative_to(SRC)}:{n}: {line.strip()}")
    assert found == []


def test_the_build_tools_send_a_user_agent_of_their_own():
    import sys
    sys.path.insert(0, str(TOOLS))
    try:
        import buildtools
    finally:
        sys.path.remove(str(TOOLS))
    assert buildtools._opener.addheaders == [("User-agent", "DAHungarianTutor-build-tools")]
