# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read an Anki collection export (.colpkg) or deck package (.apkg) without Anki.

Both are zip files. Inside:
  collection.anki21b   SQLite, zstd-compressed (Anki 2.1.50+, "latest" format)
  collection.anki21    SQLite (older)
  collection.anki2     SQLite (oldest; in new exports only a stub that says
                       "please update Anki", so it's the last resort)
  media                the media index: zstd-compressed protobuf (latest) or
                       JSON {"0": "name.mp3", ...} (legacy)
  0, 1, 2, ...         the media files, zstd-compressed in the latest format
  meta                 protobuf; field 1 = format version (3 = latest)

Nothing is extracted to disk except the collection itself, which SQLite needs
as a file; it goes to a private temporary folder that is removed on close.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import zstandard

from .model import MAX_FIELD_CHARS, MAX_FIELDS_BYTES, ROW_LIMITS, Card, Note, Review

MAX_MEDIA_BYTES = 64 << 20        # one media file
# Recordings and pictures are compressed already: real ones grow less than 4 times when
# unpacked. One that grows a hundredfold is a bomb, not a recording.
MAX_MEDIA_GROWTH = 100
MAX_COLLECTION_BYTES = 4 << 30    # the decompressed collection
MAX_INDEX_BYTES = 32 << 20        # the media list, compressed or not
MAX_META_BYTES = 1 << 20          # the format's few bytes
MAX_NOTE_FIELDS = 256
MAX_FIELD_SLOTS = 2_000_000

class PackageError(Exception):
    pass


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if i >= len(buf):
            raise PackageError("truncated protobuf")
        byte = buf[i]
        i += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return result, i
        if shift > 63:
            raise PackageError("bad protobuf varint")


def _protobuf_fields(buf: bytes) -> Iterator[tuple[int, int | bytes]]:
    """(field number, value) pairs of one protobuf message, wire types 0 and 2."""
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(buf, i)
            yield number, value
        elif wire == 2:
            length, i = _varint(buf, i)
            yield number, buf[i : i + length]
            i += length
        elif wire == 5:
            i += 4
        elif wire == 1:
            i += 8
        else:
            raise PackageError(f"unsupported protobuf wire type {wire}")


def parse_media_index(data: bytes, latest: bool) -> dict[str, str]:
    """Media file name -> zip member name."""
    if not latest:
        mapping = json.loads(data.decode("utf-8") or "{}")
        return {name: member for member, name in mapping.items()}
    # Streamed under a cap: a one-shot decompress trusts the size the frame declares.
    with zstandard.ZstdDecompressor().stream_reader(data) as reader:
        raw = _read_limited(reader, MAX_INDEX_BYTES)
    if raw is None:
        raise PackageError("its list of media files is larger than this app will read")
    index: dict[str, str] = {}
    position = 0
    for number, entry in _protobuf_fields(raw):  # MediaEntries.entries = 1
        if number != 1 or not isinstance(entry, bytes):
            continue
        for sub, value in _protobuf_fields(entry):  # MediaEntry.name = 1
            if sub == 1 and isinstance(value, bytes):
                index[value.decode("utf-8")] = str(position)
        position += 1
    return index


def _unicase(a: str, b: str) -> int:
    a, b = a.casefold(), b.casefold()
    return (a > b) - (a < b)


class Package:
    """An opened .colpkg/.apkg. Use as a context manager.

    The collection is copied into a private folder in `workdir` (by default the temp
    folder); the import worker gives the data folder, where what a killed import
    leaves is swept (paths.import_running)."""

    def __init__(self, path: Path, workdir: Path | None = None):
        self.path = Path(path)
        try:
            self.zip = zipfile.ZipFile(self.path)
        except (zipfile.BadZipFile, OSError) as exc:
            raise PackageError(f"{self.path.name} isn't an Anki package: {exc}") from exc
        prefix = "dateacher-anki-" if workdir is None else ".anki-"
        self._tmp = Path(tempfile.mkdtemp(prefix=prefix, dir=workdir))
        try:
            self.latest = self._format_version() >= 3
            self.db = self._open_collection()
            self.media_index = self._read_media_index()
        except BaseException:
            self.close()
            raise

    # -- opening -------------------------------------------------------------

    def _member(self, name: str) -> zipfile.ZipInfo | None:
        try:
            return self.zip.getinfo(name)
        except KeyError:
            return None

    def _format_version(self) -> int:
        info = self._member("meta")
        if info is None:
            return 1
        with self.zip.open(info) as src:
            meta = _read_limited(src, MAX_META_BYTES)
        if meta is None:
            raise PackageError(f"{self.path.name} isn't an Anki package: its meta is too large")
        for number, value in _protobuf_fields(meta):
            if number == 1 and isinstance(value, int):
                return value
        return 1

    def _open_collection(self) -> sqlite3.Connection:
        target = self._tmp / "collection.sqlite"
        for name, compressed in (
            ("collection.anki21b", True),
            ("collection.anki21", False),
            ("collection.anki2", False),
        ):
            info = self._member(name)
            if info is None:
                continue
            with self.zip.open(info) as src, open(target, "wb") as dst:
                if compressed:
                    reader = zstandard.ZstdDecompressor().stream_reader(src)
                    _copy_limited(reader, dst, MAX_COLLECTION_BYTES)
                else:
                    _copy_limited(src, dst, MAX_COLLECTION_BYTES)
            conn = sqlite3.connect(target.absolute().as_uri() + "?mode=ro", uri=True)
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_INDEX_BYTES)
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.create_collation("unicase", _unicase)
            return conn
        raise PackageError(f"{self.path.name} holds no Anki collection")

    def _read_media_index(self) -> dict[str, str]:
        info = self._member("media")
        if info is None:
            return {}
        with self.zip.open(info) as src:
            data = _read_limited(src, MAX_INDEX_BYTES)
        if data is None:
            raise PackageError("its list of media files is larger than this app will read")
        return parse_media_index(data, self.latest)

    def close(self) -> None:
        db = getattr(self, "db", None)
        if db is not None:
            db.close()
        self.zip.close()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def __enter__(self) -> Package:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- reading ---------------------------------------------------------------

    def _tables(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def _notetypes_and_decks(self) -> tuple[dict[int, tuple[str, list[str]]], dict[int, str]]:
        if "notetypes" in self._tables():  # schema 15+ (Anki 2.1.28+)
            types = {}
            decks = {}
            for ntid, name in self.db.execute("SELECT id, name FROM notetypes"):
                types[ntid] = (name, [])
                if len(types) > 4000:
                    raise PackageError("Too many note types in this collection.")
            for ntid, name in self.db.execute("SELECT ntid, name FROM fields ORDER BY ntid, ord"):
                if ntid in types:
                    names = types[ntid][1]
                    if len(names) >= MAX_NOTE_FIELDS:
                        raise PackageError("Too many fields in one note type.")
                    names.append(name)
            for did, name in self.db.execute("SELECT id, name FROM decks"):
                decks[did] = name.replace("\x1f", "::")
                if len(decks) > ROW_LIMITS["notes"]:
                    raise PackageError("Too many decks in this collection.")
            return types, decks
        models_json, decks_json = self.db.execute("SELECT models, decks FROM col").fetchone()
        types = {
            int(mid): (m["name"], [f["name"] for f in sorted(m["flds"], key=lambda f: f["ord"])])
            for mid, m in json.loads(models_json).items()
        }
        decks = {int(did): d["name"] for did, d in json.loads(decks_json).items()}
        return types, decks

    def decks(self) -> list[str]:
        return sorted(self._notetypes_and_decks()[1].values())

    def card_decks(self) -> set[str]:
        """The top-level decks that hold cards (a filtered deck's cards count in their
        home deck): what the package is, by name, without reading every note."""
        names = self._notetypes_and_decks()[1]
        columns = {r[1] for r in self.db.execute("PRAGMA table_info(cards)")}
        deck = "CASE WHEN odid THEN odid ELSE did END" if "odid" in columns else "did"
        return {names.get(did, "").split("::")[0]
                for (did,) in self.db.execute(f"SELECT DISTINCT {deck} FROM cards")} - {""}

    def notes(self) -> list[Note]:
        # The file limit is on disk. Python note, card and history objects also
        # need a budget before materializing the collection for the merger.
        for table, limit in ROW_LIMITS.items():
            if self.db.execute(f"SELECT 1 FROM {table} LIMIT 1 OFFSET ?", (limit,)).fetchone():
                raise PackageError(f"Too many {table} in this collection. Export a smaller deck.")
        if self.db.execute("SELECT coalesce(sum(length(CAST(flds AS BLOB)) + "
                           "length(CAST(tags AS BLOB))), 0) FROM notes"
                           ).fetchone()[0] > MAX_FIELDS_BYTES:
            raise PackageError("Too much note text in this collection. Export a smaller deck.")
        types, decks = self._notetypes_and_decks()
        reviews: dict[int, list[Review]] = {}
        for cid, at, ease, kind, ivl in self.db.execute(
            "SELECT cid, id, ease, type, ivl FROM revlog ORDER BY id"
        ):
            reviews.setdefault(cid, []).append(Review(at, ease, kind, ivl))
        cards: dict[int, list[Card]] = {}
        # A card in a filtered deck belongs to its home deck (odid).
        columns = {r[1] for r in self.db.execute("PRAGMA table_info(cards)")}
        deck = "CASE WHEN odid THEN odid ELSE did END" if "odid" in columns else "did"
        due = "due" if "due" in columns else "0"
        created = self._created()
        for cid, nid, did, ord_, ctype, ivl, reps, lapses, day in self.db.execute(
            f"SELECT id, nid, {deck}, ord, type, ivl, reps, lapses, {due} FROM cards "
            "ORDER BY nid, ord"
        ):
            cards.setdefault(nid, []).append(
                Card(cid, ord_, decks.get(did, ""), ctype, ivl, reps, lapses, reviews.get(cid, []),
                     _due_day(created, day) if ctype == 2 else None)
            )
        notes = []
        slots = 0
        for nid, mid, flds, tags in self.db.execute(
            "SELECT id, mid, flds, tags FROM notes ORDER BY id"
        ):
            name, field_names = types.get(mid, (f"notetype {mid}", []))
            count = max(len(field_names), 1 + flds.count("\x1f"))
            slots += count
            if count > MAX_NOTE_FIELDS or slots > MAX_FIELD_SLOTS:
                raise PackageError("Too many note fields. Export a smaller deck.")
            values = [v[:MAX_FIELD_CHARS] for v in flds.split("\x1f")]
            if len(field_names) < len(values):
                field_names = field_names + [f"Field {i + 1}" for i in
                                             range(len(field_names), len(values))]
            notes.append(Note(
                note_id=nid,
                notetype=name,
                fields=dict(zip(field_names, values + [""] * (len(field_names) - len(values)),
                                strict=True)),
                tags=tags.split(),
                cards=cards.get(nid, []),
            ))
        return notes

    def _created(self) -> int | None:
        """When the collection was made (Unix seconds): a review card's due date is a
        number of days from it."""
        try:
            row = self.db.execute("SELECT crt FROM col").fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row and isinstance(row[0], int) and row[0] > 0 else None

    def media_bytes(self, name: str) -> bytes | None:
        member = self.media_index.get(name)
        if member is None:
            return None
        info = self._member(member)
        if info is None or info.file_size > MAX_MEDIA_BYTES:
            return None
        # A file larger than the cap once unpacked is left out. Streamed: a one-shot
        # decompress trusts the size the frame declares and writes it all.
        limit = min(MAX_MEDIA_BYTES, MAX_MEDIA_GROWTH * info.compress_size)
        with self.zip.open(info) as src:
            if not self.latest:
                return _read_limited(src, limit)
            try:
                with zstandard.ZstdDecompressor().stream_reader(src) as reader:
                    return _read_limited(reader, limit)
            except zstandard.ZstdError:
                return None                         # damaged: left out like a missing one


def _due_day(created: int | None, day) -> datetime | None:
    """A review card's due date: Anki keeps it as days since the collection was made."""
    if created is None or not isinstance(day, int) or not 0 <= day <= 100_000:
        return None
    return datetime.fromtimestamp(created + day * 86_400, UTC)


def _read_limited(src, limit: int) -> bytes | None:
    """All of src, or None once it holds more than `limit` bytes (read no further)."""
    out = bytearray()
    while chunk := src.read(1 << 20):
        out += chunk
        if len(out) > limit:
            return None
    return bytes(out)


def _copy_limited(src, dst, limit: int) -> None:
    total = 0
    while chunk := src.read(1 << 20):
        total += len(chunk)
        if total > limit:
            raise PackageError("the collection is larger than this app will read")
        dst.write(chunk)
