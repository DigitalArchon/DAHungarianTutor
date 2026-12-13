# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Spelling and morphology with Hunspell and the Magyar Ispell dictionary (design doc §7.1).

Magyar Ispell 1.9 carries morphological data, so Hunspell's analyze() gives each
word's stem, part of speech and endings ("st:kórház po:noun is:INE"). Every
Hungarian word of an exercise must spell correctly, and a cloze's answer must
really be the form its grammar point teaches (an inessive for -ban/-ben, ...).

The library is libhunspell-1.7 (through ctypes), the dictionary hu_HU.aff/.dic.
Where they're found: $DATEACHER_HUNSPELL_LIB / $DATEACHER_HUNSPELL_DICT (the
AppImage sets both), the system's copies, or build/hunspell from
tools/fetch_hunspell.py. Without them the check is skipped, never failed, and
the log and the tray's status say so once.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import re
import sys
import threading
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from .. import textnorm

log = logging.getLogger(__name__)

DICT_NAME = "hu_HU"
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*", re.UNICODE)

# What a cloze answer's analysis must contain, per grammar point.
TARGETS: dict[str, str] = {
    "present_indefinite": r"PRES_INDIC_INDEF",
    "plural_k": r"PLUR",
    "accusative_t": r"is:ACC\b",
    "case_inessive": r"is:INE\b",
    "case_illative": r"is:ILL\b",
    "case_elative": r"is:ELA\b",
    "surface_cases": r"is:(SUE|SBL|DEL)\b",
    "proximity_cases": r"is:(ADE|ALL|ABL)\b",
    "dative_nak": r"is:DAT\b",
    "instrumental_val": r"is:INSTR\b",
    "definite_indefinite": r"_(DEF|INDEF)_",
    "lak_lek": r"OBJ_2",
    "possessive_sg": r"POSS_SG_[123]",
    "possessive_pl_owner": r"POSS_PL_[123]",     # or any owner with van/nincs: _target()
    "pronouns_with_cases": r"po:noun_pron",
    "past_tense": r"PAST_",
    "verb_prefixes": r"ip:PREF",
    "infinitive_modals": r"INFINITIVE|INF_",     # a cloze may blank the helper: HELPERS
    "hat_het": r"MODAL",
    "imperative": r"IMPER",
    "conditional": r"COND",
    "comparison": r"COMPARATIVE",
    "e_possessive": r"POSSESSEE|FAMILIAR",
    "participles": r"PART",
}

# Points taught with a helper verb: a cloze may blank the helper (akarok, kell, lehet)
# as long as the sentence still has the form (Úszni ___. (akar)).
HELPERS: dict[str, str] = {
    "infinitive_modals": r"st:(akar|tud|szeret|kell)\b|st:van po:vrb is:hAt_MODAL",
}
# Any owner's possessive, for "have" (van/nincs + a possessive ending): Nincs időm.
ANY_OWNER = r"POSS_(SG|PL)_[123]"


def _repo_build() -> Path:
    return Path(__file__).resolve().parents[3] / "build" / "hunspell"


def find_library() -> str | None:
    env = os.environ.get("DATEACHER_HUNSPELL_LIB")
    if env and Path(env).exists():
        return env
    if os.name == "nt":
        # Load the bundled DLL by absolute path only, never from the working directory.
        library = Path(sys.executable).parent / "hunspell" / "libhunspell-1.7-0.dll"
        return str(library) if library.is_file() else None
    for name in ("hunspell-1.7", "hunspell"):
        found = ctypes.util.find_library(name)
        if found:
            return found
    local = _repo_build() / "libhunspell-1.7.so.0"
    return str(local) if local.exists() else None


def find_dictionary() -> Path | None:
    candidates = []
    env = os.environ.get("DATEACHER_HUNSPELL_DICT")
    if env:
        candidates.append(Path(env))
    if os.name == "nt":
        candidates.append(Path(sys.executable).parent / "hunspell" / DICT_NAME)
    candidates += [_repo_build() / DICT_NAME, Path("/usr/share/hunspell") / DICT_NAME,
                   Path("/usr/share/myspell") / DICT_NAME]
    for base in candidates:
        if base.with_suffix(".aff").exists() and base.with_suffix(".dic").exists():
            return base
    return None


