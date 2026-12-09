# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""AnkiConnect (anki/connect.py) against a stub on loopback that answers as the add-on does."""
from __future__ import annotations

import base64
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dateacher import netpolicy
from dateacher.anki import connect
from dateacher.anki.connect import AnkiConnect, AnkiConnectError


class Stub:
    """AnkiConnect on 127.0.0.1: each action answers from `actions` (a function of the
    params, or a whole reply to send as it is); every request is kept in `calls`."""

    def __init__(self):
        self.actions: dict = {}
        self.calls: list[dict] = []
        self.release = threading.Event()        # set: a held request may answer
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.calls.append(body)
                answer = stub.actions.get(body["action"])
                if answer == "hold":
                    stub.release.wait(10)
                    return
                if callable(answer):
                    data = json.dumps({"result": answer(**body["params"]), "error": None})
                elif isinstance(answer, bytes):
                    data = answer.decode()
                else:
                    data = json.dumps(answer if answer is not None
                                      else {"result": None, "error": "unsupported action"})
                payload = data.encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        # Polled often, so that shutdown() returns at once rather than after the
        # default half second.
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,),
                                       daemon=True)
        self.thread.start()

    def stop(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def anki():
    stub = Stub()
    yield stub
    stub.stop()


def note_info(nid, front, back, cards, model="Basic"):
    return {"noteId": nid, "modelName": model, "tags": ["t"], "cards": cards,
            "fields": {"Back": {"value": back, "order": 1},
                       "Front": {"value": front, "order": 0}}}


def test_every_call_names_the_action_and_the_api_version(anki):
    anki.actions["version"] = lambda: 6
    anki.actions["deckNames"] = lambda: ["Magyar", "Default"]
    client = AnkiConnect(anki.url)
    assert client.version() == 6
    assert client.decks() == ["Default", "Magyar"]
    assert anki.calls[0] == {"action": "version", "version": connect.API_VERSION, "params": {}}


def test_notes_come_with_their_cards_and_reviews_in_order(anki, monkeypatch):
    monkeypatch.setattr(connect, "CHUNK", 2)             # three notes: two chunks each
    anki.actions["findNotes"] = lambda query: [1, 2, 3]
    anki.actions["notesInfo"] = lambda notes: [
        note_info(n, f"szó{n}", f"word{n}", [n * 10, n * 10 + 1] if n == 1 else [n * 10])
        for n in notes]
    anki.actions["cardsInfo"] = lambda cards: [
        {"cardId": c, "ord": c % 10, "deckName": "Magyar", "type": 2, "interval": 3,
         "reps": 4, "lapses": 1} for c in cards]
    anki.actions["getReviewsOfCards"] = lambda cards: {
        str(c): [{"id": 2000, "ease": 3, "type": 1, "ivl": 3},
                 {"id": 1000, "ease": 1, "type": 0, "ivl": 1}] for c in cards}
    progress = []
    notes = AnkiConnect(anki.url).notes("deck:Magyar", progress=lambda d, t: progress.append(d))

    assert [n.note_id for n in notes] == [1, 2, 3]
    first = notes[0]
    assert list(first.fields) == ["Front", "Back"]             # in the note type's order
    assert first.fields["Front"] == "szó1" and first.tags == ["t"]
    assert [c.card_id for c in first.cards] == [10, 11]        # by ord
    assert first.cards[0].deck == "Magyar" and first.cards[0].ivl == 3
    assert [r.at_ms for r in first.cards[0].reviews] == [1000, 2000]   # oldest first
    assert progress == [2, 3]
    assert anki.calls[0]["params"] == {"query": "deck:Magyar"}
    assert [len(c["params"]["notes"]) for c in anki.calls if c["action"] == "notesInfo"] == [2, 1]


def test_no_query_means_every_deck(anki):
    anki.actions["findNotes"] = lambda query: []
    assert AnkiConnect(anki.url).notes() == []
    assert anki.calls[0]["params"] == {"query": "deck:*"}


@pytest.mark.parametrize("version, expected", [
    (6, "API version 6"), (None, "isn't AnkiConnect"), (True, "isn't AnkiConnect"),
    ("6", "isn't AnkiConnect"), (0, "isn't AnkiConnect"),
])
def test_import_dialog_checks_an_actual_version(anki, qtbot, version, expected):
    from dateacher import config
    from dateacher.gui.import_dialog import ImportDialog

    anki.actions["version"] = {"result": version, "error": None}
    dialog = ImportDialog(config.Config())
    qtbot.addWidget(dialog)
    dialog.url.setText(anki.url)
    dialog.test.click()
    qtbot.waitUntil(lambda: expected in dialog.said)
    assert dialog.test.isEnabled()


def test_version_read_has_its_own_small_limit(anki):
    answer = b'{"result":6,"error":null}'
    client = AnkiConnect(anki.url)
    anki.actions["version"] = answer.ljust(4096)
    assert client.version() == 6
    anki.actions["version"] += b" "
    with pytest.raises(connect.ReplyTooLarge):
        client.version()
    anki.actions["deckNames"] = b'{"result":["Deck"],"error":null}'.ljust(4097)
    assert client.decks() == ["Deck"]


@pytest.mark.parametrize("end_check", ["timeout", "close", "delete", "change address"])
def test_late_answer_cannot_replace_the_next_check(anki, qtbot, monkeypatch, end_check):
    from PySide6.QtCore import Qt

    from dateacher import config
    from dateacher.gui.import_dialog import ImportDialog

    # Hold the first client beyond the GUI deadline or until after the window closes,
    # as a resolver can. The retry uses the real client and a loopback Anki server.
    release = threading.Event()
    workers = []
    version = AnkiConnect.version

    def hold_first(client):
        assert threading.current_thread() is not threading.main_thread()
        if not workers:
            workers.append(threading.current_thread())
            if not release.wait(10):
                raise TimeoutError("test did not release its client")
            return 5
        return version(client)

    monkeypatch.setattr(AnkiConnect, "version", hold_first)
    anki.actions["version"] = lambda: 6
    dialog = ImportDialog(config.Config())
    qtbot.addWidget(dialog)
    dialog.url.setText(anki.url)
    dialog.show()
    if end_check == "timeout":
        dialog.test_timeout_s = 0.2
    try:
        dialog.test.click()
        qtbot.waitUntil(lambda: bool(workers))
        assert not dialog.test.isEnabled()
        if end_check == "timeout":
            qtbot.waitUntil(lambda: "in time" in dialog.said, timeout=2000)
            dialog.test_timeout_s = 3.0
        elif end_check == "close":
            dialog.close()
            dialog.show()
            assert dialog.said == ""
        elif end_check == "delete":
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            with qtbot.waitSignal(dialog.destroyed):
                dialog.close()
            dialog = ImportDialog(config.Config())
            qtbot.addWidget(dialog)
            dialog.url.setText(anki.url)
            dialog.show()
        else:
            dialog.url.setText(anki.url + "/")
            assert dialog.said == ""
        assert dialog.test.isEnabled()
        dialog.test.click()
        qtbot.waitUntil(lambda: "API version 6" in dialog.said)
    finally:
        release.set()
    qtbot.waitUntil(lambda: not workers[0].is_alive())
    assert "API version 6" in dialog.said


def test_media_is_decoded_and_bad_media_is_none(anki):
    files = {"a.mp3": base64.b64encode(b"ID3 sound").decode(), "b.mp3": "not base64!",
             "c.mp3": False, "d.mp3": {"unexpected": True}}
    anki.actions["retrieveMediaFile"] = lambda filename: files[filename]
    client = AnkiConnect(anki.url)
    assert client.media_bytes("a.mp3") == b"ID3 sound"
    assert client.media_bytes("b.mp3") is None
    assert client.media_bytes("c.mp3") is None
    assert client.media_bytes("d.mp3") is None
    before = len(anki.calls)
    assert client.media_bytes("folder/a.mp3") is None
    assert len(anki.calls) == before


def test_adding_notes_sends_only_the_ones_anki_can_take(anki):
    anki.actions["createDeck"] = lambda deck: 1
    anki.actions["canAddNotes"] = lambda notes: [True, False, True]
    anki.actions["addNotes"] = lambda notes: [111, None]
    added = AnkiConnect(anki.url).add_notes("DATeacher::New words",
                                            [("ház", "<house> & home"), ("kert", "garden"),
                                             ("ló", "horse")])
    assert added == 1
    sent = next(c for c in anki.calls if c["action"] == "addNotes")["params"]["notes"]
    assert [n["fields"]["Front"] for n in sent] == ["ház", "ló"]
    assert sent[0]["fields"]["Back"] == "&lt;house&gt; &amp; home"
    assert sent[0]["deckName"] == "DATeacher::New words" and sent[0]["tags"] == ["dateacher"]


def test_nothing_new_to_add_adds_nothing(anki):
    anki.actions["createDeck"] = lambda deck: 1
    anki.actions["canAddNotes"] = lambda notes: [False]
    assert AnkiConnect(anki.url).add_notes("D", [("ház", "house")]) == 0
    assert "addNotes" not in [c["action"] for c in anki.calls]


@pytest.mark.parametrize("reply, said", [
    ({"result": None, "error": "collection is not available"}, "collection is not available"),
    ({"error": None}, "has no result"),
    ([1, 2], "has no result"),
    (b"<html>a proxy page</html>", "isn't JSON"),
])
def test_what_anki_says_wrong_is_an_error_that_says_so(anki, reply, said):
    anki.actions["version"] = reply
    with pytest.raises(AnkiConnectError, match=said):
        AnkiConnect(anki.url).version()


def test_no_anki_listening_is_an_error_that_says_what_to_do():
    with socket.socket() as s:                   # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(AnkiConnectError, match="Is Anki running"):
        AnkiConnect(f"http://127.0.0.1:{port}").version()


def test_an_anki_that_never_answers_is_given_up_on(anki):
    anki.actions["version"] = "hold"
    client = AnkiConnect(anki.url, timeout=0.2)
    with pytest.raises(AnkiConnectError, match="Is Anki running"):
        client.version()


def test_only_a_local_address_may_be_plain_http():
    with pytest.raises(netpolicy.InsecureURL):
        AnkiConnect("http://anki.example.org:8765")
    assert AnkiConnect("http://localhost:8765").url == "http://localhost:8765"
