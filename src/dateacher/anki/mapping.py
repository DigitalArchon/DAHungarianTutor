# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn one Anki note into a Candidate: Hungarian, English and extras.

Decks lay their fields out differently. Some put English on the front, and
some mix both ways within a single deck. So each field gets a role from its
name where the name says so (Szó, Fordítás, Meaning, Mondat …). Plain
Front/Back pairs are then oriented note by note, by how Hungarian each side
looks. A note that can't be decided follows the majority of its note type
(see orient_ambiguous).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .. import textnorm
from .model import Card, Note

# Field-name hints, matched on the casefolded name with accents removed.
ROLE_HINTS: dict[str, str] = {
    **dict.fromkeys(["szo", "word", "hungarian", "magyar", "expression", "hu",
                     "kifejezes", "target", "vocab"], "hu"),
    **dict.fromkeys(["forditas", "meaning", "english", "translation", "angol", "en",
                     "definition", "jelentes", "gloss"], "en"),
    **dict.fromkeys(["toldalekok", "forms", "suffixes", "ragozas", "inflection"], "forms"),
    **dict.fromkeys(["mondat", "example", "examples", "sentence", "note", "notes",
                     "peldamondat", "pelda", "context"], "example"),
    **dict.fromkeys(["szofaj", "pos", "part of speech", "word type", "type"], "pos"),
    **dict.fromkeys(["audio", "sound", "hang", "pronunciation"], "audio"),
    **dict.fromkeys(["image", "picture", "kep", "img", "photo"], "image"),
    **dict.fromkeys(["ipa", "phonetic", "phonetics", "transcription", "kiejtes"], "ipa"),
}

POS_NAMES = {
    # MagyarOK (Hungarian abbreviations)
    "fn": "noun", "i": "verb", "mn": "adjective", "e": "other", "hsz": "adverb",
    "nm": "pronoun", "szn": "numeral", "ksz": "conjunction", "nu": "postposition",
    "msz": "interjection", "f": "noun",
    # English decks
    "n": "noun", "v": "verb", "adj": "adjective", "adv": "adverb", "prep": "preposition",
    "pron": "pronoun", "conj": "conjunction", "num": "numeral", "phr": "phrase",
    "interj": "interjection",
    # spelt out (Wiktionary-based decks)
    **{name: name for name in ("noun", "verb", "adjective", "adverb", "pronoun",
                               "conjunction", "numeral", "interjection", "preposition",
                               "postposition", "article", "particle")},
    "determiner": "pronoun",
}
_POS_MARK = re.compile(r"\s*\((n|v|adj|adv|prep|pron|conj|num|phr|interj)\.?\)\s*", re.I)

HU_STOP = {
    "a", "az", "egy", "és", "is", "nem", "van", "vagy", "hogy", "ez", "azt", "ezt", "meg",
    "már", "még", "de", "itt", "ott", "mi", "ki", "én", "te", "ő", "ti", "ők", "kérem",
    "nincs", "vannak", "volt", "lesz", "csak", "nagyon", "jó", "sok", "kell", "szeretnék",
}
EN_STOP = {
    "the", "a", "an", "to", "of", "and", "is", "are", "i", "you", "it", "in", "on", "at",
    "for", "with", "this", "that", "my", "your", "be", "do", "have", "not", "what", "where",
    "please", "would", "like", "how", "there", "very", "he", "she", "we", "they", "was",
}
_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
_TTS = re.compile(r"^(hypertts|awesometts|tts|google[-_]tts|azure|polly)[-_]|[-_]tts[-_.]", re.I)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c)).strip()


def is_tts(name: str) -> bool:
    return bool(_TTS.search(name))


def is_remote(ref: str) -> bool:
    return ref.lower().startswith(("https://", "http://"))


def hungarian_score(raw: str) -> float:
    """How Hungarian a field looks. Positive: Hungarian; negative: English."""
    text = textnorm.strip_html(drop_link_notes(raw))
    tokens = [t.casefold() for t in _TOKEN.findall(text)]
    score = 0.0
    if textnorm.sounds(raw):
        score += 2  # recordings are of the language being learned
    score += min(3, textnorm.hungarian_accent_count(text))
    score += sum(1 for t in tokens if t in HU_STOP) - sum(1 for t in tokens if t in EN_STOP)
    if _POS_MARK.search(textnorm.strip_html(raw)):
        score -= 2  # "(n)", "(adj)": English-side part-of-speech markers
    if textnorm.images(raw):
        score -= 0.5  # pictures illustrate the meaning, on the English side
    joined = " ".join(tokens)
    score -= 0.5 * (joined.count("th") + joined.count("w"))
    if re.search(r"(sz|gy|ny|zs|cs|ty|ly)", joined):
        score += 0.5
    return score


