# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sqlite3
import urllib.error
import zipfile
from datetime import UTC, datetime

import pytest
import zstandard

from conftest import core100, fsi, magyarok, note, top2000
from dateacher import lessons
from dateacher.anki import importer
from dateacher.anki.colpkg import Package, PackageError


def _pb_varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _pb_bytes(field, data):
    return _pb_varint(field << 3 | 2) + _pb_varint(len(data)) + data


def make_collection(path, legacy=False):
    """A tiny collection in Anki's schema 18 (new) or 11 (legacy JSON) layout."""
    db = sqlite3.connect(path)
    db.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold())
                        - (a.casefold() < b.casefold()))
    db.executescript("""
        CREATE TABLE notes (id INTEGER PRIMARY KEY, mid INTEGER, flds TEXT, tags TEXT);
        CREATE TABLE cards (id INTEGER PRIMARY KEY, nid INTEGER, did INTEGER, ord INTEGER,
                            type INTEGER, ivl INTEGER, reps INTEGER, lapses INTEGER);
        CREATE TABLE revlog (id INTEGER PRIMARY KEY, cid INTEGER, ease INTEGER,
                             type INTEGER, ivl INTEGER);
    """)
    if legacy:
        db.execute("CREATE TABLE col (models TEXT, decks TEXT)")
        db.execute("INSERT INTO col VALUES (?, ?)", (
            json.dumps({"7": {"name": "Basic", "flds": [{"name": "Back", "ord": 1},
                                                         {"name": "Front", "ord": 0}]}}),
            json.dumps({"1": {"name": "Hungarian::Lesson 1"}})))
    else:
        db.executescript("""
            CREATE TABLE notetypes (id INTEGER PRIMARY KEY, name TEXT COLLATE unicase);
            CREATE TABLE fields (ntid INTEGER, ord INTEGER, name TEXT);
            CREATE TABLE decks (id INTEGER PRIMARY KEY, name TEXT);
        """)
        db.execute("INSERT INTO notetypes VALUES (7, 'Basic')")
        db.executemany("INSERT INTO fields VALUES (7, ?, ?)", [(0, "Front"), (1, "Back")])
        db.execute("INSERT INTO decks VALUES (1, 'Hungarian\x1fLesson 1')")
    db.execute("INSERT INTO notes VALUES (100, 7, ?, ' t1 ')",
               ("kutya[sound:kutya.mp3]\x1fdog",))
    db.execute("INSERT INTO cards VALUES (1000, 100, 1, 0, 2, 3, 2, 0)")
    db.executemany("INSERT INTO revlog VALUES (?, 1000, ?, ?, ?)",
                   [(1_700_000_000_000, 3, 0, -600), (1_700_000_900_000, 3, 1, 3)])
    db.commit()
    db.close()


@pytest.mark.parametrize("legacy", [False, True])
def test_package_reads_notes_reviews_and_media(tmp_path, legacy):
    col = tmp_path / "col.sqlite"
    make_collection(col, legacy)
    pkg = tmp_path / ("x.apkg" if legacy else "x.colpkg")
    audio = b"ID3 fake mp3"
    with zipfile.ZipFile(pkg, "w") as z:
        if legacy:
            z.write(col, "collection.anki21")
            z.writestr("media", json.dumps({"0": "kutya.mp3"}))
            z.writestr("0", audio)
        else:
            cctx = zstandard.ZstdCompressor()
            z.writestr("collection.anki21b", cctx.compress(col.read_bytes()))
            z.writestr("collection.anki2", b"stub")
            z.writestr("meta", _pb_varint(1 << 3) + _pb_varint(3))
            entry = _pb_bytes(1, b"kutya.mp3") + _pb_varint(2 << 3) + _pb_varint(len(audio))
            z.writestr("media", cctx.compress(_pb_bytes(1, entry)))
            z.writestr("0", cctx.compress(audio))
    with Package(pkg) as p:
        notes = p.notes()
        assert p.media_bytes("kutya.mp3") == audio
        assert p.media_bytes("missing.mp3") is None
    (n,) = notes
    assert n.fields == {"Front": "kutya[sound:kutya.mp3]", "Back": "dog"}
    assert n.deck == "Hungarian::Lesson 1" and n.tags == ["t1"]
    assert [r.ease for r in n.cards[0].reviews] == [3, 3]


def test_not_a_package(tmp_path):
    bad = tmp_path / "x.colpkg"
    bad.write_bytes(b"nope")
    with pytest.raises(PackageError):
        Package(bad)


class Media:
    def __init__(self):
        self.asked = []

    def media_bytes(self, name):
        self.asked.append(name)
        return b"data:" + name.encode()


NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


