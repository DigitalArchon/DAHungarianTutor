# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Record the built-in deck with computer voices: every word that has no person's
recording, in two voices, and every example sentence, in one (the two taking turns
card by card, so a learner hears both). MAI-Voice 2.1 (Microsoft's, through NanoGPT:
the voices chosen by ear in the voice comparison of 2026-12-04), the fuller of its two
models.

    uv run python tools/build_voices.py plan               what it would record, the cost
    uv run python tools/build_voices.py record [--limit N] [--workers N]
    uv run python tools/build_voices.py apply              into the app's resources

record   each clip is spoken, then heard back by a transcriber (Whisper): a sentence
         that doesn't come back as it was written is spoken again, by the other voice
         if need be, and the best take kept; one still unclear is listed for a person
         to hear. A word on its own is often misheard by the transcriber however well
         it is said, so a word is only listed, never spoken again for it. Resumable:
         every take and what was heard is kept in the build cache (voices/).
apply    the clips as resources/deck_voices/tts-<voice>-<hash>.mp3 (mono MP3, 24 kHz,
         40 kbit/s, as the deck's other recordings), named on each card ("audio": after
         any person's recording) and example ("audio"), and the deck's version renewed.

A word the FSI course has a recording of (resources/fsi.jsonl) or that has one from
Wikimedia Commons (deck_audio/) isn't recorded. Keys come from the keyring, as the app
reads them; the cost is said before anything is spent.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402

from dateacher import textnorm  # noqa: E402
from dateacher.tts.cache import word_text  # noqa: E402

RESOURCES = ROOT / "src" / "dateacher" / "resources"
DECK = RESOURCES / "deck.jsonl"
FSI = RESOURCES / "fsi.jsonl"
OUT_DIR = RESOURCES / "deck_voices"
CREDITS = RESOURCES / "deck_voices_credits.txt"
# Takes a person has listened to: voice, text, and "ok" (the mark comes off) or "redo".
CHECKED = ROOT / "tools" / "voices_checked.tsv"
CACHE = buildtools.default_cache() / "voices"

MODEL = "microsoft/mai-voice-2.1"
VOICES = {"reka": "hu-HU-Reka:MAI-Voice-2.1", "levente": "hu-HU-Levente:MAI-Voice-2.1"}
PRICE = 0.037 / 1000                  # dollars a character (NanoGPT, MAI-Voice 2.1)
TRANSCRIBER = "nanogpt:Whisper-Large-V3"
GOOD = 0.9                            # a sentence heard back this close is right
CREDITS_TEXT = ("Computer voices in deck_voices/, made for DAHungarianTutor with "
                "Microsoft's MAI-Voice 2.1 (the voices Réka and Levente, through NanoGPT) "
                "and re-encoded as mono MP3, 24 kHz, 40 kbit/s: the deck's words that have "
                "no person's recording, and its example sentences. Each sentence was "
                "heard back by a transcriber and spoken again where it was unclear.")


def deck_rows() -> tuple[dict, list[dict]]:
    lines = DECK.read_text("utf-8").splitlines()
    return json.loads(lines[0]), [json.loads(x) for x in lines[1:]]


def fsi_keys() -> set[str]:
    rows = [json.loads(x) for x in FSI.read_text("utf-8").splitlines()]
    return {textnorm.normalize_answer(r.get("hu", "")) for r in rows if r.get("hu")}


# What a person says for what a card shows: an abbreviation read out in full (a voice
# would spell it or leave it out: "A ház 10 m magas" came back as "tíz magas").
SAID_WORDS = {"m": "méter", "tv": "tévé", "sms": "esemes"}
_SAID = [(re.compile(r"(\d) m-re\b"), r"\1 méterre"), (re.compile(r"(\d) m\b"), r"\1 méter"),
         (re.compile(r"(\d) g\b"), r"\1 gramm")]


def spoken(text: str) -> str:
    """The words a voice is given for `text` (what a card shows)."""
    if text in SAID_WORDS:
        return SAID_WORDS[text]
    for pattern, said in _SAID:
        text = pattern.sub(said, text)
    return text


def clip_name(voice: str, text: str) -> str:
    digest = hashlib.sha256(f"{VOICES[voice]}\0{text}".encode()).hexdigest()[:16]
    return f"tts-{voice}-{digest}.mp3"


def plan() -> list[dict]:
    """Every clip to make: {"text", "voice", "kind": word|example, "card"}."""
    _, rows = deck_rows()
    recorded = fsi_keys()
    jobs = []
    for n, row in enumerate(rows):
        people = [a for a in row.get("audio", []) if not a.startswith("tts-")]
        if not people and textnorm.normalize_answer(row["hu"]) not in recorded:
            text = word_text(row["hu"]).replace("…", "")
            for voice in VOICES:
                jobs.append({"text": text, "voice": voice, "kind": "word", "card": row["id"]})
        voice = list(VOICES)[n % 2]
        for ex in row.get("examples", []):
            jobs.append({"text": ex["hu"], "voice": voice, "kind": "example",
                         "card": row["id"]})
    seen, out = set(), []
    for j in jobs:                           # the same sentence on two cards: once
        key = (j["voice"], j["text"])
        if key not in seen:
            seen.add(key)
            out.append(j)
    return out


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFC", text.casefold())
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


# A number said in words: a transcriber writes it in figures ("tizennyolc" -> "18",
# "negyvenen" -> "40-en"), so neither counts against a take.
_NUMBER = re.compile(r"^(nulla|egy|kettő|két|három|négy|öt|hat|hét|nyolc|kilenc|tíz|tizen|"
                     r"húsz|huszon|harminc|negyven|ötven|hatvan|hetven|nyolcvan|kilencven|"
                     r"száz|ezer|millió)+[a-záéíóöőúüű]{0,6}$")


_FIGURES = re.compile(r"\d[\d:.,]*(?:-?[a-záéíóöőúüű]{1,5}\b)?")   # 18, 40-en, 2:30


def heard_ratio(said: str, heard: str) -> float:
    """How close what was heard is to what was written: case, punctuation and spacing
    aside, and numbers (a transcriber writes them in figures, a deck in words)."""
    said, heard = said.casefold(), heard.casefold()
    if re.search(r"\d", said + heard):
        said, heard = (" ".join(w for w in _plain(_FIGURES.sub(" ", t)).split()
                                if not _NUMBER.match(w)) for t in (said, heard))
    return difflib.SequenceMatcher(None, _plain(said), _plain(heard)).ratio()


class Index:
    """voices/index.json in the build cache: "voice\\ttext" -> the take kept (its file
    in the cache, what the transcriber heard, how close, how many tries)."""

    def __init__(self) -> None:
        self.path = CACHE / "index.json"
        self.data = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
        self.lock = threading.Lock()

    def get(self, voice: str, text: str) -> dict | None:
        return self.data.get(f"{voice}\t{text}")

    def put(self, voice: str, text: str, value: dict) -> None:
        with self.lock:
            self.data[f"{voice}\t{text}"] = value
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=0), "utf-8")
            tmp.replace(self.path)


