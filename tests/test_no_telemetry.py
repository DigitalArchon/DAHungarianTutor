# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""No telemetry, and nothing that can turn it on.

The shared module (no_telemetry.py, SealedLore's copy byte for byte) seals the process first,
before anything outside the standard library is imported. Anthropic's SDK traces its calls
through OpenTelemetry by default and sends the trace context with each request: the app's
client does neither. Checks of a whole process run in a process of their own, as
OpenTelemetry's global provider can be set only once."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dateacher"
MODULE = SRC / "no_telemetry.py"
SEALEDLORE = ROOT.parent / "SealedLore" / "src" / "sealedlore" / "no_telemetry.py"


# -- the module and where it runs ---------------------------------------------------------

@pytest.mark.skipif(not SEALEDLORE.is_file(),
                    reason="SealedLore's repository isn't beside this one")
def test_the_module_is_sealedlores_copy_byte_for_byte():
    """Every DA app carries the same copy: a change is made in SealedLore's first, then
    copied here as it is."""
    assert MODULE.read_bytes() == SEALEDLORE.read_bytes(), (
        "no_telemetry.py differs from SealedLore's: change SealedLore's copy first, then copy "
        "it here, byte for byte")


def test_the_module_imports_only_the_standard_library_at_module_level():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names = [a.name for node in tree.body if isinstance(node, ast.Import) for a in node.names]
    names += [node.module for node in tree.body
              if isinstance(node, ast.ImportFrom) and node.module != "__future__"]
    assert names and all(n.split(".")[0] in sys.stdlib_module_names for n in names), names


def test_the_package_seals_before_it_does_anything_else():
    """Every entry point imports the package first: the console commands, `python -m
    dateacher` (the AppImage, the Windows shortcut, the workers, the profile transfer and its
    restart) and the helpers (`-m dateacher.gui.stalled`, `-m dateacher.gui.restart`)."""
    tree = ast.parse((SRC / "__init__.py").read_text(encoding="utf-8"))
    body = [node for node in tree.body
            if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    assert [ast.unparse(node) for node in body[:2]] == ["from . import no_telemetry",
                                                        "no_telemetry.seal()"]


def test_the_entry_points_load_nothing_before_the_seal_and_start_sealed():
    """Run as the AppImage runs them (-I), with switches in the environment: once the entry
    modules are imported, the only code from outside the standard library is what the seal
    itself loaded (OpenTelemetry's API, to pin its providers), and the switches are gone."""
    code = textwrap.dedent("""
        import json, os, sys
        import dateacher
        first = {m.split(".")[0] for m in sys.modules} - set(sys.stdlib_module_names)
        import dateacher.__main__, dateacher.gui.stalled
        after = {m.split(".")[0] for m in sys.modules} - set(sys.stdlib_module_names)
        print(json.dumps([sorted(first), sorted(after - first),
                          sorted(k for k in os.environ if k.startswith(("OTEL_EXPORTER", "SENTRY")))
                          , os.environ.get("OTEL_SDK_DISABLED"), os.environ.get("DO_NOT_TRACK")]))
    """)
    env = dict(os.environ, OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:9", SENTRY_DSN="x",
               OTEL_SDK_DISABLED="false", DO_NOT_TRACK="0")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                         timeout=60, env=env)
    assert out.returncode == 0, out.stderr
    first, added, switches, disabled, dnt = json.loads(out.stdout.strip().splitlines()[-1])
    # sitecustomize: the Python this runs on may have one (a distribution's crash reporter)
    assert set(first) <= {"dateacher", "opentelemetry", "typing_extensions", "sitecustomize",
                          "__main__"}, first
    assert added == [] and switches == [] and (disabled, dnt) == ("true", "1")


def test_the_apps_own_programs_get_the_sealed_environment(monkeypatch):
    """Piper and the stall helper are part of the app's work: built by hand from this
    process's environment, theirs go through child_environment() too."""
    from dateacher import no_telemetry
    from dateacher.gui import stall_guard
    from dateacher.tts import piper
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("SENTRY_DSN", "http://key@127.0.0.1:9/1")
    monkeypatch.setenv("DO_NOT_TRACK", "0")
    for env in (piper._environment(), stall_guard._prompt_env()):
        assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in env and "SENTRY_DSN" not in env
        assert {k: env[k] for k in no_telemetry.OFF} == {
            k: v for k, (v, _why) in no_telemetry.OFF.items()}


def test_check_telemetry_says_nothing_could_send_any(tmp_path):
    env = dict(os.environ, OTEL_PYTHON_TRACER_PROVIDER="sdk_tracer_provider",
               SENTRY_TRACES_SAMPLE_RATE="1.0", LOGFIRE_TOKEN="x", DD_TRACE_ENABLED="true",
               ANTHROPIC_OPEN_TELEMETRY="true", SSLKEYLOGFILE=str(tmp_path / "keys"))
    out = subprocess.run([sys.executable, "-I", "-m", "dateacher", "--check-telemetry"],
                         capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "DAHungarianTutor sends no telemetry" in out.stdout


# -- Anthropic's tracing --------------------------------------------------------------------

TRACED = r'''
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dateacher  # sealed: OpenTelemetry's providers pinned to no-ops, the SDK's switches off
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


# As if a working provider had got in all the same, past the pin, and the SDK's switches were
# set again: the client's own option must keep it from tracing.
trace._TRACER_PROVIDER = Provider()
os.environ.update(ANTHROPIC_OPEN_TELEMETRY="true", ANTHROPIC_OPEN_TELEMETRY_PROPAGATION="true",
                  ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE="content")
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
    """With a tracer provider in place that would see any span (put there past the seal's
    pin), and the SDK's switches in the environment set to trace and record content, the
    app's client asks for no tracer, makes no span and sends no trace context. The SDK as it
    comes does all three, there."""
    out = subprocess.run([sys.executable, "-c", TRACED], capture_output=True, text=True,
                         timeout=60, cwd=tmp_path)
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
    """The shared module's list (no_telemetry.denied), over every lock."""
    from dateacher import no_telemetry
    found = {f"{lock.name}: {name}" for lock in LOCKS
             for name in no_telemetry.denied(_locked(lock))}
    assert found == set()


@pytest.mark.parametrize("name", [
    "opentelemetry-sdk", "opentelemetry_exporter_otlp_proto_http",
    "opentelemetry-instrumentation-httpx", "opentelemetry-distro", "sentry-sdk",
    "Sentry_SDK", "ddtrace", "newrelic", "logfire", "posthog", "mixpanel",
    "amplitude-analytics", "statsig", "segment-analytics-python", "analytics-python",
    "rollbar", "bugsnag", "applicationinsights", "opencensus-ext-azure",
    "azure-monitor-opentelemetry-exporter", "opentelemetry-resourcedetector-gcp", "airbrake",
    "raygun4py", "pyroscope-io", "honeycomb-beeline"])
def test_the_list_names_each_kind_of_telemetry(name):
    from dateacher import no_telemetry
    assert no_telemetry.denied([name]) == [name]


@pytest.mark.parametrize("name", ["opentelemetry-api", "anthropic", "httpx2", "pydantic",
                                  "keyring", "segmentation"])
def test_the_list_leaves_the_rest(name):
    from dateacher import no_telemetry
    assert no_telemetry.denied([name]) == []


def _dist(site: Path, name: str, version: str = "1.0") -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")


def _site(tmp_path, name: str) -> Path:
    """A site-packages with the app in it (its no_telemetry module) and anthropic."""
    site = tmp_path / name
    (site / "dateacher").mkdir(parents=True)
    (site / "dateacher" / "no_telemetry.py").write_bytes(MODULE.read_bytes())
    _dist(site, "DAHungarianTutor")
    _dist(site, "anthropic")
    return site


def test_the_build_check_refuses_telemetry_by_name_or_by_module(tmp_path):
    run = [sys.executable, "-I", str(APPIMAGE / "no_telemetry_check.py")]
    clean = _site(tmp_path, "clean")
    _dist(clean, "opentelemetry-api")
    (clean / "opentelemetry" / "trace").mkdir(parents=True)
    ok = subprocess.run([*run, str(clean)], capture_output=True, text=True, timeout=30)
    assert ok.returncode == 0 and "no telemetry packages" in ok.stdout, ok.stderr

    named = _site(tmp_path, "named")
    _dist(named, "sentry-sdk", "2.1")
    out = subprocess.run([*run, str(named)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 1 and "sentry-sdk 2.1" in out.stderr, out.stderr

    hidden = _site(tmp_path, "hidden")
    (hidden / "opentelemetry" / "exporter" / "otlp").mkdir(parents=True)
    (hidden / "posthog.py").write_text("")
    out = subprocess.run([*run, str(hidden)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 1, out.stderr
    assert "opentelemetry.exporter (a module)" in out.stderr and "posthog (a module)" in out.stderr

    bare = tmp_path / "bare"                      # no app in it: nothing to check against
    bare.mkdir()
    out = subprocess.run([*run, str(bare)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 2


def test_the_installed_packages_pass_the_build_check():
    import sysconfig
    check = _check()
    assert check.found(Path(sysconfig.get_paths()["purelib"]), MODULE) == []


def test_the_appimage_build_runs_the_check_on_what_it_installed():
    script = (APPIMAGE / "build.sh").read_text(encoding="utf-8")
    call = script.index('"$PKG/no_telemetry_check.py" "$SITE"')
    assert script.rindex('"${PIP[@]}"') < call < script.index('log "Trimming')
    assert "set -euo pipefail" in script
