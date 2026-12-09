# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Spoken role-play with a teacher: the learner picks a situation (a restaurant, booking
a hotel by phone...), a character plays it with them in Hungarian, at their level, and
a teacher steps in in English, as in a classroom role-play: correcting a mistake,
answering a question asked in English, helping when they're stuck.

Each turn is one AI call: the scene, the learner's level (their words and the grammar
they've done) and the conversation so far go in; the teacher's correction and note,
the character's next line with its English, a few things the learner could say next,
the new words in that line, and whether the scene is over come back as JSON.

Nothing here touches Qt. `take_turn` and `speak` run on worker threads; the rest is
quick.
"""

from __future__ import annotations

import array
import json
import math
import sqlite3
import wave
from dataclasses import dataclass, field
from pathlib import Path

from .ai.client import complete_json
from .grammar import generator, morph
from .tts import azure, nanogpt, piper
from .tts.cache import Engine, available_voices

TURN_TIMEOUT = 60.0
SLOWER = 1.4             # Piper's length scale for "Slower"
HISTORY_LINES = 40       # the latest lines sent each turn: the scene's thread, without the
                         # request growing (and costing more) with every turn


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    setting: str           # for the model: where, who, what the learner wants
    character: str         # who the AI plays
    gender: str = "female"  # the character's voice
    register: str = "ön"   # ön (formal) | te (informal) | either
    phone: bool = False    # heard through a phone line


SCENARIOS = [
    Scenario("restaurant", "At a restaurant",
             "The learner arrives at a small restaurant in Budapest in the evening, without "
             "a booking. They want a table, to order a meal and a drink, and later to pay.",
             "the waiter", "male"),
    Scenario("hotel_phone", "Booking a hotel room by phone",
             "The learner phones a hotel in Eger to book a double room for two nights next "
             "weekend. The receptionist asks for dates, names, and how they'd like to pay.",
             "the hotel receptionist", "female", phone=True),
    Scenario("cafe", "Ordering at a café",
             "The learner orders a coffee and a cake at a café counter, chooses where to sit, "
             "and pays.", "the barista", "female"),
    Scenario("market", "Shopping at the market",
             "The learner buys fruit and vegetables at a market stall: asks what things "
             "cost, how much they want, and pays.", "the stallholder", "male"),
    Scenario("directions", "Asking the way",
             "The learner is lost in Budapest and asks a passer-by how to get to the "
             "Parliament, or the nearest metro station.", "a friendly passer-by", "female"),
    Scenario("doctor", "At the doctor's",
             "The learner feels ill and sees a doctor: says what hurts, since when, and "
             "listens to what to do.", "the doctor", "male"),
    Scenario("train", "Buying a train ticket",
             "The learner buys a train ticket at a station ticket office: destination, one "
             "way or return, time, and price.", "the ticket clerk", "female"),
    Scenario("new_friend", "Meeting someone new",
             "At a friend's party the learner meets someone of their own age: names, where "
             "they're from, what they do, what they like.", "a guest at the party", "female",
             register="te"),
]


def custom_scenario(description: str) -> Scenario:
    """A situation the learner describes in their own words."""
    phone = any(w in description.casefold() for w in ("phone", "call", "telefon"))
    title = description.strip().split("\n")[0]
    return Scenario("custom", title[:60] + ("…" if len(title) > 60 else ""),
                    description.strip(), "whoever the situation needs", "female",
                    register="either", phone=phone)


@dataclass
class Level:
    """What the learner knows: the words the character should mostly use."""
    words: list[str]
    grammar_done: list[str]
    grammar_todo: list[str]


def learner_level(conn: sqlite3.Connection, limit: int = 250) -> Level:
    words = [hu for hu, _en in generator.familiar_vocabulary(conn, limit=limit)]
    rows = conn.execute(
        "SELECT g.title, EXISTS (SELECT 1 FROM items i WHERE i.kind='grammar' AND "
        "i.ref_id=g.id AND i.introduced_at IS NOT NULL) FROM grammar_points g "
        "ORDER BY g.ord").fetchall()
    return Level(words, [r[0] for r in rows if r[1]], [r[0] for r in rows if not r[1]])


@dataclass
class Line:
    """One line of the conversation as shown."""
    who: str                       # character | learner | teacher
    text: str                      # what was said (Hungarian, or English for the teacher)
    en: str = ""                   # the character's line in English
    how: str = ""                  # learner: spoke | typed | asked (English) | help
    correction: dict | None = None  # teacher: {said, better, why}
    audio: str = ""                # character: the rendered speech, once made


@dataclass
class Conversation:
    scenario: Scenario
    live_corrections: bool = True   # correct as we go; else only in the summary
    lines: list[Line] = field(default_factory=list)
    corrections: list[dict] = field(default_factory=list)
    new_words: dict[str, str] = field(default_factory=dict)
    misspelt: set[str] = field(default_factory=set)     # new words the dictionary rejects
    suggestions: list[dict] = field(default_factory=list)
    over: bool = False
    outcome: str = ""               # a scripted scene: what the learner has done

    def last_character_line(self) -> Line | None:
        return next((ln for ln in reversed(self.lines) if ln.who == "character"), None)

    def heard_so_far(self) -> str:
        """The Hungarian said so far: helps the transcriber with names and words."""
        return " ".join(ln.text for ln in self.lines if ln.who in ("character", "learner")
                        and ln.how != "asked")


_PAIR = {"type": "object", "additionalProperties": False, "required": ["hu", "en"],
         "properties": {"hu": {"type": "string"}, "en": {"type": "string"}}}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["correction", "teacher", "reply_hu", "reply_en", "suggestions",
                 "new_words", "scene_over"],
    "properties": {
        "correction": {"type": "object", "additionalProperties": False,
                       "required": ["said", "better", "why"],
                       "properties": {"said": {"type": "string"},
                                      "better": {"type": "string"},
                                      "why": {"type": "string"}}},
        "teacher": {"type": "string"},
        "reply_hu": {"type": "string"},
        "reply_en": {"type": "string"},
        "suggestions": {"type": "array", "items": _PAIR},
        "new_words": {"type": "array", "items": _PAIR},
        "scene_over": {"type": "boolean"},
    },
}

REGISTERS = {
    "ön": "The character addresses the learner formally (ön / maga, third-person verb "
          "forms), as staff and strangers do.",
    "te": "The character addresses the learner informally (te).",
    "either": "Choose formal (ön) or informal (te) address as the situation calls for, and "
              "keep to it.",
}


def system_prompt(c: Conversation, level: Level) -> str:
    s = c.scenario
    teacher_when = (
        "Fill `correction` whenever the learner's Hungarian had a real mistake, and "
        "keep `teacher` for questions, help and important new words."
        if c.live_corrections else
        "Still fill `correction` when the learner's Hungarian had a real mistake (it is "
        "collected for the end), but leave `teacher` empty unless the learner asked "
        "something or asked for help.")
    words = ", ".join(level.words) or "(hardly any yet: a complete beginner)"
    done = "; ".join(level.grammar_done) or "none yet"
    todo = "; ".join(level.grammar_todo[:8]) or "none"
    return f"""You run a spoken role-play that helps an English speaker practise \