@dataclass
class Candidate:
    note: Note
    hu_field: str
    en_field: str
    swapped: bool          # Hungarian was in the field positioned/named for English
    decided: bool          # orientation came from names or a clear content signal
    hu_raw: str = ""
    en_raw: str = ""
    hu: str = ""           # cleaned display form
    en: str = ""           # cleaned English
    key: str = ""
    kind: str = "word"
    hu_variants: list[str] = field(default_factory=list)
    meanings: list[str] = field(default_factory=list)
    pos: str = ""
    forms: str = ""
    examples: list[dict[str, str]] = field(default_factory=list)
    audio: list[str] = field(default_factory=list)   # Anki media names
    images: list[str] = field(default_factory=list)  # Anki media names or URLs
    # From a recordings-only add-on (addons.py): it lends the word its recordings and
    # nothing else, and makes no word of its own.
    audio_only: bool = False

    @property
    def richness(self) -> int:
        """How many of the note's fields hold something: curated decks fill more."""
        return sum(1 for v in self.note.fields.values() if textnorm.strip_html(v) or
                   textnorm.sounds(v) or textnorm.images(v))

    def card_direction(self, card: Card) -> str:
        """Which way an Anki card asked: the first field shown is the question."""
        names = list(self.note.fields)
        hu_first = names.index(self.hu_field) < names.index(self.en_field)
        if card.ord % 2 == 1:  # a reversed card ("Card 2")
            hu_first = not hu_first
        return "hu_en" if hu_first else "en_hu"


_CLOZE = re.compile(r"\{\{c\d+::")


def candidate_from_note(note: Note) -> Candidate | None:
    if any(_CLOZE.search(value) for value in note.fields.values()):
        return None                  # a cloze sentence, not a word with a translation
    roles: dict[str, list[str]] = {}
    unnamed: list[str] = []
    for name, value in note.fields.items():
        role = ROLE_HINTS.get(_fold(name))
        if role:
            roles.setdefault(role, []).append(name)
        elif textnorm.strip_html(value) or textnorm.images(value) or textnorm.sounds(value):
            unnamed.append(name)
        else:
            unnamed.append(name)  # empty now, but positional order still matters
    hu_names, en_names = roles.get("hu", []), roles.get("en", [])
    positional = [n for n in unnamed if n not in hu_names + en_names]
    named = bool(hu_names and en_names)
    if hu_names:
        hu_field = hu_names[0]
    elif positional:
        hu_field = positional.pop(0)
    else:
        return None
    if en_names:
        en_field = en_names[0]
    elif positional:
        en_field = positional.pop(0)
    else:
        return None

    swapped, decided = False, named
    letters = [_LETTER.match(textnorm.strip_html(note.fields[n])) for n in (hu_field, en_field)]
    a, b = note.fields[hu_field], note.fields[en_field]
    if not named and wiktionary_senses(textnorm.strip_html(a), b) is not None:
        decided = True              # the definition names the word: that side is English
    elif not named and wiktionary_senses(textnorm.strip_html(b), a) is not None:
        hu_field, en_field, swapped, decided = en_field, hu_field, True, True
    elif not named and any(letters):
        # An alphabet card: the letter pair is the Hungarian side.
        if letters[1] and not letters[0]:
            hu_field, en_field, swapped = en_field, hu_field, True
        decided = True
    elif not named:
        diff = hungarian_score(note.fields[hu_field]) - hungarian_score(note.fields[en_field])
        if diff < -0.5:
            hu_field, en_field, swapped = en_field, hu_field, True
        decided = abs(diff) > 0.5

    cand = Candidate(note=note, hu_field=hu_field, en_field=en_field,
                     swapped=swapped, decided=decided)
    _fill(cand, roles)
    return cand if cand.key else None


def orient_ambiguous(cands: list[Candidate]) -> None:
    """Undecided notes take the majority orientation of their note type."""
    votes: dict[str, list[int]] = {}
    for c in cands:
        if c.decided:
            votes.setdefault(c.note.notetype, [0, 0])[int(c.swapped)] += 1
    for c in cands:
        if c.decided:
            continue
        kept, swapped = votes.get(c.note.notetype, [0, 0])
        if (swapped > kept) != c.swapped:
            roles = {r: [n for n, v in c.note.fields.items() if ROLE_HINTS.get(_fold(n)) == r]
                     for r in set(ROLE_HINTS.values())}
            c.hu_field, c.en_field, c.swapped = c.en_field, c.hu_field, not c.swapped
            _fill(c, roles)
            if not c.key or not c.en:
                # The other way round leaves no word or no English: keep it as it was.
                c.hu_field, c.en_field, c.swapped = c.en_field, c.hu_field, not c.swapped
                _fill(c, roles)


