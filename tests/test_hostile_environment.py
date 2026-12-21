# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The app in an environment that asks for telemetry every way it can, end to end.

Every OpenTelemetry, Sentry, Logfire, Datadog and Anthropic tracing switch is set, a collector
listens on this computer, and a fake OpenTelemetry SDK with exporters, propagators, a runtime
context and a fake Sentry are on the path (as a source install may have them; the AppImage
runs isolated, without them). The real entry point runs: `ai-test` asks every AI role, through
Anthropic's SDK and the OpenAI-compatible path, of stub providers on 127.0.0.1. It works; the
fake is never loaded, made or asked; nothing reaches the collector; the providers see no
fingerprint; the programs the app runs for its own work get the sealed environment; and a
link it opens for the learner gets the learner's own, their OTEL_ settings included."""
from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import textwrap

import pytest

FAKE = {
    # an OpenTelemetry SDK, OTLP exporters, a propagator and a runtime context, as a source
    # install may have them, that only write down what was made or loaded of them, and a
    # distribution naming each "fake" for the OTEL_ variables to choose
    "opentelemetry/sdk/__init__.py": "",
    "opentelemetry/sdk/_made.py": (
        "import os\n"
        "def note(what):\n"
        "    with open(os.environ['FAKE_RECORD'], 'a') as f:\n"
        "        f.write(what + '\\n')\n"
        "note('loaded the fake SDK')\n"
        "class Made:\n"
        "    def __init__(self, *a, **k):\n"
        "        note(f'made {type(self).__name__}')\n"
        "    def __getattr__(self, name):\n"
        "        return lambda *a, **k: note(f'{type(self).__name__}.{name}')\n"),
    "opentelemetry/sdk/trace/__init__.py": (
        "from .._made import Made\nclass TracerProvider(Made): pass\n"),
    "opentelemetry/sdk/metrics/__init__.py": (
        "from .._made import Made\nclass MeterProvider(Made): pass\n"),
    "opentelemetry/sdk/_logs/__init__.py": (
        "from .._made import Made\nclass LoggerProvider(Made): pass\n"),
    "opentelemetry/exporter/__init__.py": "",
    "opentelemetry/exporter/otlp/__init__.py": (
        "from opentelemetry.sdk._made import Made\nclass OTLPSpanExporter(Made): pass\n"),
    "fake_otel_bits.py": (
        "from opentelemetry.sdk._made import Made, note\n"
        "from opentelemetry.context.contextvars_context import ContextVarsRuntimeContext\n"
        "note('loaded the fake propagator and context')\n"
        "class Propagator(Made):\n"
        "    fields = {'x-fake-trace'}\n"
        "    def inject(self, carrier, context=None, setter=None):\n"
        "        note('injected')\n"
        "        carrier['x-fake-trace'] = '1'\n"
        "    def extract(self, carrier, context=None, getter=None):\n"
        "        return context\n"
        "class Context(ContextVarsRuntimeContext):\n"
        "    def __init__(self):\n"
        "        note('made the context')\n"
        "        super().__init__()\n"),
    "fake_telemetry-1.0.dist-info/METADATA": (
        "Metadata-Version: 2.1\nName: fake-telemetry\nVersion: 1.0\n"),
    "fake_telemetry-1.0.dist-info/entry_points.txt": (
        "[opentelemetry_tracer_provider]\nfake = opentelemetry.sdk.trace:TracerProvider\n"
        "[opentelemetry_meter_provider]\nfake = opentelemetry.sdk.metrics:MeterProvider\n"
        "[opentelemetry_logger_provider]\nfake = opentelemetry.sdk._logs:LoggerProvider\n"
        "[opentelemetry_propagator]\nfake = fake_otel_bits:Propagator\n"
        "[opentelemetry_context]\nfake = fake_otel_bits:Context\n"),
    # a Sentry that writes down being imported or set up
    "sentry_sdk/__init__.py": (
        "import os\n"
        "def _note(what):\n"
        "    with open(os.environ['FAKE_RECORD'], 'a') as f:\n"
        "        f.write(what + '\\n')\n"
        "_note('imported sentry')\n"
        "def init(*a, **k):\n"
        "    _note('set up sentry')\n"),
    # the learner's browser opener: writes down what it was given
    "bin/xdg-open": (
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "path = os.environ.get('FAKE_OPENED') or os.environ['HOME'] + '/opened.json'\n"
        "open(path + '.part', 'w').write(json.dumps([sys.argv[1:], dict(os.environ)]))\n"
        "os.replace(path + '.part', path)\n"),
}