Hungarian. You play two parts.

THE CHARACTER is {s.character}. Situation: {s.setting}
- Speaks only Hungarian, naturally but simply, for a beginner: one or two short \
sentences per turn (about ten words each at most), mostly built from the learner's words \
below, in any form. When the situation needs another word (a dish, a price, a street), \
use it: it will be glossed for them.
- Stays in the scene and moves it on, and asks the learner things, so they must answer.
- {REGISTERS[s.register]}
- If the learner's Hungarian can't be understood, the character says so politely in \
simple Hungarian, as a real person would.

THE TEACHER speaks English and steps in briefly, as a teacher does in a classroom role-play.
- `correction`: when the learner's own Hungarian had a mistake (wrong ending, word, word \
order, verb form, formal or informal address), give what they said (`said`), the \
corrected Hungarian (`better`), and one short English sentence on why (`why`). The \
learner's speech is machine-transcribed: ignore missing or extra accents, punctuation, \
capital letters and small transcription slips. If it was fine, leave all three empty.
- `teacher`: one or two short English sentences, only when useful: the learner asked \
something in English, asked for help, seems lost, or the character used a new word that \
matters. Otherwise empty.
- {teacher_when}
- If the learner asked the teacher something in English (for example "how do I say \
reservation?"), the teacher answers it, giving the Hungarian, and the character waits: \
`reply_hu` is empty unless the scene naturally goes on.
- If the learner asks for help, the teacher says in English what they could say now, \
and the character waits (`reply_hu` empty).

Also:
- `reply_en`: the English of `reply_hu`.
- `suggestions`: two or three short things the learner could say next, at their level, \
in Hungarian with English.
- `new_words`: the words in `reply_hu` the learner probably doesn't know (not built on \
their words below), in dictionary form with English.
- `scene_over`: true once the situation has come to its natural end (the meal is paid \
for, the room is booked, goodbyes said). The character then says goodbye.

