# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write one exercise for a grammar point (design doc §5.3, §8.1) and check it.

The generator gets the point's rule, examples and pitfalls from the syllabus,
the exercise type, and a sample of the words the learner knows. What comes
back is checked automatically before anyone sees it:

- the shape (JSON schema);
- for a cloze, the blank filled with the first accepted answer must give the
  full sentence (so the answer and the sentence can't disagree);
- the known-vocabulary rule: every content word is one the learner knows, a
  name or a common function word. Only a gap exercise may have a new word, and
  only as the word in brackets, which is shown with its English (strangers);
- length limits (short sentences, short explanations).
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from dataclasses import dataclass, field

from .. import textnorm
from ..ai.client import AIAnswerError, AIError, ModelRef, complete_json
from ..ai.plain import JARGON, PLAIN
from . import morph
from .syllabus import Point

BLANK = "___"
MAX_WORDS = 10                 # the design's limits (§8.1): asked for in the prompt,
MAX_EXPLANATION_WORDS = 25     # and checked the same, so what's asked is what passes

# Words that need no teaching: articles, pronouns, conjunctions, the most common
# verbs and adverbs. Content words outside the learner's list must be glossed.
_FUNCTION_WORDS = """
a az egy és is nem igen de vagy hogy mert ha ez ezt azt itt ott most ma már még csak én
te ő mi ti ők engem téged őt minket titeket őket ön önök maga van vannak volt lesz nincs
nincsenek lenni vagyok vagyunk vagytok ki mit kit hol hova honnan mikor miért hogyan
mennyi melyik milyen kié nagyon sok kevés minden semmi valami valaki mindig soha néha jó
rossz nagy kicsi megy jön akar tud szeret kell lehet csinál mond lát kér ad kettő két
három négy öt hat hét nyolc kilenc tíz akkor úgy így ahol amikor ahova ahonnan pedig tehát
sem se mind
"""
FUNCTION_WORDS = frozenset(_FUNCTION_WORDS.split())

EXERCISE_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt_hu": {"type": "string"},
        "prompt_en": {"type": "string"},
        "full_sentence_hu": {"type": "string"},
        "base_form": {"type": "string"},
        "base_gloss": {"type": "string"},
        "task_en": {"type": "string"},
        "accepted_answers": {"type": "array", "items": {"type": "string"}},
        "hint": {"type": "string"},
        "explanation": {"type": "string"},
        "content_words": {"type": "array", "items": {"type": "string"}},
        "new_words": {"type": "array", "items": {
            "type": "object",
            "properties": {"hu": {"type": "string"}, "en": {"type": "string"}},
            "required": ["hu", "en"], "additionalProperties": False}},
        "register": {"type": "string", "enum": ["te", "ön"]},
    },
    "required": ["prompt_hu", "prompt_en", "full_sentence_hu", "base_form", "base_gloss",
                 "task_en",
                 "accepted_answers",
                 "hint", "explanation", "content_words", "new_words", "register"],
    "additionalProperties": False,
}

SYSTEM = f"""You write short exercises for an English speaker learning Hungarian, for a \
language app that pops up a single quick exercise a few times an hour.

Rules:
- Teach exactly the grammar point given, following its rule as written. Never invent or \
"correct" rules; if the rule and your instinct differ, stay inside what the rule covers.
- Natural, everyday, correctly spelled Hungarian (accents matter). At most {MAX_WORDS} words.
- Build the sentence only from the learner's known words, in any form: conjugate and \
inflect them freely (every person and number, and the tenses and endings they have \
learned), so they meet their words in all their forms. Names of people and places are \
fine. Only a fill-the-gap exercise may use ONE word the learner doesn't know, and only as \
the word in brackets (base_form): list it in new_words with its English gloss. Any other \
exercise uses known words only, and new_words is empty.
- content_words: every noun, verb, adjective and adverb in the sentence, in dictionary \
form (verbs in the 3rd person singular present, e.g. lát, lakik).
- accepted_answers: every answer a careful teacher would accept, the most natural first. \
Include real alternatives (e.g. both lakom and lakok for -ik verbs).
- hint: a nudge in English that does not give the answer away.
- explanation: one line in English (at most {MAX_EXPLANATION_WORDS} words) saying why the \
answer is right.
- The hint, the explanation, task_en and an instruction in prompt_en are for the \
learner: {PLAIN}
- register: "te" unless the task asks for formal address.
Answer in JSON only."""

