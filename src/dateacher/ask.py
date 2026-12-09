# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask a question about a card: a short chat with the AI, which knows the card (what it
asked, the answers, what the learner typed and what they were shown). Nothing of it is
kept: it's a one-off helper for when the answer and the explanation don't help.

No Qt here; ask() is called on a worker thread (gui/ask_window.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import explain
from .ai.client import complete_json
from .ai.plain import PLAIN
from .lessons import Lesson

TIMEOUT = 45.0
MAX_MESSAGES = 20          # a brief chat: the learner's and the teacher's, together

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["reply"],
          "properties": {"reply": {"type": "string"}}}

SYSTEM = """You are a patient Hungarian teacher. An English-speaking learner is \
confused about one card from their lessons, described below, and asks you about it. \
Answer their question directly and briefly: a few short sentences, in English, with \
Hungarian where it helps (give the English of any Hungarian you use). If the question is \
unclear, answer what they most likely mean. Be accurate: say so when you're not sure, \
rather than guess. Keep to Hungarian and this card; for anything else, say in a \
sentence that you're here to help with the lesson. Plain text, no Markdown. """ + PLAIN


@dataclass
class Chat:
    context: str
    messages: list[tuple[str, str]] = field(default_factory=list)   # (learner|teacher, text)

    def full(self) -> bool:
        return len(self.messages) >= MAX_MESSAGES


def context_for(lesson: Lesson, typed: str = "", result: str = "", shown: str = "") -> str:
    """The card, as the AI is told it: explain's description, what the learner typed and
    how it was marked, and the fuller explanation if one is on screen."""
    lines = [explain.prompt_for(lesson)]
    if typed:
        lines.append(f"The learner typed: {typed}" + (f" (marked {result})" if result else ""))
    elif result:
        lines.append(f"The learner's answer was marked: {result}")
    if shown:
        lines.append("The fuller explanation they were shown: " + shown[:1500])
    return "\n".join(lines)


def prompt(chat: Chat) -> str:
    talk = "\n".join(f"{'Learner' if who == 'learner' else 'Teacher'}: {text}"
                     for who, text in chat.messages)
    return (f"The card:\n{chat.context}\n\nThe conversation so far:\n{talk}\n\n"
            "Answer the learner's last message.")


def ask(model: str, chat: Chat, timeout: float = TIMEOUT) -> tuple[str, str]:
    """(the teacher's reply, the model that wrote it). Raises AIError. Worker thread
    only. The learner asked for it, so a locked keyring may ask for its password."""
    reply = complete_json(model, SYSTEM, prompt(chat), SCHEMA, effort="low", timeout=timeout,
                          unlock=True)
    return reply.data["reply"].strip(), reply.model


__all__ = ["Chat", "context_for", "prompt", "ask", "TIMEOUT", "MAX_MESSAGES"]
