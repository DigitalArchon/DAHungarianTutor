# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the AI client sends and how it reads what comes back: Anthropic's SDK on a mock
transport, the OpenAI-compatible path against stub servers on 127.0.0.1. No real call."""
import http.server
import json
import threading
import time

import pytest

from dateacher.ai import client

SCHEMA = {"type": "object", "properties": {"hu": {"type": "string"}}, "required": ["hu"],
          "additionalProperties": False}


def instance(schema):
    """An answer of the schema's shape ("ház" for each string)."""
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {k: instance(v) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return [instance(schema["items"])] if "items" in schema else []
    return {"string": "ház", "boolean": True, "integer": 1, "number": 1.0}[kind]


# -- Anthropic ------------------------------------------------------------------------

@pytest.fixture
def claude(monkeypatch):
    """Anthropic's SDK with a mock transport in place of the network; what was sent, and
    the answer to give, are on the returned object."""
    import anthropic
    import httpx2

    class Seen:
        requests: list = []
        answer = None

    seen = Seen()
    seen.requests = []

    def handler(request):
        seen.requests.append(request)
        body = json.loads(request.content)
        if seen.answer is not None:
            return seen.answer(request, body)
        text = json.dumps(instance(body["output_config"]["format"]["schema"]))
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": body["model"],
            "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 2}})

    real = anthropic.DefaultHttpxClient

    def with_mock(**kwargs):
        return real(transport=httpx2.MockTransport(handler), **kwargs)

    monkeypatch.setattr(anthropic, "DefaultHttpxClient", with_mock)
    monkeypatch.setenv("DATEACHER_ANTHROPIC_API_KEY", "sk-ant-test")
    return seen


def sent(request):
    return json.loads(request.content)


def test_the_environment_neither_redirects_claude_nor_adds_headers(claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://198.51.100.7:8080")
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-Injected: yes")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "from-the-environment")
    reply = client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA)
    request = claude.requests[-1]
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert "x-injected" not in request.headers
    assert request.headers["authorization"] == "Bearer sk-ant-test"
    assert reply.data == {"hu": "ház"}


def test_claude_is_told_nothing_of_this_computer(claude):
    """The SDK's X-Stainless-* headers (the system, the processor, Python, their versions,
    the SDK's) come off, and the User-Agent is the app's name alone."""
    from dateacher import netpolicy
    client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA)
    headers = claude.requests[-1].headers
    assert [k for k in headers if k.lower().startswith("x-stainless")] == []
    assert headers["user-agent"] == netpolicy.USER_AGENT
    assert not {"traceparent", "tracestate", "baggage"} & {k.lower() for k in headers}
    assert headers["authorization"] == "Bearer sk-ant-test"
    assert headers["anthropic-version"]


def test_the_transport_takes_off_any_describing_header_on_a_copy():
    """Whatever X-Stainless-* header the SDK adds, and a trace's context, never reach the
    wire; the SDK's own request keeps them, for what it reads back once it is sent."""
    import httpx2
    wire = []

    def answer(request):
        wire.append(dict(request.headers))
        return httpx2.Response(200, json={})
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages", headers={
        "X-Stainless-OS": "Linux", "x-stainless-arch": "x64", "X-Stainless-New": "1",
        "User-Agent": "Anthropic/Python 9.9", "traceparent": "00-1-2-01", "baggage": "a=b",
        "anthropic-version": "2023-06-01"})
    client._NoFingerprints(httpx2.MockTransport(answer)).handle_request(request)
    assert wire == [{"host": "api.anthropic.com", "content-length": "0",
                     "anthropic-version": "2023-06-01", "user-agent": "DAHungarianTutor"}]
    assert request.headers["x-stainless-os"] == "Linux"
    assert request.headers["user-agent"] == "Anthropic/Python 9.9"


def test_every_transport_the_client_may_use_is_wrapped(monkeypatch):
    """Through a proxy the environment names, the SDK's client sends through another
    transport (its mounts): that one is wrapped too."""
    import anthropic
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    http = client._without_fingerprints(anthropic.DefaultHttpxClient(follow_redirects=False))
    try:
        mounted = [t for t in http._mounts.values() if t is not None]
        assert mounted and all(isinstance(t, client._NoFingerprints) for t in mounted)
        assert isinstance(http._transport, client._NoFingerprints)
    finally:
        http.close()


def test_a_redirect_from_anthropic_is_not_followed(claude):
    import httpx2
    claude.answer = lambda request, body: httpx2.Response(
        307, headers={"location": "https://elsewhere.example/v1/messages"})
    with pytest.raises(client.AIError, match="redirect"):
        client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA)
    assert [r.url.host for r in claude.requests] == ["api.anthropic.com"]


