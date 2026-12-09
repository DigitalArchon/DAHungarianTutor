# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pictures for DAHungarianTutor's own deck: Google's Noto Emoji drawings (Apache License 2.0),
for the words one plainly shows, in stages:

    uv run python tools/build_pictures.py match      candidates, and an AI's choice for each
    uv run python tools/build_pictures.py review     a second model's reading; wrong ones go
    uv run python tools/build_pictures.py fetch      the chosen drawings into the resources

match    every card of resources/deck.jsonl (export the deck first) is looked up in
         Unicode CLDR's Hungarian emoji names and keywords (kutya: 🐕 "kutya"; alma:
         🍎 "piros alma", keywords alma, gyümölcs). A model then picks, for each card
         with candidates, the one that plainly shows what the card means (its English),
         or none: a hamburger isn't "food", a face isn't "sad" unless that is what the
         card asks. Resumable.
review   a model from another provider reads each choice; one it finds wrong is dropped
         (no second choice is made: no picture is better than a wrong one).
fetch    the chosen drawings' 128-pixel PNGs, from Noto Emoji's repository at the
         pinned release, into resources/deck_pictures/, with Noto's LICENSE and a
         credits file. build_deck.py export then gives each card its picture.

Downloads are kept in the build cache (--cache; tools/buildtools.py), checked by
sha256; the choices too, so building again asks no model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

CACHE = buildtools.default_cache()
OUT = CACHE / "pictures"
CLDR_TAG = "49.0.0"                       # unicode-org/cldr-json, 22 October 2026
CLDR = {lang: (f"https://raw.githubusercontent.com/unicode-org/cldr-json/{CLDR_TAG}/"
               f"cldr-json/cldr-annotations-full/annotations/{lang}/annotations.json")
        for lang in ("hu", "en")}
CLDR_SHA256 = {"hu": "efcd815c5c8c218018c2c7c504be815d4804ab5308f9e59d2c85a2cb179e4986",
               "en": "6b6b6e0e5f211bc31cf3fa39f385d80dea6cd19ee19bbc6db9071fce3ae5d360"}
# googlefonts/noto-emoji, 30 November 2023: the last release whose LICENSE is the Apache
# License 2.0 its README names for the images (later ones put the fonts' OFL there).
NOTO_TAG = "v2.042"
NOTO = f"https://raw.githubusercontent.com/googlefonts/noto-emoji/{NOTO_TAG}"
DECK = ROOT / "src" / "dateacher" / "resources" / "deck.jsonl"
PICTURES = ROOT / "src" / "dateacher" / "resources" / "deck_pictures"
CHOICES = OUT / "choices.jsonl"
FLAGS = OUT / "review-flags.json"         # the reviewer's flags, with why
REVIEWED = OUT / "review.json"            # what is dropped after the chooser has answered
MAX_CANDIDATES = 10
MAX_PNG = 200_000

CREDITS_HEADER = (
    "Pictures in deck_pictures/: drawings from Noto Emoji by Google "
    "(https://github.com/googlefonts/noto-emoji, release " + NOTO_TAG + "), under the "
    "Apache License 2.0 (LICENSE in this folder), unchanged: the 128-pixel PNGs as "
    "published. Each was matched to its card through Unicode CLDR's Hungarian names for "
    "emoji, and chosen and checked by AI models. Each line: the file, the emoji and its "
    "English name.")


def _download(url: str, timeout: float = 60) -> bytes:
    with buildtools.https_open(url, timeout) as response:
        return response.read()


def cldr(lang: str) -> dict[str, dict]:
    """Emoji -> {"default": keywords, "tts": [name]} in that language (cached)."""
    path = OUT / f"cldr-{CLDR_TAG}-{lang}.json"
    if not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_download(CLDR[lang]))
    data = path.read_bytes()
    want = CLDR_SHA256.get(lang)
    if want and hashlib.sha256(data).hexdigest() != want:
        sys.exit(f"{path}: not the file pinned ({want}); delete it to download again")
    return json.loads(data)["annotations"]["annotations"]


