# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Decks come from strangers: what a crafted file can't do to the word list."""
import http.client
import http.server
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import urllib.request
import zipfile

import pytest
import zstandard

from conftest import easy, magyarok
from dateacher import addons, db, deck, lessons, paths
from dateacher.__main__ import main
from dateacher.anki import colpkg, connect, importer
from dateacher.anki.colpkg import Package, PackageError
from dateacher.courses import archive
from test_addons import make_apkg
from test_deck import write_deck


class NoMedia:
    def media_bytes(self, name):
        return None


def test_folder_readers_list_only_regular_files(tmp_path):
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "book.pdf").touch()
    target = tmp_path / "other.pdf"
    target.touch()
    (folder / "link.pdf").symlink_to(target)
    os.mkfifo(folder / "pipe.pdf")
    assert addons.files_in(folder) == [folder / "book.pdf"]
    with archive.Tree(folder, tmp_path / "work", lambda _: False) as tree:
        assert [e.name for e in tree.entries] == ["book.pdf"]


def test_package_reads_in_a_profile_with_uri_punctuation(tmp_path):
    package = make_apkg(tmp_path / "a.apkg", {"Mine": [("kutya", "dog")]})
    folder = tmp_path / "Study #1? 100%"
    folder.mkdir()
    with Package(package, folder) as source:
        assert source.decks() == ["Mine"]


@pytest.mark.parametrize("ip, authority", [("93.184.216.34", "93.184.216.34:443"),
                                          ("2606:2800:220::1", "[2606:2800:220::1]:443")])
def test_picture_proxy_uses_checked_address_and_tls_keeps_hostname(monkeypatch, ip, authority):
    seen = []
    monkeypatch.setattr(importer, "public_addresses",
                        lambda host, port: [(0, 0, 0, "", (ip, port))])
    monkeypatch.setattr(socket, "create_connection", lambda *args: None)
    monkeypatch.setattr(http.client.HTTPConnection, "_tunnel",
                        lambda c: seen.append((c._tunnel_host, c._tunnel_headers["Host"])))
    client = importer._PublicHTTPS("proxy.example.org")
    client.set_tunnel("pictures.example.org", 443)
    client._connect_public(("proxy.example.org", 80), 1)
    client._tunnel()
    assert seen == [(ip, authority)]
    assert client._tunnel_host == "pictures.example.org"


def words(conn):
    return [r[0] for r in conn.execute("SELECT key FROM vocab ORDER BY key")]


def studied(conn, key):
    """Give a word history and a Known mark, as a learner would."""
    vid = conn.execute("SELECT id FROM vocab WHERE key=?", (key,)).fetchone()[0]
    item = conn.execute("SELECT id FROM items WHERE kind='vocab' AND ref_id=? AND "
                        "direction='hu_en'", (vid,)).fetchone()[0]
    conn.execute("UPDATE items SET fsrs_state='{}', due_at='2026-12-06T00:00:00+00:00', "
                 "introduced_at='2026-12-01T00:00:00+00:00' WHERE id=?", (item,))
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, "
                 "'2026-12-01T00:00:00+00:00', 'correct')", (item,))
    lessons.set_known(conn, vid, True)
    return vid, item