TYPE_TASKS = {
    "cloze_suffix": (
        "Exercise type: cloze_suffix. Write one Hungarian sentence where one word carries the "
        "ending this point teaches. In prompt_hu, replace that whole word with ___ and put its "
        "dictionary form in parentheses at the very end, e.g. \"___ lakom. (Budapest)\". "
        "base_form is that dictionary form (Budapest), and base_gloss says in English what it "
        "is, shortly (\"a city\", \"a man's name\", \"house\"). accepted_answers are the "
        "complete word as it belongs in the blank (Budapesten). prompt_en is the English "
        "meaning of the sentence. task_en tells the learner exactly what to do without "
        "giving the answer away: the word, what it is, and what the ending means with all "
        "of its forms (\"Put Győr (a city) in the blank with the ending for 'in' (-ban or "
        "-ben).\")."
    ),
    "cloze_verb": (
        "Exercise type: cloze_verb. Write one Hungarian sentence with a verb form this point "
        "teaches. In prompt_hu, replace the verb (with its prefix if attached) with ___ and put "
        "its dictionary form (3rd person singular present) in parentheses at the very end, e.g. "
        "\"Én ___ a filmet. (lát)\". base_form is that dictionary form (lát), base_gloss "
        "its English (to see). accepted_answers are the complete verb forms that fit "
        "(látom). prompt_en is the English meaning. task_en tells the learner exactly "
        "what to do without giving the answer away (\"Put lát (to see) in the blank: I am "
        "seeing it, and it's 'the film', a definite thing.\")."
    ),
    "transformation": (
        "Exercise type: transformation. prompt_hu is a short Hungarian sentence the learner "
        "must change; prompt_en is the instruction in English, saying exactly what to change "
        "so that the result uses this point, in plain words (e.g. \"Make it 'the book' "
        "instead of 'a book'\", \"Make it negative, with nem\"). accepted_answers are the "
        "changed sentences a teacher would accept; full_sentence_hu is the most natural one. "
        "base_form, base_gloss and task_en are empty."
    ),
    "register_switch": (
        "Exercise type: register_switch. prompt_hu is a short informal Hungarian sentence "
        "said to one person (te); prompt_en is \"Say it politely, to someone you call ön.\" "
        "accepted_answers are the polite versions (the verb in its he/she form, with or "
        "without ön); full_sentence_hu is the most natural one. base_form, base_gloss and "
        "task_en are empty."
    ),
    "tense_switch": (
        "Exercise type: tense_switch. prompt_hu is a short Hungarian present-tense sentence; "
        "prompt_en asks for another time and/or person, in plain English (e.g. \"Say it in "
        "the past, about 'they'.\"). accepted_answers are the changed sentences; "
        "full_sentence_hu is the most natural one. base_form, base_gloss and task_en are "
        "empty."
    ),
    "translation": (
        "Exercise type: translation. Write a short English sentence (prompt_en) whose Hungarian "
        "translation needs this point. prompt_en is that sentence alone: no \"Translate\" "
        "before it and no quotation marks round it (the lesson says what to do). prompt_hu, "
        "base_form, base_gloss and task_en are empty. "
        "accepted_answers are natural Hungarian translations, including word-order "
        "variants a teacher would accept; full_sentence_hu is the most natural one."
    ),
}


@dataclass
class Generated:
    type: str
    payload: dict
    model: str
    problems: list[str] = field(default_factory=list)
    # The writer couldn't be asked, or didn't answer (no key, a timeout): the factory
    # decides from its kind whether that counts as a failure.
    error: AIError | None = None

    @property
    def ok(self) -> bool:
        return not self.problems


MIN_VOCABULARY = 60       # below this many words met, the core vocabulary tops it up
# A word being learned counts as one to build on once its last GOING_WELL answers were
# right, without help, and it has left its first day's steps (remembered SETTLED_DAYS).
GOING_WELL = 3
SETTLED_DAYS = 1.0
# For a word v: how many of its last GOING_WELL answers were right, unaided.
RIGHT_RUN = (
    "(SELECT count(*) FROM (SELECT r.result, r.hint_used FROM reviews r JOIN items ri ON "
    "ri.id=r.item_id WHERE ri.kind='vocab' AND ri.ref_id=v.id AND r.result IN "
    "('correct','variant','accent','understood','wrong') ORDER BY r.id DESC "
    f"LIMIT {GOING_WELL}) last WHERE last.result IN ('correct','variant') AND "
    "last.hint_used=0)")