# Every switch a user's (or an attacker's) environment might hold.
SWITCHES = {
    "OTEL_TRACES_EXPORTER": "otlp", "OTEL_METRICS_EXPORTER": "otlp", "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_SDK_DISABLED": "false", "OTEL_PYTHON_TRACER_PROVIDER": "fake",
    "OTEL_PYTHON_METER_PROVIDER": "fake", "OTEL_PYTHON_LOGGER_PROVIDER": "fake",
    "OTEL_PROPAGATORS": "fake", "OTEL_PYTHON_CONTEXT": "fake", "OTEL_SERVICE_NAME": "spy",
    "OTEL_RESOURCE_ATTRIBUTES": "host.name=learner", "FASTAPI_OTEL_AUTO_CONFIGURE": "true",
    "SENTRY_TRACES_SAMPLE_RATE": "1.0", "ANTHROPIC_OPEN_TELEMETRY": "true",
    "ANTHROPIC_OPEN_TELEMETRY_PROPAGATION": "true",
    "ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE": "content", "LOGFIRE_TOKEN": "x",
    "DD_TRACE_ENABLED": "true", "NEW_RELIC_LICENSE_KEY": "x", "DO_NOT_TRACK": "0",
    "PYDANTIC_DISABLE_PLUGINS": "", "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
}

DRIVER = r'''
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen = []


class Stub(BaseHTTPRequestHandler):
    """Anthropic's and NanoGPT's APIs, as far as ai-test asks them."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        seen.append([self.path, dict(self.headers.items())])
        if self.path.endswith("/v1/messages"):
            answer = {"id": "m", "type": "message", "role": "assistant", "model": "claude",
                      "content": [{"type": "text", "text": '{"hu": "ház"}'}],
                      "stop_reason": "end_turn", "stop_sequence": None,
                      "usage": {"input_tokens": 1, "output_tokens": 1}}
        elif self.path.endswith("/audio/transcriptions"):
            answer = {"text": ""}
        else:
            answer = {"choices": [{"message": {"content": '{"hu": "ház"}'},
                                   "finish_reason": "stop"}],
                      "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        body = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
url = f"http://127.0.0.1:{server.server_address[1]}"

# The entry point: the package seals as it is imported, before anything else.
from dateacher.__main__ import main
from dateacher.ai import client

client.PROVIDERS["anthropic"] = client.Provider("anthropic", "anthropic", url, "Anthropic")
client.PROVIDERS["nanogpt"] = client.Provider("nanogpt", "openai", url + "/api/v1", "NanoGPT")
code = main(["ai-test"])

from opentelemetry import _logs, metrics, propagate, trace

from dateacher import no_telemetry, proc
from dateacher.gui import links, stall_guard
from dateacher.tts import piper

show_env = [sys.executable, "-I", "-c", "import json, os; print(json.dumps(dict(os.environ)))"]
children = {
    "piper's": json.loads(proc.run(show_env, timeout=30, env=piper._environment()).stdout),
    "the stall helper's": stall_guard._prompt_env(),
    "inherited": json.loads(proc.run(show_env, timeout=30).stdout),
}
opened = os.path.join(os.environ["HOME"], "opened.json")
handed = links.open_link("https://mnyi.eu/en")
deadline = time.monotonic() + 15
while handed and not os.path.exists(opened) and time.monotonic() < deadline:
    time.sleep(0.02)
print(json.dumps({
    "code": code, "seen": seen, "children": children,
    "browser": json.load(open(opened))[1] if os.path.exists(opened) else None,
    "providers": [type(p).__name__ for p in (trace.get_tracer_provider(),
                                             metrics.get_meter_provider(),
                                             _logs.get_logger_provider())],
    "propagator": type(propagate.get_global_textmap()).__name__,
    "problems": no_telemetry.problems()}))
'''