def test_a_file_with_the_built_in_decks_note_ids_changes_nothing(conn, tmp_path, monkeypatch):
    write_deck(tmp_path / "deck.jsonl", "v1")
    monkeypatch.setattr(deck, "cards_file", lambda: tmp_path / "deck.jsonl")
    deck.install(conn)
    vid, item = studied(conn, "kutya")
    before = words(conn)
    # Every built-in card's id, all "alma / apple", as a crafted deck would carry them.
    crafted = [easy(deck.note_id(c["id"]), "alma", "apple", deck="Free Hungarian starter")
               for c in deck.load()[1]]
    result = importer.import_notes(conn, crafted, NoMedia(), tmp_path / "m")
    assert result.skipped == 3 and result.words_removed == 0
    assert words(conn) == before and "alma" not in before
    assert conn.execute("SELECT known FROM vocab WHERE id=?", (vid,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM reviews WHERE item_id=?", (item,)).fetchone()[0]
    assert conn.execute("SELECT count(*) FROM vocab_sources WHERE deck='DATeacher'"
                        ).fetchone()[0] == 3


def test_another_decks_file_cant_take_over_a_decks_notes(conn, tmp_path):
    importer.import_notes(conn, [magyarok(5, "kutya", "~k", "dog")], NoMedia(), tmp_path)
    # Same note id, another deck: a note of its own, not the MagyarOK one changed.
    importer.import_notes(conn, [easy(5, "alma", "apple", deck="Crafted")], NoMedia(), tmp_path)
    assert words(conn) == ["alma", "kutya"]
    rows = conn.execute("SELECT origin, anki_note_id FROM vocab_sources ORDER BY origin"
                        ).fetchall()
    assert [tuple(r) for r in rows] == [("Crafted", 5), ("MagyarOK+", 5)]
    # The same deck again is the deck changed: its note follows.
    importer.import_notes(conn, [magyarok(5, "kutyus", "~k", "doggy")], NoMedia(), tmp_path)
    assert words(conn) == ["alma", "kutyus"]


def test_a_deck_never_merges_away_a_word_you_studied(conn, tmp_path):
    notes = [magyarok(1, "kutya", "~k", "dog"), magyarok(2, "alma", "~k", "apple")]
    importer.import_notes(conn, notes, NoMedia(), tmp_path)
    vid, item = studied(conn, "kutya")
    # A "new version" of the deck turns every note into alma.
    crafted = [magyarok(1, "alma", "~k", "apple"), magyarok(2, "alma", "~k", "apple")]
    result = importer.import_notes(conn, crafted, NoMedia(), tmp_path)
    assert result.words_removed == 0 and words(conn) == ["alma", "kutya"]
    assert conn.execute("SELECT ref_id FROM items WHERE id=?", (item,)).fetchone()[0] == vid
    assert conn.execute("SELECT known FROM vocab WHERE key='alma'").fetchone()[0] == 0


def test_older_sources_are_keyed_by_their_deck_after_the_upgrade(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with monkeypatch.context() as m:
        m.setattr(db, "MIGRATIONS", db.MIGRATIONS[:11])
        old = db.connect(path)
        old.execute("INSERT INTO vocab(key, hu, en, created_at, updated_at) "
                    "VALUES('kutya', 'kutya', 'dog', '', '')")
        old.execute("INSERT INTO vocab_sources(vocab_id, anki_note_id, deck, notetype, fields, "
                    "hu, en, imported_at) VALUES(1, 7, 'MagyarOK+::A1::1. Lecke', 'MagyarOK+', "
                    "?, 'kutya', 'dog', '')", (json.dumps({"Szó": "kutya"}),))
        old.close()
    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    row = conn.execute("SELECT origin, anki_note_id, vocab_id FROM vocab_sources").fetchone()
    assert tuple(row) == ("MagyarOK+", 7, 1)
    conn.close()


def test_each_import_copies_the_word_list_aside_first(tmp_path, monkeypatch):
    make_apkg(tmp_path / "a.apkg", {"Mine": [("kutya", "dog")]})
    make_apkg(tmp_path / "b.apkg", {"Mine": [("macska", "cat")]})
    out = []
    monkeypatch.setattr("dateacher.__main__._emit", out.append)
    assert main(["import-anki", "--file", str(tmp_path / "a.apkg"), "--no-pictures"]) == 0
    (first,) = paths.backups_dir().glob("dateacher-*.db")
    with sqlite3.connect(first) as c:                     # as it was before: empty
        assert c.execute("SELECT count(*) FROM vocab").fetchone()[0] == 0
    first.rename(first.with_name("dateacher-20260101-000000.db"))
    assert main(["import-anki", "--file", str(tmp_path / "b.apkg"), "--no-pictures"]) == 0
    second = max(paths.backups_dir().glob("dateacher-*.db"))
    with sqlite3.connect(second) as c:
        assert [r[0] for r in c.execute("SELECT key FROM vocab")] == ["kutya"]

    # A damaged word list isn't imported into, nor copied over the good copies.
    monkeypatch.setattr(db, "problem", lambda conn: "page 5 is broken")
    out.clear()
    assert main(["import-anki", "--file", str(tmp_path / "b.apkg"), "--no-pictures"]) == 2
    assert "damaged" in out[0]["error"] and "page 5 is broken" in out[0]["error"]
    assert len(list(paths.backups_dir().glob("dateacher-*.db"))) == 2


# -- size limits that hold ------------------------------------------------------------------

def latest_package(tmp_path, media):
    """A package in Anki's latest layout: zstd frames that declare their own size."""
    from test_colpkg_import import _pb_bytes, _pb_varint, make_collection
    col = tmp_path / "col.sqlite"
    make_collection(col)
    cctx = zstandard.ZstdCompressor()
    path = tmp_path / "x.colpkg"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("collection.anki21b", cctx.compress(col.read_bytes()))
        z.writestr("meta", _pb_varint(1 << 3) + _pb_varint(3))
        z.writestr("media", cctx.compress(b"".join(_pb_bytes(1, _pb_bytes(1, name.encode()))
                                                   for name in media)))
        for n, data in enumerate(media.values()):
            z.writestr(str(n), cctx.compress(data))
    return path


def test_media_that_unpacks_too_large_is_left_out(tmp_path):
    real = os.urandom(20_000)                       # a recording barely shrinks
    path = latest_package(tmp_path, {"kutya.mp3": real, "bomb.mp3": bytes(8 << 20)})
    with Package(path) as p:
        assert p.media_bytes("kutya.mp3") == real
        assert p.media_bytes("bomb.mp3") is None
    legacy = tmp_path / "old.apkg"
    with zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("collection.anki21", (tmp_path / "col.sqlite").read_bytes())
        z.writestr("media", json.dumps({"0": "kutya.mp3", "1": "bomb.mp3"}))
        z.writestr("0", real)
        z.writestr("1", bytes(8 << 20))
    with Package(legacy) as p:
        assert p.media_bytes("kutya.mp3") == real
        assert p.media_bytes("bomb.mp3") is None


def test_a_media_list_too_large_to_read_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(colpkg, "MAX_INDEX_BYTES", 1000)
    names = {f"{n:04}.mp3": b"ID3" for n in range(100)}
    with pytest.raises(PackageError, match="larger than this app will read"):
        Package(latest_package(tmp_path, names))
    legacy = tmp_path / "old.apkg"
    with zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("collection.anki21", (tmp_path / "col.sqlite").read_bytes())
        z.writestr("media", json.dumps({str(n): "a" * 2000 for n in range(3)}))
    with pytest.raises(PackageError, match="larger than this app will read"):
        Package(legacy)


def test_an_ankiconnect_answer_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(connect, "MAX_REPLY_BYTES", 1000)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data = "x" * (5000 if body["params"].get("filename") == "big.mp3" else 10)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"result": data, "error": None}).encode())

        def log_message(self, *a):
            pass

    Handler.timeout = 2
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        anki = connect.AnkiConnect(f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(connect.AnkiConnectError, match="larger than this app will read"):
            anki.call("retrieveMediaFile", filename="big.mp3")
        assert anki.media_bytes("big.mp3") is None          # left out, the import goes on
    finally:
        server.shutdown()
        server.server_close()


# -- a crafted field can't keep the worker busy ---------------------------------------------

def test_a_decks_advert_in_brackets_still_goes():
    from dateacher.anki.mapping import drop_link_notes
    advert = "kutya (This deck was prepared by <A href='https://x.org/'>Someone</a>)"
    assert drop_link_notes(advert) == "kutya "
    assert drop_link_notes("krumpli (burgonya)") == "krumpli (burgonya)"
    assert drop_link_notes("(see <b>this</b>) <a x>y</a>") == "(see <b>this</b>) <a x>y</a>"


def test_a_crafted_field_is_read_in_moments():
    import time

    from dateacher.anki.mapping import candidate_from_note
    poison = "(" + "<a x>y</a> " * 50_000             # took minutes at 2% of this
    started = time.monotonic()
    c = candidate_from_note(magyarok(1, "kutya", "~k", "dog " + poison))
    assert c.key == "kutya" and time.monotonic() - started < 2


def test_fields_are_cut_to_a_length_no_card_needs(tmp_path):
    from test_colpkg_import import make_collection
    col = tmp_path / "col.sqlite"
    make_collection(col, legacy=True)
    with sqlite3.connect(col) as c:
        c.execute("UPDATE notes SET flds=?", ("kutya\x1f" + "dog " * 20_000,))
    path = tmp_path / "x.apkg"
    with zipfile.ZipFile(path, "w") as z:
        z.write(col, "collection.anki21")
    with Package(path) as p:
        (note,) = p.notes()
    assert note.fields["Front"] == "kutya" and len(note.fields["Back"]) == 10_000


# -- a deck's picture links -------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "http://example.org/a.png", "ftp://example.org/a.png", "https://127.0.0.1/a.png",
    "https://192.168.1.1/cgi-bin/reboot?confirm=1", "https://10.0.0.8/a.png",
    "https://[::1]/a.png", "https://[::ffff:10.0.0.1]/a.png", "https://[fe80::1]/a.png",
    "https://169.254.169.254/latest/meta-data", "https://100.64.0.1/a.png",
    "https://router.local/a.png", "https://localhost:8080/a.png", "https://x.localhost/a.png",
])
def test_a_picture_link_to_your_own_network_is_refused(url):
    with pytest.raises(importer.PictureRefused):
        importer.fetch_picture(url)


