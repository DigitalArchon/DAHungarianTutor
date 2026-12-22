# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line.

  dahungariantutor                      start the tray app (or, if it's running,
                                 tell it to show a lesson now with --lesson-now)
  dahungariantutor import-anki ...      the import worker the app starts; it prints
                                 one JSON object per line on stdout
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
from pathlib import Path


def _no_core_dumps() -> None:
    # Memory may hold the user's data and keys; a crash shouldn't write it to disk. A
    # limit of 1, not 0: the kernel still hands a crash to a crash collector
    # (systemd-coredump, Apport) at 0, and leaves it out only at 1.
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (1, 1))
    except (ImportError, ValueError, OSError):
        pass


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _before_import(conn) -> bool:
    """Copy the word list aside before an import changes it (the last few copies are
    kept). False, after an error message, if that can't be done safely: then the
    import doesn't start."""
    import sqlite3

    from . import db, paths
    problem = db.problem(conn)
    if problem:
        _emit({"error": "Your word list's file is damaged, so nothing was imported. Copies "
                        f"from before earlier imports are in {paths.backups_dir()}. "
                        f"(SQLite found: {problem})"})
        return False
    try:
        db.backup(conn, paths.backups_dir())
    except (OSError, sqlite3.Error) as exc:
        _emit({"error": f"Couldn't copy your word list aside first ({exc}), so nothing "
                        "was imported."})
        return False
    return True


def _picture_setting(conn, disabled: bool | None) -> bool:
    from . import db
    if disabled is not None:
        db.set_state(conn, "web_pictures", "off" if disabled else "on")
    return db.get_state(conn, "web_pictures") != "off"


def import_anki(args: argparse.Namespace) -> int:
    import sqlite3

    from . import config, db, paths
    from .anki import importer

    def progress(stage: str, done: int, total: int) -> None:
        _emit({"stage": stage, "done": done, "total": total})

    if args.inspect:
        return _inspect_anki(args)
    source = None
    conn = db.connect(timeout=30.0)
    try:
        if not _before_import(conn):
            return 2
        pictures_enabled = _picture_setting(conn, args.no_pictures)
        if args.file:
            from . import fsi
            from .anki.colpkg import Package, PackageError
            try:
                if fsi.is_original_file(Path(args.file)):
                    _emit({"refused": fsi.REFUSED})
                    _emit({"done": True})
                    return 0
            except OSError as exc:
                _emit({"error": str(exc)})
                return 2
            try:
                source = Package(Path(args.file), paths.data_dir())
                progress("read", 0, 1)
                notes = source.notes()
            except (PackageError, sqlite3.Error, OSError, ValueError) as exc:
                _emit({"error": str(exc)})
                return 2
        else:
            from .anki.connect import AnkiConnect, AnkiConnectError
            url = args.connect or config.load().anki.connect_url
            try:
                source = AnkiConnect(url)
                source.version()
                notes = source.notes(args.query or "",
                                     progress=lambda d, t: progress("read", d, t))
            except (AnkiConnectError, ValueError) as exc:
                _emit({"error": str(exc)})
                return 2
        progress("read", 1, 1)
        from . import addons
        notes, retired = addons.without_retired(notes)
        for why in retired:
            _emit({"refused": why})
        if retired and not notes:
            _emit({"done": True})
            return 0
        # Our fixes for the cards of the add-ons it is, unless imported as they are.
        fixes = addons.note_fixes([n for n in addons.known_notes(notes) if addons.for_deck(
            n.cards[0].deck.split("::")[0]).id not in set(args.as_is or ())])
        result = importer.import_notes(conn, notes, source, paths.media_dir(), progress,
                                       fixes=fixes)
        if result.refused:
            from . import fsi
            _emit({"refused": fsi.REFUSED})
        _emit({"imported": result.as_dict()})
        if pictures_enabled:
            _emit({"pictures": importer.download_pictures(
                conn, paths.media_dir(), progress)._asdict()})
        _emit({"done": True})
        return 0
    finally:
        if hasattr(source, "close"):
            source.close()
        conn.close()


