# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build src/dateacher/resources/word_levels.tsv: a learner's level (CEFR A1..C1) for
the commonest Hungarian dictionary words, so words sort by how soon a learner needs
them, not only by how often they are printed (köztársaság is common in the news, but
kávé is needed first).

    uv run python tools/build_word_levels.py [--count N] [--model M] [--workers W]

The AI levels word_ranks.tsv's commonest N words (names left out), 250 to a call,
several calls at once, at most --max-calls in a run; finished batches are kept in the
build cache's levels/ (--cache; tools/buildtools.py), so a run can resume. The table is
our own (written by the AI, from word lists only).
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from buildtools import complete_json  # noqa: E402

RANKS = ROOT / "src" / "dateacher" / "resources" / "word_ranks.tsv"
OUT = ROOT / "src" / "dateacher" / "resources" / "word_levels.tsv"
CACHE = buildtools.default_cache()
WORK = CACHE / "levels"
LEVELS = ["A1", "A2", "B1", "B2", "C1"]
BATCH = 250
# Everyday words a beginner needs to talk about people, work, the town and the day:
# rarely printed, so the AI levelled many later, but a course teaches them in its first
# lessons (the order MagyarOK's textbook teaches them in was the guide, 2026-12-12).
# They are A1 whatever the AI said.
EVERYDAY = sorted([
    "főnök", "hölgy", "ideges", "bent", "unalmas", "színész", "csendes", "kövér", "kényelmes",
    "éjfél", "szakács", "belváros", "mérnök", "esernyő", "piszkos", "vidám", "lusta",
    "szorgalmas", "jóképű", "pályaudvar", "sovány", "hétköznap", "pénztárca", "villamos",
    "kocsma", "foglalkozás", "sportol", "gyógyszertár", "bögre", "munkaidő", "fodrász",
    "parkoló", "zajos", "szimpatikus", "tegnapelőtt", "szemüveges", "benzinkút",
    "háromnegyed", "forgalmas", "uszoda", "élelmiszerbolt", "bemutatkozás", "biciklizik",
    "kávézik", "naptár", "művész", "környék", "türelmes", "nyugodt", "könyvelő",
    "informatikus", "barátságtalan", "türelmetlen", "jókedvű", "rosszkedvű", "cukrászda",
    "büfé", "söröző", "nemzetiség",
])

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["levels"],
    "properties": {"levels": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["word", "level"],
        "properties": {"word": {"type": "string"},
                       "level": {"type": "string", "enum": LEVELS}}}}},
}

SYSTEM = """You assign each Hungarian word the CEFR level at which an English-speaking \
learner of Hungarian needs it: A1 (first months: greetings, family, food, numbers, \
time, everyday verbs and adjectives), A2 (everyday life: shopping, travel, work, \
health, home), B1 (opinions, news, more abstract or specialised everyday topics), B2 \
(abstract, formal, official or technical language), C1 (rare, literary, specialised). \
Judge by how soon a learner needs the word in daily life, not by how often it is \
printed: news and official words (kormány, köztársaság, fejlesztés) are later than \
café, shop and family words, even when printed more often. Grammatical words (articles, \
pronouns, common conjunctions, postpositions) are A1 or A2. Each word is a dictionary \
form, given with its part of speech; answer for its commonest meaning. Answer every \
word given, spelt exactly as given."""


def words(count: int) -> list[tuple[str, str]]:
    out = []
    for line in RANKS.read_text("utf-8").splitlines():
        if line.startswith("#"):
            continue
        _rank, word, _zipf, pos, *_ = line.split("\t")
        if pos != "noun_prs":
            out.append((word, pos))
        if len(out) >= count:
            break
    return out


def run_batch(n: int, batch: list[tuple[str, str]], model: str) -> str:
    path = WORK / f"{n:03d}.json"
    if path.exists():
        return f"batch {n}: kept"
    prompt = "Level these words:\n" + "\n".join(f"{w} ({p})" for w, p in batch)
    reply = complete_json(model, SYSTEM, prompt, SCHEMA, timeout=600, max_tokens=24000)
    got = {x["word"]: x["level"] for x in reply.data["levels"]}
    missing = [w for w, _ in batch if w not in got]
    path.write_text(json.dumps({"levels": got, "model": reply.model, "usage": reply.usage},
                               ensure_ascii=False), "utf-8")
    return (f"batch {n}: {len(got)} levelled, {len(missing)} missing, "
            f"{reply.usage.get('input')} in / {reply.usage.get('output')} out")


HEADER = ("# A learner's CEFR level for common Hungarian dictionary words (word, level),\n"
          "# assigned by an AI model for DAHungarianTutor (tools/build_word_levels.py);\n"
          "# everyday words a beginner needs early are A1 (EVERYDAY there).\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=12000)
    ap.add_argument("--model", default="anthropic:claude-opus-5-5")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP)
    ap.add_argument("--max-calls", type=int, default=60, help=buildtools.MAX_CALLS_HELP)
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE, args.cache)
    buildtools.budget.limit = args.max_calls
    WORK.mkdir(parents=True, exist_ok=True)
    todo = words(args.count)
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    with ThreadPoolExecutor(args.workers) as pool:
        for line in pool.map(lambda nb: run_batch(nb[0], nb[1], args.model), enumerate(batches)):
            print(line, flush=True)
    levels: dict[str, str] = {}
    tokens_in = tokens_out = 0
    for path in sorted(WORK.glob("*.json")):
        data = json.loads(path.read_text("utf-8"))
        levels.update(data["levels"])
        tokens_in += data["usage"].get("input") or 0
        tokens_out += data["usage"].get("output") or 0
    wanted = {w for w, _ in todo}
    levels.update(dict.fromkeys(EVERYDAY, "A1"))
    rows = [f"{w}\t{levels[w]}" for w, _ in todo if w in levels]
    rows += [f"{w}\tA1" for w in EVERYDAY if w not in wanted]
    OUT.write_text(HEADER + "\n".join(rows) + "\n", "utf-8")
    print(f"{len(rows)} of {len(wanted)} words levelled; tokens {tokens_in} in, "
          f"{tokens_out} out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
