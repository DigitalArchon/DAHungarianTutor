# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""How DATeacher's AI talks to the learner about grammar: in plain words.

"You need the allative ending with rounded front harmony" told a beginner nothing.
Every prompt whose words the learner reads (an exercise's hint and explanation, the
grader's verdict, Explain) carries PLAIN; JARGON finds the words it rules out, so an
exercise that uses them is written again (grammar/generator.py) or, written before,
dropped for a new one (db.py, migration 14).
"""

from __future__ import annotations

import re

PLAIN = (
    "Write for a beginner who knows no grammar terms. Never use grammar-book words: no "
    "case names (allative, inessive, illative, accusative, dative...), no front, back or "
    "rounded vowels and no vowel harmony, no conjugation, imperative, conditional, "
    "infinitive, participle, postposition or suffix. Name an ending by its forms and what "
    "it does (-hoz/-hez/-höz: to someone; the -t on the thing acted on), and give the "
    "reason in everyday words (Ödön's last vowel is ö, so -höz; with 'the book' the verb "
    "takes its 'the' form: látom).")

JARGON = re.compile(
    r"\b(allative|ablative|adessive|elative|illative|inessive|sublative|superessive|"
    r"delative|terminative|essive|translative|instrumental|accusative|dative|nominative|"
    r"genitive|rounded|front vowels?|back vowels?|harmony|conjugation|subjunctive|"
    r"imperative|conditional|infinitive|participles?|postpositions?|suffix(es)?)\b",
    re.IGNORECASE)