The learner's words: {words}
Grammar they have learned: {done}
Not learned yet (avoid these where you can): {todo}"""


INPUTS = {
    "start": "The learner is ready. Begin the scene: the character's first line.",
    "spoke": "The learner said, in Hungarian (machine-transcribed): {text}",
    "typed": "The learner typed (Hungarian for the scene, or English for the teacher): {text}",
    "asked": "The learner asked the teacher, in English: {text}",
    "help": "The learner is stuck and asks for help: what could they say now?",
}


def user_prompt(c: Conversation, kind: str, text: str = "") -> str:
    lines = c.lines[-HISTORY_LINES:]
    shown: list[dict] = [{"note": "earlier lines left out"}] if len(lines) < len(c.lines) else []
    for ln in lines:
        if ln.who == "character":
            shown.append({"character": ln.text})
        elif ln.who == "learner":
            shown.append({"learner": ln.text, "how": ln.how})
        elif ln.text:
            shown.append({"teacher": ln.text})
    history = json.dumps(shown, ensure_ascii=False, indent=0) if shown else "(nothing yet)"
    return (f"The conversation so far:\n{history}\n\n"
            + INPUTS[kind].format(text=json.dumps(text, ensure_ascii=False)))


def take_turn(model: str, c: Conversation, level: Level, kind: str, text: str = "",
              timeout: float = TURN_TIMEOUT) -> dict:
    """One AI call: the reply to the learner's `kind` of input. Worker thread only;
    raises AIError."""
    # Low effort: a quick reply matters more here than anywhere else.
    reply = complete_json(model, system_prompt(c, level), user_prompt(c, kind, text),
                          SCHEMA, effort="low", timeout=timeout, unlock=True)
    data = reply.data
    h = morph.checker()
    if h is not None:
        # The new words are offered for lessons as the model wrote them: here, off the
        # window's thread, is where one the dictionary rejects (étlapp) is marked.
        for w in data["new_words"]:
            w["misspelt"] = bool(morph.misspelled(h, w.get("hu", "")))
    return data


def apply(c: Conversation, kind: str, text: str, data: dict) -> list[Line]:
    """Add the learner's input and the reply to the conversation. Returns the lines
    added, in the order to show them."""
    added = []
    if kind in ("spoke", "typed", "asked") and text.strip():
        added.append(Line("learner", text.strip(), how=kind))
    elif kind == "help":
        added.append(Line("learner", "Help: what could I say?", how="help"))
    fix = data["correction"]
    if fix.get("better", "").strip() and fix.get("better") != fix.get("said"):
        c.corrections.append(dict(fix))
        if c.live_corrections:
            added.append(Line("teacher", fix.get("why", ""), correction=dict(fix)))
    if data["teacher"].strip():
        added.append(Line("teacher", data["teacher"].strip()))
    if data["reply_hu"].strip():
        added.append(Line("character", data["reply_hu"].strip(), en=data["reply_en"].strip()))
    for w in data["new_words"]:
        if w.get("hu", "").strip():
            c.new_words.setdefault(w["hu"].strip(), w.get("en", "").strip())
            if w.get("misspelt"):
                c.misspelt.add(w["hu"].strip())
    c.suggestions = [s for s in data["suggestions"] if s.get("hu", "").strip()][:3]
    c.over = c.over or bool(data["scene_over"])
    c.lines += added
    return added


# -- the character's voice ------------------------------------------------------------

def pick_voice(engine: Engine, gender: str) -> str:
    """One of the chosen voices, of the character's gender if there is one; "" if
    none is installed."""
    voices = available_voices(engine)
    if not voices:
        return ""
    genders = (azure.VOICES if engine.engine == "azure"
               else {n: g for n, (_label, g) in nanogpt.VOICES.items()}
               if engine.engine == "nanogpt"
               else {n: v.gender for n, v in piper.VOICES.items()})
    return next((v for v in voices if genders.get(v) == gender), voices[0])


SLOWS_ITSELF = ("piper",)     # engines that can speak slower; others are played slower


def speak(text: str, engine: Engine, voice: str, target: Path, slower: bool = False,
          phone: bool = False) -> Path:
    """The character's line as a WAV file (`slower`: Piper speaks it slower; other
    voices are played slower instead). Worker thread only; raises TTSError."""
    if engine.engine == "azure":
        azure.render(text, voice, engine.azure_region, target)
    elif engine.engine == "nanogpt":
        nanogpt.render(text, voice, target)
    else:
        piper.render(text, voice, target, slower=SLOWER if slower else 1.0)
    if phone:
        phone_line(target)
    return target


def phone_line(path: Path) -> None:
    """Make a WAV sound as if heard over a telephone: only 300-3400 Hz pass, a little
    crushed. In place."""
    with wave.open(str(path), "rb") as w:
        params = w.getparams()
        frames = w.readframes(w.getnframes())
    if params.sampwidth != 2:
        return
    samples = array.array("h")
    samples.frombytes(frames)
    rate = params.framerate
    out = _biquad(_biquad(samples, rate, 300.0, "high"), rate, 3400.0, "low")
    peak = max((abs(x) for x in out), default=1.0) or 1.0
    gain = 0.8 * 32767 / peak
    shaped = array.array("h", (int(math.tanh(1.6 * x * gain / 32767) / math.tanh(1.6)
                                   * 32767 * 0.9) for x in out))
    with wave.open(str(path), "wb") as w:
        w.setparams(params)
        w.writeframes(shaped.tobytes())


def _biquad(samples, rate: int, freq: float, kind: str) -> list[float]:
    """A second-order Butterworth high- or low-pass filter (RBJ cookbook)."""
    w0 = 2 * math.pi * freq / rate
    alpha = math.sin(w0) / math.sqrt(2)
    cos = math.cos(w0)
    if kind == "low":
        b0 = b2 = (1 - cos) / 2
        b1 = 1 - cos
    else:
        b0 = b2 = (1 + cos) / 2
        b1 = -(1 + cos)
    a0, a1, a2 = 1 + alpha, -2 * cos, 1 - alpha
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    out = []
    x1 = x2 = y1 = y2 = 0.0
    for x in samples:
        y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x, y1, y
        out.append(y)
    return out