def ai_test(args: argparse.Namespace) -> int:
    """Ask each role's model for a tiny answer (the transcriber hears half a second of
    silence): keys, models and network work. Each model is asked once, so this costs a
    fraction of a cent."""
    import array
    import io
    import time
    import wave

    from . import config
    from .ai import roles
    from .ai.client import AIError, complete_json
    from .ai.transcribe import transcribe

    cfg = config.load()
    schema = {"type": "object", "properties": {"hu": {"type": "string"}},
              "required": ["hu"], "additionalProperties": False}
    silence = io.BytesIO()
    with wave.open(silence, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(array.array("h", [0] * 8000).tobytes())
    tried: dict[str, str] = {}
    failed = 0
    for role in roles.ROLES:
        model = roles.model(cfg.ai, role, roles.key_state)
        name = f"{roles.LABELS[role]}:"
        if not model:
            print(f"{name:22} off")
            continue
        if role == "validator":
            why = roles.checker(cfg.ai, roles.key_state)[1]
            if why == roles.SAME_MAKER:
                print(f"{name:22} {model}: not used, the same maker as the writer")
                continue
        if model not in tried:
            try:
                started = time.monotonic()
                if role == "transcriber":
                    heard = transcribe(model, silence.getvalue(), language="hu",
                                       timeout=60)
                    shown = repr(heard)
                else:
                    reply = complete_json(model, "Answer in JSON.", "Hungarian for 'house'?",
                                          schema, effort="low", timeout=60, unlock=True)
                    shown = repr(reply.data.get("hu"))
                tried[model] = f"ok in {time.monotonic() - started:.1f} s ({shown})"
            except AIError as exc:
                failed += 1
                tried[model] = str(exc)
        print(f"{name:22} {model}: {tried[model]}")
    return 1 if failed else 0


def bake_off(args: argparse.Namespace) -> int:
    from . import db
    from .grammar import bakeoff

    if args.score:
        sheet, key = args.score
        from .grammar.review import decode_sheet
        print(bakeoff.score(decode_sheet(Path(sheet).read_bytes()),
                            json.loads(Path(key).read_text("utf-8"))))
        return 0
    if not args.generators and not args.graders:
        print("name at least one model: --generators ... and/or --graders ...")
        return 2
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    sheet, key = bakeoff.run(lambda: db.connect(timeout=30.0), args.generators, args.graders,
                             args.per_model, out)
    print(f"Sheet to mark: {sheet}\nKey (keep it from the marker): {key}")
    return 0


def _correction_row(row) -> bool:
    """A line apply-corrections can use: a JSON object; a spelling link with its word and
    the word it joins, a kept correction with its word, fields and source."""
    if not isinstance(row, dict):
        return False
    if "alias" in row:
        row.setdefault("hu", "")
        return all(isinstance(row.get(k), str) for k in ("alias", "target", "hu"))
    if "fields" in row:
        return (isinstance(row.get("key"), str) and isinstance(row["fields"], dict)
                and isinstance(row.get("source"), str))
    return True


def apply_corrections(args: argparse.Namespace) -> int:
    from . import corrections, db
    path = Path(args.findings)
    try:
        lines = [(n, json.loads(line)) for n, line in
                 enumerate(path.read_text("utf-8").splitlines(), 1) if line.strip()]
    except FileNotFoundError:
        print(f"No file {path.resolve()}. Run this in the folder that holds it, or give "
              "its full path.", file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"Can't read {path}: {exc}", file=sys.stderr)
        return 2
    for n, row in lines:
        if not _correction_row(row):
            print(f"Can't read {path}: line {n} isn't a correction or a finding. Each line "
                  "is one JSON object, as export-corrections or an AI review writes them.",
                  file=sys.stderr)
            return 2
    findings = [row for _, row in lines]
    conn = db.connect(timeout=30.0)
    try:
        # A corrections file (export-corrections) keeps corrections and aliases by word;
        # a findings file (an AI review) holds what to change on each word.
        stored = [r for r in findings if "fields" in r or "alias" in r]
        findings = [r for r in findings if "fields" not in r and "alias" not in r]
        kept = corrections.store_rows(conn, stored, dry_run=not args.yes) if stored else None
        applied = corrections.apply_findings(conn, findings, tuple(args.severity),
                                             dry_run=not args.yes) if findings else []
    finally:
        conn.close()
    if kept is not None:
        changed, present, aliases = kept
        verb = "Kept" if args.yes else "Would keep (run again with --yes)"
        print(f"{verb}: {changed} corrections ({present} on words you have now, the rest "
              f"for words you import later) and {aliases} spelling links.")
        if not findings:
            return 0
    counts: dict[str, int] = {}
    for _vid, fields in applied:
        for name in fields:
            counts[name] = counts.get(name, 0) + 1
    verb = "Corrected" if args.yes else "Would correct (run again with --yes)"
    print(f"{verb}: {len(applied)} words; fields: "
          + ", ".join(f"{k} {n}" for k, n in sorted(counts.items())))
    return 0


def export_corrections(args: argparse.Namespace) -> int:
    from . import corrections, db, paths
    if not paths.database_file().exists():
        print("No DAHungarianTutor data here yet: nothing to export.", file=sys.stderr)
        return 2
    conn = db.connect(timeout=30.0)
    try:
        rows = corrections.export_rows(conn)
    finally:
        conn.close()
    out = Path(args.out)
    try:
        paths.atomic_write(out, "".join(json.dumps(r, ensure_ascii=False) + "\n"
                                        for r in rows).encode("utf-8"))
    except OSError as exc:
        print(f"Can't write {out}: {exc}", file=sys.stderr)
        return 2
    fixes = sum(1 for r in rows if "key" in r)
    print(f"Wrote {fixes} corrections and {len(rows) - fixes} spelling links to {out}.")
    return 0


def import_course(args: argparse.Namespace) -> int:
    """A course the learner owns (courses/catchbudapest.py): its texts, sentences,
    questions and recordings, its Anki decks, then where each sentence is in its
    recording. Progress as JSON lines, like import-anki."""
    import shutil
    import tempfile

    from . import db, paths

    workdir = Path(tempfile.mkdtemp(prefix=".course-", dir=paths.ensure_dir(paths.data_dir())))
    if args.inspect:
        try:
            return _inspect_course(Path(args.path).expanduser(), workdir)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    conn = db.connect(timeout=30.0)
    try:
        if not _before_import(conn):
            return 2
        _picture_setting(conn, args.no_pictures)
        from .courses import phrasebook
        path = Path(args.path).expanduser()
        why = _retired_course(path, workdir)
        if why:
            _emit({"refused": why})
            _emit({"done": True})
            return 0
        if phrasebook.identify(path):
            ok = _phrasebook_file(conn, path, not args.as_is)
        else:
            ok = _course_file(conn, path, workdir, not args.as_is)
        if ok:
            _emit({"done": True})
        return 0 if ok else 2
    finally:
        conn.close()
        shutil.rmtree(workdir, ignore_errors=True)


def _inspect_anki(args: argparse.Namespace) -> int:
    """--inspect: which add-ons (with fixes) a file or a running Anki holds, by its decks'
    names, before the import asks whether to use the fixes. The FSI deck's own file is
    refused here already."""
    from . import addons, config, fsi
    try:
        if args.file:
            from .anki.colpkg import Package
            path = Path(args.file)
            if fsi.is_original_file(path):
                _emit({"refused": fsi.REFUSED})
                _emit({"done": True})
                return 0
            with Package(path) as package:
                tops = package.card_decks()
        else:
            from .anki.connect import AnkiConnect
            source = AnkiConnect(args.connect or config.load().anki.connect_url)
            tops = {d.split("::")[0] for d in source.decks()}
    except Exception as exc:                 # said as the import itself would say it
        _emit({"error": str(exc)})
        return 2
    retired = sorted({a.retired for t in tops if (a := addons.for_deck(t)) and a.retired})
    for why in retired:
        _emit({"refused": why})
    if retired and all((a := addons.for_deck(t)) and a.retired for t in tops):
        _emit({"done": True})
        return 0
    _emit({"recognised": addons.recognised(tops)})
    _emit({"done": True})
    return 0


def remove_deck(args: argparse.Namespace) -> int:
    """A deck you imported out of the word list (decks.remove), after a copy of the word
    list is put aside. Run by the app as a worker, like an import."""
    from . import db, decks
    conn = db.connect(timeout=30.0)
    try:
        if not _before_import(conn):
            return 2
        try:
            gone = decks.remove(conn, args.deck)
        except ValueError as exc:
            _emit({"error": str(exc)})
            return 2
        _emit({"removed": {"deck": args.deck, "words": gone}})
        _emit({"done": True})
        return 0
    finally:
        conn.close()


def _stage(name: str, done: int, total: int) -> None:
    _emit({"stage": name, "done": done, "total": total})


def _retired_course(path: Path, workdir: Path) -> str:
    """Why this course file isn't imported, if it is a retired add-on's (the verbs PDF)."""
    from . import addons
    from .courses import catchbudapest
    try:
        name = catchbudapest.identify(path, workdir)
    except Exception:
        return ""                               # the import itself says what is wrong
    addon = addons.for_course(name) if name else None
    return addon.retired if addon is not None else ""


def _inspect_course(path: Path, workdir: Path) -> int:
    """--inspect for a course file: the add-on it is, if it has fixes."""
    from . import addons
    from .courses import catchbudapest, phrasebook
    try:
        if phrasebook.identify(path):
            found = [a for a in addons.catalogue() if a.kind == "phrases"]
            got = [{"addon": a.id, "name": a.name, "fixes": addons.fix_count(a.id)}
                   for a in found if addons.fix_count(a.id)]
            _emit({"recognised": got})
            _emit({"done": True})
            return 0
        name = catchbudapest.identify(path, workdir)
    except Exception as exc:
        _emit({"error": str(exc)})
        return 2
    addon = addons.for_course(name) if name else None
    if addon is not None and addon.retired:
        _emit({"refused": addon.retired})
        _emit({"done": True})
        return 0
    _emit({"recognised": addons.recognised({name} if name else set())})
    _emit({"done": True})
    return 0


def _phrasebook_file(conn, path: Path, with_fixes: bool = True) -> bool:
    """A phrasebook add-on (courses/phrasebook.py): its expressions as phrase cards, with
    DAHungarianTutor's fixes laid over them as they come in. False (after a warning) if it
    can't be read."""
    from . import db, paths
    from .anki import importer
    from .courses import phrasebook
    _stage("read", 0, 1)
    try:
        rows = phrasebook.read(path)
    except phrasebook.PhrasebookError as exc:
        _emit({"warning": f"{path.name}: {exc}"})
        return False
    previous = conn.execute("SELECT 1 FROM vocab_sources WHERE origin=? LIMIT 1",
                            (phrasebook.DECK,)).fetchone()
    # With our fixes, its cards as DAHungarianTutor makes them; as it is, one per row.
    fixed = phrasebook.fixes() if with_fixes else {}
    fixes = phrasebook.corrections(rows, fixed) if with_fixes else None
    result = importer.import_notes(conn, phrasebook.notes(rows, fixed), _NoMedia(),
                                   paths.media_dir(), _stage, builtin=True, fixes=fixes)
    imported = {"addon": "phrasebook", **result.as_dict()}
    with db.transaction(conn):
        if previous and db.get_state(conn, "phrasebook_revision") != phrasebook.revision():
            imported["update_note"] = (
                "The MagyarOK phrasebook now gives each meaning its own card for directions, "
                "dishes and potatoes. You can practise these in both languages. "
                "Continue practising as usual. A copy of your word list "
                "from before the import is in the backups folder.")
        db.set_state(conn, "phrasebook_revision", phrasebook.revision())
    _emit({"imported": imported})
    return True


def _course_file(conn, path: Path, workdir: Path, with_fixes: bool = True) -> bool:
    """One course file in, with DAHungarianTutor's fixes for its words. False (after an error
    message) if it isn't a course."""
    from . import addons, db, paths
    from .anki import importer
    from .anki.colpkg import Package, PackageError
    from .courses import catchbudapest, progress, store

    _stage("course-read", 0, 1)
    try:
        course = catchbudapest.read(path, workdir)
    except catchbudapest.CourseError as exc:
        _emit({"error": str(exc)})
        return False
    _stage("course-save", 0, 1)
    with db.transaction(conn):
        counts = store.save(conn, course, paths.media_dir())
    _emit({"course": {"name": course.name, **counts}})
    words = {"words_new": 0, "decks": 0}
    for deck in course.decks:
        try:
            with Package(deck, paths.data_dir()) as package:
                notes = package.notes()
                result = importer.import_notes(
                    conn, notes, package, paths.media_dir(), _stage,
                    fixes=addons.note_fixes(notes) if with_fixes else None)
        except PackageError as exc:
            _emit({"warning": f"{deck.name}: {exc}"})
            continue
        words["words_new"] += result.words_new
        words["decks"] += 1
    _emit({"course_words": words})
    todo = store.texts_to_align(conn)
    placed = weak = 0
    for n, (_text_id, speed, name, sentences) in enumerate(todo):
        _stage("course-align", n, len(todo))
        spans, ok = _align(paths.media_dir() / name, [hu for _, hu in sentences])
        if not ok:
            weak += 1
            continue
        with db.transaction(conn):
            store.set_spans(conn, speed, [(sid, a, b) for (sid, _), (a, b)
                                          in zip(sentences, spans, strict=True)])
        placed += 1
    _stage("course-align", len(todo), len(todo))
    progress.update_coverage(conn)
    _emit({"aligned": {"recordings": placed, "whole_only": weak}})
    return True


def import_folder(args: argparse.Namespace) -> int:
    """Every add-on in a folder (addons.py): found by what is in each file, the right
    file for each chosen, and each imported once with its fixes; any other file is
    left alone. Progress as JSON lines: stage, scan, addon, imported, done."""
    import shutil
    import tempfile

    from . import db, paths

    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        _emit({"error": f"There's no folder {folder}"})
        return 2
    workdir = Path(tempfile.mkdtemp(prefix=".addons-", dir=paths.ensure_dir(paths.data_dir())))
    conn = db.connect(timeout=30.0)
    try:
        if not args.scan_only and not _before_import(conn):
            return 2
        pictures_enabled = _picture_setting(conn, args.no_pictures)
        with paths.directory_handle(folder) as root_fd:
            return _scan_folder(conn, folder, workdir, root_fd, args.force, pictures_enabled,
                                args.scan_only, set(args.as_is or ()))
    finally:
        conn.close()
        shutil.rmtree(workdir, ignore_errors=True)


def _scan_folder(conn, folder, workdir, root_fd, force, pictures_enabled, scan_only=False,
                 as_is=frozenset()):
    import shutil

    from . import addons, db, paths
    from .anki import importer
    from .anki.colpkg import Package, PackageError

    files = addons.files_in(folder)
    found: list[addons.Found] = []
    unknown: list[str] = []
    for n, path in enumerate(files):
        _stage("scan", n, len(files))
        try:
            with addons.pinned_file(root_fd, path.relative_to(folder), workdir / "inputs") as src:
                got = addons.identify(src, workdir / f"scan-{n}")
            for candidate in got:
                candidate.path = path
        except OSError:
            got = []
        found += got
        if not got:
            unknown.append(path.relative_to(folder).as_posix())
    _stage("scan", len(files), len(files))
    # FSI comes with the app; a retired add-on's words are in our deck now.
    chosen = {a: fs for a, fs in addons.choose(found).items()
              if not (addons.by_id(a).builtin or addons.by_id(a).retired)}
    used = {str(f.path) for fs in chosen.values() for f in fs}
    skipped = sorted({f.path.relative_to(folder).as_posix() for f in found
                      if str(f.path) not in used and not addons.by_id(f.addon).retired})
    scan = {"folder": str(folder), "at": db.iso(db.now()),
            "found": {a: [f.path.relative_to(folder).as_posix() for f in fs]
                      for a, fs in chosen.items()},
            "skipped": [{"file": name} for name in skipped],
            "retired": [{"file": f.path.relative_to(folder).as_posix(),
                         "why": addons.by_id(f.addon).retired}
                        for f in found if addons.by_id(f.addon).retired],
            "unknown": unknown}
    db.set_state(conn, "addons_folder", str(folder))
    db.set_state(conn, "addons_scan", json.dumps(scan, ensure_ascii=False))
    _emit({"scan": scan})
    done = addons.imported_files(conn)

    def stale(f: addons.Found, stamp: list) -> bool:
        return force or done.get(str(f.path), {}).get(f.addon, {}).get("stamp") != stamp

    if scan_only:
        # Which of those this import brings in have fixes: the app asks, then imports
        # with the answer (--as-is). One already in and unchanged isn't asked about.
        _emit({"recognised": [{"addon": a, "name": addons.by_id(a).name,
                               "fixes": addons.fix_count(a)} for a, fs in chosen.items()
                              if addons.fix_count(a) and any(stale(f, f.stamp) for f in fs)]})
        _emit({"done": True})
        return 0
    # The FSI course comes with the app: said, not passed over in silence.
    for name in sorted({f.path.name for f in found if addons.by_id(f.addon).builtin}):
        _emit({"note": f"{name} is the FSI course, which DAHungarianTutor already includes, "
                       "corrected, so it was left alone. (A copy you changed yourself can be "
                       "added as a deck of its own with Import decks and courses.)"})
    for name, why in sorted({(f.path.name, addons.by_id(f.addon).retired) for f in found
                             if addons.by_id(f.addon).retired}):
        _emit({"note": f"{name}: {why}"})

    files = [f for a in addons.catalogue() for f in chosen.get(a.id, [])]
    todo = [f for f in files if not addons.by_id(f.addon).recordings_only
            and stale(f, f.stamp)]
    # Recordings-only add-ons last, over the words the others brought; again
    # whenever the words have changed since (a deck grew), for the new ones.
    words = addons.words_stamp(conn)
    lenders = [f for f in files if addons.by_id(f.addon).recordings_only
               and (todo or stale(f, [*f.stamp, words]))]
    todo.sort(key=lambda f: addons.by_id(f.addon).kind != "anki")    # decks first
    todo += lenders
    imported = 0
    for n, f in enumerate(todo):
        addon = addons.by_id(f.addon)
        _emit({"addon": addon.id, "name": addon.name, "n": n + 1, "of": len(todo)})
        try:
            with addons.pinned_file(root_fd, f.path.relative_to(folder), workdir / "inputs") as src:
                st = src.stat()
                if (st.st_size, st.st_mtime_ns) != (f.size, f.mtime):
                    _emit({"warning": f"{f.path.name} changed during the scan. Scan again."})
                    continue
                if f.path.suffix.lower() in (".apkg", ".colpkg"):
                    try:
                        with Package(src, paths.data_dir()) as package:
                            notes = [x for x in package.notes() if x.cards
                                     and x.cards[0].deck.split("::")[0] in f.decks]
                            fixes = ([] if addon.recordings_only or addon.id in as_is
                                     else addons.note_fixes(notes))
                            result = importer.import_notes(conn, notes, package,
                                                           paths.media_dir(), _stage, fixes=fixes)
                    except PackageError as exc:
                        _emit({"warning": f"{f.path.name}: {exc}"})
                        continue
                    _emit({"imported": {"addon": addon.id, **result.as_dict()}})
                elif addon.kind == "phrases":
                    if not _phrasebook_file(conn, src, addon.id not in as_is):
                        continue
                else:
                    course_dir = workdir / f"course-{n}"
                    if not _course_file(conn, src, course_dir, addon.id not in as_is):
                        continue
                    shutil.rmtree(course_dir, ignore_errors=True)
        except OSError as exc:
            _emit({"warning": f"{f.path.name}: {exc}"})
            continue
        stamp = [*f.stamp, addons.words_stamp(conn)] if addon.recordings_only else f.stamp
        with db.transaction(conn):
            done = addons.imported_files(conn)
            records = done.setdefault(str(f.path), {})
            records[addon.id] = {"stamp": stamp, "at": db.iso(db.now())}
            db.set_state(conn, "addons_files", json.dumps(done, ensure_ascii=False))
        imported += 1
        _emit({"addon_finished": addon.name})
    # Also with no deck imported now: pictures a stopped import or a server that
    # didn't answer left behind are fetched by the next one.
    if pictures_enabled:
        got = importer.download_pictures(conn, paths.media_dir(), _stage)
        if any(got):
            _emit({"pictures": got._asdict()})
    _emit({"done": True, "imported": imported})
    return 0


class _NoMedia:
    def media_bytes(self, name: str) -> None:
        return None


def _align(path: Path, sentences: list[str]) -> tuple[list[tuple[float, float]], bool]:
    from .courses import align
    weights = [float(len(hu)) for hu in sentences]
    try:
        spans = align.align(align.envelope(path), weights)
    except align.AlignError as exc:
        _emit({"warning": f"{path.name}: {exc}"})
        return [], False
    # Below the aligner's bar a recording plays whole only (normal-speed dialogues, often).
    return spans, len(spans) == len(weights) and align.quality(spans, weights) >= align.TRUSTED


def version_text() -> str:
    """'DAHungarianTutor 1.0.0b10', and the commit when the AppImage's build wrote it down."""
    from importlib import resources

    from . import __version__
    try:
        commit = (resources.files("dateacher") / "resources" / "commit.txt").read_text().strip()
    except OSError:
        commit = ""
    return f"DAHungarianTutor {__version__}" + (f" (commit {commit})" if commit else "")


class _Version(argparse.Action):
    def __init__(self, option_strings, dest=argparse.SUPPRESS, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        print(version_text())
        parser.exit()


def check_telemetry() -> list[str]:
    """--check-telemetry: what, if anything, could send telemetry from the app
    (no_telemetry.problems), with Anthropic's library loaded as a Claude call loads it, and
    OpenTelemetry's API with it. Said in words; [] for nothing."""
    import anthropic  # noqa: F401 - loaded as a Claude call loads it

    from . import no_telemetry
    found = no_telemetry.problems()
    if found:
        print("DAHungarianTutor could send telemetry:", *(f"- {p}" for p in found), sep="\n")
    else:
        print("DAHungarianTutor sends no telemetry: no switch for it is set, every off switch "
              "is, no telemetry code is loaded, and OpenTelemetry's providers are its no-op "
              "ones.")
    return found


def main(argv: list[str] | None = None) -> int:
    _no_core_dumps()
    parser = argparse.ArgumentParser(prog="dahungariantutor")
    parser.add_argument("--version", action=_Version,
                        help="say which version this is (and, in the AppImage, its commit)")
    parser.add_argument("--lesson-now", action="store_true",
                        help="show a lesson now (in the running app, or start it)")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--check-telemetry", action="store_true",
                        help="say whether anything here could send telemetry, then exit")
    sub = parser.add_subparsers(dest="command")
    imp = sub.add_parser("import-anki", help="import notes from Anki (used by the app)")
    src = imp.add_mutually_exclusive_group()
    src.add_argument("--file", help="a .colpkg or .apkg file")
    src.add_argument("--connect", help="AnkiConnect URL (default from config)")
    imp.add_argument("--query", default="", help="Anki search (default: every deck)")
    imp.add_argument("--inspect", action="store_true",
                     help="only say which add-ons with fixes it holds (the app asks first)")
    imp.add_argument("--as-is", nargs="*", default=[], metavar="ADDON",
                     help="add-ons to import as they are, without DAHungarianTutor's fixes")
    course = sub.add_parser("import-course",
                            help="import a course you own (used by the app): a Catch "
                                 "Budapest zip as sold, the verbs PDF, or MagyarOK 1's useful "
                                 "expressions")
    course.add_argument("path")
    course.add_argument("--inspect", action="store_true",
                        help="only say which add-on it is, if it has fixes")
    course.add_argument("--as-is", action="store_true",
                        help="import it as it is, without DAHungarianTutor's fixes")
    rm = sub.add_parser("remove-deck", help="take a deck you imported out of the word list "
                                            "(used by the app; the word list is copied aside "
                                            "first)")
    rm.add_argument("deck")
    folder = sub.add_parser("import-folder",
                            help="import every add-on in a folder (used by the app)")
    folder.add_argument("folder")
    folder.add_argument("--scan-only", action="store_true",
                        help="only find the add-ons and say which have fixes (the app asks)")
    folder.add_argument("--as-is", nargs="*", default=[], metavar="ADDON",
                        help="add-ons to import as they are, without DAHungarianTutor's fixes")
    folder.add_argument("--force", action="store_true",
                        help="import again files already imported unchanged")
    for command in (imp, folder, course):
        pictures = command.add_mutually_exclusive_group()
        pictures.add_argument("--pictures", dest="no_pictures", action="store_false", default=None,
                              help="allow web pictures during imports and lessons")
        pictures.add_argument("--no-pictures", action="store_true", default=None,
                              help="disable web picture downloads during imports and lessons")
    sub.add_parser("ai-test", help="check the API key and model of each AI role (one short, "
                                   "paid request per model)")
    ac = sub.add_parser("apply-corrections",
                        help="apply card corrections: a findings file (one JSON per line) "
                             "or a file export-corrections wrote")
    ac.add_argument("findings", help="findings.jsonl or corrections.jsonl")
    ec = sub.add_parser("export-corrections",
                        help="write every card correction to a file, for another profile")
    ec.add_argument("out", help="corrections.jsonl")
    ac.add_argument("--severity", nargs="+", default=["wrong", "poor", "minor"],
                    choices=["wrong", "poor", "minor"])
    ac.add_argument("--yes", action="store_true", help="apply (without it: show what would)")
    bo = sub.add_parser("bake-off", help="compare models as exercise writers and graders")
    bo.add_argument("--generators", nargs="*", default=[])
    bo.add_argument("--graders", nargs="*", default=[])
    bo.add_argument("--per-model", type=int, default=15)
    bo.add_argument("--out", default="dahungariantutor-bake-off",
                    help="where to write the sheets (default: here, in dahungariantutor-bake-off)")
    bo.add_argument("--score", nargs=2, metavar=("SHEET", "KEY"))
    for command in ("export-profile", "restore-profile"):
        transfer = sub.add_parser(command, help=("back up" if command == "export-profile" else
                                                  "restore") + " the whole learner profile")
        transfer.add_argument("file", type=Path)
        transfer.add_argument("--replace", action="store_true", help=(
            "replace an existing backup file" if command == "export-profile" else
            "replace the current profile"))
        if command == "restore-profile":
            transfer.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    for noisy in ("httpx", "httpx2", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if args.check_telemetry:
        return 1 if check_telemetry() else 0

    from . import paths
    from .db import NewerDatabase
    try:
        if args.command in ("export-profile", "restore-profile"):
            if getattr(args, "window", False):
                from .gui.profile_transfer import restore_window
                restore_window(str(args.file))
                return 0
            from . import profile

            def stop(*_args) -> None:
                # The app's Cancel: unwind, so the half-written backup or the staged
                # profile is removed on the way out.
                raise SystemExit(143)
            signal.signal(signal.SIGTERM, stop)

            def activated() -> None:
                # The restored profile is in use: a Cancel now can't undo that, so it's
                # ignored, and the app is told (it reports what happened, not the exit).
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                print(profile.ACTIVATED, flush=True)
            try:
                if args.command == "export-profile":
                    profile.export_file(args.file, replace=args.replace)
                else:
                    profile.restore_file(args.file, replace=args.replace, activated=activated)
            except Exception as exc:
                print(f"Profile transfer failed: {exc}", file=sys.stderr)
                return 2
            print(f"{'Exported' if args.command == 'export-profile' else 'Restored'} {args.file}")
            return 0
        if args.command is None:
            # The app's windows: a profile on a share that stopped answering is said so,
            # not a freeze (gui/stall_guard.py).
            from .gui import stall_guard
            stall_guard.check_profile_answers()
        with paths.profile_lock():
            return _command(args)
    except paths.ProfileBusy as exc:
        print(exc, file=sys.stderr)
        return 2
    except NewerDatabase as exc:
        if args.command and args.command.startswith("import-"):
            _emit({"error": str(exc)})                 # the app shows it
        else:
            print(exc, file=sys.stderr)
        return 2


def _command(args: argparse.Namespace) -> int:
    from . import paths
    if args.command == "import-anki":
        # Killed by the app on Cancel; the default SIGTERM action is what we want.
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        with paths.import_running():
            return import_anki(args)

    if args.command == "import-folder":
        with paths.import_running():
            return import_folder(args)
    if args.command == "remove-deck":
        with paths.import_running():
            return remove_deck(args)
    if args.command == "import-course":
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        with paths.import_running():
            return import_course(args)

    if args.command == "ai-test":
        return ai_test(args)
    if args.command == "bake-off":
        return bake_off(args)
    if args.command == "apply-corrections":
        return apply_corrections(args)
    if args.command == "export-corrections":
        return export_corrections(args)

    from .gui.app import run
    return run(lesson_now=args.lesson_now)


if __name__ == "__main__":
    sys.exit(main())