@contextmanager
def _dictionary_encoding():
    """Hunspell opens UTF-8 filenames through the Windows C runtime's fopen."""
    if os.name != "nt":
        yield
        return
    import locale
    runtime = ctypes.CDLL("ucrtbase")
    runtime.setlocale.argtypes = (ctypes.c_int, ctypes.c_char_p)
    runtime.setlocale.restype = ctypes.c_char_p
    previous = runtime._configthreadlocale(1)  # enable per-thread locale changes
    if previous == -1:
        raise OSError("Cannot set the dictionary thread's locale")
    old = runtime.setlocale(locale.LC_CTYPE, None)
    try:
        if not old or not runtime.setlocale(locale.LC_CTYPE, b".UTF8"):
            raise OSError("Cannot use UTF-8 for dictionary filenames")
        yield
    finally:
        runtime.setlocale(locale.LC_CTYPE, old)
        runtime._configthreadlocale(previous)


class Hunspell:
    """One dictionary handle. Not shared between threads: each user makes its own."""

    def __init__(self, library: str, dictionary: Path):
        lib = self.lib = ctypes.CDLL(library)
        lib.Hunspell_create.restype = ctypes.c_void_p
        lib.Hunspell_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.Hunspell_destroy.argtypes = [ctypes.c_void_p]
        lib.Hunspell_spell.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.Hunspell_analyze.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.POINTER(ctypes.c_char_p)),
                                         ctypes.c_char_p]
        lib.Hunspell_free_list.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.POINTER(ctypes.c_char_p)),
                                           ctypes.c_int]
        lib.Hunspell_suggest.argtypes = lib.Hunspell_analyze.argtypes
        lib.Hunspell_get_dic_encoding.restype = ctypes.c_char_p
        lib.Hunspell_get_dic_encoding.argtypes = [ctypes.c_void_p]
        with _dictionary_encoding():
            self.handle = lib.Hunspell_create(str(dictionary.with_suffix(".aff")).encode(),
                                              str(dictionary.with_suffix(".dic")).encode())
        if not self.handle:
            raise OSError(f"Hunspell couldn't load {dictionary}")
        self.encoding = lib.Hunspell_get_dic_encoding(self.handle).decode() or "UTF-8"

    def spell(self, word: str) -> bool:
        try:
            return bool(self.lib.Hunspell_spell(self.handle, word.encode(self.encoding)))
        except UnicodeEncodeError:
            return False

    def analyze(self, word: str) -> list[str]:
        return self._list(self.lib.Hunspell_analyze, word)

    def suggest(self, word: str) -> list[str]:
        """Listed words close to `word`. Slower than the rest (a few hundredths of a
        second): only for words the dictionary rejects."""
        return self._list(self.lib.Hunspell_suggest, word)

    def _list(self, call, word: str) -> list[str]:
        out = ctypes.POINTER(ctypes.c_char_p)()
        try:
            n = call(self.handle, ctypes.byref(out), word.encode(self.encoding))
        except UnicodeEncodeError:
            return []
        try:
            return [out[i].decode(self.encoding, "replace") for i in range(n)]
        finally:
            self.lib.Hunspell_free_list(self.handle, ctypes.byref(out), n)

    def close(self) -> None:
        if self.handle:
            self.lib.Hunspell_destroy(self.handle)
            self.handle = None

    def __del__(self) -> None:
        # A thread's handle goes when the thread ends (checker() keeps it thread-local):
        # otherwise each short-lived worker, one per explanation, would keep a whole
        # dictionary (about 16 MB) for the rest of the session.
        try:
            self.close()
        except Exception:
            pass                        # at exit the library may already be gone


_local = threading.local()
_missing_lock = threading.Lock()
_missing = ""                   # why there's no dictionary, once it has been said


def checker() -> Hunspell | None:
    """This thread's Hunspell, or None if the library or dictionary isn't there."""
    h = getattr(_local, "hunspell", False)
    if h is False:
        library, dictionary = find_library(), find_dictionary()
        why = ("no Hunspell library" if not library else
               f"no {DICT_NAME} dictionary" if not dictionary else "")
        try:
            h = Hunspell(library, dictionary) if not why else None
        except OSError as exc:
            h, why = None, str(exc)
        if why:
            _say_missing(why)
        _local.hunspell = h
    return h


