# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Portable, private snapshots of a learner's profile."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import stat
import tempfile
import tomllib
import zipfile
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from . import db, paths
from .tts import piper

FORMAT = "DATeacher profile 1"
MAX_BYTES = 64 << 30
MAX_FILES = 250_000
MAX_MANIFEST = 64 << 20
CHUNK = 1 << 20
SETTINGS = ("config.toml", "syllabus.yaml")
VOICE_DIGESTS = {f"piper/voices/{name}": digest for voice in piper.VOICES.values()
                 for _, name, digest in voice.urls()}


class ProfileError(ValueError):
    pass


def _safe_parts(name: str) -> bool:
    return ("\\" not in name and "\0" not in name
            and all(part and not part.startswith(".")
                    and (os.name != "nt" or paths.windows_filename(part))
                    for part in name.split("/")))


def _allowed(name: str) -> bool:
    return name in {"dateacher.db", "ai-usage.json", *(f"config/{n}" for n in SETTINGS)} or (
        name.startswith("media/") and _safe_parts(name)) or name in VOICE_DIGESTS


def _files(snapshot: Path):
    yield "dateacher.db", snapshot
    for name in SETTINGS:
        yield f"config/{name}", paths.config_dir() / name
    yield "ai-usage.json", paths.data_dir() / "ai-usage.json"
    for name in VOICE_DIGESTS:
        yield name, paths.data_dir() / name
    media = paths.media_dir()
    if media.is_symlink() or media.is_junction():
        raise ProfileError("The media folder is a symbolic link.")
    if media.exists():
        def failed(exc):
            raise exc
        for parent, dirs, names in os.walk(media, onerror=failed):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            if any((Path(parent) / d).is_symlink() or (Path(parent) / d).is_junction()
                   for d in dirs):
                raise ProfileError("The media folder contains a linked directory.")
            for filename in names:
                if not filename.startswith("."):
                    path = Path(parent) / filename
                    yield "media/" + path.relative_to(media).as_posix(), path


def export_file(target: Path, replace: bool = False) -> None:
    target = target.expanduser().absolute()
    with paths.profile_lock(), tempfile.TemporaryDirectory(
            dir=target.parent, prefix=".dateacher-export-") as work:
        if any(target.resolve().is_relative_to(root.resolve())
               for root in (paths.profile_root(), paths.config_dir())):
            raise ProfileError("Save the backup outside DAHungarianTutor's profile folders.")
        if target.exists() and not replace:
            raise ProfileError("Backup file already exists. Choose another name or use --replace.")
        database = paths.database_file()
        if not database.is_file():
            raise ProfileError("There is no DAHungarianTutor profile to export yet.")
        snapshot = Path(work) / "snapshot.db"
        uri = database.absolute().as_uri() + "?mode=ro"
        with (closing(sqlite3.connect(uri, uri=True)) as source,
              closing(sqlite3.connect(snapshot)) as dest):
            source.backup(dest)
            dest.execute("PRAGMA journal_mode=DELETE")
            db.migrate(dest)
        _check_database(snapshot)
        archive = Path(work) / "profile.zip"
        entries = {}
        total = 0
        with zipfile.ZipFile(archive, "x", allowZip64=True) as out:
            for name, path in _files(snapshot):
                if not _allowed(name):
                    raise ProfileError(f"Unsupported profile filename: {name}")
                try:
                    mode = path.lstat().st_mode
                except FileNotFoundError:
                    if name.startswith("media/") or name == "dateacher.db":
                        raise
                    continue
                if not stat.S_ISREG(mode):
                    raise ProfileError(f"Expected a regular file for {name}.")
                info = zipfile.ZipInfo(name)
                if name == "dateacher.db" or name.startswith("config/"):
                    info.compress_type = zipfile.ZIP_DEFLATED
                digest = hashlib.sha256()
                root = paths.data_dir() if name.startswith(("media/", "piper/")) else path.parent
                with (paths.directory_handle(root.resolve()) as directory,
                      paths.open_regular(directory, path.relative_to(root)) as src,
                      out.open(info, "w", force_zip64=True) as dst):
                    while chunk := src.read(CHUNK):
                        total += len(chunk)
                        if total > MAX_BYTES:
                            raise ProfileError("This profile exceeds the 64 GiB backup limit.")
                        digest.update(chunk)
                        dst.write(chunk)
                entries[name] = digest.hexdigest()
                if name in VOICE_DIGESTS and entries[name] != VOICE_DIGESTS[name]:
                    raise ProfileError(f"Reinstall the damaged Piper voice before export: {name}")
                if len(entries) > MAX_FILES:
                    raise ProfileError("This profile has too many files.")
        # Publish only after every member and the complete directory have been written.
        manifest = json.dumps({"format": FORMAT, "files": entries}).encode()
        if len(manifest) > MAX_MANIFEST:
            raise ProfileError("The backup manifest is too large.")
        with zipfile.ZipFile(archive, "a") as out:
            out.writestr("manifest.json", manifest)
        os.chmod(archive, 0o600)
        with archive.open("r+b") as handle:
            os.fsync(handle.fileno())
        if replace:
            os.replace(archive, target)
        else:
            try:
                os.link(archive, target)
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.ENOSYS):
                    raise
                # Removable drives may lack hard links. Reserve the name exclusively.
                with target.open("xb"):
                    pass
                try:
                    os.replace(archive, target)
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise


def _unpack(archive: Path, stage: Path) -> None:
    with zipfile.ZipFile(archive) as source:
        infos = source.infolist()
        names = {i.filename for i in infos}
        if (len(infos) != len(names) or len(names) > MAX_FILES + 1
                or not {"manifest.json", "dateacher.db"} <= names
                or sum(i.file_size for i in infos) > MAX_BYTES + MAX_MANIFEST):
            raise ProfileError("Incomplete, oversized or unrecognized DAHungarianTutor backup.")
        for info in infos:
            if (info.filename.startswith("config/") or info.filename == "ai-usage.json") and (
                    info.file_size > 16 << 20):
                raise ProfileError(f"Backup settings file is too large: {info.filename}")
        if source.getinfo("manifest.json").file_size > MAX_MANIFEST:
            raise ProfileError("The backup manifest is too large.")
        manifest = json.loads(source.read("manifest.json"))
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise ProfileError("Unsupported backup format.")
        expected = manifest.get("files")
        if not isinstance(expected, dict) or set(expected) != names - {"manifest.json"}:
            raise ProfileError("The backup file list is incomplete.")
        for name, checksum in expected.items():
            if not _allowed(name):
                raise ProfileError(f"Unexpected file in backup: {name}")
            target = stage / name
            paths.ensure_dir(target.parent)
            digest = hashlib.sha256()
            with source.open(name) as src, target.open("xb") as dst:
                while chunk := src.read(CHUNK):
                    digest.update(chunk)
                    dst.write(chunk)
            target.chmod(0o600)
            if digest.hexdigest() != checksum or VOICE_DIGESTS.get(name, checksum) != checksum:
                raise ProfileError(f"Checksum mismatch for {name}.")


def _check_database(path: Path) -> None:
    # Validate the schema before executing migrations or accepting triggers/views.
    schema = "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
    with closing(sqlite3.connect(path)) as conn, closing(sqlite3.connect(":memory:")) as template:
        conn.execute("PRAGMA trusted_schema=OFF")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if not 19 <= version <= len(db.MIGRATIONS):
            raise ProfileError(f"Unsupported DAHungarianTutor database version {version}.")
        db.migrate(template, target=version)
        if conn.execute(schema).fetchall() != template.execute(schema).fetchall():
            raise ProfileError("The backup database schema does not match DAHungarianTutor.")
        if db.problem(conn) or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ProfileError("The backup database is damaged.")
        for table, field in (("audio_cache", "path"), ("media_remote", "file"),
                             ("forms", "audio"), ("exercises", "audio_hash")):
            for (name,) in conn.execute(f"SELECT {field} FROM {table} WHERE {field} != ''"):
                _check_ref(name)
        for table, field in (("vocab", "audio"), ("vocab", "images"),
                             ("texts", "audio"), ("vocab_sources", "media")):
            for (raw,) in conn.execute(f"SELECT {field} FROM {table}"):
                refs = json.loads(raw)
                expected = list if table == "vocab" else dict
                if not isinstance(refs, expected):
                    raise ProfileError(f"Invalid media references in {table}.{field}.")
                if isinstance(refs, dict):
                    refs = refs.values()
                for ref in refs:
                    if (table == "vocab" and isinstance(ref, str)
                            and ref.lower().startswith(("https://", "http://"))):
                        continue
                    _check_ref(ref)
        db.migrate(conn)


