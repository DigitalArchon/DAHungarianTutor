# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a lesson from an item, grade it, and record how it went.

Lesson modes:
  new      a word seen for the first time: shown with its meaning, typed once
  hu_en    Hungarian shown, type the English
  en_hu    English shown, type the Hungarian
  grammar  a generated exercise for a grammar point (cloze or translation)

Grading is local first (exact, then accents). When that says wrong and the
lesson allows free text (ai_task is set), the controller may ask the AI grader
and record its verdict instead; see grammar/grader.py.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from fsrs import Card

from . import corrections, db, srs, textnorm
from .grader import Grade, english_forms, grade
from .grammar import feedback
from .tts import cache as tts_cache

REPLAY_REPLY = " Press Ctrl+Space to listen again."
LESSON_CARD = "grammar_lesson"      # the mode of the card that says which lesson is next


@dataclass
class Lesson:
    item_id: int
    vocab_id: int | None
    # new | read | hu_en | en_hu | grammar | listen | phrase | question | grammar_lesson
    mode: str
    prompt: str
    instruction: str
    tag: str                    # shown top right, e.g. "HU → EN · noun"
    accepted: list[str]
    english_answer: bool
    hu: str
    en: str
    explanation: str
    more: list[str] = field(default_factory=list)
    # Each line of `more`'s recording, "" for none (an example the deck has recorded),
    # and whether no person has checked it yet (a computer voice heard back unclearly).
    more_audio: list[str] = field(default_factory=list)
    more_unsure: list[bool] = field(default_factory=list)
    audio: list[str] = field(default_factory=list)
    unsure_audio: list[str] = field(default_factory=list)   # of `audio`: not checked yet
    images: list[str] = field(default_factory=list)
    shown_at: datetime | None = None
    started_at: datetime | None = None      # the first key pressed in the answer
    submitted_at: datetime | None = None    # Enter: the time stops (not after the grader)
    hints: int = 0
    replays: int = 0            # played again (Ctrl+Space) before answering
    exercise_id: int | None = None
    exercise_type: str = ""
    base_form: str = ""         # a cloze's dictionary form: typing just the ending works
    # The same for a gap's sentence when it's heard and typed whole: the word the
    # exercise is about, though nothing marks it in the answer, and which of the
    # sentence's words it is, counting from 0 (A várnál várnak has vár twice).
    practises: str = ""
    practised_at: int | None = None
    hint_text: str = ""         # the exercise's own hint, shown on the first Tab
    ai_task: str = ""           # for the AI grader; empty: exact answers only
    # Graded by the AI even with ai.grade = "translations": a translation, or an answer
    # in your own words.
    translation: bool = False
    new_point: bool = False
    # The point's introduction or a later page shown before the first exercise
    # that needs it. Guided practice has already shown these pages.
    rule_rest: str = ""
    # A card that comes back after a miss, and a drill: the point's endings for the form
    # it asks (its reminder in the syllabus, else its rule), shown before the answer.
    reminder: str = ""
    check_text: str = ""       # original passage for checking a question with no answer key
    highlight: list[str] = field(default_factory=list)   # spellings to underline (sounds.py)
    # A word met before, with a sound this one is easily mixed up with: Ctrl+Space plays
    # it after this word (sounds.py). Not one of this word's speakers.
    compare_audio: list[str] = field(default_factory=list)
    # A reply card: the choice that doesn't fit (and its number), never sent to the
    # grader; a name in the reply that stands for any name (Anna vagyok), and the words
    # that aren't names (Jól vagyok is no name).
    wrong: list[str] = field(default_factory=list)
    point: str = ""             # a grammar question's point (its key): K marks it Known
    any_name: str = ""
    not_names: frozenset[str] = frozenset()

    @property
    def answer_first(self) -> str:
        return self.accepted[0] if self.accepted else ""

    @property
    def display_only(self) -> bool:
        return self.mode in ("phrase", "read", "preview", LESSON_CARD)

    def filled_prompt(self, result: Grade) -> str:
        """Show the whole word in place, even when only the ending was typed."""
        word = result.expected
        if word in self.accepted and len(word.split()) == 1:
            return self.prompt.replace(BLANK_MARK, word, 1)
        return self.hu

    @property
    def assisted(self) -> bool:
        """A reminder gives help just as surely as asking for it with Tab."""
        return self.hints > 0 or bool(self.reminder or (self.rule_rest and not self.new_point))

    def hint(self) -> str:
        """The exercise's hint first (if any), then one more letter of the answer each time."""
        self.hints += 1
        if self.hint_text:
            if self.hints == 1:
                return self.hint_text
            letters = self.hints - 1
        else:
            letters = self.hints
        answer = self.answer_first
        if self.base_form and answer.casefold() == self.base_form.casefold():
            return f"Use {answer} as it is."
        if self.base_form and (stem := _ending_stem(self.base_form, answer)):
            answer = "-" + answer[len(stem):]
            letters += 1
        return answer[:letters] + ("…" if letters < len(answer) else "")


def _vocab(conn: sqlite3.Connection, vocab_id: int) -> sqlite3.Row:
    return conn.execute("SELECT * FROM study_vocab WHERE id=coalesce("
                        "(SELECT card FROM card_links WHERE member=?), ?)",
                        (vocab_id, vocab_id)).fetchone()


_BRACKETS = re.compile(r"\s*\([^)]*\)")


def _said(meaning: str) -> str:
    """A meaning as said: case, the end punctuation and a bracket aside ("Good morning.",
    "Good morning! (short form)" and "Good morning!" say the same)."""
    return textnorm.normalize_answer(_BRACKETS.sub("", meaning)).rstrip(".!?…")


def _distinct(meanings: list[str]) -> list[str]:
    """Meanings without those already said by an earlier one: "With pleasure. / You're very
    welcome." covers "With pleasure" and "You're very welcome" (kept as answers, not
    shown twice)."""
    out: list[str] = []
    said: set[str] = set()
    for m in meanings:
        key = _said(m)
        if key in said:
            continue
        out.append(m)
        said.add(key)
        said |= {_said(p) for p in re.split(r"\s*(?:/|;|,)\s*", _BRACKETS.sub("", m))}
    return out


def _audio(conn: sqlite3.Connection, v: sqlite3.Row) -> list[str]:
    """The deck's recordings; for a word without one, Piper's (if the factory has made
    it already: a lesson never waits for speech)."""
    audio = json.loads(v["audio"])
    if audio or v["kind"] == "letter":
        return audio
    name = tts_cache.lookup(conn, tts_cache.word_text(v["hu"]))
    return [name] if name else []


def unsure(conn: sqlite3.Connection, names: list[str]) -> list[str]:
    """Of these recordings, those no person has checked yet (db: unsure_audio)."""
    if not names:
        return []
    marks = ",".join("?" * len(names))
    try:
        found = {r[0] for r in conn.execute(
            f"SELECT name FROM unsure_audio WHERE name IN ({marks})", names)}
    except sqlite3.OperationalError:
        return []                                 # busy: shown without the mark
    return [n for n in names if n in found]


def card_meanings(conn: sqlite3.Connection, v: sqlite3.Row) -> tuple[list[str], list[str]]:
    """Meanings to show and extra answers accepted by the grader. A grader-only
    answer can be a typo, but when another deck teaches it, show it. Built-in
    cards use only built-in sources, and what the learner taught another deck's copy
    (their edit, the grader's accepted answers)."""
    def source(row):
        graded = corrections.grader_meanings(conn, row["deck"], row["key"])
        hidden = {g.casefold() for g in graded}
        meanings = [m for m in json.loads(row["meanings"]) if m.casefold() not in hidden]
        return meanings, graded

    meanings, graded = source(v)
    meanings = meanings or [v["en"]]
    have = {textnorm.normalize_answer(m) for m in [v["en"], *meanings]}
    for row in conn.execute(
            "SELECT m.deck, m.key, m.en, m.meanings FROM card_links l "
            "JOIN vocab m ON m.id=l.member WHERE l.card=? ORDER BY m.id", (v["id"],)):
        if v["deck"] == db.OUR_DECK and row["deck"] != db.OUR_DECK:
            # Another deck's wording doesn't join ours, but what the learner taught its
            # copy does: their own meaning (Edit) and the answers the grader accepted.
            found = corrections.get(conn, row["deck"], row["key"])
            fields = found["fields"] if found else {}
            graded.extend(fields.get("extra_meanings", []))
            taught = []
            if found and found["source"] == "user":
                taught = [fields.get("en", ""), *fields.get("meanings", [])]
        else:
            linked, extra = source(row)
            graded.extend(extra)
            taught = [row["en"], *linked]
        for m in taught:
            key = textnorm.normalize_answer(m)
            if m.strip() and key not in have:
                have.add(key)
                meanings.append(m)
    extras = []
    for m in graded:
        key = textnorm.normalize_answer(m)
        if key not in have:
            have.add(key)
            extras.append(m)
    return meanings, extras