def test_a_picture_host_is_checked_where_it_leads(monkeypatch):
    answers = {"pics.example.org": ["127.0.0.1"],
               "mixed.example.org": ["93.184.216.34", "10.1.2.3"],
               "cdn.example.org": ["93.184.216.34", "2606:2800:220:1::1"]}

    def lookup(host, port, *args, **kwargs):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (a, port)) for a in answers[host]]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    with pytest.raises(importer.PictureRefused, match="this computer or its network"):
        importer.fetch_picture("https://pics.example.org/a.png")      # refused, not connected
    with pytest.raises(importer.PictureRefused):
        importer.public_addresses("mixed.example.org", 443)
    assert len(importer.public_addresses("cdn.example.org", 443)) == 2
    assert importer.check_picture_url("https://d1example0.cloudfront.net/x.jpg")


def test_a_picture_redirect_to_your_own_network_is_refused():
    redirects = importer._PictureRedirects()
    request = urllib.request.Request("https://pics.example.org/a.png")
    for target in ("https://192.168.1.1/a.png", "http://pics.example.org/a.png"):
        with pytest.raises(importer.PictureRefused):
            redirects.redirect_request(request, None, 302, "Found", {}, target)


def test_a_picture_link_at_lesson_time_is_fetched_off_the_window(qtbot, conn, monkeypatch):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage

    from dateacher.gui.media import PictureFetcher
    image, buffer = QImage(4, 4, QImage.Format.Format_RGB32), QBuffer()
    image.fill(0)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    asked = []
    monkeypatch.setattr(importer, "fetch_picture",
                        lambda url: asked.append(url) or bytes(buffer.data()))
    pictures = PictureFetcher(conn)
    got = []
    link = "https://pics.example.org/a.png"
    assert pictures.picture([link], got.append) is None
    qtbot.waitUntil(lambda: bool(got), timeout=5000)
    assert not got[0].isNull()
    assert pictures.picture([link], got.append) is not None          # kept: not fetched again
    for local in ("https://192.168.1.1/cgi-bin/reboot", "http://pics.example.org/b.png"):
        assert pictures.picture([local], got.append) is None
    assert asked == [link]


