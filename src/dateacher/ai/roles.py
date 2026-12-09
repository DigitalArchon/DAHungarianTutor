# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The six jobs the AI does, the model and key each uses, and what to tell the user
about them (Settings › AI, the tray menu).

A role still on its shipped default model, whose provider has no key, uses the same
model through a provider that has one: with only a NanoGPT key, Claude writes through
NanoGPT and Gemini checks through NanoGPT. The config is left as the user wrote it;
this is worked out each time a role is used.

The checker must come from another maker than the writer (Anthropic, Google, OpenAI…),
whichever gateway serves either. When there is no checker that may be used (none set,
no key for it, or the same maker as the writer), exercises are released without the
second model's check, still through the dictionary, known-words and form checks, and
the app says so.
"""

from __future__ import annotations

from collections.abc import Callable

from .. import config
from . import keys, models
from .client import PROVIDERS, AIError, ModelRef

ROLES = ("generator", "validator", "grader", "explainer", "conversation", "transcriber")
LABELS = {
    "generator": "Writes exercises", "validator": "Double-checks them",
    "grader": "Grades free answers", "explainer": "Explains cards",
    "conversation": "Plays conversations", "transcriber": "Hears you in them",
}
# Where to get a checker from another maker with one more key.
CHECKER_HINT = "A NanoGPT or OpenRouter key lets a model from another maker check them."

HasKey = Callable[[str], "bool | None"]      # provider -> stored, none, or not known yet


def key_state(provider: str) -> bool | None:
    """Whether `provider` has a key: True, False, or None when the keyring is locked or
    didn't answer. Blocks for up to the keyring's limit: background threads only."""
    found = keys.lookup(provider)[1]
    return {keys.STORED: True, keys.NONE: False}.get(found)


def provider_of(model: str) -> str:
    try:
        return ModelRef.parse(model).provider
    except AIError:
        return ""


def configured(ai: config.AI, role: str) -> str:
    """The model the user set for `role` (Explain: the grader's when it has none)."""
    if role == "explainer":
        return ai.explainer or ai.grader
    return getattr(ai, role)


def _default(ai: config.AI, role: str) -> str:
    return getattr(config.AI, "grader" if role == "explainer" and not ai.explainer else role)


def model(ai: config.AI, role: str, has_key: HasKey) -> str:
    """The model `role` uses now: the one set, or for a shipped default whose provider
    has no key, the same model through a provider that has one. "" when none is set."""
    value = configured(ai, role).strip()
    if not value or value != _default(ai, role) or has_key(provider_of(value)) is not False:
        return value
    for other in models.SAME_MODEL.get(value, ()):
        if has_key(provider_of(other)):
            return other
    return value


def maker(model_name: str) -> str:
    try:
        ref = ModelRef.parse(model_name)
    except AIError:
        return ""
    return models.maker(ref.provider, ref.model)


def same_maker(a: str, b: str) -> bool:
    return bool(a and b and maker(a) == maker(b))


# Why there is no checker.
OFF, NO_KEY, SAME_MAKER = "off", "no key", "same maker"


def checker(ai: config.AI, has_key: HasKey) -> tuple[str, str]:
    """(the checker to use, or "", and why there is none: OFF, NO_KEY or SAME_MAKER).
    A checker whose key isn't known yet (a locked keyring) is still the checker:
    exercises wait for it rather than go out unchecked."""
    chosen = model(ai, "validator", has_key)
    if not chosen:
        return "", OFF
    if same_maker(model(ai, "generator", has_key), chosen):
        return "", SAME_MAKER
    if has_key(provider_of(chosen)) is False:
        return "", NO_KEY
    return chosen, ""


def available(ai: config.AI, role: str, has_key: HasKey) -> bool | None:
    """Whether `role` can be asked: a model is set and its provider has a key. None
    while that isn't known (ask, and let the call say)."""
    chosen = model(ai, role, has_key)
    if not chosen:
        return False
    return has_key(provider_of(chosen))


def label(provider: str) -> str:
    return {"anthropic": "Anthropic"}.get(provider, PROVIDERS[provider].label
                                          if provider in PROVIDERS else provider)


def status_line(ai: config.AI, has_key: HasKey) -> str:
    """One short line on what holds grammar back, for the tray menu; "" when nothing
    does (or it isn't known yet)."""
    writer = model(ai, "generator", has_key)
    if not writer:
        return "Grammar exercises are off (Settings › AI)"
    if has_key(provider_of(writer)) is False:
        return "Grammar needs an AI key: add one in Settings › AI"
    if checker(ai, has_key)[1]:
        return "Exercises aren't cross-checked by a second model (Settings › AI)"
    return ""


def describe(ai: config.AI, has_key: HasKey, key_words: Callable[[str], str]) -> str:
    """Settings › AI's panel, as rich text: each role, the model it uses, the key that
    needs, and whether it works. `key_words(provider)` says what is known of a key the
    keyring hasn't told yet."""
    from html import escape
    lines = []
    for role in ROLES:
        chosen = model(ai, role, has_key)
        if not chosen:
            lines.append(f"{LABELS[role]}: <b>off</b>")
            continue
        provider = provider_of(chosen)
        known = has_key(provider)
        state = ("works" if known else f"needs a {escape(label(provider))} key"
                 if known is False else escape(key_words(provider)))
        if role == "validator":
            why = checker(ai, has_key)[1]
            if why == SAME_MAKER:
                state = "not used: the same maker as the writer"
            elif why == NO_KEY:
                state = f"needs a {escape(label(provider))} key"
        lines.append(f"{LABELS[role]}: {escape(chosen.partition(':')[2])} through "
                     f"{escape(label(provider))} · <b>{state}</b>")
    notes = []
    writer = model(ai, "generator", has_key)
    if writer and has_key(provider_of(writer)) is False:
        others = models.SAME_MODEL.get(writer, ())
        notes.append(f"Grammar needs a key for {escape(label(provider_of(writer)))}"
                     + (", or for " + " or ".join(label(provider_of(o)) for o in others)
                        + ", which serve the same model" if others else "") + ".")
    why = checker(ai, has_key)[1]
    if writer and why:
        reason = {OFF: "no checker is set",
                  SAME_MAKER: "the checker comes from the same maker as the writer",
                  NO_KEY: "there is no key for the checker"}[why]
        notes.append(f"Exercises aren't cross-checked by a second model ({reason}); they "
                     "still pass the dictionary, known-words and form checks. "
                     + CHECKER_HINT)
    return ("<p style='margin:0'>" + "<br>".join(lines) + "</p>"
            + "".join(f"<p style='margin:6px 0 0 0'>{n}</p>" for n in notes))