def _speak(text: str, voice: str, wav: Path) -> None:
    from dateacher.tts import nanogpt
    for attempt in range(3):
        try:
            nanogpt.render(text, VOICES[voice], wav, timeout=60)
            return
        except Exception:                      # busy, cut off: try again, then give up
            if attempt == 2:
                raise


def _hear(wav: Path) -> str:
    from dateacher.ai import transcribe
    return transcribe.transcribe(TRANSCRIBER, wav.read_bytes(), language="hu",
                                 timeout=60, unlock=False)


def _encode(wav: Path, mp3: Path) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(wav),
                    "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                    "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "40k",
                    str(mp3)], check=True, timeout=60)


def record_one(job: dict, index: Index) -> dict:
    """Speak a clip, hear it back; a sentence heard wrong is said again (then by the
    other voice), and the closest take kept under the voice it was asked for."""
    text, voice = job["text"], job["voice"]
    done = index.get(voice, text)
    if done:
        return done
    tries = [voice] if job["kind"] == "word" else [voice, voice, *[v for v in VOICES
                                                                 if v != voice]]
    best = None
    with tempfile.TemporaryDirectory() as work:
        for n, speaker in enumerate(tries):
            wav = Path(work) / f"{n}.wav"
            _speak(spoken(text), speaker, wav)
            try:
                heard = _hear(wav)
            except Exception:
                if job["kind"] != "word":
                    raise
                heard = ""        # too short to transcribe ("á"): kept, listed to hear
            ratio = heard_ratio(spoken(text), heard)
            if best is None or ratio > best["ratio"]:
                take = hashlib.sha256(f"{speaker}\0{text}\0{n}".encode()).hexdigest()[:20]
                mp3 = CACHE / "clips" / f"{take}.mp3"
                mp3.parent.mkdir(parents=True, exist_ok=True)
                _encode(wav, mp3)
                best = {"file": str(mp3.relative_to(CACHE)), "voice": speaker,
                        "heard": heard, "ratio": round(ratio, 3)}
            if ratio >= GOOD:
                break
    best["tries"] = n + 1
    index.put(voice, text, best)
    return best