def _vocabulary(conn: sqlite3.Connection, known_days: float, limit: int,
                top_up: bool = True, learning: bool = True) -> list[sqlite3.Row]:
    """Known words first (marked Known, stable for known_days: design §5.3, or being
    learned and going well: GOING_WELL), then,
    with `learning`, words being learned, most stable first. Words never met only with
    `top_up`, for a beginner who has met fewer than MIN_VOCABULARY: the first in learning
    order. A conversation takes all three: it needs words to start from. A grammar
    exercise takes only the known words (learning=False, top_up=False): it's built from
    words the learner knows, as Settings › Learning says."""
    rows = conn.execute(
        f"""SELECT v.key, v.hu, v.en, v.hu_variants, v.known, v.intro_order, v.pos,
                  (SELECT max(json_extract(i.fsrs_state, '$.stability')) FROM items i
                   WHERE i.kind='vocab' AND i.ref_id=v.id AND i.fsrs_state IS NOT NULL)
                  AS stability, {RIGHT_RUN} AS right_run
           FROM study_vocab v WHERE v.kind='word'""").fetchall()
    known = [r for r in rows if r["known"] or (r["stability"] or 0) >= known_days
             or ((r["stability"] or 0) >= SETTLED_DAYS and r["right_run"] >= GOING_WELL)]
    if not learning:
        return known[:limit]
    being_learned = sorted((r for r in rows if r not in known and r["stability"] is not None),
                           key=lambda r: -r["stability"])
    met = known + being_learned
    if top_up and len(met) < MIN_VOCABULARY:
        unmet = sorted((r for r in rows if r["stability"] is None and not r["known"]),
                       key=lambda r: r["intro_order"])
        met += unmet[:MIN_VOCABULARY - len(met)]
    return met[:limit]


def familiar_vocabulary(conn: sqlite3.Connection, limit: int = 300,
                        known_days: float = 7, top_up: bool = True,
                        learning: bool = True) -> list[tuple[str, str]]:
    """The words to build sentences from (see _vocabulary)."""
    return [(r["hu"], r["en"])
            for r in _vocabulary(conn, known_days, limit, top_up, learning)]


def allowed_words(conn: sqlite3.Connection, limit: int = 600,
                  known_days: float = 7, top_up: bool = True,
                  learning: bool = True) -> set[str]:
    """Normalised dictionary forms the known-vocabulary check accepts."""
    allowed = set(FUNCTION_WORDS)
    for row in _vocabulary(conn, known_days, limit, top_up, learning):
        allowed.add(row["key"])
        allowed.add(textnorm.normalize_answer(row["hu"]))
        for variant in json.loads(row["hu_variants"]):
            allowed.add(textnorm.normalize_answer(variant))
    return allowed


def build_prompt(point: Point, kind: str, vocab: list[tuple[str, str]], register: str,
                 recent_errors: list[str], avoid: list[str] | None = None,
                 suggest: list[str] | None = None, person: str = "",
                 learned: tuple[list[str], list[str]] = ([], [])) -> str:
    examples = "\n".join(f"- {e['hu']} = {e['en']}" for e in point.examples)
    words = ", ".join(f"{hu} ({en})" for hu, en in vocab)
    parts = [
        f"Grammar point: {point.title} [{point.key}]",
        f"Rule: {point.rule}",
        f"Examples:\n{examples}",
    ]
    if point.pitfalls:
        parts.append(f"Pitfalls: {point.pitfalls}")
    parts.append(TYPE_TASKS[kind])
    if register == "ön":
        parts.append("Use formal address (ön / önök with 3rd person forms).")
    if person:
        parts.append(f"Person: build it around {PERSONS[person]} (the subject, or the owner "
                     "for a possessive ending), unless the exercise type fixes the person.")
    done, todo = learned
    if done:
        parts.append("Grammar the learner has learned (use it freely in the rest of the "
                     "sentence, varying tense and person): " + "; ".join(done))
    if todo:
        parts.append("Not learned yet (keep it out of the rest of the sentence where you "
                     "can): " + "; ".join(todo))
    if recent_errors:
        parts.append("The learner recently got these wrong on this point (vary the exercise "
                     "and target the weakness): " + "; ".join(recent_errors[:3]))
    if avoid:
        parts.append("Already written for this point (write something clearly different, "
                     "with other words): " + " | ".join(avoid[:12]))
    if suggest:
        parts.append("For variety, try building it around one of: " + ", ".join(suggest))
    parts.append(f"The learner's known words: {words}")
    return "\n\n".join(parts)