def sample_notes():
    return [
        magyarok(1, "kutya", "~k, ~t, ~ja", "dog", "A kutya ugat.<br>The dog barks."),
        core100(2, "kutya", "dog", reviews=[(1_764_000_000_000, 3, 0, 1),
                                            (1_764_100_000_000, 3, 1, 4)]),
        top2000(3, "house", "ház"),
        fsi(4, "Jó napot kívánok!", "Good day!"),
    ]


def test_import_creates_words_items_media_and_seeds(conn, tmp_path):
    media = Media()
    r = importer.import_notes(conn, sample_notes(), media, tmp_path / "media", now=NOW)
    # Each deck keeps its own cards: kutya is in two decks, so it is two cards.
    assert (r.words_new, r.notes, r.seeded) == (4, 4, 1)
    rows = {(row["deck"], row["key"]): row for row in conn.execute("SELECT * FROM vocab")}
    assert set(rows) == {("MagyarOK+", "kutya"), ("Hungarian Core 100", "kutya"),
                         ("Hungarian top 2000", "ház"),
                         ("Hungarian FSI I Vocab and Basic Sentences (imported)",
                          "jó napot kívánok")}
    mok, core = rows["MagyarOK+", "kutya"], rows["Hungarian Core 100", "kutya"]
    assert mok["forms"] == "~k, ~t, ~ja" and core["forms"] == ""
    for kutya in (mok, core):
        audio = json.loads(kutya["audio"])
        assert len(audio) == 1 and (tmp_path / "media" / audio[0]).exists()
    # The Core 100 card's two Anki reviews seeded its own HU->EN; EN->HU waits to be
    # introduced, and the MagyarOK card has no history.
    items = {r["direction"]: r for r in conn.execute(
        "SELECT * FROM items WHERE ref_id=?", (core["id"],))}
    assert items["hu_en"]["fsrs_state"] and not items["en_hu"]["fsrs_state"]
    assert not conn.execute("SELECT 1 FROM items WHERE ref_id=? AND fsrs_state IS NOT NULL",
                            (mok["id"],)).fetchone()
    # A phrase gets HU->EN only.
    phrase = rows["Hungarian FSI I Vocab and Basic Sentences (imported)",
                  "jó napot kívánok"]["id"]
    assert [r[0] for r in conn.execute("SELECT direction FROM items WHERE ref_id=?",
                                       (phrase,))] == ["hu_en"]
    # Web pictures stay links until downloaded.
    assert json.loads(rows["Hungarian top 2000", "ház"]["images"]) == [
        "https://example.org/thumb/3_192square.jpg"]


def test_reimport_never_duplicates_and_keeps_known_and_own_reviews(conn, tmp_path):
    importer.import_notes(conn, sample_notes(), Media(), tmp_path / "media", now=NOW)
    kutya = conn.execute("SELECT id FROM vocab WHERE key='kutya' AND deck='MagyarOK+'"
                         ).fetchone()[0]
    lessons.set_known(conn, kutya, True)
    item = conn.execute("SELECT id, fsrs_state FROM items WHERE ref_id=? AND direction='hu_en'",
                        (kutya,)).fetchone()
    conn.execute("INSERT INTO reviews(item_id, shown_at, result) VALUES(?, ?, 'correct')",
                 (item[0], "2026-12-02T00:00:00+00:00"))
    conn.execute("UPDATE items SET fsrs_state='{\"mine\":1}' WHERE id=?", (item[0],))

    media = Media()
    r = importer.import_notes(conn, sample_notes()[:2], media, tmp_path / "media", now=NOW)
    assert r.words_new == 0 and media.asked  # a re-export may have replaced the bytes
    assert r.words_updated == 0 and r.media_copied == 0
    assert conn.execute("SELECT count(*) FROM vocab").fetchone()[0] == 4
    assert conn.execute("SELECT count(*) FROM vocab_sources").fetchone()[0] == 4
    assert conn.execute("SELECT known FROM vocab WHERE id=?", (kutya,)).fetchone()[0] == 1
    assert conn.execute("SELECT fsrs_state FROM items WHERE id=?",
                        (item[0],)).fetchone()[0] == '{"mine":1}'


def test_a_later_deck_with_the_same_word_is_a_card_of_its_own(conn, tmp_path):
    importer.import_notes(conn, [top2000(3, "house", "ház")], Media(), tmp_path / "m", now=NOW)
    importer.import_notes(conn, [magyarok(9, "ház", "~ak, ~at, ~a", "house, home")],
                          Media(), tmp_path / "m", now=NOW)
    rows = {r["deck"]: r for r in conn.execute("SELECT * FROM vocab WHERE key='ház'")}
    assert set(rows) == {"Hungarian top 2000", "MagyarOK+"}
    assert rows["MagyarOK+"]["forms"] == "~ak, ~at, ~a"
    assert "home" in json.loads(rows["MagyarOK+"]["meanings"])
    assert rows["Hungarian top 2000"]["forms"] == ""            # the first deck's is untouched
    assert "home" not in json.loads(rows["Hungarian top 2000"]["meanings"])