def _taught_spellings(conn: sqlite3.Connection, card: int) -> list[str]:
    """Hungarian answers the grader accepted on a copy that now shares this card."""
    out = []
    for deck, key in conn.execute("SELECT m.deck, m.key FROM card_links l JOIN vocab m "
                                  "ON m.id=l.member WHERE l.card=? ORDER BY m.id", (card,)):
        found = corrections.get(conn, deck, key)
        out += found["fields"].get("extra_hu_variants", []) if found else []
    return out


def _study_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row:
    """Follow a change of source even if the import finished mid-lesson."""
    item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if item["kind"] == "vocab":
        active = conn.execute(
            "SELECT i.* FROM card_links l JOIN items i ON i.ref_id=l.card "
            "WHERE l.member=? AND i.kind='vocab' ORDER BY i.direction!=? LIMIT 1",
            (item["ref_id"], item["direction"])).fetchone()
        if active:
            return active
    return item


def build(conn: sqlite3.Connection, item_id: int, new: bool = False,
          exercise_id: int | None = None, listen: bool = False) -> Lesson:
    """`listen`: if there's a recording, give it as listening (hear it, type it)."""
    lesson = _build(conn, item_id, new, exercise_id, listen)
    if explains_endings(lesson):
        feedback.start()            # loaded by the time there's an answer to explain
    return lesson


def explains_endings(lesson: Lesson) -> bool:
    """A wrong answer here may be explained with the dictionary's help (ending_note). The
    window showing it keeps the dictionary loaded while the question is open
    (feedback.hold), so an answer after a long pause is still explained."""
    return (bool(lesson.accepted) and not lesson.english_answer and not lesson.display_only
            and lesson.mode not in ("respond", "reply"))


def question_open(owner: object, lesson: Lesson | None) -> None:
    """`owner` (a window, or its controller) now shows `lesson` unanswered; None: its
    question is answered, or gone. The dictionary stays loaded for as long as a question
    it may explain is open, and its idle time counts from the last one closing."""
    if lesson is not None and explains_endings(lesson):
        feedback.hold(owner)
    else:
        feedback.drop(owner)


def _build(conn: sqlite3.Connection, item_id: int, new: bool, exercise_id: int | None,
           listen: bool) -> Lesson:
    item = _study_item(conn, item_id)
    item_id = item["id"]
    if item["kind"] == "grammar":
        return build_grammar(conn, item_id, exercise_id, listen)
    if item["kind"] == "form":
        return build_form(conn, item_id)
    if item["kind"] in ("sentence", "question"):
        from .courses import lessons as course_lessons
        if item["kind"] == "question":
            return course_lessons.build_question(conn, item_id)
        return course_lessons.build_sentence(conn, item_id, new=new)
    v = _vocab(conn, item["ref_id"])
    meanings, graded = card_meanings(conn, v)
    variants = json.loads(v["hu_variants"]) + _taught_spellings(conn, v["id"])
    examples = json.loads(v["examples"])
    pos = v["pos"]
    hu_answers = [v["hu"]] + variants
    others = [m for m in meanings if m.casefold() != v["en"].casefold()]
    # Shown: only what the card's English doesn't say already (all stay answers).
    also = _distinct([v["en"], *others])[1:]

    more = []
    if also:
        more.append("Also: " + "; ".join(also))
    if v["forms"]:
        more.append(f"Forms: {v['forms']}")
    more_audio = [""] * len(more)
    more_unsure = [False] * len(more)
    for ex in examples[:3]:
        more.append(f"{ex['hu']}" + (f" — {ex['en']}" if ex.get("en") else ""))
        more_audio.append(ex.get("audio", ""))
        more_unsure.append(bool(ex.get("audio") and ex.get("audio_unsure")))
    audio = _audio(conn, v)

    common = dict(
        item_id=item_id, vocab_id=v["id"], hu=v["hu"], en=v["en"],
        more=more, more_audio=more_audio, more_unsure=more_unsure, audio=audio,
        unsure_audio=unsure(conn, audio), images=json.loads(v["images"]),
    )
    kind = "phrase" if v["kind"] == "phrase" else (pos or "word")
    note = f"\n{v['note']}" if v["note"] else ""
    if new:
        # A sound met for the first time: how it sounds, and the word it's easily
        # mistaken for, played after it with Ctrl+Space.
        from . import sounds

        def recording(hu: str) -> list[str]:
            other = conn.execute("SELECT * FROM study_vocab WHERE key=?",
                                 (textnorm.normalize_answer(hu),)).fetchone()
            return _audio(conn, other) if other is not None else []

        lines, heard_beside = sounds.notes(conn, v["hu"], recording if common["audio"] else None)
        return Lesson(mode="new", prompt=v["hu"], compare_audio=heard_beside,
                      instruction="\n".join([f"New {kind}: {v['en']}", *lines]),
                      tag="new · type it once", accepted=hu_answers, english_answer=False,
                      explanation=(f"Also: {'; '.join(also[:3])}" if also else "")
                      + note, highlight=sounds.new_ones(conn, v["hu"]), **common)
    # Heard, typed: a dictation, so only in place of HU -> EN (it tests no recall of the
    # Hungarian from its meaning).
    if listen and common["audio"] and item["direction"] == "hu_en":
        return Lesson(mode="listen", prompt="Listen", instruction="Type the Hungarian you "
                      "hear (Ctrl+Space plays it again)", tag=f"listening · {kind}",
                      accepted=hu_answers, english_answer=False,
                      explanation=f"{v['hu']} = {v['en']}", **common)
    if item["direction"] == "en_hu":
        framed = _framed(conn, item_id, v)
        if framed:
            # A phrase to say: first with its frame (Egy ___ kérek.), the whole of it
            # once that's been right.
            frame, gap = framed
            return Lesson(mode="en_hu", prompt=v["en"],
                          instruction=f"Fill in the Hungarian: {frame}",
                          tag=f"EN → HU · {kind} · with a frame", accepted=[gap, *hu_answers],
                          english_answer=False, explanation=f"{v['hu']} = {v['en']}{note}",
                          ai_task=f"Fill the gap in '{frame}' so it says: {v['en']}",
                          translation=True, **common)
        return Lesson(mode="en_hu", prompt=v["en"], instruction="Type it in Hungarian",
                      tag=f"EN → HU · {kind}", accepted=hu_answers, english_answer=False,
                      explanation=f"{v['hu']} = {v['en']}{note}",
                      ai_task=f"Translate into Hungarian: {v['en']}", translation=True,
                      **common)
    return Lesson(mode="hu_en", prompt=v["hu"], instruction="Type the English",
                  tag=f"HU → EN · {kind}", accepted=[v["en"]] + others + graded,
                  english_answer=True,
                  explanation=f"{v['hu']} = {'; '.join(_distinct(meanings)[:4])}{note}",
                  ai_task=f"Translate into English: {v['hu']}", translation=True,
                  **common)


def _framed(conn: sqlite3.Connection, item_id: int, v: sqlite3.Row) -> tuple[str, str] | None:
    """(the frame, what fills its gap) for a phrase the deck gives a frame (Egy ___ kérek.
    for Egy kávét kérek.), while it has never been answered right from English; else
    None."""
    if v["deck"] != db.OUR_DECK:
        return None                     # a frame is our card's: another deck's isn't framed
    row = conn.execute("SELECT fields FROM deck_cards WHERE key=?", (v["key"],)).fetchone()
    # The deck stores every field, a card without a frame with "frame": null.
    frame = (json.loads(row[0]).get("frame") or "") if row else ""
    if BLANK_MARK not in frame:
        return None
    if conn.execute("SELECT 1 FROM reviews WHERE item_id=? AND result IN ('correct', "
                    "'variant') LIMIT 1", (item_id,)).fetchone():
        return None
    before, after = frame.split(BLANK_MARK, 1)
    hu = v["hu"]
    if not (hu.startswith(before) and hu.endswith(after)) or len(before) + len(after) >= len(hu):
        return None
    return frame, hu[len(before):len(hu) - len(after)].strip()


BLANK_MARK = "___"


def _practised(kind: str, prompt: str, base: str) -> dict:
    """A gap exercise's word, for its sentence heard and typed whole: its dictionary form
    and its place among the sentence's words."""
    if kind not in ("cloze_suffix", "cloze_verb") or BLANK_MARK not in prompt:
        return {}
    before = prompt.partition(BLANK_MARK)[0]
    return {"practises": base, "practised_at": len(_LETTERS.findall(before))}


def build_grammar(conn: sqlite3.Connection, item_id: int, exercise_id: int | None,
                  listen: bool = False) -> Lesson:
    lesson = _build_grammar(conn, item_id, exercise_id, listen)
    g = conn.execute("SELECT g.* FROM items i JOIN grammar_points g ON g.id=i.ref_id "
                     "WHERE i.id=?", (item_id,)).fetchone()
    lesson.point = g["key"]
    # Only a retry of the missed exercise gets help. The next sentence on the
    # same point must still give the learner a chance to answer independently.
    if (not lesson.new_point and lesson.mode == "grammar"
            and lesson.exercise_type not in ("situation", "respond")
            and _missed_last(conn, item_id, lesson.exercise_id)):
        lesson.reminder = reminder(g, lesson.base_form, lesson.answer_first)
    return lesson