def generate(conn: sqlite3.Connection, point: Point, model: ModelRef | str,
             kind: str | None = None, register: str = "te", rng: random.Random | None = None,
             recent_errors: list[str] | None = None, timeout: float = 90.0,
             known_days: float = 7) -> Generated:
    rng = rng or random.Random()
    kinds = point.usable_types or ["translation"]
    kind = kind or rng.choice(kinds)
    if kind == "register_switch":
        register = "te"        # its task is an informal sentence made formal
    # Only words the learner has met: grammar in familiar words (design §1).
    vocab = familiar_vocabulary(conn, known_days=known_days, top_up=False, learning=False)
    # The same prompt gives the same sentence: tell it what exists, and nudge it elsewhere.
    avoid = [json.loads(r[0]).get("full_sentence_hu", "") for r in conn.execute(
        "SELECT e.payload FROM exercises e JOIN items i ON i.id=e.item_id "
        "JOIN grammar_points g ON g.id=i.ref_id WHERE g.key=? ORDER BY e.id DESC LIMIT 12",
        (point.key,))]
    suggest = [hu for hu, _en in rng.sample(vocab, min(6, len(vocab)))]
    person = pick_person(conn, point, kind, register, rng)
    prompt = build_prompt(point, kind, vocab, register, recent_errors or [],
                          [a for a in avoid if a], suggest, person, learned_grammar(conn, point))
    allowed = known_words(conn, known_days)
    h = morph.checker()
    known = known_lemmas(h, allowed) if h else set()
    prefixes_ok = prefixes_allowed(conn, point.key)
    result = None
    for _attempt in range(2):
        try:
            reply = complete_json(model, SYSTEM, prompt, EXERCISE_SCHEMA, effort="medium",
                                  timeout=timeout)
        except AIAnswerError as exc:
            # Paid for, but unusable: a rejected exercise, counted against the point.
            return Generated(kind, {}, str(model), [f"unusable answer: {exc}"])
        except AIError as exc:
            return Generated(kind, {}, str(model), [f"generator: {exc}"], error=exc)
        payload = dict(reply.data)
        payload.update(type=kind, grammar_id=point.key, person=person)
        if kind == "translation":
            payload["prompt_en"] = textnorm.sentence_asked(payload.get("prompt_en", ""))
        result = Generated(kind, payload, reply.model,
                           check(payload, allowed, h, known, prefixes_ok))
        strangers = [p for p in result.problems if p.startswith(UNKNOWN)]
        if not strangers or len(strangers) < len(result.problems):
            break
        # Only words the learner hasn't met: one more try, saying which.
        prompt += (f"\n\nYour last exercise ({payload.get('full_sentence_hu', '')}) used "
                   f"{strangers[0][len(UNKNOWN):]}. Write a new one from the known words "
                   "only (in any form).")
    return result


PERSONS = {"én": "I (én)", "te": "you, one person, informal (te)", "ő": "he or she (ő)",
           "mi": "we (mi)", "ti": "you, several people, informal (ti)", "ők": "they (ők)",
           "ön": "you, formal (ön, with 3rd-person forms)",
           "önök": "you, several people, formal (önök)"}
# Points whose exercise type or subject fixes the person.
FIXED_PERSON = frozenset({"lak_lek", "formal_address"})
PREFIX_POINTS = frozenset({"verb_prefixes", "prefix_word_order"})
UNKNOWN = "words the learner doesn't know, not glossed: "


def prefixes_allowed(conn: sqlite3.Connection, point_key: str) -> bool:
    """Whether a prefixed verb counts as known when its verb is (once prefixes are taught,
    or on the prefix points themselves)."""
    return point_key in PREFIX_POINTS or point_met(conn, "verb_prefixes")


def point_met(conn: sqlite3.Connection, key: str) -> bool:
    """The writer can use points the learner marked Known without practising them."""
    return conn.execute(
        "SELECT 1 FROM items i JOIN grammar_points g ON g.id=i.ref_id WHERE i.kind='grammar' "
        "AND g.key=? AND (g.known=1 OR i.introduced_at IS NOT NULL)", (key,)).fetchone() is not None


def pick_person(conn: sqlite3.Connection, point: Point, kind: str, register: str,
                rng: random.Random) -> str:
    """The person this exercise is built around: the one this point's recent exercises
    used least, so every person comes round. "" when the exercise fixes it."""
    if kind == "register_switch" or point.key in FIXED_PERSON:
        return ""
    options = ["ön", "önök"] if register == "ön" else ["én", "te", "ő", "mi", "ti", "ők"]
    used = {p: 0 for p in options}
    for (payload,) in conn.execute(
            "SELECT e.payload FROM exercises e JOIN items i ON i.id=e.item_id "
            "JOIN grammar_points g ON g.id=i.ref_id WHERE g.key=? ORDER BY e.id DESC LIMIT 12",
            (point.key,)):
        person = json.loads(payload).get("person", "")
        if person in used:
            used[person] += 1
    least = min(used.values())
    return rng.choice([p for p, n in used.items() if n == least])