def record(limit: int, workers: int) -> None:
    jobs = plan()
    index = Index()
    todo = [j for j in jobs if not index.get(j["voice"], j["text"])]
    if limit:
        todo = todo[:limit]
    chars = sum(len(j["text"]) for j in todo)
    print(f"{len(todo)} clips to make ({len(jobs) - len(todo) if not limit else '-'} done "
          f"already), {chars:,} characters: about ${chars * PRICE:.2f} of speech, more for "
          "a sentence said again, and the transcriber's minutes", flush=True)
    lock, counts = threading.Lock(), {"done": 0, "unclear": 0}

    def one(job: dict) -> None:
        got = record_one(job, index)
        with lock:
            counts["done"] += 1
            if job["kind"] == "example" and got["ratio"] < GOOD:
                counts["unclear"] += 1
            if counts["done"] % 100 == 0 or counts["done"] == len(todo):
                print(f"  {counts['done']}/{len(todo)}; {counts['unclear']} sentences still "
                      "unclear", flush=True)

    with ThreadPoolExecutor(workers) as pool:
        for future in [pool.submit(one, j) for j in todo]:
            try:
                future.result()
            except Exception as exc:              # one failing: the rest go on
                print(f"  a clip failed ({exc}); run record again for it", flush=True)


def report() -> list[dict]:
    """The takes a person should hear: sentences never heard back right, and words the
    transcriber heard as something else."""
    index = Index()
    out = []
    for job in plan():
        got = index.get(job["voice"], job["text"])
        ratio = heard_ratio(spoken(job["text"]), got["heard"]) if got else 1.0
        if ratio < GOOD:
            out.append({**job, **got, "ratio": round(ratio, 3)})
    return out


