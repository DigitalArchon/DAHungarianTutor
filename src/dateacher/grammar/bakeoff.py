# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare models for the generator and grader roles (design doc §8.4).

  dateacher bake-off --generators M1 M2 ... --graders M1 M2 ... [--per-model N]
  dateacher bake-off --score SHEET.csv KEY.json

Each generator writes the same set of exercises (same points, same types, in
the same order); each grader judges the same fixed answers, some wrong, some
right but worded differently. Everything goes into one sheet with the models'
names hidden and the rows shuffled; the key file says which row is whose. A
Hungarian speaker marks each row ok / awkward / wrong, and --score totals the
marks per model and role.
"""

from __future__ import annotations

import concurrent.futures
import csv
import io
import json
import random
import sqlite3
import zlib
from collections import defaultdict
from pathlib import Path

from .. import paths
from ..ai.client import AIError
from . import grader, morph, syllabus
from .generator import generate
from .review import cell

# Learner answers with a known right verdict: (task, stored answers, answer, verdict).
GRADER_CASES = [
    ("Translate into Hungarian: I'm in the house.", ["A házban vagyok."],
     "A házon vagyok.", "wrong"),
    ("Translate into Hungarian: I'm going to the shop.", ["Megyek a boltba.", "A boltba megyek."],
     "Megyek a boltban.", "wrong"),
    ("Translate into Hungarian: I see the dog.", ["Látom a kutyát."], "Látok a kutyát.",
     "wrong"),
    ("Translate into Hungarian: I see a dog.", ["Látok egy kutyát."], "Látom egy kutyát.",
     "wrong"),
    ("Translate into Hungarian: Yesterday the chef cooked fish.",
     ["Tegnap a szakács halat főzött."], "Tegnap a szakács halat főzte.", "wrong"),
    ("Translate into Hungarian: I love you.", ["Szeretlek."], "Szeretem téged.", "wrong"),
    ("Translate into Hungarian: I go to work by bus.", ["Busszal megyek dolgozni."],
     "Buszval megyek dolgozni.", "wrong"),
    ("Translate into Hungarian: The key isn't here.", ["A kulcs nincs itt."],
     "A kulcs nem van itt.", "wrong"),
    ("Translate into Hungarian: I'm not going in.", ["Nem megyek be."], "Nem bemegyek.",
     "wrong"),
    ("Translate into English: köszönöm", ["Thank you."], "please", "wrong"),
    ("Translate into Hungarian: I'm going to the shop.", ["Megyek a boltba."],
     "A boltba megyek.", "right"),
    ("Translate into English: Nagyon szívesen.", ["I'll be very glad to."], "you're welcome",
     "right"),
    ("Translate into Hungarian: I live in Budapest.", ["Budapesten lakom."],
     "Budapesten lakok.", "right"),
    ("Translate into English: kutya", ["dog"], "a dog", "right"),
    ("Translate into Hungarian: Yesterday the chef cooked fish.",
     ["Tegnap a szakács halat főzött."], "A szakács tegnap halat főzött.", "right"),
]

COLUMNS = ["row", "role", "point", "prompt", "answers", "english", "explanation",
           "auto_check", "mark", "note"]
FAILED = "the call failed (the key file says why)"


def plan(points: list[syllabus.Point], n: int, rng: random.Random) -> list[tuple[str, str]]:
    """The same (point, type) list for every generator."""
    usable = [p for p in points if p.usable_types]
    order = usable[:]
    rng.shuffle(order)
    out = []
    for i in range(n):
        p = order[i % len(order)]            # every point once before any comes again
        out.append((p.key, rng.choice(p.usable_types)))
    return out


def run(conn_factory, generators: list[str], graders: list[str], per_model: int,
        out_dir: Path, seed: int = 1) -> tuple[Path, Path]:
    rng = random.Random(seed)
    points = {p.key: p for p in syllabus.load()}
    tasks = plan(list(points.values()), per_model, rng)
    rows: list[dict] = []
    key: dict[str, dict] = {}

    def write_one(model: str, point_key: str, kind: str) -> dict:
        conn: sqlite3.Connection = conn_factory()
        # The same seed for every model (and every run): the same suggested words.
        seed = zlib.crc32(f"{point_key}/{kind}".encode())
        try:
            g = generate(conn, points[point_key], model, kind=kind, rng=random.Random(seed))
        finally:
            conn.close()
        if not g.payload:
            # The call failed: its message names the provider or the model, so it goes in
            # the key, and the marker sees only that it failed.
            return {"role": "generator", "model": model, "point": point_key, "prompt": "",
                    "answers": "", "english": "", "explanation": "",
                    "auto_check": FAILED, "error": "; ".join(g.problems)}
        h = morph.checker()
        problems = list(g.problems)
        if h:
            problems += morph.check_exercise(h, g.payload)
        p = g.payload
        return {"role": "generator", "model": model, "point": point_key,
                "prompt": p.get("prompt_hu") or p.get("prompt_en", ""),
                "answers": " | ".join(p.get("accepted_answers", [])),
                "english": p.get("prompt_en", ""), "explanation": p.get("explanation", ""),
                "auto_check": "; ".join(problems) or "ok"}

    def judge(model: str, case: tuple) -> dict:
        task, expected, answer, truth = case
        try:
            v = grader.grade(model, task, expected, answer, timeout=30)
        except AIError as exc:
            return {"role": "grader", "model": model, "point": task,
                    "prompt": f"answer: {answer}", "answers": " | ".join(expected),
                    "english": "verdict: none", "explanation": "", "auto_check": FAILED,
                    "error": str(exc)}
        ok = (v.result == "wrong") == (truth == "wrong")
        return {"role": "grader", "model": model, "point": task,
                "prompt": f"answer: {answer}", "answers": " | ".join(expected),
                "english": f"verdict: {v.result}", "explanation": v.explanation,
                "auto_check": "verdict right" if ok else f"verdict WRONG (should be {truth})"}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(write_one, m, pk, kind) for m in generators for pk, kind in tasks]
        jobs += [pool.submit(judge, m, case) for m in graders for case in GRADER_CASES]
        for job in concurrent.futures.as_completed(jobs):
            rows.append(job.result())
    rng.shuffle(rows)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    for i, r in enumerate(rows, 1):
        key[str(i)] = {"role": r["role"], "model": r["model"]}
        if r.get("error"):
            key[str(i)]["error"] = r["error"]
        w.writerow([i, r["role"]] + [cell(r[k]) for k in (
            "point", "prompt", "answers", "english", "explanation", "auto_check")] + ["", ""])
    sheet, key_file = out_dir / "bake-off.csv", out_dir / "bake-off-key.json"
    paths.atomic_write(sheet, buf.getvalue().encode("utf-8"))
    paths.atomic_write(key_file, json.dumps(key, indent=1).encode())
    return sheet, key_file


MARK_SCORES = {"ok": 1.0, "✅": 1.0, "awkward": 0.5, "🟡": 0.5, "wrong": 0.0, "❌": 0.0}


def score(sheet_text: str, key: dict) -> str:
    """Per model and role: rows marked, mean mark, automatic checks passed."""
    totals: dict[tuple[str, str], dict] = defaultdict(lambda: {"n": 0, "marked": 0,
                                                               "points": 0.0, "auto": 0})
    from .review import sheet_rows
    for row in sheet_rows(sheet_text):
        who = key.get(row.get("row", ""))
        if not who:
            continue
        t = totals[(who["role"], who["model"])]
        t["n"] += 1
        auto = row.get("auto_check", "")
        t["auto"] += int(auto in ("ok", "verdict right"))
        mark = (row.get("mark") or "").strip().lower()
        if mark in MARK_SCORES:
            t["marked"] += 1
            t["points"] += MARK_SCORES[mark]
    lines = [f"{'role':10} {'model':45} {'rows':>4} {'auto ok':>8} {'marked':>6} {'mark':>6}"]
    for (role, model), t in sorted(totals.items()):
        mean = f"{t['points'] / t['marked']:.0%}" if t["marked"] else "-"
        lines.append(f"{role:10} {model:45} {t['n']:>4} {t['auto'] / t['n']:>8.0%} "
                     f"{t['marked']:>6} {mean:>6}")
    return "\n".join(lines)
