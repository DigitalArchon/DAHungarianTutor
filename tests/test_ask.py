# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask a question about a card (ask.py, gui/ask_window.py): a short chat with the AI,
which is told the card, what was typed and what was shown. Nothing is kept."""
import threading

import pytest
from PySide6.QtCore import Qt

from dateacher import ask, lessons
from dateacher.ai.client import AIError
from dateacher.gui.ask_window import AskWindow


def _lesson():
    return lessons.Lesson(item_id=1, vocab_id=1, mode="en_hu", prompt="dog",
                          instruction="Type it in Hungarian", tag="EN → HU · noun",
                          accepted=["kutya", "eb"], english_answer=False, hu="kutya",
                          en="dog", explanation="kutya = dog", more=["Forms: kutyák"])


def test_the_ai_is_told_the_card_what_was_typed_and_what_was_shown():
    context = ask.context_for(_lesson(), "macska", "wrong", "How it's built: a noun.")
    assert "It asked: Type it in Hungarian: dog" in context
    assert "The answer: kutya" in context and "Also accepted: eb" in context
    assert "The learner typed: macska (marked wrong)" in context
    assert "kutya = dog" in context and "How it's built: a noun." in context
    chat = ask.Chat(context, [("learner", "Why not macska?"), ("teacher", "That's cat.")])
    text = ask.prompt(chat)
    assert "Learner: Why not macska?\nTeacher: That's cat." in text
    assert text.endswith("Answer the learner's last message.")


@pytest.fixture
def window(qtbot, monkeypatch):
    replies = []

    def answer(model, chat, timeout=ask.TIMEOUT):
        replies.append((model, list(chat.messages)))
        return f"Reply {len(replies)}.", model

    monkeypatch.setattr(ask, "ask", answer)
    w = AskWindow("dog (kutya)", ask.Chat("the card"), lambda: "anthropic:m")
    qtbot.addWidget(w)
    w.show()
    return w, replies


def test_a_short_chat(window, qtbot):
    w, replies = window
    assert "dog (kutya)" in w.about.text()
    w.input.setText("Why kutya?")
    qtbot.keyClick(w.input, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "Reply 1." in w.talk.toPlainText(), timeout=3000)
    w.input.setText("And eb?")
    w.send()
    qtbot.waitUntil(lambda: "Reply 2." in w.talk.toPlainText(), timeout=3000)
    assert replies[1] == ("anthropic:m", [("learner", "Why kutya?"), ("teacher", "Reply 1."),
                                          ("learner", "And eb?")])
    text = w.talk.toPlainText()
    assert "You: Why kutya?" in text and "Teacher: Reply 2." in text


def test_a_question_can_have_hungarian_letters(window, qtbot):
    w, _ = window
    qtbot.keyClicks(w.input, "Why kuty")
    qtbot.mouseClick(w.letters.buttons[0], Qt.MouseButton.LeftButton)
    qtbot.keyClicks(w.input, "k?")
    assert w.input.text() == "Why kutyák?"


def test_a_failed_question_goes_back_in_the_box(window, qtbot, monkeypatch):
    w, _ = window

    def broken(model, chat, timeout=ask.TIMEOUT):
        raise AIError("no API key for Anthropic (Settings › AI)")

    monkeypatch.setattr(ask, "ask", broken)
    w.input.setText("Why?")
    w.send()
    qtbot.waitUntil(lambda: "No answer" in w.status.text(), timeout=3000)
    assert w.input.text() == "Why?" and w.chat.messages == [] and w.send_button.isEnabled()


def test_without_a_model_it_says_so(qtbot):
    w = AskWindow("dog", ask.Chat("c"), lambda: "", "Questions need an AI key: Settings › AI.")
    qtbot.addWidget(w)
    assert not w.input.isEnabled() and "Settings › AI" in w.status.text()
    assert not w.letters.isEnabled()


def test_an_answer_after_closing_is_dropped_and_the_chat_is_brief(window, qtbot, monkeypatch):
    w, _ = window
    release = threading.Event()
    monkeypatch.setattr(ask, "ask", lambda *a, **k: (release.wait(5), ("late", "m"))[1])
    w.input.setText("Slow?")
    w.send()
    w.close()
    release.set()
    qtbot.wait(100)
    assert "late" not in w.talk.toPlainText()
    w.chat.messages = [("learner", "x")] * ask.MAX_MESSAGES
    w.busy = False
    w.input.setText("More?")
    w.send()
    assert "as long as a chat" in w.status.text()