@pytest.mark.parametrize("model, effort, thinking, sent_effort", [
    ("claude-opus-5-5", "medium", "adaptive", "medium"),
    ("claude-sonnet-5-5", "low", "adaptive", "low"),
    ("claude-opus-4-8", "medium", "adaptive", "medium"),      # thinks only if asked to
    ("claude-opus-4-6", "xhigh", "adaptive", "max"),          # no xhigh: the nearest above
    ("claude-opus-4-5", "xhigh", None, "high"),
    ("claude-haiku-4-5", "low", None, None),                  # an effort is refused there
    ("claude-opus-7", "low", "adaptive", "low"),              # newer than the tables
])
def test_thinking_and_effort_fit_the_model(claude, model, effort, thinking, sent_effort):
    client.complete_json(f"anthropic:{model}", "s", "u", SCHEMA, effort=effort)
    body = sent(claude.requests[-1])
    assert (body.get("thinking") or {}).get("type") == thinking
    assert body["output_config"].get("effort") == sent_effort
    assert body["max_tokens"] == client.ROOM >= 16000


def test_no_connection_isnt_a_timeout_that_may_be_billed(claude, monkeypatch):
    import httpx2

    from dateacher.ai import usage

    def connect_timeout(request, body):
        raise httpx2.ConnectTimeout("timed out", request=request)

    def read_timeout(request, body):
        raise httpx2.ReadTimeout("timed out", request=request)
    usage.TALLY.load()                             # this test's profile: none counted yet
    claude.answer = connect_timeout
    with pytest.raises(client.AIUnreachable):
        client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA, timeout=1)
    assert usage.summary() == ""                   # nothing was asked: nothing counted
    claude.answer = read_timeout
    with pytest.raises(client.AITimeout):
        client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA, timeout=1)
    assert "1 timed out" in usage.summary()
    import urllib.error
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "sk-n")

    def no_connection(request, timeout):
        raise urllib.error.URLError(TimeoutError("timed out"))
    monkeypatch.setattr(client.netpolicy, "urlopen", no_connection)
    with pytest.raises(client.AIUnreachable, match="no connection to NanoGPT"):
        client.complete_json("nanogpt:z-ai/glm-5.3", "s", "u", SCHEMA, timeout=1)


def test_each_role_asks_for_its_own_effort(claude):
    import types

    from dateacher import conversation, explain
    from dateacher.grammar import grader, validator
    point = types.SimpleNamespace(title="Inessive", rule="-ban/-ben", pitfalls="", key="k")
    grader.grade("anthropic:claude-opus-5-5", "Translate: x", ["a"], "b")
    validator.validate("anthropic:claude-opus-5-5", {"type": "translation"}, point)
    explain.ask("anthropic:claude-opus-5-5", "Card: x")
    conversation.take_turn("anthropic:claude-sonnet-5-5",
                           conversation.Conversation(conversation.SCENARIOS[0]),
                           conversation.Level([], [], []), "start")
    efforts = [sent(r)["output_config"].get("effort") for r in claude.requests]
    assert efforts == ["low", "medium", "low", "low"]
    assert all(sent(r)["max_tokens"] >= 16000 for r in claude.requests)


@pytest.mark.parametrize("answer", [
    lambda httpx2: httpx2.Response(200, text="<html>hello</html>",
                                   headers={"content-type": "text/html"}),
    lambda httpx2: httpx2.Response(200, json={"hello": 1}),
])
def test_a_reply_that_isnt_a_message_is_an_ai_error(claude, answer):
    import httpx2
    claude.answer = lambda request, body: answer(httpx2)
    with pytest.raises(client.AIError, match="isn't an answer"):
        client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA)


@pytest.mark.parametrize("bad", ["sk-ant-​key", "sk-ant-ke\ny", "sk ant"])
def test_a_key_no_header_can_carry_is_refused_without_quoting_it(claude, monkeypatch, bad):
    monkeypatch.setenv("DATEACHER_ANTHROPIC_API_KEY", "x")
    with pytest.raises(client.AIError) as caught:
        client.complete_json("anthropic:claude-opus-5-5", "s", "u", SCHEMA, key=bad)
    assert "Enter it again" in str(caught.value) and bad not in str(caught.value)
    assert claude.requests == []


# -- OpenAI-compatible providers ---------------------------------------------------------

class Stub(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, respond):
        self.seen = []
        self.respond = respond
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 5

    def log_message(self, *a):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw
        self.server.seen.append({"path": self.path, "body": body,
                                 "auth": self.headers.get("Authorization")})
        self.server.respond(self, body)

    do_GET = do_POST

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


OK = {"choices": [{"message": {"content": '{"hu": "ház"}'}, "finish_reason": "stop"}],
      "usage": {"prompt_tokens": 3, "completion_tokens": 2}}


@pytest.fixture
def stubs(monkeypatch):
    """Stub servers, NanoGPT pointed at the first made."""
    made = []
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "sk-nano-test")

    def make(respond):
        server = Stub(respond)
        if not made:
            monkeypatch.setitem(client.PROVIDERS, "nanogpt", client.Provider(
                "nanogpt", "openai", server.url + "/api/v1", "NanoGPT"))
        made.append(server)
        return server
    yield make
    for server in made:
        server.shutdown()
        server.server_close()


