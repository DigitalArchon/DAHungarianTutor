# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys

import pytest

from dateacher import config, netpolicy, paths


@pytest.mark.parametrize("url", [
    "https://example.org/x", "http://127.0.0.1:8765", "http://localhost:8765",
    "http://192.168.1.5", "http://10.0.0.2", "http://[::1]:8765", "http://anki.local",
    "http://abcdefghijklmnop.onion/x", "http://172.20.0.3", "http://169.254.1.1",
    "http://[fd00::5]", "http://[::ffff:192.168.0.9]",
])
def test_allowed(url):
    assert netpolicy.check_url(url) == url


@pytest.mark.parametrize("url", [
    "http://example.org", "http://8.8.8.8", "ftp://x", "x",
    # Not the user's own network, though Python's is_private says so:
    "http://192.0.2.1", "http://198.18.0.1", "http://100.64.0.1", "http://[2001:db8::1]",
])
def test_rejected_never_rewritten(url):
    with pytest.raises(netpolicy.InsecureURL):
        netpolicy.check_url(url)


def test_config_round_trip(tmp_path):
    cfg = config.Config()
    cfg.schedule.min_gap_minutes = 5
    cfg.ui.position = "top-left"
    config.save(cfg)
    if os.name != "nt":
        assert (paths.config_file().stat().st_mode & 0o777) == 0o600
    loaded = config.load()
    assert loaded.schedule.min_gap_minutes == 5
    assert loaded.ui.position == "top-left"


def test_expired_config_write_discards_its_temporary_file(tmp_path):
    path = tmp_path / "settings" / "config.toml"
    chosen = config.Config()
    chosen.learning.grammar_ratio = 0.45
    config.save(chosen, path)
    with pytest.raises(TimeoutError):
        config.save(config.Config(), path, deadline=0)
    assert config.load(path).learning.grammar_ratio == 0.45
    assert list(path.parent.iterdir()) == [path]


def test_bad_values_fall_back_to_defaults(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[schedule]\nmin_gap_minutes = "lots"\nactive_hours = "9-5"\n'
                    '[anki]\nconnect_url = "http://example.org:8765"\n[ui]\nautoplay_audio = 1\n')
    cfg = config.load(path)
    assert cfg.schedule.min_gap_minutes == 12
    assert cfg.schedule.active_hours == "09:00-01:00"
    assert cfg.anki.connect_url == "http://127.0.0.1:8765"
    assert cfg.ui.autoplay_audio is True


