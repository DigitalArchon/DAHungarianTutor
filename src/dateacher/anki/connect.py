# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read notes, cards, reviews and media from a running Anki via AnkiConnect.

AnkiConnect (add-on 2055492159) listens on http://127.0.0.1:8765. Every call
has a timeout; nothing here ever waits for an answer without a limit.
"""

from __future__ import annotations

import base64
import html
import http.client
import json
import time
import urllib.request

from .. import netpolicy
from .model import MAX_FIELD_CHARS, MAX_FIELDS_BYTES, ROW_LIMITS, Card, Note, Review

API_VERSION = 6
CHUNK = 500
# The largest answer read: a media file as large as a package's may be (64 MB), in
# base64, with room to spare. More is refused, not held in memory.
MAX_REPLY_BYTES = 96 << 20
MAX_VERSION_BYTES = 4096


class AnkiConnectError(Exception):
    pass


class AnkiConnectUnavailable(AnkiConnectError):
    pass


class ReplyTooLarge(AnkiConnectError):
    pass


class AnkiConnect:
    def __init__(self, url: str, timeout: float = 10.0):
        self.url = netpolicy.check_url(url)
        self.timeout = timeout

    def call(self, action: str, **params):
        body = json.dumps({"action": action, "version": API_VERSION, "params": params}).encode()
        request = urllib.request.Request(
            self.url, data=body, headers={"Content-Type": "application/json"}
        )
        deadline = time.monotonic() + self.timeout
        limit = MAX_VERSION_BYTES if action == "version" else MAX_REPLY_BYTES
        try:
            with netpolicy.urlopen(request, timeout=self.timeout) as response:
                data = netpolicy.read_all(response, deadline, limit)
        except netpolicy.TooLarge as exc:
            raise ReplyTooLarge(f"AnkiConnect's answer to {action} is larger than this app "
                                "will read") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise AnkiConnectUnavailable(
                f"can't reach AnkiConnect at {netpolicy.shown(self.url)}. "
                "Is Anki running with the AnkiConnect add-on?"
            ) from exc
        try:
            reply = json.loads(data)
        except (ValueError, RecursionError) as exc:
            raise AnkiConnectError(f"AnkiConnect sent something that isn't JSON: {exc}") from exc
        if not isinstance(reply, dict) or "result" not in reply:
            raise AnkiConnectError("AnkiConnect's reply has no result")
        if reply.get("error"):
            raise AnkiConnectError(f"AnkiConnect: {reply['error']}")
        return reply["result"]

    def version(self) -> int:
        version = self.call("version")
        if type(version) is not int or version < 1:
            raise AnkiConnectError("AnkiConnect's reply has no valid API version")
        return version

    def decks(self) -> list[str]:
        return sorted(self.call("deckNames"))

    def notes(self, query: str = "", progress=None) -> list[Note]:
        def check_count(count: int, table: str) -> None:
            if count > ROW_LIMITS[table]:
                raise AnkiConnectError(f"Too many {table}. Choose a smaller deck or Anki query.")

        note_ids = self.call("findNotes", query=query or "deck:*")
        check_count(len(note_ids), "notes")
        notes = []
        card_ids = []
        note_cards = []
        size = 0
        for start in range(0, len(note_ids), CHUNK):
            for info in self.call("notesInfo", notes=note_ids[start : start + CHUNK]):
                check_count(len(notes) + 1, "notes")
                ids = info.get("cards", [])
                check_count(len(card_ids) + len(ids), "cards")
                ordered = sorted(info["fields"].items(), key=lambda kv: kv[1].get("order", 0))
                fields = {name: f.get("value", "")[:MAX_FIELD_CHARS] for name, f in ordered}
                tags = info.get("tags", [])
                model = info.get("modelName", "")
                size += sum(len(s.encode()) + 64 for s in (*fields, *fields.values(), *tags, model))
                if size > MAX_FIELDS_BYTES:
                    raise AnkiConnectError("Too much note text. Choose a smaller deck or query.")
                notes.append(Note(info["noteId"], model, fields, tags))
                note_cards.append(ids)
                card_ids.extend(ids)
            if progress:
                progress(len(notes), len(note_ids))
        review_count = 0
        cards: dict[int, Card] = {}
        for start in range(0, len(card_ids), CHUNK):
            chunk = card_ids[start : start + CHUNK]
            for c in self.call("cardsInfo", cards=chunk):
                check_count(len(cards) + 1, "cards")
                cards[c["cardId"]] = Card(
                    card_id=c["cardId"], ord=c.get("ord", 0), deck=c.get("deckName", ""),
                    ctype=c.get("type", 0), ivl=c.get("interval", 0),
                    reps=c.get("reps", 0), lapses=c.get("lapses", 0),
                )
            for cid, revs in self.call("getReviewsOfCards", cards=chunk).items():
                card = cards.get(int(cid))
                if card is not None:
                    review_count += len(revs)
                    check_count(review_count, "revlog")
                    card.reviews = sorted(
                        (Review(r["id"], r["ease"], r["type"], r["ivl"]) for r in revs),
                        key=lambda r: r.at_ms,
                    )
        for note, ids in zip(notes, note_cards, strict=True):
            note.cards = sorted((cards[c] for c in ids if c in cards), key=lambda c: c.ord)
        return notes

    def media_bytes(self, name: str) -> bytes | None:
        if not name or any(ch in name for ch in ("/", "\\", "\0")) or name in (".", ".."):
            return None
        try:
            data = self.call("retrieveMediaFile", filename=name)
        except ReplyTooLarge:
            return None                       # too large to copy: left out, like a missing one
        if not isinstance(data, str) or not data:
            return None
        try:
            return base64.b64decode(data, validate=True)
        except ValueError:
            return None

    def add_notes(self, deck: str, notes: list[tuple[str, str]]) -> int:
        """Add Basic notes (Front = Hungarian, Back = English) to `deck`."""
        self.call("createDeck", deck=deck)
        payload = [{"deckName": deck, "modelName": "Basic",
                    "fields": {"Front": html.escape(hu), "Back": html.escape(en)},
                    "tags": ["dateacher"],
                    "options": {"allowDuplicate": False}} for hu, en in notes]
        # addNotes fails the whole call if any note is a duplicate: send only the new ones.
        can = self.call("canAddNotes", notes=payload)
        fresh = [n for n, ok in zip(payload, can, strict=True) if ok]
        if not fresh:
            return 0
        result = self.call("addNotes", notes=fresh)
        return sum(1 for r in result if r)