def _build_grammar(conn: sqlite3.Connection, item_id: int, exercise_id: int | None,
                   listen: bool = False) -> Lesson:
    item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    g = conn.execute("SELECT * FROM grammar_points WHERE id=?", (item["ref_id"],)).fetchone()
    if exercise_id is None:
        from .selector import ready_exercise
        exercise_id = ready_exercise(conn, item_id)
        if exercise_id is None:
            raise LookupError(f"no exercise ready for {g['key']}")
    e = conn.execute("SELECT * FROM exercises WHERE id=?", (exercise_id,)).fetchone()
    p = json.loads(e["payload"])
    new_point = item["fsrs_state"] is None
    gloss = "; ".join(f"{w['hu']} = {w['en']}" for w in p.get("new_words", []))
    more = _point_more(g)
    title = g["title"]
    base = p.get("base_form", "")
    if e["type"] == "respond":
        lesson = _build_respond(conn, item_id, e, p, g, more)
        lesson.new_point = new_point
        if new_point:
            headline, lesson.rule_rest = _introduction(g)
            lesson.instruction = f"{headline}\n{lesson.instruction}"
        return lesson
    if e["type"] == "situation":
        # Which would you say to whom: the situation, and the choice.
        prompt, instruction = p["prompt_en"], p["task_en"]
        ai_task = f"Say in Hungarian what fits: {p['prompt_en']} ({p['task_en']})"
    elif e["type"] == "translation":
        # One written before the writer was told so may have its instruction in it.
        p["prompt_en"] = textnorm.sentence_asked(p["prompt_en"])
        prompt, instruction = p["prompt_en"], "Say it in Hungarian"
        ai_task = f"Translate into Hungarian (practising {title}): {p['prompt_en']}"
        if task := p.get("task_en", "").strip():
            instruction += f". {task}"
            ai_task += f" {task}"
    elif e["type"] in ("transformation", "register_switch", "tense_switch"):
        prompt, instruction = p["prompt_hu"], p["prompt_en"]
        ai_task = (f"Change this Hungarian sentence as asked (practising {title}). "
                   f"Instruction: {p['prompt_en']} Sentence: {p['prompt_hu']}")
    else:
        prompt = p["prompt_hu"]
        instruction = p.get("prompt_en", "")
        if e["type"] in ("cloze_suffix", "cloze_verb"):
            # "___ megyek. (Ödön)" read as if Ödön came after megyek: the word to put in
            # goes on a line of its own, saying what it is.
            prompt, base = _cloze(prompt, base)
            instruction = _cloze_instruction(conn, base, p["accepted_answers"][0], instruction, p)
        # A cloze has stored answers, but another form can fit the blank too.
        ai_task = (f"Fill the blank with the right form of the word in brackets "
                   f"(practising {title}). Sentence: {p['prompt_hu']}"
                   + (f" Task: {p['task_en']}" if p.get("task_en") else "")
                   + (f" Meaning: {p['prompt_en']}" if p.get("prompt_en") else ""))
    if gloss:
        instruction += f"  (new: {gloss})"
    introduction = ""
    if new_point:
        # "New: ..." here, how the point works below, before the answer.
        headline, introduction = _introduction(g)
        instruction = f"{headline}\n{instruction}"
    if page := p.get("page"):
        from .grammar import course
        if not conn.execute(
                "SELECT 1 FROM reviews r JOIN exercises x ON x.id=r.exercise_id "
                "WHERE r.item_id=? AND r.mode='grammar' AND json_extract(x.payload, '$.page')=? "
                "LIMIT 1", (item_id, page)).fetchone():
            extra = course.continuation(g["key"], page)
            introduction = "\n\n".join(filter(None, (introduction, extra)))
    audio = [e["audio_hash"]] if e["audio_hash"] else []
    if listen and audio and not new_point and not introduction and e["type"] != "situation":
        full = p.get("full_sentence_hu", "")
        # A change of tense or person has an instruction in prompt_en, not a translation.
        meaning = p.get("prompt_en", "") if e["type"] in (
            "translation", "cloze_suffix", "cloze_verb") else ""
        return Lesson(
            item_id=item_id, vocab_id=None, mode="listen", prompt="Listen",
            instruction="Type the sentence you hear (Ctrl+Space plays it again)",
            tag=f"listening · {title}", accepted=[full] if full else list(p["accepted_answers"]),
            english_answer=False, hu=full, en=meaning,
            explanation=f"{full} = {meaning}" if meaning else full, more=more,
            exercise_id=exercise_id, exercise_type=e["type"], audio=audio,
            **_practised(e["type"], prompt, base))
    return Lesson(
        item_id=item_id, vocab_id=None, mode="grammar", prompt=prompt, audio=audio,
        instruction=instruction.strip(), tag=f"grammar · {title}",
        accepted=list(p["accepted_answers"]), english_answer=False,
        hu=p.get("full_sentence_hu", ""), en=p.get("prompt_en", ""),
        explanation=p.get("explanation", ""), more=more, exercise_id=exercise_id,
        exercise_type=e["type"], base_form=base,
        hint_text=p.get("hint", ""), ai_task=ai_task, translation=e["type"] == "translation",
        new_point=new_point, rule_rest=introduction)


def _point_more(g: sqlite3.Row) -> list[str]:
    """Under More on a point's cards: its rule, what to watch out for, two examples."""
    more = [f"Rule: {g['rule']}"]
    if g["pitfalls"]:
        more.append(f"Watch out: {g['pitfalls']}")
    for ex in json.loads(g["examples"])[:2]:
        more.append(f"{ex['hu']} — {ex['en']}")
    return more


def _introduction(g: sqlite3.Row) -> tuple[str, str]:
    """A point's first card: (the line above its instruction, how the point works,
    shown below it before the answer). The grammar course's pages for the point, in
    plain words with their tables; for a point the course doesn't teach, the rule's
    first sentence, then the rest of it and what to watch out for."""
    from .grammar import course
    title = g["title"]
    stop = "" if title.endswith(("?", "!", ".")) else "."
    pages = course.teaching(g["key"])
    if pages:
        return f"New: {title}{stop}", "\n\n".join(course.page_plain(p) for p in pages)
    return (f"New: {title}{stop} {_first_sentence(g['rule'])}",
            _rest_of_rule(g["rule"], g["pitfalls"]))


MISSED = ("wrong", "accent", "understood")


def _missed_last(conn: sqlite3.Connection, item_id: int,
                 exercise_id: int | None = None) -> bool:
    """The item's last answer was a miss (not counting dictations and replies, which are
    about hearing and understanding, not the form)."""
    row = conn.execute("SELECT result FROM reviews WHERE item_id=? "
                       "AND (? IS NULL OR exercise_id=?) AND mode NOT IN "
                       "('listen', 'respond', 'reply') ORDER BY answered_at DESC, id DESC "
                       "LIMIT 1", (item_id, exercise_id, exercise_id)).fetchone()
    return row is not None and row[0] in MISSED


def reminder(g: sqlite3.Row, base: str, answer: str) -> str:
    """The point's endings for the form asked (base -> answer): its reminder's lines for
    that form and the lines for every form; all of them when the form can't be told
    (no base, an irregular word, a sentence to translate). A point with no reminder:
    its rule."""
    _, lines = _table(g["reminder"])
    if not lines:
        return g["rule"]
    forms = [line for line in lines if "endings" in line]
    chosen = _lines_for(forms, _ending_of(base, answer))
    return "\n".join(line["text"] for line in lines
                     if "endings" not in line or not chosen or line in chosen)


def _table(raw: str | None) -> tuple[str, list[dict]]:
    """A point's reminder as stored: (what its forms are, its lines)."""
    value = json.loads(raw or "[]")
    if isinstance(value, dict):
        return str(value.get("name") or ""), list(value.get("lines") or [])
    return "", list(value)


def _match(line: dict, ending: str) -> str | None:
    """The line's ending that the answer's ending is (the longest it ends with), or None."""
    if ending == "":
        return "" if "" in line["endings"] else None
    fits = [e for e in line["endings"] if e and ending.endswith(e)]
    return max(fits, key=len) if fits else None


def _label(line: dict) -> str:
    """Who a line is for: "they (ők)" of "they (ők): -nak / -nek (...)"."""
    return line["text"].split(":", 1)[0]