# ---- field contents ------------------------------------------------------------

_ATTACHED_PAREN = re.compile(r"(\w)\((\w+)\)")
_SPACED_PAREN = re.compile(r"\s*\(([^)]*)\)")
_FRAME = re.compile(r"^(vala\w*|vki\w*|vmi\w*)(/(vala\w*|vki\w*|vmi\w*))*$", re.I)
_SENTENCE_END = re.compile(r"[.!?…]$")
_LETTER = re.compile(r"^([A-ZÁÉÍÓÖŐÚÜŰ]{1,3}) ([a-záéíóöőúüű]{1,3})$")


# Grammar labels in brackets, "cigarettát (accusative)": notes, not other answers.
_LABELS = {"accusative", "nominative", "dative", "imperative", "plural", "singular", "sg",
           "pl", "formal", "informal", "adj", "adv", "abbr", "fn", "ige", "object", "n", "v",
           "noun", "verb", "adjective", "adverb", "colloquial", "slang"}


def _is_note(inner: str) -> bool:
    return (inner.casefold().rstrip(".") in _LABELS or _FRAME.match(inner.split()[0]) is not None
            or hungarian_score(inner) <= -1)


def split_headword(text: str) -> tuple[str, list[str]]:
    """'krumpli (burgonya)' -> ('krumpli', ['burgonya', 'krumpli (burgonya)']).

    Attached brackets are optional endings (báty(a) -> báty, bátya). Spaced
    brackets are synonyms or notes; ones starting vala-/vki-/vmi- are verb
    frames and are dropped from the key. Trailing frame words (imád
    valamit/valakit) are dropped too.
    """
    variants: list[str] = []
    text = text.strip()
    # A whole entry in brackets is a scene heading, "(Az állomáson.)": unwrap it.
    if text.startswith("(") and text.endswith(")") and text.count("(") == 1:
        text = text[1:-1].strip()
    if _ATTACHED_PAREN.search(text):
        variants.append(_SPACED_PAREN.sub("", _ATTACHED_PAREN.sub(r"\1\2", text)).strip())
    base = _ATTACHED_PAREN.sub(r"\1", text)
    for inner in _SPACED_PAREN.findall(base):
        inner = inner.strip()
        if inner and not _is_note(inner):
            variants.append(inner)
    base = _SPACED_PAREN.sub("", base).strip()
    words = base.split()
    while len(words) > 1 and _FRAME.match(words[-1]):
        words.pop()
    head = " ".join(words)
    if head != text.strip():
        variants.append(text.strip())
    return head, [v for v in dict.fromkeys(variants) if v and v != head]


def split_forms(text: str) -> tuple[str, str]:
    """'híd, hidat, hídja' -> ('híd', 'hidat, hídja'): a headword with some of its forms
    after commas (an ending, or a word sharing its start), so it keys as the headword and
    merges with the same word from other decks. Two different words ("kicsi, kis" share
    a start, and are kept together as one) and phrases are left alone."""
    parts = [p.strip() for p in text.split(",")]
    head, tails = parts[0], parts[1:]
    if not tails or len(head.split()) != 1 or any(len(t.split()) != 1 for t in tails):
        return text, ""
    start = textnorm.strip_accents(head.casefold())[:2]
    if all(t.startswith(("-", "~")) or textnorm.strip_accents(t.casefold()).startswith(start)
           for t in tails):
        return head, ", ".join(tails)
    return text, ""


def key_for(hu_text: str, kind: str) -> str:
    """The key a word's Hungarian gives it (what the merge groups by)."""
    if kind == "letter":
        return dedupe_key(hu_text, kind)
    head, _variants = split_headword(split_forms(hu_text)[0])
    key = dedupe_key(head, kind)
    return key + "." if _ABBREVIATION.match(hu_text) else key


def dedupe_key(head: str, kind: str) -> str:
    key = textnorm.normalize_answer(head)
    return f"letter:{key}" if kind == "letter" else key


# A piece that is only one of these isn't a meaning of its own ("your, his wife").
_LONE = {"he", "she", "it", "his", "her", "hers", "its", "my", "your", "our", "their", "a",
         "an", "the", "to", "of", "in", "on", "at", "for", "with", "by", "i", "you", "we",
         "they", "me", "him", "us", "them", "and", "or"}