def ask(model="nanogpt:z-ai/glm-5.3", **kw):
    return client.complete_json(model, "sys", "user", SCHEMA, **kw)


def test_a_redirect_never_takes_the_key_elsewhere(stubs):
    first = stubs(lambda h, body: (h.send_response(302), h.send_header(
        "Location", other.url + "/elsewhere"), h.send_header("Content-Length", "0"),
        h.end_headers()))
    other = stubs(lambda h, body: h.send_json(200, OK))
    with pytest.raises(client.AIError, match="redirect"):
        ask()
    assert len(first.seen) == 1 and other.seen == []


@pytest.mark.parametrize("status, payload, words", [
    (401, {"message": "Invalid API key"}, "NanoGPT refused the API key (Invalid API key)"),
    (402, {"detail": "Insufficient balance"}, "Insufficient balance"),
    (500, "upstream exploded", "HTTP 500: upstream exploded"),
    (200, [], "isn't an answer"),
    (200, {"error": {"message": "model overloaded"}}, "model overloaded"),
])
def test_error_bodies_of_any_shape_say_what_went_wrong(stubs, status, payload, words):
    stubs(lambda h, body: h.send_json(status, payload))
    with pytest.raises(client.AIError) as caught:
        ask()
    assert words in str(caught.value)


def test_content_given_as_parts_is_read(stubs):
    stubs(lambda h, body: h.send_json(200, {"choices": [{"message": {"content": [
        {"type": "text", "text": '{"hu": '}, {"type": "text", "text": '"ház"}'}]},
        "finish_reason": "stop"}]}))
    assert ask().data == {"hu": "ház"}


def test_provider_diagnostics_redact_the_submitted_key(stubs):
    stubs(lambda h, body: h.send_json(400, {"error": {"message": "invalid sk-nano-test"}}))
    with pytest.raises(client.AIError, match="invalid") as caught:
        ask()
    assert "sk-nano-test" not in str(caught.value)


def test_a_model_without_json_schema_is_told_the_shape(stubs):
    def no_schema(h, body):
        if body["response_format"]["type"] == "json_schema":
            return h.send_json(400, {"error": {"message": "response_format json_schema "
                                                          "is not supported"}})
        h.send_json(200, OK)
    server = stubs(no_schema)
    assert ask().data == {"hu": "ház"}
    second = server.seen[-1]["body"]
    assert second["response_format"] == {"type": "json_object"}
    assert json.dumps(SCHEMA) in second["messages"][0]["content"]


@pytest.mark.parametrize("model, effort, expected", [
    ("z-ai/glm-5.3", "medium", "high"),          # low, high, max: the nearer above
    ("google/gemini-3.1-pro-preview", "low", "low"),
    ("deepseek/deepseek-v4-pro-0813", "medium", "high"),
    ("someone/unknown-model", "medium", None),   # not known to take one: none sent
    ("z-ai/glm-5.3", None, None),
])
def test_effort_goes_only_where_the_model_takes_it(stubs, model, effort, expected):
    server = stubs(lambda h, body: h.send_json(200, OK))
    ask(f"nanogpt:{model}", effort=effort)
    body = server.seen[-1]["body"]
    assert body.get("reasoning_effort") == expected
    assert body["max_tokens"] == client.ROOM


def test_a_reply_that_trickles_in_still_ends_at_the_time_limit(stubs):
    stop = threading.Event()

    def trickle(h, body):
        data = json.dumps(OK).encode()
        h.send_response(200)
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        try:
            for i in range(len(data)):
                if stop.is_set():
                    return
                h.wfile.write(data[i:i + 1])
                h.wfile.flush()
                stop.wait(0.05)
        except OSError:
            pass
    stubs(trickle)
    started = time.monotonic()
    try:
        with pytest.raises(client.AITimeout):
            ask(timeout=0.5)
    finally:
        stop.set()
    assert time.monotonic() - started < 2


def test_a_key_with_a_stray_character_is_never_sent(stubs, monkeypatch):
    server = stubs(lambda h, body: h.send_json(200, OK))
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "sk-na​no")
    with pytest.raises(client.AIError, match="Enter it again in Settings › AI"):
        ask()
    assert server.seen == []


def test_speech_cut_off_mid_file_is_not_kept(stubs, tmp_path):
    from dateacher.tts import nanogpt
    from dateacher.tts.piper import TTSError

    def cut(h, body):
        h.send_response(200)
        h.send_header("Content-Length", "100000")
        h.end_headers()
        h.wfile.write(b"RIFF" + b"\0" * 40)
        h.wfile.flush()
        h.close_connection = True
    stubs(cut)
    target = tmp_path / "x.wav"
    with pytest.raises(TTSError, match="cut off"):
        nanogpt.render("szia", "hu-HU-Lilla:MAI-Voice-2.1-Flash", target)
    assert not target.exists()