def form_note(conn: sqlite3.Connection, lesson: Lesson, typed: str) -> str:
    """A gap's wrong word, named from the dictionary: which form was typed, and which the
    answer is ("Számolnál: -nál is for you (te) in the 'would' forms. Here it's the
    present tense, for they (ők): számolnak."). The words come from the points' tables
    of endings, whichever point the gap belongs to: one point can practise both látok
    and látom, and a point with no table (the future's fognak) is still a verb. "" when
    the dictionary can't say which forms they are, or a form has no table."""
    key = lesson.point or _drill_point(conn, lesson.item_id)
    if not key or not lesson.base_form or not lesson.accepted:
        return ""
    verb = _point_kind(conn, key) == "verb" or lesson.exercise_type == "cloze_verb"
    checked = feedback.check(lesson.base_form, typed, lesson.answer_first, verb)
    if not checked:
        return ""
    return _say_form(conn, lesson.base_form, typed, lesson.answer_first, checked, key)


def _say_form(conn: sqlite3.Connection, base: str, word: str, answer: str,
              checked: tuple[feedback.Form, feedback.Form], point: str = "") -> str:
    """The note for `word` typed where `answer` was right, both forms of `base` that the
    dictionary has identified (feedback.identify): each form's line in the tables.

    `point` is the lesson's. A helper verb's forms are another point's (fogom is in the
    present tense's table), but in its own point they make something else: "Fog makes
    the future with the endings of the present tense with 'the': fogom." Anywhere else
    it isn't known which fog it is (will, or hold), so no tense is named."""
    tables = _tables(conn)
    (where, given), (target, wanted) = checked
    if where not in tables or target not in tables or where == target and given == wanted:
        return ""
    other, lines = tables[where]
    name, forms = tables[target]
    if given >= len(lines) or wanted >= len(forms):
        return ""
    line = lines[given]
    ending = _ending_of(base, word)
    e = _match(line, ending) if ending is not None else None
    if e is None or (not e and word.casefold().endswith("ik")):
        return ""
    expected = _lines_for(forms, _ending_of(base, answer))
    note = (f"{word[:1].upper()}{word[1:]}"
            + (f": -{e} is for {_label(line)}" if e else f", with no ending, is for "
               f"{_label(line)}")
            + (f" in {other}" if other and other != name else "") + ".")
    # Who the answer is for, unless that's two forms spelled alike (várnék).
    mine = _label(forms[wanted]) if len(expected) == 1 else ""
    if other and other != name and name:
        helps = _helpers(conn).get(base.casefold())
        if helps:
            its_point, makes = helps
            if its_point != point:
                return ""
            return note + (f" {base[:1].upper()}{base[1:]} makes {makes} with the endings "
                           f"of {name}"
                           + (f", for {mine}" if mine and mine != _label(line) else "")
                           + f": {answer}.")
        return note + (f" Here it's {name}"
                       + (f", for {mine}" if mine and mine != _label(line) else "")
                       + f": {answer}.")
    return note + (f" For {mine}: {answer}." if mine else "")


def _tables(conn: sqlite3.Connection) -> dict[str, tuple[str, list[dict]]]:
    """Every point's table of endings (its reminder in the syllabus): {the point's key:
    (what its forms are, a line for each form)}."""
    tables = {}
    for row in conn.execute("SELECT key, reminder FROM grammar_points WHERE in_syllabus=1"):
        name, lines = _table(row["reminder"])
        forms = [line for line in lines if "endings" in line]
        if forms:
            tables[row["key"]] = (name, forms)
    return tables


