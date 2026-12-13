# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build src/dateacher/resources/fsi.jsonl and resources/fsi_audio/: the FSI Hungarian
Basic Course's words and basic sentences with their recordings, built into DAHungarianTutor.
The course (Hungarian Basic Course, Volume I, Augustus A. Koski and Ilona Mihályfy,
Foreign Service Institute, US Department of State, 1962) is a work of the US
government, so in the public domain; the clips come from the AnkiWeb deck that cut its
recordings into one per item (https://ankiweb.net/shared/info/124854924).

    uv run --group tools python tools/build_fsi.py --apkg PATH

The course is from the 1960s: items that would sound dated or odd in today's Hungarian
are left out. One model (Opus) reads them all and flags what may be; a second (Gemini)
checks that list; then each flagged item is sorted: really dated (left out), only a
spelling, OCR or translation error in its text (corrected to what the recording says),
or fine after all (kept). Decisions are kept in the build cache's fsi-*.json (--cache;
tools/buildtools.py), so a rebuild asks no AI; at most --max-calls AI calls in a run.

Recordings are re-encoded for speech (mono, 24 kHz, 40 kbit/s MP3, no metadata) under
their original names, and notes keep their original ids and fields: importing the FSI
deck as well then changes nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

DATA = ROOT / "src" / "dateacher" / "resources" / "fsi.jsonl"
ORIGINAL = ROOT / "src" / "dateacher" / "resources" / "fsi_original.json"
CORRECTIONS = Path(__file__).with_name("fsi_corrections.jsonl")
AUDIO = ROOT / "src" / "dateacher" / "resources" / "fsi_audio"
CACHE = buildtools.default_cache()
DECIDED = CACHE / "fsi-dated.json"
DECK = "Hungarian FSI I Vocab and Basic Sentences"
BATCH = 150
CREDITS = ("Hungarian Basic Course, Volume I, by Augustus A. Koski and Ilona "
           "Mihályfy, Foreign Service Institute, US Department of State, 1962: a work of the "
           "US government, so in the public domain. Its words and basic sentences with their "
           "recordings, as an AnkiWeb deck cut them into items "
           "(https://ankiweb.net/shared/info/124854924); items dated in today's Hungarian "
           "left out, errors in transcriptions and translations corrected, and the "
           "recordings re-encoded for DAHungarianTutor (mono MP3, without metadata).")

DATED = """You check items from the FSI Hungarian Basic Course (US Foreign Service \
Institute, early 1960s) for a vocabulary app that teaches today's Hungarian. Each item \
is a Hungarian word or sentence with its English. Name ONLY the items a Hungarian \
speaker today would find dated or odd: obsolete or archaic words, forms or spellings, \
things that no longer exist or work that way (old currency, Cold War or socialist-era \
institutions and titles, old technology), phrasing nobody uses now, or English that \
would mislead a learner about today's usage. Old-fashioned but still current \
expressions (Csókolom, Kezét csókolom, maga as a polite you) are fine: keep them. \
Diplomatic or formal situations are fine if the language is current. When unsure, \
keep. For each item to leave out, give its id and a short reason."""
CHECK = """You are a native Hungarian speaker. A reviewer wants to leave these items out \
of a modern Hungarian course as dated or odd (each with the reviewer's reason). For \
each, say whether you agree that a learner today should not learn it (agree true), or \
whether it is fine in today's Hungarian (agree false)."""
_OUT = {"type": "object", "additionalProperties": False, "required": ["items"],
        "properties": {"items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "reason"],
            "properties": {"id": {"type": "string"}, "reason": {"type": "string"}}}}}}
_AGREE = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["id", "agree"],
              "properties": {"id": {"type": "string"}, "agree": {"type": "boolean"}}}}}}