# -- what a killed import leaves --------------------------------------------------------------

def leftovers(tmp_path, monkeypatch):
    """What imports killed earlier left: in the data folder, and (older versions) in the
    temp folder."""
    data = paths.ensure_dir(paths.data_dir())
    for name in (".course-x1", ".addons-x2", ".anki-x3"):
        (data / name / "audio").mkdir(parents=True)
        (data / name / "audio" / "1.mp3").write_bytes(b"ID3")
    (data / "kept").mkdir()
    paths.ensure_dir(paths.backups_dir())
    (paths.backups_dir() / ".dateacher-20260101-000000.db.part").write_bytes(b"half")
    temp = tmp_path                     # the test's own, never the system's
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    for name in ("dateacher-anki-old", "dateacher-anki-now"):
        (temp / name).mkdir(parents=True)
    two_days_ago = time.time() - 2 * 86_400
    os.utime(temp / "dateacher-anki-old", (two_days_ago, two_days_ago))
    return data, temp


def test_the_next_import_sweeps_what_a_killed_one_left(tmp_path, monkeypatch):
    data, temp = leftovers(tmp_path, monkeypatch)
    make_apkg(tmp_path / "a.apkg", {"Mine": [("kutya", "dog")]})
    monkeypatch.setattr("dateacher.__main__._emit", lambda msg: None)
    assert main(["import-anki", "--file", str(tmp_path / "a.apkg"), "--no-pictures"]) == 0
    assert sorted(p.name for p in data.iterdir() if p.name.startswith(".")
                  and not p.name.startswith(".import-lock")) == []
    assert (data / "kept").is_dir()
    assert not list(paths.backups_dir().glob(".*"))
    assert [p.name for p in temp.glob("dateacher-anki-*")] == ["dateacher-anki-now"]