def _check_ref(name: str) -> None:
    if not isinstance(name, str) or not _safe_parts(name):
        raise ProfileError("The database contains a media path outside its folder.")


def _clear_leftovers(generations: Path, active: Path) -> None:
    """What a restore that was killed left behind: its staging folder, or a profile it
    had unpacked but not switched to. Safe here: restoring holds the profile lock alone."""
    for folder in generations.iterdir():
        if folder != active and folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)


@contextmanager
def _sigterm_held():
    """SIGTERM's handler is put off until the block ends (Python runs handlers in the main
    thread, whichever thread the system gave the signal to). If the block changed the
    handler itself (to ignore it, say), the held signal is dropped."""
    held: list = []

    def hold(*sig) -> None:
        held.append(sig)
    try:
        before = signal.signal(signal.SIGTERM, hold)
    except ValueError:                           # not the main thread: no handler runs here
        yield
        return
    try:
        yield
    finally:
        if signal.getsignal(signal.SIGTERM) is hold:
            signal.signal(signal.SIGTERM, before)
            if held and callable(before):
                before(*held[0])
            elif held and before == signal.SIG_DFL:
                os.kill(os.getpid(), signal.SIGTERM)     # as it would have: the end


# What the restore worker prints the moment the restored profile is the one in use.
ACTIVATED = "restore: the restored profile is in use"


def restore_file(archive: Path, replace: bool = False,
                 activated: Callable[[], None] | None = None) -> None:
    """Stage on the destination filesystem. One atomic pointer write activates all files.

    `activated` is called just after that write, with SIGTERM's handler held back from
    the switch until it returns: a Cancel arrives before the switch (and unwinds it all)
    or after `activated` has said so, never in between."""
    with paths.profile_lock(restoring=True):
        previous = paths.data_dir()
        if not replace and (paths.database_file().exists() or paths.config_file().exists()
                            or paths.media_dir().exists()):
            raise ProfileError("A profile already exists. Use --replace to restore over it.")
        root = paths.profile_root()
        generations = paths.ensure_dir(root / "profiles")
        _clear_leftovers(generations, previous)
        profile = generations / uuid4().hex
        with tempfile.TemporaryDirectory(dir=generations, prefix=".restore-") as work:
            stage = Path(work)
            _unpack(archive.expanduser(), stage)
            _check_database(stage / "dateacher.db")
            settings = stage / "config" / "config.toml"
            if settings.exists():
                with settings.open("rb") as source:
                    tomllib.load(source)
            if (stage / "config" / "syllabus.yaml").exists():
                from .grammar import syllabus
                syllabus.load(stage / "config" / "syllabus.yaml")
            usage = stage / "ai-usage.json"
            if usage.exists():
                data = json.loads(usage.read_bytes())
                if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
                    raise ProfileError("Invalid AI usage file.")
            # Publish the directory before the pointer. Cleanup can only remove the
            # temporary path, even if an interrupt arrives just after activation.
            stage.rename(profile)
            with _sigterm_held():
                try:
                    paths.atomic_write(root / ".active-profile", profile.name.encode("ascii"))
                finally:
                    paths.active_profile.cache_clear()
                if activated:
                    activated()
        if previous != root:
            shutil.rmtree(previous, ignore_errors=True)