def _plain(hu: str) -> str:
    return re.sub(r"[!?.]+$", "", hu.strip()).casefold()


def candidates(cards: list[dict]) -> dict[str, list[dict]]:
    """Card id -> the emoji CLDR names or tags with the card's word, its own name first."""
    hu, en = cldr("hu"), cldr("en")
    by_name: dict[str, list[str]] = {}
    by_keyword: dict[str, list[str]] = {}
    for emoji, a in hu.items():
        for name in a.get("tts", []):
            by_name.setdefault(name.casefold(), []).append(emoji)
        for word in a.get("default", []):
            by_keyword.setdefault(word.casefold(), []).append(emoji)
    out = {}
    for card in cards:
        word = _plain(card["hu"])
        found = list(dict.fromkeys(by_name.get(word, []) + sorted(
            by_keyword.get(word, []), key=lambda e: len(hu[e].get("default", [])))))
        if found:
            out[card["id"]] = [{"emoji": e, "name_hu": hu[e]["tts"][0],
                                "name_en": en.get(e, {}).get("tts", [""])[0]}
                               for e in found[:MAX_CANDIDATES]]
    return out


MATCH = """You choose pictures for the cards of a Hungarian vocabulary deck for \
English-speaking beginners. Each card has its Hungarian, the English it shows (en) and \
its part of speech, and a few emoji whose Unicode names or tags contain the word. For \
each card, choose the one emoji that plainly shows what the card means, so that a \
learner seeing the drawing thinks of the card's English: the thing itself (kutya, dog: \
🐕), an action that is drawn as such (úszik, to swim: 🏊), a feeling only when the card \
is that feeling and the face is its standard drawing. Choose none ("") when no candidate \
plainly shows the card's meaning: something merely related (étel, food: not 🍔), a wider \
or narrower thing (gyümölcs, fruit: not 🍎), another sense of the word (nap, day: not \
☀️, which is the sun), a symbol or sign, or when unsure. No picture is better than a \
misleading one."""
_MATCH_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cards"],
                 "properties": {"cards": {"type": "array", "items": {
                     "type": "object", "additionalProperties": False,
                     "required": ["id", "emoji"],
                     "properties": {"id": {"type": "string"},
                                    "emoji": {"type": "string"}}}}}}
REVIEW = """You check pictures chosen for the cards of a Hungarian vocabulary deck for \
English-speaking beginners. Each card has its Hungarian, the English it shows (en) and \
the emoji chosen for it, with the emoji's English name. Flag every card whose picture \
would make a learner think of something other than the card's English: another sense \
of the word, a related but different thing, a wider or narrower thing. Don't flag a \
picture that plainly shows the card's meaning. Give the id of each card you flag and \
why."""
ANSWER = """You chose pictures for the cards of a Hungarian vocabulary deck for \
English-speaking beginners, and a reviewer flagged some. For each, decide: "keep" when \
the drawing is the plain, usual picture of what the card means (🌊 for the sea, ❄️ for \
snow, 💃 for to dance), so that the reviewer's worry wouldn't mislead a learner; "drop" \
when the reviewer is right that a learner would think of something else (🚶 walking for \
to go, a grey heart for grey). When unsure, drop: no picture is better than a misleading \
one."""
_ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cards"],
                  "properties": {"cards": {"type": "array", "items": {
                      "type": "object", "additionalProperties": False,
                      "required": ["id", "decision"],
                      "properties": {"id": {"type": "string"},
                                     "decision": {"type": "string",
                                                  "enum": ["keep", "drop"]}}}}}}
_REVIEW_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["flagged"],
                  "properties": {"flagged": {"type": "array", "items": {
                      "type": "object", "additionalProperties": False,
                      "required": ["id", "why"],
                      "properties": {"id": {"type": "string"},
                                     "why": {"type": "string"}}}}}}


