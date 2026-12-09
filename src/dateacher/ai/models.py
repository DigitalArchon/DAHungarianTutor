# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""What DATeacher knows of models: who made one, whether it thinks adaptively, which
levels of effort it takes, and where else the same model is served.

Claude's rules follow Anthropic's model reference as of Nov 2026 (as DA Toolkit's
llm/anthropic_api.py has them); a Claude model newer than the tables gets what the
newest ones take. The levels of the other models are NanoGPT's model list of
2026-12-05; a model not listed here is sent no effort (its provider's default).
"""

from __future__ import annotations

import re

EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
ALL_FIVE = ("low", "medium", "high", "xhigh", "max")


def bare(model: str) -> str:
    """A model id without a gateway's "anthropic/" prefix, dots as dashes, lower case."""
    return model.split("/")[-1].lower().replace(".", "-").replace("_", "-")


# -- Claude -------------------------------------------------------------------------

ADAPTIVE = ("opus-4-6", "opus-4-7", "opus-4-8", "opus-5", "opus-5-5", "sonnet-4-6", "sonnet-5",
            "sonnet-5-5", "haiku-5-5", "fable-5", "fable-5-1", "fable-5-2", "mythos-5",
            "mythos-5-1", "mythos-5-2")
# Thinking by a token budget or none; Opus 4.5 takes three levels of effort, the rest none.
OLDER = ("haiku-4-5", "opus-4-5", "sonnet-4-5", "opus-4-1", "opus-4", "opus-4-0", "sonnet-4",
         "sonnet-4-0", "mythos-preview")
_OLD_NAMING = re.compile(r"claude-(\d|instant)")         # Claude 3 and before


def _claude_is(model: str, *names: str) -> bool:
    b = bare(model)
    return any(re.fullmatch(rf"claude-{re.escape(n)}(-\d{{8}})?", b) for n in names)


def _newer_than_tables(model: str) -> bool:
    b = bare(model)
    return (b.startswith("claude-") and not _OLD_NAMING.match(b)
            and not _claude_is(model, *ADAPTIVE, *OLDER))


def claude_adaptive(model: str) -> bool:
    """Whether a Claude model takes adaptive thinking (an older one thinks by a budget,
    or not at all: it is sent none)."""
    return _claude_is(model, *ADAPTIVE) or _newer_than_tables(model)


def claude_efforts(model: str) -> tuple[str, ...]:
    if _claude_is(model, "opus-4-5"):
        return ("low", "medium", "high")
    if _claude_is(model, "opus-4-6", "sonnet-4-6"):
        return ("low", "medium", "high", "max")
    if claude_adaptive(model):
        return ALL_FIVE
    return ()                           # Haiku 4.5, Sonnet 4.5: an effort is refused


# -- through NanoGPT or OpenRouter -----------------------------------------------------

GATEWAY_EFFORTS = {
    "claude-opus-5-5": ALL_FIVE, "claude-fable-5-2": ALL_FIVE, "claude-haiku-5-5": ALL_FIVE,
    "claude-sonnet-5-5": ("low", "medium", "high"),
    "gpt-6-2-astra": ALL_FIVE,
    "gemini-3-1-pro-preview": ("low", "medium", "high"),
    "deepseek-v4-pro-0813": ("none", "low", "high", "max"),
    "glm-5-3": ("low", "high", "max"),
}


def gateway_efforts(model: str) -> tuple[str, ...]:
    return GATEWAY_EFFORTS.get(bare(model), ())


def nearest(want: str, levels: tuple[str, ...]) -> str | None:
    """The level to send for `want` to a model that takes `levels`: itself, else the
    nearest it takes, the higher of two as near (more was asked for, not less). Never
    "none", which turns reasoning off. None when it takes no effort at all."""
    choices = [e for e in levels if e in EFFORTS and e != "none"]
    if not choices or want not in EFFORTS:
        return None
    if want in choices:
        return want
    i = EFFORTS.index(want)
    return min(choices, key=lambda e: (abs(EFFORTS.index(e) - i), -EFFORTS.index(e)))


# -- who made it ------------------------------------------------------------------------

# How gateways and model names say the maker, as one name each.
_MAKER_NAMES = {
    "anthropic": "anthropic", "claude": "anthropic",
    "openai": "openai", "gpt": "openai", "o1": "openai", "o3": "openai", "o4": "openai",
    "whisper": "openai", "chatgpt": "openai",
    "google": "google", "gemini": "google", "gemma": "google",
    "z-ai": "z-ai", "zai": "z-ai", "zhipu": "z-ai", "glm": "z-ai",
    "deepseek": "deepseek",
    "qwen": "qwen", "alibaba": "qwen", "qwq": "qwen",
    "moonshotai": "moonshotai", "moonshot": "moonshotai", "kimi": "moonshotai",
    "x-ai": "x-ai", "xai": "x-ai", "grok": "x-ai",
    "meta-llama": "meta", "meta": "meta", "llama": "meta",
    "mistralai": "mistral", "mistral": "mistral", "magistral": "mistral",
    "minimax": "minimax", "nvidia": "nvidia", "cohere": "cohere", "amazon": "amazon",
    "microsoft": "microsoft", "phi": "microsoft",
}


def maker(provider: str, model: str) -> str:
    """Who made a model, whichever gateway serves it: anthropic:claude-opus-5-5 and
    nanogpt:anthropic/claude-opus-5.5 are both "anthropic"."""
    if provider == "anthropic":
        return "anthropic"
    parts = [p.lower() for p in model.split("/")]
    for org in parts[:-1]:
        if org in _MAKER_NAMES:
            return _MAKER_NAMES[org]
    name = parts[-1]
    for word in re.split(r"[-_.: ]", name):
        if word in _MAKER_NAMES:
            return _MAKER_NAMES[word]
    first = re.match(r"[a-z]+", name)
    if first and first.group(0) in _MAKER_NAMES:
        return _MAKER_NAMES[first.group(0)]
    return parts[0] if len(parts) > 1 else (first.group(0) if first else name)


# -- the same model elsewhere -----------------------------------------------------------

# The shipped defaults, as other gateways name them: used when the default's own provider
# has no key and one of these has. NanoGPT's ids are from its model list of 2026-12-05;
# OpenRouter's follow its naming and weren't checked against its list.
SAME_MODEL = {
    "anthropic:claude-opus-5-5": ("nanogpt:anthropic/claude-opus-5.5",
                                  "openrouter:anthropic/claude-opus-5.5"),
    "anthropic:claude-sonnet-5-5": ("nanogpt:anthropic/claude-sonnet-5.5",
                                    "openrouter:anthropic/claude-sonnet-5.5"),
    "nanogpt:google/gemini-3.1-pro-preview": ("openrouter:google/gemini-3.1-pro-preview",),
}