def learned_grammar(conn: sqlite3.Connection, point: Point) -> tuple[list[str], list[str]]:
    """Titles of the grammar points introduced (with this one) and of those not yet. Not
    the listening one: what someone answers is no grammar to write with."""
    rows = [r for r in conn.execute(
        "SELECT g.key, g.title, g.known OR EXISTS (SELECT 1 FROM items i "
        "WHERE i.kind='grammar' AND i.ref_id=g.id AND i.introduced_at IS NOT NULL), "
        "g.exercise_types "
        "FROM grammar_points g ORDER BY g.ord") if json.loads(r[3]) != ["respond"]]
    done = [r[1] for r in rows if r[2] or r[0] == point.key]
    todo = [r[1] for r in rows if not (r[2] or r[0] == point.key)]
    return done, todo


def known_words(conn: sqlite3.Connection, known_days: float = 7) -> set[str]:
    """Every word the learner knows (marked Known, or remembered known_days), with the
    free ones: what a grammar exercise may be built from. Not capped like the prompt's
    list: a known word the writer chose from beyond it is still known."""
    return allowed_words(conn, limit=1_000_000, known_days=known_days, top_up=False,
                         learning=False)


def known_count(conn: sqlite3.Connection, known_days: float = 7) -> int:
    """How many words the learner knows (the free ones not counted)."""
    return len(_vocabulary(conn, known_days, 1_000_000, top_up=False, learning=False))


def known_nouns_and_verbs(conn: sqlite3.Connection, known_days: float = 7) -> int:
    """How many of the words the learner knows are words to build a sentence on: nouns
    and verbs (a word with no part of speech counts, as some decks give none, unless
    it's one of the first steps). With the first greetings marked Known and nothing
    else, the writer wrote 19 sentences of 20 opening Igen, Nem, Bocsánat or Szia."""
    from .. import frequency
    steps = {textnorm.normalize_answer(s["hu"]) for s in frequency.first_steps()}
    count = 0
    for row in _vocabulary(conn, known_days, 1_000_000, top_up=False, learning=False):
        kinds = set((row["pos"] or "").split("/"))
        if kinds & {"noun", "verb"} or (
                not row["pos"] and textnorm.normalize_answer(row["hu"]) not in steps):
            count += 1
    return count


GAP_TYPES = ("cloze_suffix", "cloze_verb")


def new_word(p: dict) -> set[str]:
    """The one word the learner needn't know: in a gap exercise, the word in brackets
    when it's glossed (it's shown with its English, and putting it in the right form is
    the task). In a translation, a new word would be one to produce from nothing (főz in
    "Are you cooking tomorrow evening too?"): none there."""
    if p.get("type") not in GAP_TYPES:
        return set()
    base = textnorm.normalize_answer(p.get("base_form", ""))
    glossed = {textnorm.normalize_answer(w.get("hu", "")) for w in p.get("new_words", [])
               if isinstance(w, dict)}
    return {base} if base and base in glossed else set()


def strangers(p: dict, allowed: set[str], h: morph.Hunspell | None = None,
              known: set[str] | None = None, prefixes_ok: bool = False) -> list[str]:
    """Words of an exercise's sentence the learner doesn't know, in any form (its one
    glossed new word aside). With the dictionary (h, and known: the learner's words as
    dictionary forms) every word is looked at; without it, the model's own list of
    content words."""
    # The participles point teaches making them: there, fekvő is fekszik.
    participles_ok = p.get("grammar_id") == "participles"
    full, kind = p.get("full_sentence_hu", ""), p.get("type")
    glossed = new_word(p)
    unknown: list[str] = []
    if h is not None and known is not None:
        new = known_lemmas(h, glossed)
        texts = [full] + ([p.get("prompt_hu", "")] if kind in (
            "transformation", "register_switch", "tense_switch") else [])
        for text in texts:
            unknown += [w for w in morph.unknown_words(h, text, known | new, prefixes_ok,
                                                       participles_ok) if w not in unknown]
    else:
        for word in p.get("content_words", []):
            norm = textnorm.normalize_answer(word)
            if not norm or norm in allowed or norm in glossed or word[:1].isupper():
                continue
            unknown.append(word)
    return unknown


