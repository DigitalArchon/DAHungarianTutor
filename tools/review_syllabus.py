# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Have AI reviewers check the grammar syllabus, point by point.

    uv run python tools/review_syllabus.py MODEL [MODEL ...] [--only ID ...]

Keys come from the usual places (keyring or DATEACHER_<PROVIDER>_API_KEY).
Each model's findings are written to docs/syllabus-review/<model>.json; a
person then decides what to change. The reviewers advise: they never edit
the syllabus, and verified_by stays for a Hungarian speaker.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
from pathlib import Path

import buildtools
import yaml
from buildtools import complete_json

from dateacher.ai.client import AIError

ROOT = Path(__file__).resolve().parent.parent
SYLLABUS = ROOT / "src" / "dateacher" / "resources" / "syllabus.yaml"
OUT = ROOT / "docs" / "syllabus-review"

SYSTEM = """You are a meticulous reviewer of Hungarian grammar teaching material, \
with native-level Hungarian. A language-learning app teaches English speakers from \
this syllabus entry; an AI later writes exercises from it, so any error spreads.

Check:
- the rule: is it correct, and not misleading for a learner? Missing exceptions that \
matter at this level?
- every example: grammatical, correctly spelled (accents!), natural everyday \
Hungarian, and does the English translation match? Does it actually show the point?
- the pitfalls: correct?

Flag only real problems: errors, unnatural phrasing, misleading statements. Do not \
rewrite correct text for style. Be concrete: give the corrected Hungarian."""

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["ok", "minor", "major"]},
        "rule_problems": {"type": "array", "items": {"type": "string"}},
        "suggested_rule": {"type": "string"},
        "example_problems": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "index": {"type": "integer"},
                "problem": {"type": "string"},
                "corrected_hu": {"type": "string"},
                "corrected_en": {"type": "string"},
            },
            "required": ["index", "problem", "corrected_hu", "corrected_en"],
            "additionalProperties": False,
        }},
        "pitfall_problems": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "rule_problems", "suggested_rule", "example_problems",
                 "pitfall_problems"],
    "additionalProperties": False,
}


def review(model: str, point: dict) -> dict:
    entry = yaml.safe_dump(point, allow_unicode=True, sort_keys=False)
    numbered = "\n".join(f"{i}: {e['hu']} = {e['en']}" for i, e in enumerate(point["examples"]))
    user = (f"Syllabus entry:\n\n{entry}\nExamples by index:\n{numbered}\n\n"
            "Leave suggested_rule empty if the rule is fine.")
    try:
        reply = complete_json(model, SYSTEM, user, SCHEMA, effort="high", timeout=240,
                              max_tokens=16000)
        return {"id": point["id"], "seconds": round(reply.seconds, 1), **reply.data}
    except AIError as exc:
        return {"id": point["id"], "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+")
    parser.add_argument("--only", nargs="*", default=[])
    parser.add_argument("--max-calls", type=int, default=100, help=buildtools.MAX_CALLS_HELP)
    args = parser.parse_args()
    buildtools.budget.limit = args.max_calls
    points = yaml.safe_load(SYLLABUS.read_text("utf-8"))
    if args.only:
        points = [p for p in points if p["id"] in args.only]
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for model in args.models:
            for point in points:
                jobs[pool.submit(review, model, point)] = model
        results: dict[str, list] = {m: [] for m in args.models}
        for future in concurrent.futures.as_completed(jobs):
            results[jobs[future]].append(future.result())
    for model, found in results.items():
        found.sort(key=lambda r: [p["id"] for p in points].index(r["id"]))
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", model)
        (OUT / f"{name}.json").write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n")
        verdicts = [r.get("verdict", "error") for r in found]
        print(f"{model}: " + ", ".join(f"{v} {verdicts.count(v)}"
                                       for v in ("ok", "minor", "major", "error")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
