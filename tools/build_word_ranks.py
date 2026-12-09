# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build src/dateacher/resources/word_ranks.tsv: Hungarian dictionary words ranked by
how often they occur, every form counted for its dictionary word (mentünk, ment and
menni all count for megy; a prefixed verb, elmegy, stays a word of its own).

    uv run --group tools python tools/build_word_ranks.py

Two counts are blended, leaning on the everyday one: wordfreq's Hungarian data
(Wikipedia, OpenSubtitles subtitles, web text and Twitter: mostly written, CC BY-SA
4.0) and Tatoeba's Hungarian sentences (everyday sentences, CC BY 2.0 FR; downloaded
for tools/build_deck.py into the build cache, --cache). Written text alone put
greetings and café words far too late and news words (köztársaság, nemzetközi) far too
early. Each form is turned into its dictionary word(s) with the Magyar Ispell
dictionary through Hunspell, as the app does; a form that could be two words shares its
count between them. Names (po:noun_prs) are
kept and marked. The tables are CC BY-SA 4.0, as their sources allow.
"""

from __future__ import annotations

import bisect
import math
import re
import sys
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path

import wordfreq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import buildtools  # noqa: E402
from build_deck import CACHE, TATOEBA, TATOEBA_SHA256, TATOEBA_ZIP, sha256  # noqa: E402

from dateacher.frequency import readings  # noqa: E402
from dateacher.grammar import morph  # noqa: E402

OUT = ROOT / "src" / "dateacher" / "resources" / "word_ranks.tsv"
FORMS = ROOT / "src" / "dateacher" / "resources" / "word_forms.tsv"
KEEP = 25_000
EVERYDAY = 0.6           # Tatoeba's share of a word's score (written text: the rest)
FLOOR = 5e-7             # below wordfreq's smallest list: a word it doesn't have
_WORD = re.compile(r"[a-záéíóöőúüű]+(?:-[a-záéíóöőúüű]+)?")

HEADER = f"""\
# Hungarian dictionary words, most common first: every form counted for its dictionary
# word. Built by tools/build_word_ranks.py from wordfreq {version("wordfreq")}'s Hungarian data
# (Wikipedia, OpenSubtitles subtitles, web text, Twitter) blended with Tatoeba's
# Hungarian sentences ({EVERYDAY:.0%} Tatoeba), lemmatised with the Magyar Ispell dictionary
# (Hunspell). Licence: CC BY-SA 4.0. Credits: wordfreq by Robyn Speer
# (doi:10.5281/zenodo.7199437); subtitles from OpenSubtitles; sentences by Tatoeba's
# contributors (tatoeba.org, CC BY 2.0 FR).
# Columns: rank, word, blended zipf, part of speech, written zipf, Tatoeba uses.
"""
FORMS_HEADER = """\
# Hungarian word forms, most common first, each with the rank in word_ranks.tsv that a
# dictionary word as common as the form would have. From the same source and under the
# same licence as word_ranks.tsv (CC BY-SA 4.0). Columns: form, rank.
"""


def tatoeba_tokens() -> list[str]:
    """Every word of Tatoeba's Hungarian sentences (each sentence once)."""
    buildtools.need(TATOEBA_ZIP, "download https://www.manythings.org/anki/hun-eng.zip there "
                                 "and unpack its hun.txt beside it")
    if sha256(TATOEBA_ZIP) != TATOEBA_SHA256:
        sys.exit(f"{TATOEBA_ZIP} isn't the file this build was made from")
    sentences = dict.fromkeys(line.split("\t")[1] for line in
                              TATOEBA.read_text("utf-8").splitlines() if line.count("\t") >= 2)
    return [t.lower() for s in sentences for t in morph.words(s)]


def blend(written: float, everyday: float) -> float:
    """The score both counts give a word (frequencies as shares of all words)."""
    return 10 ** ((1 - EVERYDAY) * math.log10(max(written, FLOOR))
                  + EVERYDAY * math.log10(everyday))


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path, default=buildtools.default_cache(),
                    help=buildtools.CACHE_HELP + "; Tatoeba's sentences are read from it")
    args = ap.parse_args()
    buildtools.relocate(globals(), CACHE, args.cache)
    h = morph.checker()
    if h is None:
        print("Hunspell or the Hungarian dictionary isn't there (tools/fetch_hunspell.py)")
        return 1
    written_forms = {f: x for f, x in wordfreq.get_frequency_dict("hu", wordlist="small").items()
                     if _WORD.fullmatch(f)}
    tokens = [t for t in tatoeba_tokens() if _WORD.fullmatch(t)]
    everyday_forms = Counter(tokens)
    total = len(tokens)
    found: dict[str, list[tuple[str, str]]] = {}
    for form in set(written_forms) | set(everyday_forms):
        found[form] = readings(h, form)
    written, everyday = Counter(), Counter()
    pos: dict[str, Counter] = defaultdict(Counter)
    for form, ws in found.items():
        for word, p in ws:
            written[word] += written_forms.get(form, 0) / len(ws)
            everyday[word] += everyday_forms.get(form, 0) / len(ws)
            pos[word][p] += written_forms.get(form, 0) + everyday_forms.get(form, 0) / total
    score = {w: blend(written[w], (everyday[w] + 0.5) / total) for w in written | everyday}
    ranked = sorted(score.items(), key=lambda kv: -kv[1])[:KEEP]
    lines = [HEADER.rstrip("\n")]
    for n, (word, f) in enumerate(ranked, 1):
        wz = math.log10(max(written[word], FLOOR) * 1e9)
        lines.append(f"{n}\t{word}\t{math.log10(f * 1e9):.2f}\t"
                     f"{pos[word].most_common(1)[0][0]}\t{wz:.2f}\t{everyday[word]:.0f}")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Each form, on the same scale: the rank a dictionary word as common as it would
    # have (for decks with a card per form: vagyok, tudom).
    descending = [-f for _, f in ranked]
    form_lines = [FORMS_HEADER.rstrip("\n")]
    forms = {f: blend(written_forms.get(f, 0), (everyday_forms.get(f, 0) + 0.5) / total)
             for f, ws in found.items() if ws}
    for form, f in sorted(forms.items(), key=lambda kv: -kv[1]):
        form_lines.append(f"{form}\t{bisect.bisect_right(descending, -f) + 1}")
    FORMS.write_text("\n".join(form_lines) + "\n", encoding="utf-8")
    read = sum(1 for ws in found.values() if ws)
    print(f"{len(written_forms)} written forms and {len(everyday_forms)} Tatoeba forms "
          f"({total} words); {read} read by the dictionary; {len(score)} dictionary words, "
          f"the {len(ranked)} commonest kept")
    return 0


if __name__ == "__main__":
    sys.exit(main())