def test_download_pictures_records_success_and_failure(conn, tmp_path):
    importer.import_notes(conn, [top2000(3, "house", "ház"), top2000(5, "cat", "macska")],
                          Media(), tmp_path / "media", now=NOW)

    def fetch(url):
        if "3_" in url:
            return b"\x89PNG\r\n\x1a\nrest"
        raise OSError("timed out")

    assert importer.download_pictures(conn, tmp_path / "media", fetch=fetch) == (1, 1, 0)
    rows = dict(conn.execute("SELECT url, file FROM media_remote").fetchall())
    assert sum(1 for f in rows.values() if f and f.endswith(".png")) == 1
    # Only the failed one is tried again.
    tried = []
    importer.download_pictures(conn, tmp_path / "media", fetch=lambda u: tried.append(u) or b"x")
    assert len(tried) == 1 and "5_" in tried[0]


def _with_pictures(conn, tmp_path, count, host="example.org"):
    notes = [note(n, "Basic + Note", "Hungarian top 2000", {
        "Front": f"word{n} <i>(n)</i><br><img src='https://{host}/thumb/{n}_192square.jpg'>",
        "Back": f"szó{n}", "Note": "<br><br>"}) for n in range(1, count + 1)]
    importer.import_notes(conn, notes, Media(), tmp_path / "media", now=NOW)


def test_a_picture_server_that_does_not_answer_is_left_for_next_time(conn, tmp_path):
    _with_pictures(conn, tmp_path, 40)
    tried, said = [], []

    def silent(url):
        tried.append(url)
        raise urllib.error.URLError(TimeoutError("timed out"))

    got = importer.download_pictures(conn, tmp_path / "media", fetch=silent, workers=1,
                                     progress=lambda *a: said.append(a))
    assert len(tried) == importer.UNREACHABLE_AFTER                 # not 40 timeouts
    assert got == (0, importer.UNREACHABLE_AFTER - 1, 40 - importer.UNREACHABLE_AFTER + 1)
    assert said[0] == ("pictures", 0, 40) and said[-1] == ("pictures", 40, 40)
    # Next time every one is tried again, and the server is back.
    got = importer.download_pictures(conn, tmp_path / "media", workers=1,
                                     fetch=lambda u: b"\x89PNG\r\n\x1a\nrest")
    assert got == (40, 0, 0)


