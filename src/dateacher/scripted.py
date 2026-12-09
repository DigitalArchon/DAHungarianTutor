# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scripted conversations: short exchanges with no AI, that work offline, beside the AI
role-plays. The barista asks Segíthetek?,
the learner asks for a coffee, the barista asks Egyet vagy kettőt?, and either answer
is an order: the second turn gives a reason to listen after asking.

The scenes are resources/scripted.yaml. A run keeps its place in the scene and fills
the same Conversation the AI fills (conversation.py), so the conversation window shows,
voices and sums it up the same way. Nothing here touches Qt, and nothing waits.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources

import yaml

from . import conversation, grader
from .conversation import Conversation, Line
from .textnorm import normalize_answer, strip_accents

# Said anywhere (compared without accents or punctuation): the line again, slower, or
# in English.
AGAIN = {"meg egyszer", "meg egyszer kerem", "meg egyszer legyen szives", "tessek",
         "bocsanat", "elnezest"}
SLOWER = {"lassabban", "lassabban kerem", "lassabban legyen szives"}
LOST = {"nem ertem", "bocsanat nem ertem", "elnezest nem ertem"}
# A greeting before a reply: "Jó napot! Kávét kérek." is the order.
GREETING = re.compile(r"^\s*(jó napot kívánok|jó napot|jó reggelt kívánok|jó reggelt|"
                      r"jó estét kívánok|jó estét|szia|sziasztok|helló)\s*[!.,]*\s+(?=\S)",
                      re.IGNORECASE)


@dataclass(frozen=True)
class Reply:
    hu: str
    en: str
    next: str
    also: tuple[str, ...] = ()
    shown: bool = True


@dataclass(frozen=True)
class Fix:
    said: tuple[str, ...]
    means: str          # the reply it counts as
    why: str


@dataclass(frozen=True)
class Step:
    key: str
    says: str
    en: str
    replies: tuple[Reply, ...]
    fixes: tuple[Fix, ...] = ()
    outcome: str = ""
    words: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Script:
    key: str
    title: str
    setting: str
    character: str
    gender: str
    again: str
    steps: dict[str, Step]
    first: str

    def scenario(self) -> conversation.Scenario:
        return conversation.Scenario(f"script:{self.key}", self.title, self.setting,
                                     self.character, self.gender)


def _text(value) -> str:
    return " ".join(str(value or "").split())


def _step(entry: dict) -> Step:
    return Step(
        key=entry["key"], says=_text(entry["says"]), en=_text(entry.get("en")),
        replies=tuple(Reply(_text(r["hu"]), _text(r.get("en")), str(r.get("next") or ""),
                            tuple(_text(a) for a in r.get("also", [])),
                            bool(r.get("shown", True))) for r in entry.get("replies", [])),
        fixes=tuple(Fix(tuple(_text(s) for s in f["said"]), _text(f["means"]),
                        _text(f["why"])) for f in entry.get("fixes", [])),
        outcome=_text(entry.get("outcome")),
        words=tuple((_text(hu), _text(en)) for hu, en in entry.get("words", [])))


def load(text: str | None = None) -> list[Script]:
    if text is None:
        text = resources.files("dateacher.resources").joinpath(
            "scripted.yaml").read_text("utf-8")
    scripts = []
    for entry in yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or []:
        steps = [_step(s) for s in entry["steps"]]
        scripts.append(Script(
            key=entry["key"], title=_text(entry["title"]), setting=_text(entry["setting"]),
            character=_text(entry["character"]), gender=entry.get("gender", "female"),
            again=_text(entry.get("again")), steps={s.key: s for s in steps},
            first=steps[0].key))
    return scripts


def problems(script: Script) -> list[str]:
    """What's wrong with a scene: a reply leading nowhere, a fix meaning no reply."""
    out = []
    for step in script.steps.values():
        if not step.replies:
            out.append(f"{step.key}: no replies")
        for r in step.replies:
            if r.next and r.next not in script.steps:
                out.append(f"{step.key}: {r.hu} leads to {r.next}, which isn't a step")
        for f in step.fixes:
            if f.means not in [r.hu for r in step.replies]:
                out.append(f"{step.key}: a fix means {f.means}, which isn't a reply")
    return out


class Run:
    """One scene played: where it has got to."""

    def __init__(self, script: Script):
        self.script = script
        self.step = script.steps[script.first]

    def start(self, c: Conversation) -> list[Line]:
        return self._arrive(c, self.step, [])

    def _arrive(self, c: Conversation, step: Step, added: list[Line]) -> list[Line]:
        self.step = step
        added.append(Line("character", step.says, en=step.en))
        for hu, en in step.words:
            c.new_words.setdefault(hu, en)
        if step.outcome:
            c.outcome = step.outcome
        c.suggestions = [{"hu": r.hu, "en": r.en} for r in step.replies if r.shown]
        c.lines += added
        return added

    def _match(self, text: str) -> tuple[Reply | None, dict | None]:
        """The reply the learner's words are, and the correction if they're one only
        with a slip (an accent, a missing -t). A greeting before it doesn't matter."""
        reply, fix = self._match_reply(text)
        rest = GREETING.sub("", text, count=1)
        if reply is None and rest != text:
            reply, fix = self._match_reply(rest)
        return reply, fix

    def _match_reply(self, text: str) -> tuple[Reply | None, dict | None]:
        for r in self.step.replies:
            g = grader.grade(text, [r.hu, *r.also])
            if g.result == "correct":
                return r, None
            if g.result == "accent":
                return r, {"said": text, "better": g.expected,
                           "why": "Mind the accents: they change the sound, and the word."}
        for f in self.step.fixes:
            g = grader.grade(text, list(f.said))
            if g.result in ("correct", "accent"):
                reply = next(r for r in self.step.replies if r.hu == f.means)
                return reply, {"said": text, "better": f.means, "why": f.why}
        return None, None

    def answer(self, c: Conversation, kind: str, text: str) -> tuple[list[Line], bool]:
        """The learner said (or typed) `text`, or asked for Help: the lines that follow,
        and whether the character's line is to be heard slower."""
        added: list[Line] = []
        if kind == "help":
            added.append(Line("learner", "Help: what could I say?", how="help"))
            added.append(Line("teacher", self._options()))
            c.lines += added
            return added, False
        if c.over:
            return [], False
        said = text.strip()
        added.append(Line("learner", said, how=kind))
        key = " ".join(strip_accents(re.sub(r"[^\w\s]", " ", normalize_answer(said))).split())
        if key in SLOWER or key in AGAIN or key in LOST:
            if key in LOST:
                added.append(Line("teacher", f"{self.step.says} means: {self.step.en}"))
            added.append(Line("character", self.step.says, en=self.step.en))
            c.lines += added
            return added, key in SLOWER
        reply, fix = self._match(said)
        if reply is None:
            added.append(Line("teacher", "To go on, try one of these replies. "
                              + self._options()))
            c.lines += added
            return added, False
        if fix is not None:
            c.corrections.append(fix)
            if c.live_corrections:
                added.append(Line("teacher", fix["why"], correction=dict(fix)))
        if not reply.next:
            c.over = True
            c.suggestions = []
            c.lines += added
            return added, False
        return self._arrive(c, self.script.steps[reply.next], added), False

    def _options(self) -> str:
        shown = [r for r in self.step.replies if r.shown]
        said = f"They said: {self.step.says} = {self.step.en.rstrip('.')}."
        return f"{said} You could say: " + " or ".join(f"{r.hu} ({r.en})" for r in shown)