def deck_cards() -> list[dict]:
    rows = [json.loads(line) for line in DECK.read_text("utf-8").splitlines() if line.strip()]
    return [r for r in rows[1:] if r.get("kind") in ("word", "phrase")]


def _choices() -> dict[str, dict]:
    return ({c["id"]: c for c in map(json.loads, CHOICES.open())}
            if CHOICES.exists() else {})


def match(model: str, per_call: int = 40, workers: int = 4) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor
    cards = {c["id"]: c for c in deck_cards()}
    found = candidates(list(cards.values()))
    done = _choices()
    todo = [i for i in found if i not in done]
    print(f"{len(found)} of {len(cards)} cards have candidates; {len(todo)} to choose",
          flush=True)
    lock = threading.Lock()
    log = CHOICES.open("a", encoding="utf-8")

    def one(batch: list[str]) -> None:
        payload = [{"id": i, "hu": cards[i]["hu"], "en": cards[i]["en"],
                    "pos": cards[i].get("pos", ""), "candidates": found[i]} for i in batch]
        reply = complete_json(model, MATCH, "Choose the pictures:\n" + json.dumps(
            payload, ensure_ascii=False), _MATCH_SCHEMA, timeout=300, max_tokens=8000)
        allowed = {i: {c["emoji"] for c in found[i]} for i in batch}
        with lock:
            for item in reply.data["cards"]:
                i = item["id"]
                if i in allowed and (item["emoji"] in allowed[i] or not item["emoji"]):
                    log.write(json.dumps({"id": i, "emoji": item["emoji"],
                                          "model": reply.model}, ensure_ascii=False) + "\n")
            log.flush()

    batches = [todo[n:n + per_call] for n in range(0, len(todo), per_call)]
    try:
        with ThreadPoolExecutor(workers) as pool:
            for future in [pool.submit(one, b) for b in batches]:
                try:
                    future.result()
                except buildtools.CallLimit:
                    raise
                except Exception as exc:
                    print(f"  a batch failed ({exc}); run match again for it", flush=True)
    finally:
        log.close()
    chosen = sum(1 for c in _choices().values() if c["emoji"])
    print(f"{chosen} cards have a picture chosen", flush=True)


def review(reviewer: str, model: str, per_call: int = 60) -> None:
    """The reviewer flags; the chooser answers each flag (a reviewer can be mistaken);
    a flag it agrees with, or doesn't answer, drops the picture."""
    cards = {c["id"]: c for c in deck_cards()}
    en = cldr("en")
    choices = _choices()
    chosen = [c for c in choices.values() if c["emoji"] and c["id"] in cards]
    if FLAGS.exists():
        flagged: dict[str, str] = json.loads(FLAGS.read_text("utf-8"))
    else:
        flagged = {}
        _review(reviewer, chosen, cards, en, flagged, per_call)
        FLAGS.write_text(json.dumps(flagged, ensure_ascii=False, indent=1), "utf-8")
    items = [{"id": i, "hu": cards[i]["hu"], "en": cards[i]["en"],
              "emoji": choices[i]["emoji"], "reviewer": why}
             for i, why in flagged.items() if i in cards]
    kept: set[str] = set()
    for n in range(0, len(items), 40):
        reply = complete_json(model, ANSWER, json.dumps(items[n:n + 40], ensure_ascii=False),
                              _ANSWER_SCHEMA, timeout=300, max_tokens=8000)
        kept |= {c["id"] for c in reply.data["cards"] if c["decision"] == "keep"}
    dropped = {i: why for i, why in flagged.items() if i not in kept}
    REVIEWED.write_text(json.dumps(dropped, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(flagged)} flagged, {len(kept)} kept on a second look, {len(dropped)} "
          f"dropped: {len(chosen) - len(dropped)} pictures stay", flush=True)