def _helpers(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """The helper verbs (reminder_helper in the syllabus): {fog: (its point's key, what
    it makes: "the future")}."""
    helpers = {}
    for row in conn.execute("SELECT key, reminder FROM grammar_points WHERE in_syllabus=1"):
        value = json.loads(row["reminder"] or "[]")
        if isinstance(value, dict) and value.get("helper") and value.get("name"):
            helpers[str(value["helper"])] = (row["key"], str(value["name"]))
    return helpers


def _point_kind(conn: sqlite3.Connection, key: str) -> str:
    """"verb" for a point whose gaps are verbs (the present tense, the future), "noun"
    for one whose gaps are nouns and the like (-ban/-ben, my and your), "" for a point
    with no gaps, or none."""
    row = conn.execute("SELECT exercise_types FROM grammar_points WHERE key=?",
                       (key,)).fetchone()
    types = json.loads(row[0]) if row else []
    return "verb" if "cloze_verb" in types else "noun" if "cloze_suffix" in types else ""


def _drill_point(conn: sqlite3.Connection, item_id: int | None) -> str:
    row = conn.execute("SELECT f.grammar_key FROM items i JOIN forms f ON f.id=i.ref_id "
                       "WHERE i.id=? AND i.kind='form'", (item_id,)).fetchone()
    return row[0] if row else ""


def _lines_for(forms: list[dict], ending: str | None) -> list[dict]:
    """The lines whose ending is the answer's: the same, or the longest one it ends with
    (tanítanak ends in -nak, after an extra vowel). Two lines can fit equally well:
    kérnék is 'I would ask' and 'they would ask for it'."""
    if ending is None:
        return []
    matched = [(line, e) for line in forms if (e := _match(line, ending)) is not None]
    best = max((len(e) for _, e in matched), default=0)
    return [line for line, e in matched if len(e) == best]


_LONG = str.maketrans("áé", "ae")


def _ending_of(base: str, answer: str) -> str | None:
    """What the answer adds to its base: számol -> számolnak gives "nak", alma -> almám
    "m", lakik -> lakom "om", eszik -> ettünk "ttünk", tanul -> tanul "". None when the
    answer doesn't start as the base does (megy -> gyere), or there's no base."""
    base, answer = base.strip().casefold(), answer.strip().casefold()
    if not answer.isalpha():
        return None
    n = 0
    while (n < min(len(answer), len(base))
           and answer[n].translate(_LONG) == base[n].translate(_LONG)):
        n += 1
    return answer[n:] if n else None


def _in_blank(prompt: str, typed: str) -> str:
    """Extract the replacement only when the rest of the sentence matches."""
    before, _, after = prompt.partition(BLANK_MARK)
    words = _LETTERS.findall(typed.casefold())
    left, right = _LETTERS.findall(before.casefold()), _LETTERS.findall(after.casefold())
    if (len(words) == len(left) + 1 + len(right) and words[:len(left)] == left
            and words[len(left) + 1:] == right):
        return words[len(left)]
    return ""


def _rest_of_rule(rule: str, pitfalls: str | None) -> str:
    """What a point's first card shows below its instruction: the rule after its first
    sentence (the endings, the forms), then what to watch out for."""
    first = _first_sentence(rule)
    rest = rule[len(first):].strip()
    return "\n\n".join(filter(None, [rest, f"Watch out: {pitfalls}" if pitfalls else ""]))


def _first_sentence(rule: str) -> str:
    """A rule's first sentence. (One ends where the next begins with a capital: not at
    "e.g. -ban".)"""
    return re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÖŐÚÜŰ'\"])", rule, maxsplit=1)[0]


def _build_respond(conn: sqlite3.Connection, item_id: int, e: sqlite3.Row, p: dict,
                   g: sqlite3.Row, more: list[str]) -> Lesson:
    """Hear something said to you and choose the reply that fits, of two you've met.
    The other reply is drawn each time from the ones the learner knows; heard as a
    recording where there is one, read where there isn't. Its review is kept as mode
    "respond" when heard, "reply" when read: understanding, not spelling, and only a
    heard one is understanding speech."""
    import random
    heard, reply = p["prompt_hu"], p["accepted_answers"][0]
    from .selector import steps_met
    known = [d for d in p.get("distractors", []) if steps_met(conn, [d])]
    other = random.choice(known or p.get("distractors") or [reply])
    choices = [reply, other]
    random.shuffle(choices)
    number = str(choices.index(reply) + 1)
    row = conn.execute("SELECT * FROM study_vocab WHERE key=?",
                       (textnorm.normalize_answer(heard),)).fetchone()
    audio = _audio(conn, row) if row is not None else []
    if not audio and e["audio_hash"]:
        audio = [e["audio_hash"]]
    listen = bool(audio)
    context = (p.get("situation") or "Someone says this to you.") + " What would you answer?"
    if listen:
        context += REPLAY_REPLY
    said = heard + (f" ({p['prompt_en']})" if p.get("prompt_en") else "")
    name = p.get("any_name", "")
    why = _about_shown(p.get("explanation", ""), other, p.get("distractors", []))
    return Lesson(
        item_id=item_id, vocab_id=None, mode="respond" if listen else "reply",
        prompt="Listen" if listen else heard,
        instruction=(f"{context} Type 1 or 2, or the reply.\n"
                     f"1) {choices[0]}\n2) {choices[1]}"),
        tag="listen and answer" if listen else "read and answer",
        accepted=[reply, number, *p["accepted_answers"][1:]],
        wrong=[other, str(choices.index(other) + 1)] if other != reply else [],
        any_name=name, not_names=_common_words(conn) if name else frozenset(),
        # A reply in their own words: the grader judges whether it answers what was
        # said, not whether it's the stored one.
        ai_task=(f"Someone says this to the learner in Hungarian: {said}. Judge whether "
                 "the learner's Hungarian reply is a natural answer to it. The stored "
                 "answers are examples, not the only right ones: their own name or other "
                 "true details count, as does any reply that fits. It is wrong if it "
                 "doesn't answer what was said, or has a grammar or spelling mistake."),
        translation=True,
        english_answer=False, hu=heard, en=p.get("prompt_en", ""),
        explanation="\n".join(x for x in (
            said,
            f"The answer: {reply}" + (f" = {p['reply_en']}" if p.get("reply_en") else ""),
            why) if x),
        more=more, exercise_id=e["id"], exercise_type="respond", audio=audio)


_SENTENCES = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÖŐÚÜŰ'\"])")


def _about_shown(why: str, shown: str, others: list[str]) -> str:
    """A reply card's explanation without what it says about a choice that wasn't offered
    this time (the other reply is drawn from several: "Viszontlátásra! is for leaving"
    under Jó napot! or Igen. spoke of a third)."""
    absent = [o.rstrip(".!?") for o in others if o != shown]
    return " ".join(s for s in _SENTENCES.split(why.strip())
                    if not any(a and a in s for a in absent))


# A dictation shown without its recording (a preview) waits this long before it is chosen
# again: unscored, it would otherwise stay overdue and come back at every lesson.
PREVIEW_WAIT = timedelta(days=1)


def postpone(conn: sqlite3.Connection, item_id: int, now: datetime | None = None,
             wait: timedelta = PREVIEW_WAIT) -> None:
    """Move only when the item is due: no review, and its learning state stays."""
    conn.execute("UPDATE items SET due_at=? WHERE id=?",
                 (db.iso((now or db.now()) + wait), item_id))


def without_recording(conn: sqlite3.Connection, lesson: Lesson) -> Lesson:
    """The player found no file. Keep the question answerable without sound."""
    if lesson.mode == "respond":
        return replace(lesson, mode="reply", prompt=lesson.hu, tag="read and answer",
                       instruction=lesson.instruction.replace(REPLAY_REPLY, ""), audio=[])
    if lesson.mode == "read":
        return replace(lesson, instruction="Read the new sentence", audio=[])
    if lesson.mode != "listen":
        return lesson
    if lesson.vocab_id is not None or lesson.exercise_id is not None:
        # A word or grammar exercise can still be asked the usual way.
        try:
            written = build(conn, lesson.item_id, exercise_id=lesson.exercise_id)
            return replace(written, audio=[])
        except (LookupError, TypeError, sqlite3.OperationalError):
            pass  # The source may have gone away since the notification.
    # A story's dictation has its own schedule. Reading mustn't count as hearing it.
    return replace(lesson, mode="preview", prompt=lesson.hu, audio=[], explanation="",
                   tag=lesson.tag.removeprefix("listening · "),
                   instruction="Recording unavailable. Read this one without a score.")


def _common_words(conn: sqlite3.Connection) -> frozenset[str]:
    """Every word in the word list that isn't a name (a name is only ever written with a
    capital inside a phrase: Péter in Ő Péter.), without its accents: Jol is jól typed
    without them, not a name."""
    return frozenset(_unaccented(w) for (hu,) in conn.execute("SELECT hu FROM study_vocab")
                     for i, w in enumerate(_LETTERS.findall(hu))
                     if not (i and w[0].isupper()))


def _unaccented(word: str) -> str:
    return textnorm.strip_accents(word.casefold())


_LETTERS = re.compile(r"[^\W\d_]+")
_BASE_AT_END = re.compile(r"\s*\(([^()]*)\)\s*$")


def _cloze(prompt: str, base_form: str) -> tuple[str, str]:
    """(the sentence without its "(word)" at the end, the word to put in the blank)."""
    m = _BASE_AT_END.search(prompt)
    if not m:
        return prompt, base_form
    return prompt[:m.start()].rstrip(), base_form or m.group(1).strip()


def _cloze_instruction(conn: sqlite3.Connection, base: str, word: str, meaning: str,
                       payload: dict) -> str:
    """Keep the original task on a repeat drill. Older questions may have only a base."""
    task = payload.get("task_en", "").strip().rstrip(".")
    if not task and base:
        task = f"Put {base}{_gloss(conn, base, payload)} in the blank, in the right form"
    if not task:
        return meaning
    return f"{task} ({_word_instruction(base, word)}).\n{meaning}".strip()


def _gloss(conn: sqlite3.Connection, base: str, payload: dict) -> str:
    """What the word to put in means, in brackets: the exercise's own words for it, the
    learner's word list, or "a name" for one with a capital (Ödön, Budapest)."""
    if payload.get("base_gloss"):
        return f" ({payload['base_gloss']})"
    row = conn.execute("SELECT en FROM study_vocab WHERE key=? OR key LIKE ? ORDER BY known DESC "
                       "LIMIT 1", (textnorm.normalize_answer(base),
                                   textnorm.normalize_answer(base) + "#%")).fetchone()
    if row and row[0]:
        return f" ({_BRACKETS.sub('', row[0]).strip()})"
    return " (a name)" if base[:1].isupper() else ""


def build_phrase(conn: sqlite3.Connection, vocab_id: int) -> Lesson:
    """A useful phrase: no answer; read it, hear it, try it on someone."""
    v = _vocab(conn, vocab_id)
    vocab_id = v["id"]
    examples = json.loads(v["examples"])
    more = [f"{ex['hu']} — {ex.get('en', '')}" for ex in examples[:3]]
    more_audio = [ex.get("audio", "") for ex in examples[:3]]
    more_unsure = [bool(ex.get("audio") and ex.get("audio_unsure")) for ex in examples[:3]]
    meanings, _ = card_meanings(conn, v)
    also = _distinct([v["en"], *meanings])[1:]
    if also:
        more.insert(0, "Also: " + "; ".join(also))
        more_audio.insert(0, "")
        more_unsure.insert(0, False)
    audio = _audio(conn, v)
    item = conn.execute("SELECT id FROM items WHERE kind='vocab' AND ref_id=? LIMIT 1",
                        (vocab_id,)).fetchone()
    return Lesson(item_id=item[0] if item else 0, vocab_id=vocab_id, mode="phrase",
                  prompt=v["hu"], instruction="A useful phrase: try it on someone today.",
                  tag="useful phrase", accepted=[v["hu"]], english_answer=False,
                  hu=v["hu"], en=v["en"], explanation=v["note"] or "",
                  more=more, more_audio=more_audio, more_unsure=more_unsure, audio=audio,
                  unsure_audio=unsure(conn, audio), images=json.loads(v["images"]))


def questions_left(left: int, total: int) -> str:
    """The same count on a reminder, the lesson overview and the summary."""
    pronoun = "it" if left == 1 else "them"
    return (f"You have {left} of {total} questions left. "
            f"Answer {pronoun} correctly without help to finish.")


def build_lesson_card(number: int, title: str, left: int = 0, total: int = 0,
                      first: bool = False) -> Lesson:
    """The card that sends the learner to a grammar lesson (selector.lesson_due): nothing
    to answer. `left` of its `total` questions are still to answer right unaided (total 0: it
    hasn't been taken); `first`: no grammar lesson has been taken at all."""
    if total:
        instruction = "A grammar lesson to finish"
        said = (questions_left(left, total) + " Open the lesson and choose Remaining questions. "
                "For points you've started, correct answers here count too.")
    elif first:
        instruction = "Time for your first grammar lesson"
        said = ("Grammar is taught in lessons of its own: a few pages to read, then "
                "questions on them. Once you've taken one, its grammar comes up here among "
                "your words.")
    else:
        instruction = "Time for your next grammar lesson"
        said = ("You've practised the grammar from the lessons you've taken. New grammar "
                "comes with the next one: a few pages to read, then questions on them.")
    return Lesson(item_id=0, vocab_id=None, mode=LESSON_CARD,
                  prompt=f"Grammar lesson {number}: {title}", instruction=instruction,
                  tag="grammar lessons", accepted=[], english_answer=False, hu="", en=said,
                  explanation="Open it with the button below, or from the tray menu: Grammar "
                              "lessons. Your word lessons carry on either way.")


def build_form(conn: sqlite3.Connection, item_id: int) -> Lesson:
    item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    f = conn.execute("SELECT * FROM forms WHERE id=?", (item["ref_id"],)).fetchone()
    g = conn.execute("SELECT * FROM grammar_points WHERE key=?",
                     (f["grammar_key"],)).fetchone()
    title = g["title"] if g else f["grammar_key"]
    prompt, base = _cloze(f["prompt_hu"], f["base"])
    # Keep the original cue (who does it, which ending), including on old drills.
    # A drill can outlive its exercise, so the saved sentence must work alone too.
    source = conn.execute(
        "SELECT e.payload FROM exercises e JOIN items i ON i.id=e.item_id "
        "JOIN grammar_points g ON g.id=i.ref_id WHERE g.key=? AND i.kind='grammar' AND "
        "json_extract(e.payload, '$.prompt_hu')=? AND "
        "json_extract(e.payload, '$.accepted_answers[0]')=? ORDER BY e.id DESC LIMIT 1",
        (f["grammar_key"], f["prompt_hu"], f["form"])).fetchone()
    payload = json.loads(source[0]) if source else {}
    accepted = list(dict.fromkeys(json.loads(f["accepted"]) + payload.get("accepted_answers", [])))
    full = prompt.replace(BLANK_MARK, f["form"], 1)
    if prompt.startswith(BLANK_MARK):       # the form opens the sentence: Olvass egy könyvet!
        full = full[:1].upper() + full[1:]
    # A drill is a form missed twice: its endings come with it until it's answered right.
    remind = g is not None and (_missed_last(conn, item_id) or not conn.execute(
        "SELECT 1 FROM reviews WHERE item_id=? LIMIT 1", (item_id,)).fetchone())
    return Lesson(
        item_id=item_id, vocab_id=None, mode="grammar", prompt=prompt,
        instruction=_cloze_instruction(conn, base, f["form"], f["prompt_en"], payload),
        tag=f"drill · {base}", accepted=accepted, english_answer=False,
        hu=full, en=f["prompt_en"],
        explanation=payload.get("explanation") or f"{base} → {f['form']} ({title})",
        base_form=base, hint_text=payload.get("hint", ""),
        audio=[f["audio"]] if f["audio"] else [],
        more=_point_more(g) if g is not None else [],
        reminder=reminder(g, base, f["form"]) if remind else "")


_PUNCT = re.compile(r"[^\w\s]+")


def _ending_stem(base: str, word: str) -> str:
    """The part supplied by the exercise when the learner types only the ending.

    Use the spelling in the answer (alma → almá-k, utazik → utaz-om). For a
    different stem like megy → mentem, ask for the word instead of guessing.
    """
    base = base.casefold()
    if not base or not word.isalpha():
        return ""
    lower = word.casefold()
    if base.endswith(("a", "e")):
        longer = base[:-1] + ("á" if base.endswith("a") else "é")
        if lower.startswith(longer):
            base = longer
    if base.endswith("ik") and not lower.startswith(base):
        base = base[:-2]
    if base and len(word) > len(base) and lower.startswith(base):
        return word[:len(base)]
    return ""


def _word_instruction(base: str, word: str) -> str:
    """What may be typed in a gap. "Its ending" isn't always what's typed: the ending
    taught for olvassa is -ja and the letters added are -sa, for segítenénk -nénk and
    -enénk. So it says the letters, whatever the lesson calls them."""
    if _ending_stem(base, word):
        return "the whole word, or all the letters you add to the word given"
    return "the whole word"


def _unpunctuated(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", text).split())


# Vowels an ending's two forms differ by: -hoz / -höz, -unk / -ünk, -ból / -ből.
_FORM_PAIRS = {frozenset(pair) for pair in ("oö", "óő", "uü", "úű")}


def _typed_ending(lesson: Lesson, answer: str, word: str) -> tuple[str, str] | None:
    """(the ending typed, the right one) in a gap answered with the word as given and
    an ending, with the ending alone, or with the whole sentence. None when the word
    itself isn't as given: typed without its accents (holgyhoz), nothing can be said
    about the ending's."""
    stem = _ending_stem(lesson.base_form, word)
    if not stem:
        return None
    typed = answer.strip()
    if BLANK_MARK in lesson.prompt and len(typed.split()) > 1:
        typed = _in_blank(lesson.prompt, typed)
    typed = textnorm.normalize_answer(typed).removeprefix("-")
    if not typed.isalpha():
        return None
    stem, right = stem.casefold(), word[len(stem):].casefold()
    if typed.startswith(stem):
        return typed[len(stem):], right
    bare = textnorm.strip_accents
    if len(typed) > len(right) and bare(typed).startswith(bare(stem)):
        return None
    return typed, right


def other_form(lesson: Lesson, answer: str) -> tuple[str, str] | None:
    """(the ending typed, the right one) when a gap's answer has the ending's other form,
    spelt as that form is: -hoz where -höz is right, -unk for -ünk, -ból for -ből. That
    is the wrong ending, not an accent left off: it was shown as "Accents: hölgyhöz" and
    scheduled as remembered, while hölgyhez was wrong. (liftbol stays an accent slip:
    that is neither form.)"""
    if not lesson.base_form:
        return None
    for word in lesson.accepted:
        got = _typed_ending(lesson, answer, word) if len(word.split()) == 1 else None
        if got is None:
            continue
        typed, right = got
        if typed != right and len(typed) == len(right) and all(
                a == b or frozenset((a, b)) in _FORM_PAIRS
                for a, b in zip(typed, right, strict=True)):
            return typed, right
    return None


def grade_answer(lesson: Lesson, answer: str) -> Grade:
    """Local grading: exact, then accents. A cloze also takes just the ending; a
    dictation is compared without its punctuation (a comma can't be heard). An ending's
    other form is wrong, though only its accents differ (other_form)."""
    g = _grade_answer(lesson, answer)
    if g.result == "accent" and other_form(lesson, answer):
        return Grade("wrong", g.expected)
    return g


def _grade_answer(lesson: Lesson, answer: str) -> Grade:
    g = grade(answer, lesson.accepted, english=lesson.english_answer)
    if g.result != "correct" and lesson.mode == "listen" and lesson.accepted:
        bare = [_unpunctuated(a) for a in lesson.accepted]
        g2 = grade(_unpunctuated(answer), bare)
        if g2.result == "correct" or (g2.result == "accent" and g.result == "wrong"):
            # Shown as written, with its commas (the accent marks would point elsewhere).
            return Grade(g2.result, lesson.accepted[bare.index(g2.expected)])
    if g.result != "correct" and lesson.base_form and answer.strip():
        ending = textnorm.normalize_answer(answer).removeprefix("-")
        if ending.isalpha():
            for word in lesson.accepted:
                stem = _ending_stem(lesson.base_form, word)
                if stem:
                    g2 = grade(stem + ending, [word])
                    if g2.result == "correct":
                        return g2
                    if g2.result == "accent" and g.result == "wrong":
                        g = g2
        # A valid alternative fits the whole sentence too (utazom or utazok).
        if BLANK_MARK in lesson.prompt:
            sentences = {lesson.prompt.replace(BLANK_MARK, word, 1): word
                         for word in lesson.accepted if len(word.split()) == 1}
            if lesson.hu:
                sentences[lesson.hu] = lesson.answer_first
            whole = grade(answer, list(sentences))
            if whole.result == "correct":
                return Grade("correct", sentences[whole.expected])
            if whole.result == "accent" and g.result == "wrong":
                return whole
    if g.result != "correct" and lesson.any_name:
        g2 = _own_name(lesson, answer)
        if g2 is not None and (g2.result == "correct" or g.result == "wrong"):
            return g2
    return g


def _own_name(lesson: Lesson, answer: str) -> Grade | None:
    """The learner's own name where the reply has one that stands for any (Anna
    vagyok): Tom vagyok is graded against Tom vagyok. A name is one to three words
    the word list doesn't have, so Jól vagyok stays wrong."""
    words = answer.split()
    name = lesson.any_name
    for option in lesson.accepted:
        parts = option.split()
        bare = [w.strip(".,!?;:") for w in parts]
        if name not in bare:
            continue
        i = bare.index(name)
        for k in (1, 2, 3):
            if len(words) != len(parts) - 1 + k:
                continue
            theirs = [w.strip(".,!?;:") for w in words[i:i + k]]
            if not all(w and _LETTERS.fullmatch(w.replace("-", "")) and
                       _unaccented(w) not in lesson.not_names for w in theirs):
                continue
            mine = parts[:i] + [parts[i].replace(name, " ".join(theirs))] + parts[i + 1:]
            g = grade(answer, [" ".join(mine)])
            if g.result != "wrong":
                return g
    return None


def picked_wrong(lesson: Lesson, answer: str) -> bool:
    """The reply card's other choice (or its number): wrong, and nothing to ask the
    grader about."""
    return bool(lesson.wrong) and grade(answer, lesson.wrong).result != "wrong"


_SPLIT_EN = re.compile(r"\s*[/;]\s*")


def _english(texts: list[str]) -> set[str]:
    """Every loose form of these English answers, each part of "Hi! / Bye!" too."""
    out: set[str] = set()
    for text in texts:
        for part in _SPLIT_EN.split(text):
            if part.strip():
                out |= english_forms(part)
    return out


_NOTED = re.compile(r"\(([^)]*)\)")
# What a card's English says in brackets about whom a word is said to: two words that
# differ in it don't mean the same.
_SAID_TO = ((("informal", "casual"), ("polite", "formal", "respectful")),
            (("one person",), ("several",)))


def _said_differently(one: str, other: str) -> bool:
    """One is informal and the other polite, or one is said to one person and the other to
    several (by the notes in brackets: "Bye! (informal, to several people)")."""
    notes = [" ".join(_NOTED.findall(en)).casefold() for en in (one, other)]
    for kinds in _SAID_TO:
        which = [{i for i, words in enumerate(kinds)
                  if any(re.search(rf"\b{w}\b", note) for w in words)} for note in notes]
        if which[0] and which[1] and not which[0] & which[1]:
            return True
    return False


def rival(conn: sqlite3.Connection, lesson: Lesson, answer: str) -> str | None:
    """EN -> HU, an answer that isn't this card's: is it another word that means this
    too (szia, on the card for helló's "Hello!")? Its Hungarian if so, else None. Not
    wrong, and not to be kept as this word's: the card asks again. Not a word said to
    someone else: Viszontlátásra! (polite) on the card for "Bye! (informal, to several
    people)" was told it "means that too"."""
    if lesson.mode != "en_hu" or lesson.vocab_id is None:
        return None
    from .anki.mapping import key_for
    key = key_for(answer.strip(), "word")
    if not key:
        return None
    wanted = _english([lesson.en])
    for row in conn.execute(
            "SELECT id, deck, key, hu, en, meanings FROM study_vocab "
            "WHERE key IN (?, ?) AND id != ?",
            (key, key + "#verb", lesson.vocab_id)):
        meanings, _ = card_meanings(conn, row)
        if wanted & _english([row["en"], *meanings]) and not _said_differently(
                lesson.en, row["en"]):
            return row["hu"]
    return None


SLIP_LETTERS = 5        # in a shorter answer one letter is too much of it (nem, ne)


def _one_keystroke(typed: str, right: str) -> bool:
    """A letter left out, one too many, or two next to each other swapped."""
    if typed == right or abs(len(typed) - len(right)) > 1:
        return False
    if len(typed) == len(right):
        diff = [i for i, (a, b) in enumerate(zip(typed, right, strict=True)) if a != b]
        return (len(diff) == 2 and diff[1] == diff[0] + 1
                and typed[diff[0]] == right[diff[1]] and typed[diff[1]] == right[diff[0]])
    short, long = sorted((typed, right), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def typing_slip(conn: sqlite3.Connection, lesson: Lesson, answer: str) -> bool:
    """A word card's answer one keystroke from a right one (accents aside): Szisztok! for
    Sziasztok!, thnak you. The card asks again, once, without showing the answer: with
    no AI grader every such slip was a miss, and the word came round again as forgotten.
    Not a grammar question (there one letter is what's asked), nor a short word, nor
    another word of the learner's (that is a mix-up)."""
    if (lesson.vocab_id is None or lesson.mode not in ("en_hu", "hu_en", "listen")
            or not lesson.accepted):
        return False
    bare = textnorm.strip_accents
    typed = bare(textnorm.normalize_answer(answer))
    if not typed:
        return False
    if not lesson.english_answer:
        from .anki.mapping import key_for
        key = key_for(answer.strip(), "word")
        if key and conn.execute("SELECT 1 FROM study_vocab WHERE key IN (?, ?) AND id != ?",
                                (key, key + "#verb", lesson.vocab_id)).fetchone():
            return False
    options: set[str] = set()
    for option in lesson.accepted:
        options |= (english_forms(option) if lesson.english_answer
                    else {textnorm.normalize_answer(option)})
    return any(len(o) >= SLIP_LETTERS and _one_keystroke(typed, bare(o)) for o in options)


@dataclass
class Answered:
    grade: Grade
    rating: int
    due: datetime
    result: str = ""


def ending_note(lesson: Lesson, answer: str, conn: sqlite3.Connection | None = None) -> str:
    """For a wrong Hungarian answer: what the ending typed says, and what the right one
    does; "" if it isn't an ending's mistake, or it can't be told.

    A verb's ending is never read as a noun's (számolnak's -nak isn't 'for someone').
    A gap-fill or a drill knows what its word is from its grammar point: a verb's form
    comes from the dictionary and the tables of endings (form_note), or nothing is
    said; a noun's case from endings.py, which needs no dictionary. Any other answer (a
    dictation, a translation, a word) is a sentence to compare: _sentence_note. `conn`
    gives the points and their tables; without it only a noun's gap is explained."""
    if lesson.english_answer or not lesson.accepted or lesson.mode in ("respond", "reply"):
        return ""
    from . import endings
    typed = answer.strip()
    if lesson.mode != "grammar" or not lesson.base_form:
        return _sentence_note(conn, lesson, typed)
    if other := other_form(lesson, answer):
        return (f"You typed -{other[0]}. Here it's -{other[1]}: another form of the same "
                "ending, not just an accent.")
    sentence = BLANK_MARK in lesson.prompt and len(typed.split()) > 1
    if sentence:
        typed = _in_blank(lesson.prompt, typed)
        if not typed:
            return ""
    stem = _ending_stem(lesson.base_form, lesson.answer_first)
    if not sentence and stem and len(typed.split()) == 1 and not typed.casefold().startswith(
            stem[:2].casefold()):
        typed = stem + typed.removeprefix("-")         # just the ending was typed
    verb = lesson.exercise_type == "cloze_verb"
    said = ""
    if conn is not None:
        key = lesson.point or _drill_point(conn, lesson.item_id)
        verb = verb or (bool(key) and _point_kind(conn, key) == "verb")
        said = form_note(conn, lesson, typed)
    if said or verb:
        return said
    return endings.feedback(typed, lesson.accepted[0], sentence=lesson.hu)


def _sentence_note(conn: sqlite3.Connection | None, lesson: Lesson, typed: str) -> str:
    """A whole answer against the right one: the one word that differs, or the first
    whose ending does, explained only as the dictionary reads both words.

    A verb is told its form from the tables of endings, as in the written exercise, and
    so is a word with an owner's ending (kávéd for kávém). A noun or a name is told what
    its ending says when the dictionary finds those two endings on the same word.

    Some words can be read more than one way: várnak is 'they wait' and 'for the
    castle', nagyon 'very' and 'on the big one'. The lesson's grammar point settles it
    only for the word the exercise practises (the gap's, in a sentence heard), found by
    its place in the sentence: A várnál várnak has vár twice, once as each. For any
    other word nothing is said: a lesson on -ban/-ben has verbs in its sentences too.
    Nor is anything said when the dictionary can't be asked."""
    from . import endings
    expected = lesson.accepted[0]
    odd = _odd_word(typed, expected)
    pair = odd[:2] if odd else endings.mismatch(typed, expected)
    if pair is None:
        return ""
    mine, theirs = pair
    # Only a sentence typed word for word says where its odd word stands.
    practised = odd is not None and odd[2] == lesson.practised_at
    looked = feedback.lookup(mine, theirs)
    if looked is None:
        return ""
    given, wanted = looked
    read = feedback.kinds(wanted)
    target = lesson.practises.strip().casefold() if practised else ""
    kind = _point_kind(conn, lesson.point) if conn is not None and lesson.point else ""

    def reads_as(base: str, what: str) -> bool:
        """The expected word is `what` and nothing else, or it's the practised word and
        the point practises that kind of word."""
        return read == {what} or (
            base == target and kind == ("verb" if what == feedback.VERB else "noun"))

    if conn is not None:
        for verb, what in ((True, feedback.VERB), (False, feedback.OWNER)):
            for base in sorted(feedback.stems(wanted, verb) & feedback.stems(given, verb)):
                forms = (feedback.identify(given, base, verb),
                         feedback.identify(wanted, base, verb))
                if reads_as(base, what) and forms[0] and forms[1]:
                    return _say_form(conn, base, mine, theirs, forms, lesson.point)
    had = {base for base, e in feedback.cases(given) if e == endings.ending(mine)}
    has = {base for base, e in feedback.cases(wanted) if e == endings.ending(theirs)}
    if any(reads_as(base, feedback.case(endings.ending(theirs))) for base in had & has):
        return endings.feedback(mine, theirs, sentence=expected)
    return ""


def _odd_word(typed: str, expected: str) -> tuple[str, str, int] | None:
    """(the word typed, the word expected, its place counting from 0) when the two
    answers are the same word for word but for one."""
    mine, theirs = _LETTERS.findall(typed), _LETTERS.findall(expected)
    if len(mine) != len(theirs):
        return None
    odd = [(m, t, i) for i, (m, t) in enumerate(zip(mine, theirs, strict=True))
           if m.casefold() != t.casefold()]
    return odd[0] if len(odd) == 1 else None


def record(conn: sqlite3.Connection, lesson: Lesson, answer: str, scheduler,
           now: datetime | None = None, result: str | None = None,
           grader_model: str | None = None, explanation: str = "") -> Answered:
    """Update FSRS and log the review. `result` overrides local grading (the AI grader,
    or the learner marking themselves when the grader didn't answer)."""
    now = now or db.now()
    g = grade_answer(lesson, answer)
    if result is not None and result != g.result:
        g = Grade(result, g.expected, [])
    if explanation:
        lesson.explanation = explanation
    if g.result == "wrong" and not explanation:
        # (The AI grader's explanation is about the answer typed: under the app's own
        # note on its ending, the same thing was said twice.)
        said = ending_note(lesson, answer, conn)
        if said and said not in lesson.explanation:
            lesson.explanation = said + (f"\n{lesson.explanation}" if lesson.explanation else "")
    # From the first key to Enter: not the time it took to notice the pop-up, nor the
    # grader's wait or the self-mark key after it.
    start = lesson.started_at or lesson.shown_at
    end = lesson.submitted_at or now
    latency = int((end - start).total_seconds() * 1000) if start else None
    with db.transaction(conn):
        item = _study_item(conn, lesson.item_id)
        if item["kind"] == "vocab":
            lesson.item_id, lesson.vocab_id = item["id"], item["ref_id"]
        state = item["fsrs_state"]
        if lesson.mode in ("new", "read"):
            # Seeing it is the first review; typing it wrong (accents too: kor isn't kör)
            # just means look again soon.
            rating = srs.Rating.Good if g.result in ("correct", "variant") else srs.Rating.Again
            outcome = srs.review(scheduler, state, rating, now)
            _save(conn, lesson.item_id, outcome.card, now, introduce=True)
            # The other direction starts too, due straight away: recall it next.
            for other in conn.execute(
                "SELECT id FROM items WHERE kind='vocab' AND ref_id=? AND id != ? "
                "AND fsrs_state IS NULL", (lesson.vocab_id, lesson.item_id)
            ).fetchall():
                _save(conn, other[0], srs.introduce(now), now, introduce=True)
            if lesson.vocab_id is None and lesson.exercise_id is None:
                from .courses import progress  # a sentence: its dictation starts too
                progress.introduce_siblings(conn, lesson.item_id, now)
            if lesson.highlight:
                # Its sounds are met now: the next card's are the new ones.
                from . import sounds
                sounds.mark(conn, lesson.hu)
            logged = "introduced"
        else:
            rating = srs.rating_for(g.result, lesson.assisted, latency,
                                    len(lesson.answer_first or answer))
            outcome = srs.review(scheduler, state, rating, now)
            _save(conn, lesson.item_id, outcome.card, now, introduce=state is None)
            logged = g.result
        if lesson.exercise_id is not None:
            again = (logged in ("wrong", "accent", "understood")
                     and lesson.mode in ("grammar", "listen")
                     and _misses(conn, lesson.exercise_id) < RETRIES)
            conn.execute("UPDATE exercises SET status=?, used_at=? WHERE id=?",
                         ("ready" if again else "used", db.iso(now), lesson.exercise_id))
            _example_again(conn, lesson.item_id)
        conn.execute(
            "INSERT INTO reviews(item_id, exercise_id, shown_at, answered_at, user_answer, "
            "result, rating, latency_ms, grader_model, hint_used, mode, replays) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (lesson.item_id, lesson.exercise_id, db.iso(lesson.shown_at or now), db.iso(now),
             answer, logged, int(rating), latency, grader_model, int(lesson.assisted),
             lesson.mode, lesson.replays))
        if (lesson.exercise_id is not None and logged in ("wrong", "accent")
                and lesson.mode not in ("listen", "respond", "reply")):
            from .grammar import forms
            forms.note_miss(conn, lesson.exercise_id, now)
    return Answered(g, int(rating), outcome.due, logged)


# An exercise answered wrong comes back, the next time its point is due (selector:
# EXERCISE_ORDER puts it first), to try again the sentence whose answer was just shown:
# after RETRIES misses it's retired (a form missed that often has a drill of its own by
# then: grammar/forms.py). Right answers leave the ready queue. The selector can still
# ask an unfinished lesson's question again until it has an independent answer.
RETRIES = 2


def _misses(conn: sqlite3.Connection, exercise_id: int) -> int:
    """How often this exercise was answered wrong before (this answer not counted)."""
    return conn.execute("SELECT count(*) FROM reviews WHERE exercise_id=? AND result IN "
                        "('wrong', 'accent', 'understood')", (exercise_id,)).fetchone()[0]


def _example_again(conn: sqlite3.Connection, item_id: int) -> None:
    """A point with nothing ready (no AI key, say) gets the example used longest ago
    back: made by hand from the syllabus, it can come again."""
    if conn.execute("SELECT 1 FROM exercises WHERE item_id=? AND status='ready' AND "
                    "json_type(payload, '$.waits_for') IS NULL LIMIT 1", (item_id,)).fetchone():
        return
    conn.execute("UPDATE exercises SET status='ready' WHERE id=(SELECT id FROM exercises "
                 "WHERE item_id=? AND generator_model='syllabus' AND status='used' "
                 "AND EXISTS (SELECT 1 FROM items i JOIN grammar_points g ON g.id=i.ref_id, "
                 "json_each(g.examples) ex WHERE i.id=exercises.item_id AND "
                 "coalesce(json_extract(ex.value, '$.heard'), json_extract(ex.value, '$.hu'))"
                 "=json_extract(exercises.payload, "
                 "'$.full_sentence_hu')) ORDER BY used_at, id LIMIT 1)", (item_id,))


def accept_variant(conn: sqlite3.Connection, lesson: Lesson, answer: str) -> None:
    """The AI grader accepted an answer no list had: keep it, so it's free next time."""
    answer = answer.strip()
    if not answer:
        return
    if lesson.exercise_id is not None:
        row = conn.execute("SELECT payload FROM exercises WHERE id=?",
                           (lesson.exercise_id,)).fetchone()
        p = json.loads(row[0])
        if answer not in p["accepted_answers"]:
            p["accepted_answers"].append(answer)
            p.setdefault("ai_added", []).append(answer)
            conn.execute("UPDATE exercises SET payload=? WHERE id=?",
                         (db.dumps(p), lesson.exercise_id))
    elif lesson.vocab_id is not None:
        # Kept with the word's corrections, so a re-import doesn't drop it.
        corrections.accept_answer(conn, lesson.vocab_id, answer, lesson.english_answer)


def _save(conn: sqlite3.Connection, item_id: int, card: Card, now: datetime,
          introduce: bool = False) -> None:
    conn.execute(
        "UPDATE items SET fsrs_state=?, due_at=?, "
        "introduced_at=CASE WHEN ? AND introduced_at IS NULL THEN ? ELSE introduced_at END "
        "WHERE id=?",
        (card.to_json(), db.iso(card.due), int(introduce), db.iso(now), item_id))


def set_known(conn: sqlite3.Connection, vocab_id: int, known: bool) -> None:
    # Not updated_at: that says the word itself changed, and puts every word in order
    # again (frequency.needs_reorder). Known isn't part of the order; the grammar
    # writer's checks see it through factory.known_stamp.
    conn.execute("WITH target(id) AS (SELECT coalesce((SELECT card FROM card_links "
                 "WHERE member=?), ?)) UPDATE vocab SET known=? WHERE id IN (SELECT id FROM target "
                 "UNION ALL SELECT member FROM card_links WHERE card IN target)",
                 (vocab_id, vocab_id, int(known)))


def flag_drill(conn: sqlite3.Connection, item_id: int) -> int | None:
    """F on a form drill: it stops coming back, and the exercise whose cloze it
    repeats goes to the flagged items (a drill has nothing of its own to check).
    The flag's id, if there is one."""
    with db.transaction(conn):
        conn.execute("UPDATE items SET suspended=1 WHERE id=?", (item_id,))
        f = conn.execute("SELECT f.* FROM forms f JOIN items i ON i.ref_id=f.id "
                         "WHERE i.id=?", (item_id,)).fetchone()
        if f is None:
            return None
        ex = conn.execute(
            "SELECT id FROM exercises WHERE json_extract(payload, '$.prompt_hu')=? "
            "ORDER BY id DESC LIMIT 1", (f["prompt_hu"],)).fetchone()
        if ex:
            return flag(conn, None, f"from the drill {f['base']} → {f['form']}",
                        exercise_id=ex[0])
        return None


def flag(conn: sqlite3.Connection, vocab_id: int | None, note: str = "",
         exercise_id: int | None = None) -> int:
    """Flag a word or an exercise; the flag's id (its note can be added later)."""
    cur = conn.execute("INSERT INTO flags(vocab_id, exercise_id, reason, note, created_at) "
                       "VALUES(?, ?, 'user', ?, ?)",
                       (vocab_id, exercise_id, note, db.iso(db.now())))
    if exercise_id is not None:
        # A flagged exercise never reaches the learner again unless approved (§9).
        conn.execute("UPDATE exercises SET status='flagged' WHERE id=?", (exercise_id,))
    return cur.lastrowid


def note_flag(conn: sqlite3.Connection, flag_id: int, note: str) -> None:
    """What the learner said seems wrong, after the flag's own note if it has one."""
    conn.execute("UPDATE flags SET note=CASE WHEN note IS NULL OR note='' THEN ? "
                 "ELSE note || ' — ' || ? END WHERE id=?", (note, note, flag_id))