def _split(text: str, commas: bool) -> list[str]:
    parts, depth, buf = [], 0, ""
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        spaced_slash = ch == "/" and text[i - 1 : i] == " " and text[i + 1 : i + 2] == " "
        if depth == 0 and (ch == ";" or spaced_slash or (commas and ch == ",")):
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    return [p.strip() for p in parts if p.strip()]


_FORM_OF = re.compile(
    r"\b(?:singular|plural|past|present|future|conditional|imperative|subjunctive|"
    r"superlative|comparative|possessive|accusative|nominative|dative|illative|inessive|"
    r"elative|sublative|superessive|delative|allative|adessive|ablative|terminative|"
    r"essive|translative|causal|instrumental|infinitive|participle|person|degree|form)\b"
    r".*\bof\s+\S+\s*$", re.I)


def wiktionary_senses(head: str, raw: str) -> list[str] | None:
    """A Wiktionary-style definition: a first line naming the headword (with its
    grammar: "hasznos (comparative hasznosabb)"), then one sense per line. Returns the
    senses, or None when the field isn't one."""
    lines = textnorm.lines(raw)
    if len(lines) < 2 or not head:
        return None
    first, h = lines[0].casefold(), head.casefold()
    if first != h and not re.match(re.escape(h) + r"[\s!?(]", first):
        return None
    return lines[1:]


def _drop_trailing_brackets(text: str) -> str:
    """'travelling, travel (act of travel(l)ing)' -> 'travelling, travel'."""
    text = text.rstrip()
    if not text.endswith(")"):
        return text
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(text[i], 0)
        if depth == 0:
            return text[:i].rstrip() if text[:i].strip() else text
    return text


def _sense(line: str) -> str:
    """One sense line, without its labels and explanations: "(interrogative) how?" ->
    "how?", "useful (having a practical use)" -> "useful", "so, so that; Specifying the
    aim of an action. ..." -> "so, so that"."""
    line = re.sub(r"^\([^()]*\)\s*", "", line.strip())
    line = _drop_trailing_brackets(line)
    if ";" in line and len(line.split()) > 6:
        line = line.split(";")[0]
    if len(line.split()) > 6 and line.rstrip().endswith("."):
        return ""                 # an explanation ("The thirty-first letter of ..."), no answer
    return line.strip(" .;:")


def split_meanings(en: str, phrase: bool = False) -> list[str]:
    """'little, small' -> ['little', 'small'].

    Semicolons split, and a slash with spaces round it ("he/she speaks" is one
    meaning, "Albanian (adj.) / Albanian (person)" two). Commas split only a list of
    glosses: not a phrase, not a sentence ("Hello, Mr. Johnson! How are you?"), not
    a number ("1,500 forints"), and not where a piece would be a lone pronoun or
    article ("your, his wife").
    Separators inside brackets never split.
    """
    out: list[str] = []
    for part in _split(en, commas=False):
        pieces = _split(part, commas=True)
        sentence = bool(re.search(r"[.!?…]\s*$", part)) and len(part.split()) > 2
        number = re.search(r"\d,\d", part) is not None     # "1,500 forints"
        if (phrase or sentence or number or len(pieces) < 2
                or any(p.casefold().strip(".") in _LONE for p in pieces)):
            out.append(part)
        else:
            out += pieces
    return out


def parse_examples(raw: str) -> list[dict[str, str]]:
    """Pairs of Hungarian sentence + English translation from an example field.

    Handles "HU<br><i>EN</i>" (italic translations) and "HU<br>EN" (alternating
    lines). Each pair is oriented by how Hungarian its two halves look.
    """
    segments = [s for s in re.split(r"<\s*br\s*/?\s*>|</?div>", raw, flags=re.I)
                if textnorm.strip_html(s)]
    italic = [bool(re.match(r"\s*<i>", s, re.I)) for s in segments]
    pairs: list[dict[str, str]] = []
    i = 0
    while i < len(segments):
        hu = textnorm.strip_html(segments[i])
        nxt = i + 1 < len(segments)
        if nxt and (italic[i + 1] or not any(italic)):
            en = textnorm.strip_html(segments[i + 1])
            if hungarian_score(en) > hungarian_score(hu):
                hu, en = en, hu
            pairs.append({"hu": hu, "en": en})
            i += 2
        else:
            pairs.append({"hu": hu, "en": ""})
            i += 1
    return [p for p in pairs if p["hu"]]


