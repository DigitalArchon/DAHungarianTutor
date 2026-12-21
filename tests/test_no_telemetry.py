# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""No telemetry, and nothing that can turn it on.

Anthropic's SDK traces its calls through OpenTelemetry by default and sends the trace
context with each request: the app's client does neither. Each check runs in a process of
its own, as OpenTelemetry's global provider can be set only once."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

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


# -- packaging -------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]
APPIMAGE = ROOT / "packaging" / "appimage"
LOCKS = [ROOT / "uv.lock", APPIMAGE / "requirements.txt", APPIMAGE / "build-requirements.txt"]
# Not the project's: what builds and checkouts leave, and the owner's material.
SKIPPED = {"build", "dist", "reference", "resources", "__pycache__"}


def _check():
    spec = importlib.util.spec_from_file_location("no_telemetry_check",
                                                  APPIMAGE / "no_telemetry_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _locked(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".lock":
        return [p["name"] for p in tomllib.loads(text)["package"]]
    return re.findall(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*==", text, re.M)


def test_every_lock_is_read_and_nothing_else_locks_packages():
    assert all(len(_locked(lock)) >= 1 for lock in LOCKS)
    assert "anthropic" in _locked(ROOT / "uv.lock")
    found = set()
    for folder, subfolders, files in os.walk(ROOT):
        subfolders[:] = [d for d in subfolders if d not in SKIPPED and not d.startswith(".")]
        found |= {(Path(folder) / f).relative_to(ROOT) for f in files
                  if f.endswith(".lock") or re.fullmatch(r".*requirements.*\.(txt|in)", f)}
    assert found == {lock.relative_to(ROOT) for lock in LOCKS}


def test_no_lock_holds_a_telemetry_package():
    check = _check()
    rules = check.denied()
    found = {f"{lock.name}: {name}" for lock in LOCKS for name in _locked(lock)
             if check.is_denied(name, rules)}
    assert found == set()


@pytest.mark.parametrize("name", [
    "opentelemetry-sdk", "opentelemetry_exporter_otlp_proto_http",
    "opentelemetry-instrumentation-httpx", "opentelemetry-distro", "sentry-sdk",
    "Sentry_SDK", "ddtrace", "newrelic", "logfire", "posthog", "mixpanel",
    "amplitude-analytics", "statsig", "segment-analytics-python", "analytics-python",
    "rollbar", "bugsnag", "applicationinsights", "opencensus-ext-azure"])
def test_the_list_names_each_kind_of_telemetry(name):
    assert _check().is_denied(name)


@pytest.mark.parametrize("name", ["opentelemetry-api", "anthropic", "httpx2", "pydantic",
                                  "keyring", "segmentation"])
def test_the_list_leaves_the_rest(name):
    assert not _check().is_denied(name)


def _dist(site: Path, name: str, version: str = "1.0") -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")


def test_the_build_check_refuses_telemetry_by_name_or_by_module(tmp_path):
    check = APPIMAGE / "no_telemetry_check.py"
    clean = tmp_path / "clean"
    _dist(clean, "anthropic")
    _dist(clean, "opentelemetry-api")
    (clean / "opentelemetry" / "trace").mkdir(parents=True)
    run = [sys.executable, "-I", str(check)]
    ok = subprocess.run([*run, str(clean)], capture_output=True, text=True, timeout=30)
    assert ok.returncode == 0, ok.stderr

    named = tmp_path / "named"
    _dist(named, "anthropic")
    _dist(named, "sentry-sdk", "2.1")
    out = subprocess.run([*run, str(named)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 1 and "sentry-sdk 2.1" in out.stderr

    hidden = tmp_path / "hidden"
    _dist(hidden, "anthropic")
    (hidden / "opentelemetry" / "exporter" / "otlp").mkdir(parents=True)
    out = subprocess.run([*run, str(hidden)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 1 and "opentelemetry/exporter" in out.stderr


def test_the_installed_packages_pass_the_build_check():
    import sysconfig
    site = Path(sysconfig.get_paths()["purelib"])
    assert _check().found(site) == []


def test_the_appimage_build_runs_the_check_on_what_it_installed():
    script = (APPIMAGE / "build.sh").read_text(encoding="utf-8")
    call = script.index('"$PKG/no_telemetry_check.py" "$SITE"')
    assert script.rindex('"${PIP[@]}"') < call < script.index('log "Trimming')
    assert "set -euo pipefail" in script