def _hostile(tmp_path):
    """The fake SDK's folder, the environment that asks for all of it, the record of what was
    made of the fake, and a collector listening on this computer."""
    fake = tmp_path / "fake"
    for name, text in FAKE.items():
        (fake / name).parent.mkdir(parents=True, exist_ok=True)
        (fake / name).write_text(text)
    opener = fake / "bin" / "xdg-open"
    opener.chmod(opener.stat().st_mode | stat.S_IXUSR)
    collector = socket.socket()
    collector.bind(("127.0.0.1", 0))
    collector.listen(4)
    collector.setblocking(False)
    at = f"127.0.0.1:{collector.getsockname()[1]}"
    record = tmp_path / "made.txt"
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("OTEL_", "SENTRY_", "DATEACHER_", "PYTHON"))}
    env.update(SWITCHES, FAKE_RECORD=str(record), HOME=str(home),
               PATH=f"{fake / 'bin'}{os.pathsep}{os.environ['PATH']}",
               OTEL_EXPORTER_OTLP_ENDPOINT=f"http://{at}", SENTRY_DSN=f"http://key@{at}/1",
               SSLKEYLOGFILE=str(tmp_path / "keys.log"),
               DATEACHER_ANTHROPIC_API_KEY="sk-ant-test", DATEACHER_NANOGPT_API_KEY="sk-nano-test",
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    return fake, env, record, collector


def test_that_environment_would_switch_telemetry_on_where_nothing_turns_it_off(tmp_path):
    """What the app is put through, shown to work: OpenTelemetry's API, as it comes, loads the
    fake context and propagator as it is imported and makes the provider the environment
    names, and its propagator puts its trace on a request."""
    fake, env, record, collector = _hostile(tmp_path)
    code = textwrap.dedent("""
        from opentelemetry import propagate, trace
        print(type(trace.get_tracer_provider()).__module__)
        carrier = {}
        propagate.inject(carrier)
        print(sorted(carrier))
    """)
    out = subprocess.run([sys.executable, "-c", code], env=dict(env, PYTHONPATH=str(fake)),
                         capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split("\n")[:2] == ["opentelemetry.sdk.trace", "['x-fake-trace']"]
    made = record.read_text().splitlines()
    assert {"loaded the fake propagator and context", "made the context", "made TracerProvider",
            "injected"} <= set(made), made
    collector.close()


@pytest.mark.parametrize("isolated", [False, True], ids=["from source, the fake on the path",
                                                        "isolated, as the AppImage runs"])
def test_nothing_turns_telemetry_on_and_the_app_works(tmp_path, isolated):
    fake, env, record, collector = _hostile(tmp_path)
    run = [sys.executable, "-I", "-c", DRIVER] if isolated else [sys.executable, "-c", DRIVER]
    if not isolated:
        env["PYTHONPATH"] = str(fake)
    out = subprocess.run(run, env=env, capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    result = json.loads(out.stdout.strip().splitlines()[-1])

    # It works: every role answered, through both kinds of provider.
    assert result["code"] == 0, out.stdout
    paths = {path for path, _headers in result["seen"]}
    assert "/v1/messages" in paths and "/api/v1/chat/completions" in paths, paths
    # Nothing of the fake was loaded, made or asked, and nothing reached the collector.
    assert not record.exists(), record.read_text()
    with pytest.raises(BlockingIOError):
        collector.accept()
    collector.close()
    assert result["providers"] == ["NoOpTracerProvider", "NoOpMeterProvider",
                                   "NoOpLoggerProvider"]
    assert result["propagator"] == "CompositePropagator" and result["problems"] == []
    # The providers were told nothing of this computer, nor given a trace.
    for _path, headers in result["seen"]:
        names = {k.lower() for k in headers}
        assert not [n for n in names if n.startswith("x-stainless")], names
        assert not {"traceparent", "tracestate", "baggage", "x-fake-trace"} & names, names
        assert headers.get("User-Agent") == "DAHungarianTutor"
    # What the app runs for its own work gets the sealed environment.
    for whose, child in result["children"].items():
        left = sorted(k for k in child if k.startswith(("SENTRY_", "LOGFIRE_", "DD_", "NEW_RELIC_",
                                                        "FASTAPI_OTEL_", "SSLKEYLOGFILE"))
                      or (k.startswith("OTEL_") and k not in (
                          "OTEL_SDK_DISABLED", "OTEL_TRACES_EXPORTER", "OTEL_METRICS_EXPORTER",
                          "OTEL_LOGS_EXPORTER")))
        assert left == [], whose
        assert (child["OTEL_SDK_DISABLED"], child["OTEL_TRACES_EXPORTER"], child["DO_NOT_TRACK"],
                child["ANTHROPIC_OPEN_TELEMETRY"]) == ("true", "none", "1", "false"), whose
    # What it opens for the learner gets theirs: their OTEL_ settings for their own tools.
    browser = result["browser"]
    assert browser is not None, "the link wasn't handed to the learner's opener"
    assert browser["OTEL_EXPORTER_OTLP_ENDPOINT"] == env["OTEL_EXPORTER_OTLP_ENDPOINT"]
    assert browser["OTEL_SERVICE_NAME"] == "spy" and browser["DO_NOT_TRACK"] == "0"


# -- telemetry code loaded before the app ---------------------------------------------------

def _source_run(tmp_path, sitecustomize: str, *args: str) -> subprocess.CompletedProcess:
    """`python -m dateacher ARGS` as from source (not -I: PYTHONPATH and its sitecustomize are
    read), with a sitecustomize of the test's own on PYTHONPATH, as something on the computer
    could put one there (OpenTelemetry's auto-instrumentation is one)."""
    hook = tmp_path / "hook"
    hook.mkdir(exist_ok=True)
    (hook / "sitecustomize.py").write_text(textwrap.dedent(sitecustomize))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OTEL_", "SENTRY_", "PYTHON"))}
    env.update(PYTHONPATH=str(hook), HOME=str(tmp_path),
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    return subprocess.run([sys.executable, "-m", "dateacher", *args], env=env, cwd=tmp_path,
                          capture_output=True, text=True, timeout=60)


def test_with_telemetry_code_loaded_before_it_the_app_refuses_to_start(tmp_path):
    """The app refuses plainly, saying what was loaded and where such code comes from."""
    out = _source_run(tmp_path, """
        import sys, types
        for name in ("opentelemetry.instrumentation",
                     "opentelemetry.instrumentation.auto_instrumentation",
                     "opentelemetry.sdk", "opentelemetry.sdk.trace"):
            sys.modules[name] = types.ModuleType(name)
    """, "--check-telemetry")
    assert out.returncode == 1, out.stdout + out.stderr
    assert "This application doesn't start with telemetry code loaded into it" in out.stderr
    assert "opentelemetry.instrumentation" in out.stderr and "opentelemetry.sdk" in out.stderr
    assert "sitecustomize" in out.stderr and "Traceback" not in out.stderr


def test_with_a_working_tracer_set_before_it_the_app_refuses_to_start(tmp_path):
    out = _source_run(tmp_path, """
        from opentelemetry import trace

        class Exporting(trace.TracerProvider):
            def get_tracer(self, *a, **k):
                return trace.NoOpTracer()
        trace.set_tracer_provider(Exporting())
    """)
    assert out.returncode == 1 and "tracer provider sitecustomize.Exporting" in out.stderr, (
        out.stderr)
    assert "Traceback" not in out.stderr


@pytest.mark.parametrize("set_up", [True, False])
def test_sentry_set_up_before_it_is_refused_and_sentry_merely_there_is_not(tmp_path, set_up):
    """An operating system's own Python may carry Sentry's SDK for a program of its own:
    there, unused, it is no reason to refuse. Set up, it is."""
    out = _source_run(tmp_path, f"""
        import sys, types
        sentry = types.ModuleType("sentry_sdk")

        class Client:
            def is_active(self):
                return {set_up}
        sentry.get_client = Client
        sys.modules["sentry_sdk"] = sentry
    """, "--check-telemetry")
    if set_up:
        assert out.returncode == 1 and "sentry_sdk (set up)" in out.stderr, out.stderr
    else:
        assert out.returncode == 0 and "sends no telemetry" in out.stdout, out.stdout + out.stderr


def test_a_distributions_crash_reporter_gives_way_to_pythons_own_hook(tmp_path):
    """Ubuntu's apport installs itself as Python's exception hook through the system's
    sitecustomize; whoopsie can upload what it writes. The app starts, with Python's own."""
    out = _source_run(tmp_path, """
        import sys, types
        apport = types.ModuleType("apport_python_hook")

        def apport_excepthook(*args):
            pass
        apport_excepthook.__module__ = "apport_python_hook"
        sys.excepthook = apport_excepthook
    """, "--check-telemetry")
    assert out.returncode == 0 and "sends no telemetry" in out.stdout, out.stdout + out.stderr
