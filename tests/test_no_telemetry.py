# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""No telemetry, and nothing that can turn it on.

Anthropic's SDK traces its calls through OpenTelemetry by default and sends the trace
context with each request: the app's client does neither. Each check runs in a process of
its own, as OpenTelemetry's global provider can be set only once."""
from __future__ import annotations

import json
import subprocess
import sys

TRACED = r'''
import json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

asked, spans = [], []


class Tracer(trace.NoOpTracer):
    """Spans with a real trace context, so that one sent along would show."""
    def start_span(self, name, *args, **kwargs):
        spans.append(name)
        return NonRecordingSpan(SpanContext(0x5EED, 0xC0FFEE, is_remote=False,
                                            trace_flags=TraceFlags(1)))


class Provider(trace.NoOpTracerProvider):
    def get_tracer(self, name, *args, **kwargs):
        asked.append(name)
        return Tracer()


trace.set_tracer_provider(Provider())
seen = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        seen.append(sorted({k.lower() for k in self.headers}))
        body = json.dumps({
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": '{"hu": "ház"}'}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
url = f"http://127.0.0.1:{server.server_address[1]}"

import anthropic

from dateacher.ai import client

client.PROVIDERS["anthropic"] = client.Provider("anthropic", "anthropic", url, "Anthropic")
client.complete_json("anthropic:claude-opus-5-5", "s", "u", {"type": "object"}, key="sk-test")
app = {"asked": list(asked), "spans": list(spans), "headers": seen[-1]}
# The same SDK as it comes, for comparison: it traces, and sends the trace context.
with anthropic.Anthropic(api_key="sk-test", base_url=url, max_retries=0) as sdk:
    sdk.messages.create(model="claude-opus-5-5", max_tokens=10,
                        messages=[{"role": "user", "content": "u"}])
print(json.dumps({"app": app, "sdk": {"asked": asked[len(app["asked"]):],
                                      "spans": spans[len(app["spans"]):],
                                      "headers": seen[-1]}}))
'''


def test_anthropic_traces_nothing_and_sends_no_trace_context(tmp_path):
    """With a tracer provider in place that would see any span, and the SDK's switches in
    the environment set to trace and record content, the app's client asks for no tracer,
    makes no span and sends no trace context. The SDK as it comes does all three, here."""
    import os
    env = dict(os.environ, ANTHROPIC_OPEN_TELEMETRY="true",
               ANTHROPIC_OPEN_TELEMETRY_PROPAGATION="true",
               ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE="content")
    out = subprocess.run([sys.executable, "-c", TRACED], capture_output=True, text=True,
                         timeout=60, env=env, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    assert seen["app"] == {"asked": [], "spans": [], "headers": seen["app"]["headers"]}
    assert not {"traceparent", "tracestate", "baggage"} & set(seen["app"]["headers"])
    # The comparison: what the option turns off is on by default.
    assert seen["sdk"]["asked"] == ["com.anthropic.sdk.python"]
    assert seen["sdk"]["spans"]
    assert "traceparent" in seen["sdk"]["headers"]


def test_the_sdk_takes_the_option_and_resolves_it_whole(monkeypatch):
    """The installed SDK takes `open_telemetry`, and the option given is the whole of it:
    the environment can't turn tracing or propagation back on. Moving the SDK to a version
    that doesn't, or reads it otherwise, fails here."""
    import anthropic

    from dateacher.ai import client
    monkeypatch.setenv("ANTHROPIC_OPEN_TELEMETRY", "true")
    monkeypatch.setenv("ANTHROPIC_OPEN_TELEMETRY_PROPAGATION", "true")
    monkeypatch.setenv("ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE", "content")
    with anthropic.Anthropic(api_key="sk-test", open_telemetry=client.TRACING_OFF) as sdk:
        assert sdk.open_telemetry["traces"]["enabled"] is False
        assert sdk.open_telemetry["propagation"] is False
        assert sdk._tracer is None