def dated(notes: list, model: str, reviewer: str) -> dict[str, str]:
    """note id -> why it is left out."""
    from dateacher import textnorm
    if DECIDED.exists():
        return json.loads(DECIDED.read_text("utf-8"))
    items = [{"id": str(n.note_id), "hu": textnorm.strip_html(n.fields["Expression"]),
              "en": textnorm.strip_html(n.fields["Meaning"])} for n in notes]
    proposed: dict[str, str] = {}
    for i in range(0, len(items), BATCH):
        reply = complete_json(model, DATED, json.dumps(items[i:i + BATCH],
                                                       ensure_ascii=False),
                              _OUT, timeout=300, max_tokens=8000)
        proposed.update({x["id"]: x["reason"] for x in reply.data["items"]})
        print(f"  read {min(i + BATCH, len(items))}/{len(items)}: {len(proposed)} proposed",
              flush=True)
    by_id = {x["id"]: x for x in items}
    payload = [{**by_id[x], "reason": why} for x, why in proposed.items() if x in by_id]
    agreed: dict[str, str] = {}
    for i in range(0, len(payload), 80):
        reply = complete_json(reviewer, CHECK, json.dumps(payload[i:i + 80],
                                                          ensure_ascii=False),
                              _AGREE, timeout=300, max_tokens=8000)
        for x in reply.data["items"]:
            if x["agree"] and x["id"] in proposed:
                agreed[x["id"]] = proposed[x["id"]]
    print(f"  {len(proposed)} proposed, {len(agreed)} agreed by both: left out")
    DECIDED.parent.mkdir(parents=True, exist_ok=True)
    DECIDED.write_text(json.dumps(agreed, ensure_ascii=False, indent=1), "utf-8")
    return agreed


TRIAGED = CACHE / "fsi-triage.json"
TRIAGE = """These items from the FSI Hungarian Basic Course (early 1960s) were flagged for a \
modern vocabulary app, each with the reason. Decide each one:
- "dated": the language itself, or the thing it is about, is outdated or odd in today's \
Hungarian (obsolete words or forms of address, institutions, currency units or technology \
that are gone): leave it out.
- "fix": the item is current Hungarian, but its text has a spelling, typing or OCR error, \
an old spelling, or a wrong or garbled English: give the corrected Hungarian (exactly the \
words a speaker says in the recording, spelt correctly today) and the corrected English. \
Surnames are not translated (Molnár úr = Mr. Molnár).
- "keep": it is fine as it is (a price in forints is still good Hungarian, even if the \
amount is from another time).
For "dated" and "keep", repeat the item's text unchanged."""
_TRIAGE = {"type": "object", "additionalProperties": False, "required": ["items"],
           "properties": {"items": {"type": "array", "items": {
               "type": "object", "additionalProperties": False,
               "required": ["id", "verdict", "hu", "en"],
               "properties": {"id": {"type": "string"},
                              "verdict": {"type": "string", "enum": ["dated", "fix", "keep"]},
                              "hu": {"type": "string"}, "en": {"type": "string"}}}}}}


def triage(notes: list, flagged: dict[str, str], model: str) -> dict[str, dict]:
    """note id -> {"verdict", "hu", "en"} for every flagged item."""
    from dateacher import textnorm
    from dateacher.grammar import morph
    if TRIAGED.exists():
        return json.loads(TRIAGED.read_text("utf-8"))
    h = morph.checker()
    by_id = {str(n.note_id): n for n in notes}
    items = [{"id": x, "hu": textnorm.strip_html(by_id[x].fields["Expression"]),
              "en": textnorm.strip_html(by_id[x].fields["Meaning"]), "reason": why}
             for x, why in flagged.items() if x in by_id]
    out: dict[str, dict] = {}
    for i in range(0, len(items), 60):
        reply = complete_json(model, TRIAGE, json.dumps(items[i:i + 60], ensure_ascii=False),
                              _TRIAGE, timeout=300, max_tokens=12000)
        for x in reply.data["items"]:
            out[x["id"]] = {"verdict": x["verdict"], "hu": x["hu"].strip(),
                            "en": x["en"].strip()}
    for d in out.values():
        if d["verdict"] == "fix" and morph.misspelled(h, d["hu"]):
            d["verdict"] = "dated"            # no fix the dictionary can confirm: leave out
            d["unconfirmed"] = True
    counts = {v: sum(1 for d in out.values() if d["verdict"] == v)
              for v in ("dated", "fix", "keep")}
    print(f"  triage: {counts}")
    TRIAGED.write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    return out


def encode(src: bytes, scratch: Path, name: str) -> bytes:
    raw = scratch / ("in-" + name)
    out = scratch / ("out-" + name)
    raw.write_bytes(src)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(raw),
                    "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                    "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "40k",
                    str(out)], check=True, timeout=60)
    data = out.read_bytes()
    raw.unlink()
    out.unlink()
    return data