def release() -> None:
    """Let this thread's dictionary go, and give its memory back to the system: on Linux
    glibc keeps freed memory for the process unless asked (malloc_trim)."""
    h = getattr(_local, "hunspell", False)
    _local.hunspell = False
    if h:
        h.close()
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL(None).malloc_trim(0)
        except (OSError, AttributeError):
            pass                        # not glibc (musl): the memory is reused instead


def _say_missing(why: str) -> None:
    # Once a session, not once a thread: every worker would say it again.
    global _missing
    with _missing_lock:
        if _missing:
            return
        _missing = why
    log.warning("Hungarian spelling and form checks are off (%s): exercises, explanations "
                "and new words go unchecked. tools/fetch_hunspell.py fetches them; the "
                "AppImage has them.", why)


def words(text: str) -> list[str]:
    # Composed first: a decomposed "á" (a + combining accent) would split the word.
    return _WORD.findall(unicodedata.normalize("NFC", text))


def misspelled(h: Hunspell, text: str) -> list[str]:
    """Words of `text` the dictionary rejects. A capitalised word may be a name the
    dictionary doesn't list: it passes if its lowercase form is listed, or if it's past
    the start of the text and plausibly a name."""
    bad = []
    for i, word in enumerate(words(text)):
        if h.spell(word):
            continue
        if word[:1].isupper() and (h.spell(word.lower()) or (i > 0 and _plausibly_a_name(h, word))):
            continue
        bad.append(word)
    return bad


def _plausibly_a_name(h: Hunspell, word: str) -> bool:
    """A capitalised word the dictionary doesn't know is taken for a name it doesn't
    list (Jessica, Starbucks), unless a listed word is one slip away: the same but for
    accents (Szegedrol, Korhaz; a bare name like Márk doesn't count, so Mark passes), or
    with a letter doubled by mistake (Budapestenn)."""
    flat = textnorm.strip_accents(word).casefold()
    for s in h.suggest(word):
        other = textnorm.strip_accents(s).casefold()
        if other == flat and not any("po:noun_prs" in a and " is:" not in a
                                     for a in h.analyze(s)):
            return False
        if len(flat) == len(other) + 1:
            i = next((i for i, (a, b) in enumerate(zip(flat, other, strict=False)) if a != b),
                     len(other))
            if i > 0 and flat[i] == flat[i - 1] and flat[i + 1:] == other[i:]:
                return False
    return True


def own_tags(analysis: str) -> str:
    """The analysis without the stem's tags.

    ts: fields describe the dictionary entry the word is built on ("lovat" is
    built on the plural stem lova-, "olvasott" on olvas's present tense). They are
    the word's own only when it has no inflection (is:) of its own ("házak" is
    listed as a plural), and then only those after its last derivation (ds:).
    """
    tokens = analysis.split()
    if any(t.startswith("is:") for t in tokens):
        return " ".join(t for t in tokens if not t.startswith("ts:"))
    last = max((i for i, t in enumerate(tokens) if t.startswith("ds:")), default=-1)
    return " ".join(t for i, t in enumerate(tokens) if not t.startswith("ts:") or i > last)


def check_exercise(h: Hunspell, payload: dict) -> list[str]:
    problems: list[str] = []
    texts = [payload.get("full_sentence_hu", "")] + list(payload.get("accepted_answers", []))
    if payload.get("type") in ("transformation", "register_switch", "tense_switch"):
        texts.append(payload.get("prompt_hu", ""))
    bad = sorted({w for t in texts for w in misspelled(h, t)})
    if bad:
        problems.append(f"not in the Hungarian dictionary: {', '.join(bad)}")
    texts = list(payload.get("accepted_answers", []))
    if payload.get("type") not in ("cloze_suffix", "cloze_verb"):
        # Its answers are whole sentences that must contain the form (a translation that
        # avoids the point teaches nothing), and so must its own sentence.
        texts.insert(0, payload.get("full_sentence_hu", ""))
    return problems + form_problems(h, payload, texts)


def form_problems(h: Hunspell, payload: dict, texts: list[str]) -> list[str]:
    """Which of `texts` lack the form the exercise's grammar point teaches: a gap-fill's
    answers are that form itself, any other exercise's answers whole sentences with it."""
    key = payload.get("grammar_id", "")
    sentence = payload.get("full_sentence_hu", "")
    pattern = _target(h, key, sentence)
    if not pattern:
        return []
    cloze = payload.get("type") in ("cloze_suffix", "cloze_verb")
    problems = []
    for text in dict.fromkeys(t for t in texts if t.strip()):
        analyses = [a for w in words(text) for a in h.analyze(w)]
        if not analyses or _has(analyses, pattern):
            continue
        if cloze and key in HELPERS and _has(analyses, HELPERS[key]) and _has(
                [a for w in words(sentence) for a in h.analyze(w)], pattern):
            continue                    # the gap is the helper verb: akarok, kell
        problems.append(f"{text!r} doesn't have the form this point teaches "
                        f"(analysed as: {analyses[0].strip()})")
    return problems


