# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The trainer's small, closed set of verb tables. Never guess a form from a spelling."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from functools import cache
from importlib import resources

PEOPLE = ("I", "you (one)", "he/she", "we", "you all", "they")
HU = ("én", "te", "ő", "mi", "ti", "ők")
NONE = "No ending"

# The first three stages share one table. 4 and 10 revisit forms in a new combination.
TITLES = (
    "I", "You and he/she", "We, you all and they", "Which vowel?", "You after s, sz or z",
    "Verbs in -ik", "An extra vowel", "Forms to learn together", "With ‘the’",
    "A bus or the bus?", "I do something to you", "The past", "The past with ‘the’",
    "Would", "Commands", "Can and must", "Mixed practice",
)
TEACHING = (
    "The ending tells you who, so you can leave out én (I). Start with tanul (learn). "
    "Add -ok for I learn. With beszél (speak) use -ek, with ül (sit) use -ök.",
    "For one person you call te, add -sz. For he or she, leave these verbs as they are. "
    "Tanulsz means you learn. Tanul means he or she learns.",
    "For we, add -unk or -ünk. For you all, add -tok, -tek or -tök. For they, add -nak "
    "or -nek. Try saying tanulunk, tanultok, tanulnak in order.",
    "In tanul the a and u go with -ok, in beszél the e and é go with -ek. "
    "With ö, ő, ü or ű last, as in ül, use -ök. Compare tanultok, beszéltek, ültök. "
    "There are just two choices for we and they. Learn mixed words such as ír (írok) by ear.",
    "After s, sz, z or dz use -ol, -el or -öl for you. Compare olvasol (you read), "
    "nézel (you watch) and főzöl (you cook). The other people keep the familiar endings.",
    "Keep -ik for he or she. Take it off before adding another ending. For I, try "
    "lakom (I live) and dolgozom (I work). You'll hear lakok and dolgozok too.",
    "Sometimes a vowel helps you say an ending. Compare tanulsz with tanítasz (you teach), "
    "tanítotok (you all teach) and tanítanak (they teach). Check each verb's table.",
    "Here even the first part can change. Learn the whole words together. For go, "
    "compare megyek (I go), mész (you go) and mennek (they go). Type the whole word.",
    "When you see the bus, use látom a buszt. For you, use látod. For he or she, látja. "
    "Compare kérem, kéred, kéri. The j can change to match the sound before it, as in "
    "olvassa (reads it) and nézzük (we watch it). Type the letters missing on screen.",
    "Look at the thing the person sees, reads or asks for. Egy buszt (a bus) goes with "
    "látok. A buszt (the bus) goes with látom. Names, this one, that one and things "
    "belonging to someone also take the second set. So does an understood it, as in "
    "Már látom (I can see it now).",
    "When I do something to you (te or ti), use -lak or -lek. Látlak means I see you, "
    "szeretlek means I love you. Tanítalak and értelek have an extra vowel.",
    "For the past, add -t or -tt and then show who. Tanultam means I learned and "
    "tanultunk means we learned. Watch for a longer form in olvasott (he or she read).",
    "In the past, I saw a bus and I saw the bus both use láttam. For you the forms "
    "differ. Láttál egy buszt means you saw a bus. Láttad a buszt means you saw the bus.",
    "For I would, use -nék even in tanulnék. For other people listen to the vowels "
    "again. Tanulnál means you would learn. Kérnél means you would ask for.",
    "For a request to one friend, try tanulj (learn). Tanuljunk means let's learn. "
    "The j can sound and look like the letter before it. Olvass means read! "
    "The longer form olvassál works too. For I, the form asks a question. "
    "Tanuljak? means shall I learn?",
    "For can, put -hat or -het before the familiar ending. Tanulhatok means I can learn. "
    "With kell (must), the ending on the other word tells you who. Tanulnom kell means "
    "I must learn. Tanulnod kell means you must learn.",
    "Use the English and the time given to decide which ending you need. Check who is "
    "acting, then look for clues such as a bus or the bus.",
)


@dataclass(frozen=True)
class Form:
    stage: int
    base: str
    gloss: str
    stem: str
    tails: tuple[str, ...]
    person: int
    gap: str
    english: str

    @property
    def word(self) -> str:
        return self.stem + self.tails[0]

    @property
    def words(self) -> tuple[str, ...]:
        return tuple(self.stem + t for t in self.tails)

    @property
    def ending(self) -> str:
        return ("-" + self.tails[0] if self.tails[0] else NONE) if self.stem else self.word

    @property
    def who(self) -> str:
        return f"{PEOPLE[self.person]} ({HU[self.person]})"

    @property
    def family(self) -> str:
        if self.stage <= 3:
            return "Present"
        if self.stage == 16:
            return "Must" if "kell" in self.gap else "Can"
        return TITLES[self.stage - 1]

    @property
    def time(self) -> str:
        # Keep the choice of ending open. Only the sentence gives away a specific object.
        if self.stage <= 11:
            return "Present"
        if self.stage <= 13:
            return "Past"
        return self.family

    @property
    def skill(self) -> str:
        # Keep vocabulary separate from the pattern, except for individual irregulars.
        tail = self.tails[0] if self.stem else self.base
        return f"{self.stage}.{self.person}.{tail}"

    @property
    def point(self) -> str:
        if self.family == "Must":
            return "infinitive_modals"
        return {8: "van_nincs" if self.base == "van" else "present_indefinite",
                9: "definite_indefinite", 11: "lak_lek", 12: "past_tense", 13: "past_tense",
                14: "conditional", 15: "imperative", 16: "hat_het"}.get(
                    self.stage, "present_indefinite")

    @property
    def sentence(self) -> str:
        text = self.gap.replace("___", self.word)
        return text[:1].upper() + text[1:]

    def accepts(self, answer: str) -> bool:
        text = normalize(answer)
        if not text:
            return False
        if text == NONE.casefold():
            return "" in self.tails
        return text in self.words or (bool(text.removeprefix("-"))
                                      and text.removeprefix("-") in self.tails)


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text.strip().casefold())


