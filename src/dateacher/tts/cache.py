# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Speech rendered once and kept: by hash(text + voice), as a media file.

Voices alternate between sentences (by the sentence's hash), so the ear hears
more than one speaker. Everything here runs on worker threads.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass

from .. import db, paths
from ..config import TTS
from . import azure, nanogpt, piper
from .piper import TTSError


@dataclass
class Engine:
    engine: str                 # piper | nanogpt | azure | off
    voices: list[str]
    azure_region: str = ""


def available_voices(e: Engine) -> list[str]:
    if e.engine == "piper":
        installed = set(piper.installed_voices())
        return [v for v in e.voices if v in installed] if piper.binary().exists() else []
    if e.engine == "azure":
        return [v for v in e.voices if v in azure.VOICES] if e.azure_region else []
    if e.engine == "nanogpt":
        return [v for v in e.voices if v in nanogpt.VOICES]
    return []


def pick_voice(text: str, voices: list[str]) -> str:
    digest = hashlib.sha1(text.encode()).digest()
    return voices[digest[0] % len(voices)]


def key(text: str, voice: str) -> str:
    return hashlib.sha1(f"{text}\0{voice}".encode()).hexdigest()


_ABBREVIATION = re.compile(r"^[^\s(]+\.\s*\(([^)]+)\)$")   # de. (délelőtt)
_ENDING_SHOWN = re.compile(r",\s*-\S*")                       # baj, -t
_OPTIONAL_PART = re.compile(r"(\w)\((\w+)\)")                   # Idő(járás)
_BRACKETED = re.compile(r"\s*\([^)]*\)")


# Abbreviations on cards of their own, said the way they're read out.
SAID_IN_FULL = {"pl.": "például", "em.": "emelet", "u.": "utca", "ill.": "illetve",
                "stb.": "satöbbi", "kb.": "körülbelül", "du.": "délután", "de.": "délelőtt",
                "ld.": "lásd", "db": "darab", "db.": "darab", "sz.": "szám", "ún.": "úgynevezett"}


def word_text(hu: str) -> str:
    """What to say for a word card: the words a person would read out, not its notes.

    An abbreviation is said in full, an ending shown after a comma is left out, and
    a part in brackets inside a word is said as part of it."""
    text = " ".join(hu.split())
    if text.casefold() in SAID_IN_FULL:
        return SAID_IN_FULL[text.casefold()]
    m = _ABBREVIATION.match(text)
    if m:
        return m.group(1).strip()
    text = _ENDING_SHOWN.sub("", text)
    text = _OPTIONAL_PART.sub(r"\1\2", text)
    return _BRACKETED.sub("", text).strip(" ,;")


def lookup(conn: sqlite3.Connection, text: str) -> str | None:
    """The word's own rendering of `text` (in any voice), or None: the first made, so
    one made since for another speaker, or after the engine changed, doesn't take its
    place. Never renders, so it is safe on the GUI thread."""
    text = " ".join(text.split())
    for (name,) in conn.execute("SELECT path FROM audio_cache WHERE text=? "
                                "ORDER BY created_at, rowid", (text,)):
        if (paths.media_dir() / name).exists():
            return name
    return None


def speak(conn: sqlite3.Connection, text: str, e: Engine) -> str | None:
    """The media name of `text` spoken, rendering it if needed. None if speech is off."""
    text = " ".join(text.split())
    voices = available_voices(e)
    if not text or not voices:
        return None
    return speak_as(conn, text, e, pick_voice(text, voices))


def render_limit(engine: str) -> float:
    """How long making one rendering may take with this engine: its own limit."""
    return {"piper": piper.RENDER_LIMIT, "nanogpt": nanogpt.TIMEOUT,
            "azure": azure.TIMEOUT}.get(engine, piper.RENDER_LIMIT)


def chosen(t: TTS, nanogpt_key: bool | None) -> Engine | None:
    """The engine that reads sentences, from the settings (config.TTS) and whether there
    is a NanoGPT key. Automatic is NanoGPT's voices with a key, Piper's without (an
    unknown key counts as none); a list left empty there is its default. None: off."""
    engine = t.engine
    if engine == "off":
        return None
    if engine == "auto":
        if nanogpt_key is True:
            return Engine("nanogpt", list(t.nanogpt_voices or TTS().nanogpt_voices))
        return Engine("piper", list(t.voices or TTS().voices))
    voices = {"piper": t.voices, "nanogpt": t.nanogpt_voices}.get(engine, t.azure_voices)
    return Engine(engine, list(voices), t.azure_region)


def paid_voices(t: TTS, e: Engine | None, nanogpt_key: bool | None) -> Engine | None:
    """NanoGPT's voices as other speakers when another engine reads the sentences: with
    a NanoGPT key, unless the learner wants free voices only (tts.another_voice)."""
    if (e is None or e.engine == "nanogpt" or t.another_voice == "free"
            or nanogpt_key is not True):
        return None
    return Engine("nanogpt", list(t.nanogpt_voices or TTS().nanogpt_voices))


def is_paid_extra(e: Engine | None, maker: Engine) -> bool:
    """A voice that costs money and isn't the chosen engine's: made only when the learner
    agrees (or has said always)."""
    return maker.engine != "piper" and (e is None or maker.engine != e.engine)


def other_voices(e: Engine | None, paid: Engine | None = None) -> list[tuple[str, Engine]]:
    """Every voice another speaker can be, with the engine that makes it: the chosen
    engine's, then `paid`'s (NanoGPT's, made with the key: paid_voices), then Piper's
    voices installed on this computer (free, offline) when another engine is chosen.
    None when speech is off."""
    if e is None:
        return []
    out = [(v, e) for v in available_voices(e)]
    if paid is not None and paid.engine != e.engine:
        out += [(v, Engine(paid.engine, [v], paid.azure_region))
                for v in available_voices(paid) if v not in {name for name, _ in out}]
    if e.engine != "piper" and piper.binary().exists():
        out += [(v, Engine("piper", [v])) for v in piper.installed_voices()
                if v not in {name for name, _ in out}]
    return out


def cached_as(conn: sqlite3.Connection, text: str, voice: str) -> str | None:
    """`text` in `voice`, if it has been made already (safe on the GUI thread)."""
    row = conn.execute("SELECT path FROM audio_cache WHERE hash=?",
                       (key(" ".join(text.split()), voice),)).fetchone()
    return row[0] if row and (paths.media_dir() / row[0]).exists() else None


def voice_of(conn: sqlite3.Connection, name: str) -> str | None:
    """The voice a media file was made in; None for a recording of a person."""
    row = conn.execute("SELECT voice FROM audio_cache WHERE path=?", (name,)).fetchone()
    return row[0] if row else None


def voice_label(voice: str) -> str:
    """Imre, male: a voice's name and whether it's a man's or a woman's."""
    if voice in piper.VOICES:
        v = piper.VOICES[voice]
        return f"{v.label}, {v.gender}"
    if voice in nanogpt.VOICES:
        return ", ".join(nanogpt.VOICES[voice])
    if voice in azure.VOICES:
        return f"{voice.split('-')[-1].removesuffix('Neural')}, {azure.VOICES[voice]}"
    return voice


def speak_as(conn: sqlite3.Connection, text: str, e: Engine, voice: str) -> str:
    """The media name of `text` in `voice`, rendering it if needed. Worker thread only:
    rendering takes seconds (piper.render has its limit)."""
    text = " ".join(text.split())
    h = key(text, voice)
    row = conn.execute("SELECT path FROM audio_cache WHERE hash=?", (h,)).fetchone()
    if row and (paths.media_dir() / row[0]).exists():
        return row[0]
    name = f"tts/{h}.wav"
    target = paths.media_dir() / name
    if e.engine == "piper":
        piper.render(text, voice, target)
    elif e.engine == "nanogpt":
        nanogpt.render(text, voice, target)
    else:
        azure.render(text, voice, e.azure_region, target)
    conn.execute("INSERT OR REPLACE INTO audio_cache(hash, text, voice, path, created_at) "
                  "VALUES(?, ?, ?, ?, ?)", (h, text, voice, name, db.iso(db.now())))
    return name


__all__ = ["Engine", "speak", "speak_as", "cached_as", "voice_of", "voice_label", "lookup",
           "other_voices", "render_limit", "chosen", "paid_voices", "is_paid_extra",
           "word_text", "available_voices", "TTSError"]