def write_original(apkg: Path, notes: list) -> None:
    """resources/fsi_original.json: what the published deck is, so the app can refuse to
    import it again (fsi.is_original): its file's hash, and each note's id with a hash of
    its fields (ids and hashes only: none of its text)."""
    from dateacher import fsi
    digest = hashlib.sha256(apkg.read_bytes()).hexdigest()
    ORIGINAL.write_text(json.dumps({
        "about": "The published FSI deck (AnkiWeb 124854924): its file's SHA-256, and each "
                 "note's id with the first 16 hex digits of a SHA-256 of its fields.",
        "apkg_sha256": digest,
        "notes": {str(n.note_id): fsi.note_hash(n.fields) for n in notes}},
        ensure_ascii=False, sort_keys=True, indent=1) + "\n", "utf-8")


def main() -> int:
    from dateacher.anki.colpkg import Package
    ap = argparse.ArgumentParser()
    ap.add_argument("--apkg", type=Path, required=True,
                    help="the AnkiWeb deck's file, FSI_Hungarian_I_Vocab__Basic_Sentences_"
                         "with_audio.apkg (https://ankiweb.net/shared/info/124854924)")
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=50, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE, args.cache)
    buildtools.budget.limit = args.max_calls
    buildtools.need(args.apkg, "give --apkg the FSI deck's .apkg from AnkiWeb")
    with Package(args.apkg) as package:
        everything = package.notes()
        write_original(args.apkg, everything)
        notes = [n for n in everything if n.cards and n.cards[0].deck == DECK]
        flagged = dated(notes, args.model, args.reviewer)
        decided = triage(notes, flagged, args.model)
        leave = {x for x, d in decided.items() if d["verdict"] == "dated"}
        kept = []
        for n in notes:
            d = decided.get(str(n.note_id))
            if str(n.note_id) in leave:
                continue
            if d and d["verdict"] == "fix":
                # The text under the recording, put right (the recording says it right).
                n.fields = {**n.fields, "Expression": d["hu"], "Meaning": d["en"]}
            kept.append(n)
        names = sorted({name for n in kept for name in
                        re.findall(r"\[sound:([^\]]+)\]", n.fields["Audio"])})
        scratch = CACHE / "fsi-encode"
        scratch.mkdir(parents=True, exist_ok=True)
        AUDIO.mkdir(parents=True, exist_ok=True)
        wanted = {name: package.media_bytes(name) for name in names}

        def one(name: str) -> str | None:
            data = wanted[name]
            if not data or "/" in name:
                return name
            target = AUDIO / name
            encoded = encode(data, scratch, name)
            if not target.exists() or target.read_bytes() != encoded:
                target.write_bytes(encoded)
            return None

        with ThreadPoolExecutor(8) as pool:
            missing = [m for m in pool.map(one, names) if m]
    for stale in AUDIO.glob("*.mp3"):
        if stale.name not in names:
            stale.unlink()
    rows = [{"id": n.note_id, "fields": n.fields} for n in kept]
    # Our corrections, kept by note: an English put right, and each item's card (what
    # the learner sees over the course's text: meanings, notes, examples).
    fixes = {e["id"]: e for e in map(json.loads, CORRECTIONS.read_text("utf-8").splitlines())}
    for row in rows:
        if e := fixes.get(row["id"]):
            if "meaning" in e:
                row["fields"]["Meaning"] = e["meaning"]
            if "card" in e:
                row["card"] = e["card"]
            if "joins" in e:
                row["joins"] = e["joins"]
    # Then the corrections of the card review (tools/review_cards.py).
    import review_cards
    review_cards.apply_fsi(rows, review_cards.corrections("fsi"))
    # Last: no grammar-book words in what a learner reads, nor a label in the Hungarian
    # shown ("azt (accusative)" is shown as azt).
    import plain_words
    plain_words.reword_fsi(rows)
    head = {"deck": DECK, "version": hashlib.sha256(json.dumps(
                rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16],
            "licence": "public domain", "credits": CREDITS}
    DATA.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [head, *rows]),
                    "utf-8")
    size = sum(f.stat().st_size for f in AUDIO.glob("*.mp3"))
    fixed = sum(1 for d in decided.values() if d["verdict"] == "fix")
    print(f"{len(rows)} items ({len(leave)} dated ones left out, {fixed} corrected), "
          f"{len(names)} recordings "
          f"({size / 1e6:.1f} MB), {len(missing)} missing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