def _has(analyses: list[str], pattern: str) -> bool:
    return any(re.search(pattern, own_tags(a)) for a in analyses)


def _target(h: Hunspell, key: str, sentence: str) -> str | None:
    """What a point's answers must contain. Several owners' endings, unless the
    sentence says "have" (van, nincs, in any tense): the point teaches that for every
    owner (Nincs időm. Neked van testvéred?)."""
    pattern = TARGETS.get(key)
    if key == "possessive_pl_owner" and any(
            _field(a, "po") == "vrb" and _field(a, "st") in ("van", "nincs")
            and "MODAL" not in a for w in words(sentence) for a in h.analyze(w)):
        return ANY_OWNER
    return pattern


# -- the known-words check -------------------------------------------------------------------

# Parts of speech a learner needs no teaching for: pronouns, articles, conjunctions,
# negation, numbers, names, postpositions, greetings.
FREE_POS = frozenset([
    "noun_pron", "det_def", "det_indef", "con", "neg", "adj_num", "adj_num_wh", "noun_prs",
    "post", "sentint", "noun_ind", "art"])
# Prefixes whose meaning adds to the verb's (ki-megy: go out) once prefixes are taught.
TRANSPARENT_PREFIXES = frozenset([
    "meg", "el", "ki", "be", "fel", "föl", "le", "vissza", "át", "haza", "oda", "ide", "össze"])


def _field(analysis: str, name: str) -> str:
    m = re.search(rf"(?:^|\s){name}:(\S+)", analysis)
    return m.group(1) if m else ""


def lemmas(h: Hunspell, word: str) -> set[str]:
    """The dictionary forms `word` can be (a prefixed verb as one word: elmegy), from
    analyses without derivation (lakás is not lakik). Lowercase."""
    out = set()
    for a in h.analyze(word) or h.analyze(word.lower()):
        if "ds:" in a or not _field(a, "st"):
            continue
        out.add((_field(a, "sp") + _field(a, "st")).lower())
    return out


def unknown_words(h: Hunspell, text: str, known: set[str], prefixes_ok: bool = False,
                  participles_ok: bool = False) -> list[str]:
    """Words of `text` built on none of the `known` dictionary forms, in any inflection:
    mentünk is megy, házaitokban is ház. Pronouns, articles, numbers, names and the like
    always pass. A prefixed verb passes if it's known itself, or (prefixes_ok) if its verb
    is and the prefix only adds a direction or completion. A participle (fekvő) passes
    with participles_ok if its verb (fekszik) is known: what the participles point
    teaches is making them."""
    out = []
    for i, word in enumerate(words(text)):
        low = word.lower()
        if low in known or (i > 0 and word[:1].isupper()):
            continue
        analyses = h.analyze(word) or h.analyze(low)
        if not analyses:
            continue                    # not a word the dictionary has: the spelling check's
        if any(_passes(a, low, known, prefixes_ok, participles_ok) for a in analyses):
            continue
        out.append(word)
    return out


def _passes(a: str, low: str, known: set[str], prefixes_ok: bool,
            participles_ok: bool = False) -> bool:
    pos = _field(a, "po")
    if pos in FREE_POS or pos.startswith("noun_ref"):
        return True
    stem, prefix = _field(a, "st").lower(), _field(a, "sp").lower()
    if participles_ok and "PART" in _field(a, "ds") and (prefix + stem in known
                                                          or stem in known):
        return True
    if "ds:" in a:
        # A derived word the dictionary has no entry for (kávézó): known if it starts with a
        # known word (kávézóban), allowing for a final a/e that lengthens (kutyá-t).
        return any(low.startswith(k) or (k[-1] in "ae" and low.startswith(k[:-1]))
                   for k in known if len(k) >= 4)
    if prefix:
        return prefix + stem in known or (prefixes_ok and prefix in TRANSPARENT_PREFIXES
                                          and stem in known)
    return stem in known