def test_a_server_that_answers_without_pictures_is_not_given_up_on(conn, tmp_path):
    _with_pictures(conn, tmp_path, 30)

    def missing(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    got = importer.download_pictures(conn, tmp_path / "media", fetch=missing, workers=1)
    assert got == (0, 30, 0)                                        # each one has its answer


def test_a_server_that_answers_now_and_then_is_kept(conn, tmp_path):
    _with_pictures(conn, tmp_path, 40)
    calls = []

    def flaky(url):
        calls.append(url)
        if len(calls) % 5:
            raise TimeoutError("timed out")
        return b"\x89PNG\r\n\x1a\nrest"

    got = importer.download_pictures(conn, tmp_path / "media", fetch=flaky, workers=1)
    assert got == (8, 32, 0) and len(calls) == 40


def test_no_pictures_to_fetch_says_nothing(conn, tmp_path):
    said = []
    assert importer.download_pictures(conn, tmp_path / "media",
                                      progress=lambda *a: said.append(a)) == (0, 0, 0)
    assert said == []


def test_plain_http_picture_is_refused():
    with pytest.raises(Exception, match="only https"):
        importer.fetch_picture("http://example.org/a.jpg")


def test_cancel_leaves_nothing_saved(conn, tmp_path):
    with pytest.raises(importer.Cancel):
        importer.import_notes(conn, sample_notes(), Media(), tmp_path / "m",
                              cancelled=lambda: True, now=NOW)
    assert conn.execute("SELECT count(*) FROM vocab").fetchone()[0] == 0


def test_anki_history_is_replayed_at_your_retention(tmp_path):
    from dateacher import config, db
    ms, day = int(NOW.timestamp() * 1000), 86_400_000
    note = magyarok(9, "alma", "~k", "apple",
                    reviews=[(ms - 30 * day, 3, 0, 1), (ms - 20 * day, 3, 1, 10)])
    due = {}
    for retention in (0.8, 0.97):
        cfg = config.Config()
        cfg.learning.desired_retention = retention
        config.save(cfg)                                     # as Settings would
        conn = db.connect(tmp_path / f"{retention}.db")
        importer.import_notes(conn, [note], Media(), tmp_path / "m", now=NOW)
        due[retention] = conn.execute("SELECT due_at FROM items WHERE direction='hu_en'"
                                      ).fetchone()[0]
        conn.close()
    assert due[0.8] > due[0.97]                              # less kept: longer gaps


def test_a_review_card_without_a_log_keeps_ankis_due_date(conn, tmp_path):
    created = 1_700_000_000                                  # the collection, in Unix seconds
    col = tmp_path / "col.sqlite"
    c = sqlite3.connect(col)
    c.executescript("""
        CREATE TABLE col (crt INTEGER, models TEXT, decks TEXT);
        CREATE TABLE notes (id INTEGER PRIMARY KEY, mid INTEGER, flds TEXT, tags TEXT);
        CREATE TABLE cards (id INTEGER PRIMARY KEY, nid INTEGER, did INTEGER, ord INTEGER,
                            type INTEGER, ivl INTEGER, reps INTEGER, lapses INTEGER,
                            due INTEGER);
        CREATE TABLE revlog (id INTEGER PRIMARY KEY, cid INTEGER, ease INTEGER,
                             type INTEGER, ivl INTEGER);
    """)
    c.execute("INSERT INTO col VALUES (?, ?, ?)", (created, json.dumps(
        {"7": {"name": "Basic", "flds": [{"name": "Front", "ord": 0},
                                          {"name": "Back", "ord": 1}]}}),
        json.dumps({"1": {"name": "Shared"}})))
    c.execute("INSERT INTO notes VALUES (100, 7, 'szilva\x1fplum', '')")
    c.execute("INSERT INTO cards VALUES (1000, 100, 1, 0, 2, 40, 5, 0, 400)")  # day 400
    c.commit()
    c.close()
    path = tmp_path / "x.apkg"
    with zipfile.ZipFile(path, "w") as z:
        z.write(col, "collection.anki21")
    anki_date = datetime.fromtimestamp(created + 400 * 86_400, UTC)
    with Package(path) as p:
        notes = p.notes()
    assert notes[0].cards[0].due == anki_date
    importer.import_notes(conn, notes, Media(), tmp_path / "m", now=NOW)
    assert conn.execute("SELECT due_at FROM items WHERE direction='hu_en'").fetchone()[0] == \
        anki_date.isoformat()


def test_decks_with_identical_media_names_keep_their_own_contents(conn, tmp_path):
    class Source:
        def __init__(self, value):
            self.value = value

        def media_bytes(self, name):
            return self.value + name.encode()

    def add(deck, hu, data):
        n = note(42, "Basic", deck, {"Hungarian": hu, "English": "meaning",
                                     "Audio": "[sound:same.mp3]",
                                     "Picture": '<img src="same.jpg">'})
        importer.import_notes(conn, [n], Source(data), tmp_path)

    def media(deck, hu, field):
        row = conn.execute(f"SELECT {field} FROM vocab WHERE deck=? AND hu=?",
                           (deck, hu)).fetchone()
        names = json.loads(row[0])
        return {(tmp_path / name).read_bytes() for name in names}

    add("A", "ház", b"a")
    add("B", "kutya", b"b")
    add("C", "ház", b"c")
    add("A", "ház", b"updated")
    add("D", "macska", b"d")
    for field, filename in (("audio", b"same.mp3"), ("images", b"same.jpg")):
        assert media("A", "ház", field) == {b"updated" + filename}
        assert media("C", "ház", field) == {b"c" + filename}
        assert media("B", "kutya", field) == {b"b" + filename}
        assert media("D", "macska", field) == {b"d" + filename}


def test_other_import_committing_during_media_read_keeps_both_recordings(conn, tmp_path):
    from contextlib import closing

    from dateacher import db

    class SecondDeck:
        def media_bytes(self, _):
            return b"second"

    class FirstDeck:
        def media_bytes(self, _):
            with closing(db.connect(tmp_path / "test.db")) as other:
                importer.import_notes(other, [magyarok(8, "ház", "", "house", deck="B")],
                                      SecondDeck(), tmp_path / "media")
            return b"first"

    importer.import_notes(conn, [magyarok(8, "ház", "", "house", deck="A")],
                          FirstDeck(), tmp_path / "media")
    for deck, data in (("A", b"first"), ("B", b"second")):
        names = json.loads(conn.execute("SELECT audio FROM vocab WHERE deck=? AND hu='ház'",
                                        (deck,)).fetchone()[0])
        assert {(tmp_path / "media" / name).read_bytes() for name in names} == {data}