def known_lemmas(h: morph.Hunspell, allowed: set[str]) -> set[str]:
    """The dictionary forms of the learner's words (and the free ones), lowercase."""
    known = set()
    for entry in allowed:
        for word in morph.words(entry):
            known.add(word.lower())
            known |= morph.lemmas(h, word)
    return known


def fill_blank(prompt_hu: str, answer: str) -> str:
    """The cloze with its blank filled and the dictionary form in brackets dropped."""
    filled = prompt_hu.replace(BLANK, answer, 1)
    return re.sub(r"\s*\([^()]*\)\s*$", "", filled).strip()


def check(p: dict, allowed: set[str], h: morph.Hunspell | None = None,
          known: set[str] | None = None, prefixes_ok: bool = False) -> list[str]:
    """Problems with a generated exercise. With the dictionary (h, and known: the
    learner's words as dictionary forms), every word of the sentence must be built on a
    known word, in any form; without it, the model's own list of content words is used."""
    problems = shape_problems(p)
    full = p.get("full_sentence_hu", "")
    kind = p.get("type")
    if len(full.split()) > MAX_WORDS:
        problems.append(f"the sentence is longer than {MAX_WORDS} words")
    if len(p.get("explanation", "").split()) > MAX_EXPLANATION_WORDS:
        problems.append("the explanation is too long")
    if kind in ("cloze_suffix", "cloze_verb"):
        task = textnorm.normalize_answer(p.get("task_en", ""))
        if not task:
            problems.append("task_en is missing: say what to put in the blank")
        elif any(f" {textnorm.normalize_answer(a)} " in f" {task} "
                 for a in p.get("accepted_answers", []) if a.strip()):
            problems.append("task_en gives the answer away")
    learner = ["hint", "explanation", "task_en"] + (
        ["prompt_en"] if kind in ("transformation", "register_switch", "tense_switch") else [])
    for name in learner:
        term = JARGON.search(p.get(name, ""))
        if term:
            problems.append(f"the {name} uses a grammar term ({term.group()}): say it in "
                            "plain words")

    if len({textnorm.normalize_answer(w["hu"]) for w in p.get("new_words", [])}) > 1:
        problems.append("more than one new word")
    unknown = strangers(p, allowed, h, known, prefixes_ok)
    if unknown:
        problems.append(UNKNOWN + ", ".join(unknown))
    return problems


def shape_problems(p: dict) -> list[str]:
    """What would break the lesson itself: no answers, a cloze without its one blank, a
    change or a translation without what it asks. Also checked on a person's edit."""
    problems: list[str] = []
    kind = p.get("type")
    answers = [a for a in p.get("accepted_answers", []) if a.strip()]
    if not answers:
        problems.append("no accepted answers")
    full = p.get("full_sentence_hu", "")
    if kind in ("cloze_suffix", "cloze_verb"):
        prompt = p.get("prompt_hu", "")
        if prompt.count(BLANK) != 1:
            problems.append("the cloze must have exactly one ___")
        elif not re.search(r"\([^()]+\)\s*$", prompt):
            problems.append("the cloze must end with its dictionary form in brackets")
        elif answers and textnorm.normalize_answer(fill_blank(prompt, answers[0])) != \
                textnorm.normalize_answer(full):
            problems.append(f"filling the blank with {answers[0]!r} doesn't give the full "
                            f"sentence {full!r}")
    elif kind in ("transformation", "register_switch", "tense_switch"):
        if not p.get("prompt_hu", "").strip() or not p.get("prompt_en", "").strip():
            problems.append("a change needs a Hungarian sentence and an instruction")
        elif BLANK in p.get("prompt_hu", ""):
            problems.append("a change has no blank")
        if answers and textnorm.normalize_answer(full) not in {
                textnorm.normalize_answer(a) for a in answers}:
            problems.append("the full sentence isn't among the accepted answers")
        if answers and textnorm.normalize_answer(p.get("prompt_hu", "")) in {
                textnorm.normalize_answer(a) for a in answers}:
            problems.append("an accepted answer is the unchanged sentence")
    elif kind == "translation":
        if not p.get("prompt_en", "").strip():
            problems.append("a translation needs an English sentence")
        if answers and textnorm.normalize_answer(full) not in {
                textnorm.normalize_answer(a) for a in answers}:
            problems.append("the full sentence isn't among the accepted answers")
    return problems