def _english(template: str, stage: int, p: int) -> str:
    who = ("I", "You", "She", "We", "You all", "They")[p]
    if stage == 15:
        # On its own, the I form asks (Tanuljak? Shall I learn?). "Let me" needs hadd.
        who = ("Shall I", "", "Let her", "Let's", "All of you,", "Let them")[p]
        if p == 0:
            template = template.replace("!", "?")
    text = (template.replace("@", who).strip().replace("+", "s" if p == 2 else "")
            .replace("^", "es" if p == 2 else "").replace("HAVE", "has" if p == 2 else "have")
            .replace("FLY", "flies" if p == 2 else "fly")
            .replace("BE", ("am", "are", "is", "are", "are", "are")[p]))
    return text[:1].upper() + text[1:]


@cache
def forms() -> tuple[Form, ...]:
    return read_forms("verb_endings.tsv")


def read_forms(filename: str) -> tuple[Form, ...]:
    rows = resources.files("dateacher.resources").joinpath(filename)
    result = []
    for line in rows.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        number, base, gloss, stem, endings, hu, en, *question = line.split("\t")
        stem = {"=": base, "*": ""}.get(stem, stem)
        for p, choices in enumerate(endings.split()):
            stage = (1, 2, 2, 3, 3, 3)[p] if number == "1" else int(number)
            tails = tuple(t.removeprefix("-") for t in choices.split("/"))
            gap = hu.replace("!", "?") if stage == 15 and p == 0 else hu
            english = _english(en, stage, p)
            if question and p in (1, 4):
                gap = hu.removesuffix(".") + "?"
                english = question[0].replace("@", "you" if p == 1 else "you all")
            result.append(Form(stage, base, gloss, stem, tails, p, gap, english))
    return tuple(result)


@cache
def table(form: Form) -> tuple[Form, ...]:
    return tuple(f for f in forms() if f.base == form.base and f.family == form.family)


@cache
def pair(form: Form) -> Form | None:
    if form.stage > 5 and form.stage != 9:
        return None
    return next((f for f in forms() if f.base == form.base and f.person == form.person
                 and ((form.stage == 9 and f.stage <= 5)
                      or (form.stage <= 5 and f.stage == 9))), None)


@cache
def stage_forms(stage: int) -> tuple[Form, ...]:
    if stage == 4:
        return tuple(f for f in forms() if f.stage <= 3)
    if stage == 10:
        return tuple(f for f in forms() if pair(f))
    if stage == 17:
        return forms()
    return tuple(f for f in forms() if f.stage == stage)


@cache
def contexts() -> tuple[Form, ...]:
    rows = resources.files("dateacher.resources").joinpath("verb_contexts.tsv")
    result = []
    for line in rows.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        base, gap, english = line.split("\t")
        result.extend(replace(f, gap=gap, english=_english(english, 9, f.person))
                      for f in stage_forms(9) if f.base == base)
    return tuple(result)


def feedback(f: Form, answer: str, reverse: bool = False) -> tuple[str, str]:
    """A reason for scheduling and a short explanation for the learner."""
    text = normalize(answer)
    if reverse:
        return "person", f"{f.word} goes with {f.who} here."
    other = pair(f)
    if other and other.accepts(answer):
        return "set", f"Compare {other.sentence} ({other.english}) with {f.sentence} ({f.english})"
    for row in table(f):
        if row != f and row.accepts(answer):
            return "person", f"{row.word} goes with {row.who}. This time you need {f.who}."
    if f.stage in (12, 13):
        for row in forms():
            if (row.base == f.base and row.stage in (12, 13) and row.person == f.person
                    and row.accepts(answer)):
                return "set", f"Compare {row.sentence} ({row.english}) with {f.sentence}"
    if f.stem:
        tail = text.removeprefix(f.stem).removeprefix("-")
        for row in forms():
            if (row.person == f.person and row.family == f.family and row.stem
                    and tail and tail in row.tails):
                return "vowel", (f"You have the right person. Compare {row.word} "
                                 f"({row.ending}) with {f.word} ({f.ending}).")
    return "form", f"For {f.who}, {f.base} becomes {f.word}. {TEACHING[f.stage - 1]}"