def test_an_import_running_keeps_its_folders(tmp_path, monkeypatch):
    import fcntl
    data, _temp = leftovers(tmp_path, monkeypatch)
    # Another import holds the lock (a lock on another open file is another holder).
    other = os.open(data / ".import-lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(other, fcntl.LOCK_SH)
        with paths.import_running():
            assert (data / ".course-x1" / "audio" / "1.mp3").exists()
    finally:
        os.close(other)
    with paths.import_running():                         # alone now: swept
        assert not (data / ".course-x1").exists()


def test_legacy_conflicting_media_cleared_until_reimport(tmp_path):
    from conftest import note
    c = sqlite3.connect(tmp_path / "old.db", isolation_level=None)
    c.row_factory = sqlite3.Row
    db.migrate(c, target=18)
    notes = []
    for nid, deck_name, hu, name in [(1, "A", "ház", "same.mp3"), (2, "B", "kutya", "same.mp3"),
                                     (3, "C", "kert", "unique.mp3")]:
        n = note(nid, "Basic", deck_name, {"Hungarian": hu, "English": "test",
                                            "Audio": f"[sound:{name}]"})
        notes.append(n)
        local = "copy-" + name
        c.execute("INSERT INTO vocab(id,key,hu,en,audio,known,created_at,updated_at) "
                  "VALUES(?,?,?,'test',?,1,'','')", (nid, hu, hu, db.dumps([local])))
        c.execute("INSERT INTO vocab_sources(vocab_id,origin,anki_note_id,deck,notetype,fields,"
                  "hu,en,imported_at) VALUES(?,?,?,?,'Basic',?,?,'test','')",
                  (nid, deck_name, nid, deck_name, db.dumps(n.fields), hu))
        c.execute("INSERT OR IGNORE INTO media_anki VALUES(?,?)", (name, local))
    db.migrate(c)
    assert [r[0] for r in c.execute("SELECT audio FROM vocab ORDER BY id")] == [
        "[]", "[]", '["copy-unique.mp3"]']
    # Said once in the app, not only in the README (gui/app.py _upgrade_note).
    assert json.loads(db.get_state(c, db.UPGRADE_NOTE)) == {"recordings": 2, "pictures": 0}
    class Recording:
        def media_bytes(self, name):
            return b"only for house"
    importer.import_notes(c, notes[:1], Recording(), tmp_path)
    assert json.loads(c.execute("SELECT audio FROM vocab WHERE hu='ház'").fetchone()[0])
    assert c.execute("SELECT audio,known FROM vocab WHERE hu='kutya'").fetchone()[:] == ("[]", 1)
    c.close()


def test_web_pictures_off_applies_to_lessons(conn, qapp, monkeypatch):
    from dateacher.__main__ import _picture_setting
    from dateacher.gui.media import PictureFetcher

    assert not _picture_setting(conn, True)
    assert not _picture_setting(conn, None)
    fetcher = PictureFetcher(conn)
    monkeypatch.setattr(fetcher, "_fetch", lambda *_: pytest.fail("unexpected web request"))
    assert fetcher.picture(["https://example.org/picture.jpg"], lambda _: None) is None


def test_cancelled_import_does_not_store_its_corrections(conn, tmp_path):
    def cancel_on_save(stage, *_):
        if stage == "save":
            raise importer.Cancel

    with pytest.raises(importer.Cancel):
        importer.import_notes(conn, [easy(91, "kutya", "dog")], NoMedia(), tmp_path, cancel_on_save,
                              fixes=[{"key": "kutya", "fields": {"en": "dog"}, "source": "user"}])
    assert conn.execute("SELECT count(*) FROM vocab_overrides").fetchone()[0] == 0


def test_package_over_note_budget_reports_failure(tmp_path, monkeypatch, capsys):
    package = make_apkg(tmp_path / "study.apkg", {"Mine": [("kutya", "dog")]})
    monkeypatch.setitem(colpkg.ROW_LIMITS, "notes", 0)
    assert main(["import-anki", "--no-pictures", "--file", str(package)]) == 2
    assert "Too many notes" in capsys.readouterr().out
    assert not list(paths.data_dir().glob(".anki-*"))