def _review(model: str, chosen: list[dict], cards: dict, en: dict, flagged: dict,
            per_call: int) -> None:
    for n in range(0, len(chosen), per_call):
        payload = [{"id": c["id"], "hu": cards[c["id"]]["hu"], "en": cards[c["id"]]["en"],
                    "emoji": c["emoji"], "emoji_name": en.get(c["emoji"], {}).get("tts",
                                                                                 [""])[0]}
                   for c in chosen[n:n + per_call]]
        reply = complete_json(model, REVIEW, json.dumps(payload, ensure_ascii=False),
                              _REVIEW_SCHEMA, timeout=300, max_tokens=8000)
        flagged.update({f["id"]: f["why"] for f in reply.data["flagged"]})
        print(f"  reviewed {min(n + per_call, len(chosen))}/{len(chosen)}: "
              f"{len(flagged)} flagged", flush=True)


def noto_file(emoji: str) -> str:
    """Noto's file name for an emoji: its code points, without variation selectors."""
    return "emoji_u" + "_".join(f"{ord(ch):04x}" for ch in emoji if ch != "\ufe0f") + ".png"


def picked() -> dict[str, str]:
    """Card id -> emoji: chosen, and not flagged by the review."""
    flagged = json.loads(REVIEWED.read_text("utf-8")) if REVIEWED.exists() else {}
    return {i: c["emoji"] for i, c in _choices().items() if c["emoji"] and i not in flagged}


def fetch() -> None:
    """The chosen drawings into resources/deck_pictures/, with Noto's LICENSE and the
    credits; a manifest in the cache pins each file's sha256."""
    if not REVIEWED.exists():
        sys.exit("review the choices first")
    en = cldr("en")
    manifest_path = OUT / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    store = OUT / "png"
    store.mkdir(parents=True, exist_ok=True)
    emojis = sorted(set(picked().values()))
    PICTURES.mkdir(parents=True, exist_ok=True)
    for old in PICTURES.glob("emoji_u*.png"):
        old.unlink()
    lines: list[str] = []
    missing: list[str] = []
    for emoji in emojis:
        name = noto_file(emoji)
        cached = store / name
        if not cached.exists():
            try:
                data = _download(f"{NOTO}/png/128/{name}")
            except OSError as exc:
                print(f"  {name} ({emoji}): {exc}; left out", flush=True)
                missing.append(emoji)
                continue
            if not data.startswith(b"\x89PNG") or len(data) > MAX_PNG:
                sys.exit(f"{name}: not a picture as expected")
            cached.write_bytes(data)
        data = cached.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if manifest.setdefault(name, digest) != digest:
            sys.exit(f"{cached}: not the file pinned in {manifest_path}")
        (PICTURES / name).write_bytes(data)
        lines.append(f"{name}: {emoji} {en.get(emoji, {}).get('tts', [''])[0]}")
    licence = OUT / f"noto-LICENSE-{NOTO_TAG}"
    if not licence.exists():
        licence.write_bytes(_download(f"{NOTO}/LICENSE"))
    (PICTURES / "LICENSE").write_bytes(licence.read_bytes())
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True), "utf-8")
    (PICTURES / "credits.txt").write_text(CREDITS_HEADER + "\n" + "\n".join(lines) + "\n",
                                         "utf-8")
    print(f"{len(emojis)} drawings for {len(picked())} cards in "
          f"{PICTURES.relative_to(ROOT)}")


def relocate(cache: Path) -> None:
    """Another tool's --cache (build_deck.py export reads the choices)."""
    if cache / "pictures" != OUT:
        buildtools.relocate(globals(), CACHE, cache)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["match", "review", "fetch"])
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--reviewer", default="nanogpt:google/gemini-3.1-pro-preview")
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=100, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE, args.cache)
    buildtools.budget.limit = args.max_calls
    OUT.mkdir(parents=True, exist_ok=True)
    if args.stage == "match":
        match(args.model)
    elif args.stage == "review":
        review(args.reviewer, args.model)
    else:
        fetch()
    return 0


if __name__ == "__main__":
    sys.exit(main())