def test_an_old_limit_on_snoozed_lessons_is_ignored_and_gone_at_the_next_save(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[schedule]\nsnooze_minutes = 15\ndebt_cap = 3\n')
    cfg = config.load(path)
    assert cfg.schedule.snooze_minutes == 15 and not hasattr(cfg.schedule, "debt_cap")
    config.save(cfg, path)
    assert "debt_cap" not in path.read_text() and config.load(path) == cfg


@pytest.mark.parametrize("voices", ["[]", "[1, 2]", '[["hu_HU-imre-medium"]]', '["", "x"]'])
def test_voices_that_arent_names_fall_back_to_the_default(tmp_path, voices):
    path = tmp_path / "c.toml"
    path.write_text(f'[tts]\nengine = "piper"\nvoices = {voices}\nnanogpt_voices = []\n')
    cfg = config.load(path)
    assert cfg.tts.voices == config.TTS().voices
    assert cfg.tts.nanogpt_voices == []             # not in use: none chosen is fine


def test_unreadable_config_gives_defaults(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[[[ not toml")
    assert config.load(path) == config.Config()


def test_concurrent_first_opens_migrate_once(tmp_path):
    import concurrent.futures

    from dateacher import db
    path = tmp_path / "race.db"
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: db.connect(path, timeout=10).close(), range(8)))
    assert db.connect(path).execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


def test_course_items_are_added_without_touching_history(tmp_path):
    import sqlite3

    from dateacher import db
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("PRAGMA foreign_keys=ON")
    for script in db.MIGRATIONS[:7]:                     # a profile from before courses
        for statement in db._split(script):
            old.execute(statement)
    old.execute("PRAGMA user_version=7")
    old.execute("INSERT INTO vocab(key, hu, en, intro_order, created_at, updated_at) "
                "VALUES('ház', 'ház', 'house', 0, 'x', 'x')")
    old.execute("INSERT INTO items(kind, ref_id, direction) VALUES('vocab', 1, 'hu_en')")
    old.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(1, 'x', 'correct')")
    old.commit()
    old.close()
    conn = db.connect(path)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT count(*) FROM reviews").fetchone()[0] == 1
    conn.execute("INSERT INTO items(kind, ref_id, direction) VALUES('sentence', 1, 'hu_en')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO items(kind, ref_id, direction) VALUES('other', 1, '')")



def test_redirects_may_not_leave_https():
    import urllib.request

    from dateacher import netpolicy
    handler = netpolicy._SafeRedirects()
    req = urllib.request.Request("https://example.org/a")
    with pytest.raises(netpolicy.InsecureURL):
        handler.redirect_request(req, None, 301, "Moved", {}, "http://example.org/b")
    ok = handler.redirect_request(req, None, 301, "Moved", {}, "https://example.org/b")
    assert ok.full_url == "https://example.org/b"


def test_a_killed_process_is_not_waited_for_without_a_limit():
    import time

    from dateacher import proc
    started = time.monotonic()
    with pytest.raises(proc.TimedOut):
        proc.run([sys._base_executable, "-I", "-c", "import threading; threading.Event().wait(30)"],
                 timeout=0.3)
    assert time.monotonic() - started < 3
    echo = ("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); "
            "sys.stderr.buffer.write(b'err\\n')")
    done = proc.run([sys._base_executable, "-I", "-c", echo], timeout=5, input=b"hi")
    assert (done.returncode, done.stdout, done.stderr) == (0, b"hi", b"err\n")


def test_qt_requests_follow_only_redirects_netpolicy_allows(qapp, qtbot):
    import http.server
    import threading

    from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply

    from dateacher.gui import net

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/ok":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"fine")
                return
            self.send_response(302)
            where = ("http://example.org/" if self.path == "/away"
                     else f"http://127.0.0.1:{self.server.server_port}/ok")
            self.send_header("Location", where)
            self.end_headers()

        def log_message(self, *a):
            pass

    # Threaded, with a socket timeout: a connection Qt opens and doesn't use (it may, with
    # its pool warmed up by earlier tests) must not hold the server, or shutdown() waits
    # for ever.
    Handler.timeout = 2
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    manager = QNetworkAccessManager()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        local = net.checked(manager.get(net.request(f"{base}/here", 5000)))
        away = net.checked(manager.get(net.request(f"{base}/away", 5000)))
        qtbot.waitUntil(lambda: local.isFinished() and away.isFinished(), timeout=5000)
        assert local.error() == QNetworkReply.NetworkError.NoError
        assert bytes(local.readAll()) == b"fine"
        assert away.error() == QNetworkReply.NetworkError.OperationCanceledError
    finally:
        manager.deleteLater()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("url", [
    "http://192.168.1.50.:11434/v1",       # a dot after it: a name DNS answers for
    "http://127.0.0.1%2e.evil.com/v1", "http://evil.com%2f.local/v1",
    "http://evil.com%00.local/", "http://evil.com\\@localhost/", "http://evil.com%2f.onion/",
    "http://exam ple.local/", "http://127.0.0.1:99999/",
])
def test_odd_spellings_of_local_addresses_are_refused(url):
    with pytest.raises(netpolicy.InsecureURL):
        netpolicy.check_url(url)


def test_a_half_typed_address_is_refused_not_raised_and_the_app_still_starts(tmp_path):
    with pytest.raises(netpolicy.InsecureURL):
        netpolicy.check_url("http://[fd00::5")
    path = tmp_path / "c.toml"
    path.write_text('[anki]\nconnect_url = "http://[fd00::5"\n')
    assert config.load(path).anki.connect_url == "http://127.0.0.1:8765"


def test_a_refusal_never_quotes_a_password_in_the_address():
    with pytest.raises(netpolicy.InsecureURL) as caught:
        netpolicy.check_url("http://user:secret@example.com/v1")
    assert "secret" not in str(caught.value) and "example.com" in str(caught.value)
    assert netpolicy.shown("https://alice:pw@host/x") == "https://…@host/x"


def test_a_request_carrying_a_key_follows_no_redirect():
    import urllib.request
    handler = netpolicy._SafeRedirects()
    for header in ("Authorization", "Ocp-Apim-Subscription-Key"):
        req = urllib.request.Request("https://nano-gpt.com/api/v1/x",
                                     headers={header: "sk-secret"})
        with pytest.raises(netpolicy.RedirectRefused) as caught:
            handler.redirect_request(req, None, 302, "Found", {}, "https://elsewhere.example/")
        assert "sk-secret" not in str(caught.value)


def _stub(respond):
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 5

        def do_POST(self):
            self.server.seen.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            respond(self)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.seen = []
    # A short poll: shutdown() waits for it.
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    return server


def test_local_addresses_are_reached_directly_not_through_a_proxy(monkeypatch):
    import urllib.request

    def ok(h):
        h.send_response(200)
        h.send_header("Content-Length", "2")
        h.end_headers()
        h.wfile.write(b"ok")

    proxy, local = _stub(ok), _stub(ok)
    try:
        monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy.server_port}")
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.delenv("NO_PROXY", raising=False)
        req = urllib.request.Request(f"http://127.0.0.1:{local.server_port}/", data=b"{}")
        with netpolicy.urlopen(req, timeout=5) as response:
            assert response.read() == b"ok"
        assert local.seen == ["/"] and proxy.seen == []
    finally:
        for s in (proxy, local):
            s.shutdown()
            s.server_close()


def test_approved_redirect_discards_the_intermediate_body():
    import io
    import urllib.request

    reply = io.BytesIO(b"moved")
    request = urllib.request.Request("https://example.org/old")
    new = netpolicy._SafeRedirects().redirect_request(
        request, reply, 302, "Found", {}, "https://example.org/new")
    assert new.full_url == "https://example.org/new" and reply.closed


def test_a_reply_has_one_time_limit_however_slowly_it_trickles():
    import http.client
    import threading
    import time
    import urllib.request

    stop = threading.Event()

    def trickle(h):
        h.send_response(200)
        h.send_header("Content-Length", "1000")
        h.end_headers()
        try:
            while not stop.is_set():
                h.wfile.write(b"x")
                h.wfile.flush()
                stop.wait(0.05)
        except OSError:
            pass

    def cut_short(h):
        h.send_response(200)
        h.send_header("Content-Length", "1000")
        h.end_headers()
        h.wfile.write(b"RIFF" + b"\0" * 40)
        h.wfile.flush()
        h.close_connection = True

    slow, short = _stub(trickle), _stub(cut_short)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{slow.server_port}/", data=b"{}")
        started = time.monotonic()
        with netpolicy.urlopen(req, timeout=0.5) as response, pytest.raises(TimeoutError):
            netpolicy.read_all(response, time.monotonic() + 0.5, 1 << 20)
        assert time.monotonic() - started < 2       # each read alone never times out
        req = urllib.request.Request(f"http://127.0.0.1:{short.server_port}/", data=b"{}")
        with netpolicy.urlopen(req, timeout=5) as response, \
                pytest.raises(http.client.IncompleteRead):
            netpolicy.read_all(response, time.monotonic() + 5, 1 << 20)
    finally:
        stop.set()
        for s in (slow, short):
            s.shutdown()
            s.server_close()


def test_windows_https_still_verifies_hostname_and_certificate(monkeypatch):
    import ssl
    import urllib.request
    from types import SimpleNamespace

    import truststore

    monkeypatch.setattr(netpolicy, "sys", SimpleNamespace(platform="win32"))
    opener = netpolicy._build_opener()
    https, = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler)]
    assert isinstance(https._context, truststore.SSLContext)
    assert https._context.check_hostname
    assert https._context.verify_mode == ssl.CERT_REQUIRED
    assert any(isinstance(h, netpolicy._SafeRedirects) for h in opener.handlers)