# A short word with a full stop, then what it stands for: "de. (délelőtt)".
_ABBREVIATION = re.compile(r"^[^\W\d_]{1,4}\.\s*\(")

# A bracket holding a link is a deck's advert: "(This deck was prepared by <a ...>)".
# Found in two steps that each read the text once: one pattern for both backtracked
# so badly that a crafted field of 17 KB kept the import busy for minutes.
_BRACKET = re.compile(r"\([^()]*\)")
_LINK_OPEN = re.compile(r"<a\b", re.I)
_LINK_CLOSE = re.compile(r"</a>", re.I)


def _has_link(text: str) -> bool:
    """`<a ...>...</a>` in text."""
    start = _LINK_OPEN.search(text)
    if start is None:
        return False
    end = text.find(">", start.end())
    return end >= 0 and _LINK_CLOSE.search(text, end + 1) is not None


def drop_link_notes(text: str) -> str:
    return _BRACKET.sub(lambda m: "" if _has_link(m.group()) else m.group(), text)


def _fill(c: Candidate, roles: dict[str, list[str]]) -> None:
    f = c.note.fields
    c.hu_raw, c.en_raw = f[c.hu_field], f[c.en_field]
    hu_text = textnorm.strip_html(drop_link_notes(c.hu_raw)).strip(" ;,")
    en_text = textnorm.strip_html(drop_link_notes(c.en_raw))
    pos = ""
    mark = _POS_MARK.search(en_text)
    if mark:
        pos = POS_NAMES.get(mark.group(1).lower(), "")
        en_text = _POS_MARK.sub(" ", en_text).strip()
    for name in roles.get("pos", []):
        codes = [POS_NAMES.get(code.strip().lower(), "") for code in re.split(r"[/ ]+", f[name])]
        named_pos = "/".join(dict.fromkeys(p for p in codes if p))
        pos = named_pos or pos
    c.pos = pos

    forms_shown = ""
    if _LETTER.match(hu_text):
        c.kind = "letter"
        c.hu, c.key, c.en = hu_text, dedupe_key(hu_text, "letter"), en_text
        c.meanings = [en_text] if en_text else []
    else:
        head_text, forms_shown = split_forms(hu_text)
        alternatives: list[str] = []
        if " / " in head_text and " / " not in en_text:
            # Ways of saying one thing ("jó reggelt / jó reggelt kívánok" = "good
            # morning"): the first is shown, any of them is right. (Pairs glossed pair by
            # pair, "alkohol / alkoholista" = "alcohol / alcoholic", stay one card.)
            head_text, *alternatives = [p.strip() for p in head_text.split(" / ")]
        head, variants = split_headword(head_text)
        words = head.split()
        phrase = len(words) >= 3 or (len(words) >= 2 and bool(_SENTENCE_END.search(head)))
        c.kind = "phrase" if phrase else "word"
        c.hu = head_text            # the forms after a comma go with the forms
        # The bare headword counts too: "hoz" for "hoz valamit", "krumpli" for
        # "krumpli (burgonya)".
        c.hu_variants = variants + alternatives + (
            [head] if head and head.casefold() != head_text.casefold() else [])
        c.key = dedupe_key(head, c.kind)
        if _ABBREVIATION.match(hu_text):
            c.key += "."          # "de. (délelőtt)" = a.m. is not "de" = but
        c.en = en_text
        c.meanings = split_meanings(en_text, phrase=c.kind == "phrase")
        senses = wiktionary_senses(head, c.en_raw)
        if senses is not None:
            # Only the meanings: a note that is just another word's form ("accusative
            # singular of lehetőség") is no card of its own.
            kept = [x for x in (_sense(line) for line in senses
                                if not _FORM_OF.search(line)) if x]
            if not kept:
                c.key = ""
                return
            pieces = [m for k in kept for m in split_meanings(k, phrase=c.kind == "phrase")]
            short = list(dict.fromkeys(m for m in pieces if len(m.split()) <= 5))[:8]
            if not short:
                c.key = ""            # only explanations ("The thirty-first letter of...")
                return
            c.en, c.meanings = kept[0], short

    c.forms = " ".join(textnorm.strip_html(f[n]) for n in roles.get("forms", [])).strip()
    if forms_shown and not c.forms:
        c.forms = forms_shown
    c.examples = [ex for n in roles.get("example", []) for ex in parse_examples(f[n])]
    for value in f.values():
        c.audio += textnorm.sounds(value)
        c.images += textnorm.images(value)
    c.audio = list(dict.fromkeys(c.audio))
    c.images = list(dict.fromkeys(c.images))