def checked() -> dict[tuple[str, str], str]:
    """(voice, text) -> "ok" or "redo", for the takes a person has listened to."""
    if not CHECKED.exists():
        return {}
    out = {}
    for line in CHECKED.read_text("utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            voice, text, verdict = line.split("\t")[:3]
            out[(voice, text)] = verdict.strip()
    return out


def apply() -> None:
    """The clips into the resources, and on the deck. A take the transcriber didn't hear
    back as written is marked unsure ("audio_unsure" on its card, or on its example:
    the app shows a red mark) until a person has listened to it (CHECKED: ok)."""
    import shutil
    head, rows = deck_rows()
    index = Index()
    heard_ok = checked()

    def unchecked(voice: str, text: str) -> bool:
        got = index.get(voice, text)
        return (bool(got) and heard_ok.get((voice, text)) != "ok"
                and heard_ratio(spoken(text), got["heard"]) < GOOD)
    missing, used = 0, set()
    by_card: dict[str, list[dict]] = {}
    for job in plan():
        by_card.setdefault(job["card"], []).append(job)
    OUT_DIR.mkdir(exist_ok=True)

    def place(job: dict) -> str | None:
        nonlocal missing
        got = index.get(job["voice"], job["text"])
        if not got:
            missing += 1
            return None
        name = clip_name(job["voice"], job["text"])
        target = OUT_DIR / name
        if not target.exists():
            shutil.copyfile(CACHE / got["file"], target)
        used.add(name)
        return name

    for n, row in enumerate(rows):
        jobs = {(j["kind"], j["text"]): j for j in by_card.get(row["id"], [])}
        people = [a for a in row.get("audio", []) if not a.startswith("tts-")]
        voices, unsure = [], []
        for job in by_card.get(row["id"], []):
            if job["kind"] == "word":
                name = place(job)
                if name:
                    voices.append(name)
                    if unchecked(job["voice"], job["text"]):
                        unsure.append(name)
        if unsure:
            row["audio_unsure"] = unsure
        else:
            row.pop("audio_unsure", None)
        row_audio = people + voices
        if row_audio:
            row["audio"] = row_audio
        else:
            row.pop("audio", None)
        voice = list(VOICES)[n % 2]
        for ex in row.get("examples", []):
            job = jobs.get(("example", ex["hu"])) or {"text": ex["hu"], "voice": voice,
                                                      "kind": "example"}
            said_by = job["voice"] if index.get(job["voice"], job["text"]) else None
            if said_by is None:
                # Said once already for another card (plan keeps a sentence once).
                said_by = next((v for v in VOICES if index.get(v, ex["hu"])), None)
            name = place({"text": ex["hu"], "voice": said_by, "kind": "example"}) \
                if said_by else None
            ex.pop("audio_unsure", None)
            if name:
                ex["audio"] = name
                if unchecked(said_by, ex["hu"]):
                    ex["audio_unsure"] = True
            else:
                ex.pop("audio", None)
                missing += 1
    for stale in OUT_DIR.glob("*.mp3"):
        if stale.name not in used:
            stale.unlink()
    head["version"] = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True)
                                     .encode()).hexdigest()[:16]
    if "MAI-Voice" not in head.get("credits", ""):
        head["credits"] = head.get("credits", "").rstrip(".") + (
            "; computer voices made with Microsoft's MAI-Voice 2.1 for DAHungarianTutor "
            "(see deck_voices_credits.txt).")
    DECK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [head, *rows]),
                    "utf-8")
    CREDITS.write_text(CREDITS_TEXT + "\n", "utf-8")
    size = sum(p.stat().st_size for p in OUT_DIR.glob("*.mp3"))
    print(f"{len(used)} clips in {OUT_DIR.relative_to(ROOT)} ({size / 1e6:.1f} MB); "
          f"{missing} not recorded yet; deck version {head['version']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["plan", "record", "report", "apply"])
    ap.add_argument("--limit", type=int, default=0, help="record: only the first N clips")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    if args.stage == "plan":
        jobs = plan()
        words = [j for j in jobs if j["kind"] == "word"]
        chars = sum(len(j["text"]) for j in jobs)
        print(f"{len(words)} word clips ({len({j['card'] for j in words})} words, two voices) "
              f"and {len(jobs) - len(words)} example sentences: {chars:,} characters, about "
              f"${chars * PRICE:.2f}")
    elif args.stage == "record":
        record(args.limit, args.workers)
    elif args.stage == "report":
        for r in report():
            print(f"{r['card']}\t{r['kind']}\t{r['voice']}\t{r['ratio']}\t{r['text']}\t"
                  f"heard: {r['heard']}")
    else:
        apply()
    return 0


if __name__ == "__main__":
    sys.exit(main())
