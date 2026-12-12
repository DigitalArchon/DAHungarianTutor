# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A scripted café exchange, with no AI: the
barista asks Segíthetek?, the learner asks for a coffee, the barista asks Egyet vagy
kettőt?, and either number is an order. Slips the barista would still understand are
corrected; Még egyszer, Lassabban and Nem értem work anywhere."""
import pytest

from dateacher import conversation, scripted
from dateacher.gui.course_window import BLOCK


@pytest.fixture
def cafe():
    script = next(s for s in scripted.load() if s.key == "cafe_order")
    c = conversation.Conversation(script.scenario())
    run = scripted.Run(script)
    return run, c


def said(run, c, text):
    lines, slower = run.answer(c, "typed", text)
    return [(ln.who, ln.text) for ln in lines], slower


def test_the_shipped_scenes_hang_together():
    scripts = scripted.load()
    assert scripts and all(scripted.problems(s) == [] for s in scripts)


def test_ordering_two_coffees(cafe):
    run, c = cafe
    first = run.start(c)
    assert [(ln.who, ln.text) for ln in first] == [("character", "Jó napot! Segíthetek?")]
    assert "segít = help" in first[0].en
    assert [s["hu"] for s in c.suggestions] == ["Kávét kérek."]       # the hidden ones count
    lines, _ = said(run, c, "Kávét kérek.")
    assert lines[-1] == ("character", "Egyet vagy kettőt?")
    assert [s["hu"] for s in c.suggestions] == ["Egyet, köszönöm.", "Kettőt, köszönöm."]
    lines, _ = said(run, c, "kettőt")
    assert lines[-1] == ("character", "Tessék, két kávé.")
    assert c.outcome == "You ordered two coffees in Hungarian."
    said(run, c, "Köszönöm szépen!")
    lines, _ = said(run, c, "Viszontlátásra!")
    assert lines == [("learner", "Viszontlátásra!")] and c.over and not c.corrections
    assert {"Egyet vagy kettőt?", "két", "Segíthetek?"} == set(c.new_words)


def test_asking_for_one_straight_away_skips_the_question(cafe):
    run, c = cafe
    run.start(c)
    lines, _ = said(run, c, "Jó napot! Egy kávét kérek.")
    assert lines[-1] == ("character", "Tessék, egy kávé.")
    assert c.outcome == "You ordered a coffee in Hungarian."


def test_a_slip_is_understood_and_corrected(cafe):
    run, c = cafe
    run.start(c)
    said(run, c, "Kavet kerek")                                    # accents
    lines, _ = said(run, c, "Kettő, köszönöm.")                    # no -t
    assert lines[-1] == ("character", "Tessék, két kávé.")
    assert [f["better"] for f in c.corrections] == ["Kávét kérek.", "Kettőt, köszönöm."]
    assert "két kávé" in c.corrections[1]["why"]
    assert lines[1][0] == "teacher"                                # shown as it happens


def test_corrections_can_wait_for_the_end(cafe):
    run, c = cafe
    c.live_corrections = False
    run.start(c)
    lines, _ = said(run, c, "Kave kerek")
    assert [who for who, _ in lines] == ["learner", "character"] and c.corrections


def test_once_more_slower_and_i_dont_understand(cafe):
    run, c = cafe
    run.start(c)
    said(run, c, "Kávét kérek.")
    lines, slower = said(run, c, "Még egyszer, kérem.")
    assert lines[-1] == ("character", "Egyet vagy kettőt?") and not slower
    lines, slower = said(run, c, "lassabban kerem")
    assert lines[-1] == ("character", "Egyet vagy kettőt?") and slower
    lines, _ = said(run, c, "Nem értem.")
    assert lines[1][0] == "teacher" and "One or two?" in lines[1][1]
    assert lines[-1] == ("character", "Egyet vagy kettőt?")


def test_what_doesnt_fit_gets_the_options(cafe):
    run, c = cafe
    run.start(c)
    lines, _ = said(run, c, "Hol van a mosdó?")
    assert lines[-1][0] == "teacher" and "You could say: Kávét kérek." in lines[-1][1]
    assert "Can I help?" in lines[-1][1] and ".." not in lines[-1][1]
    help_lines, _ = run.answer(c, "help", "")
    assert help_lines[-1].text.startswith("They said: Jó napot! Segíthetek?")


def test_the_window_plays_it_without_any_ai(conn, qtbot):
    from dateacher import config
    from dateacher.gui.conversation_window import ConversationWindow
    cfg = config.Config()
    cfg.ai.conversation = ""                       # no model for the AI's scenes
    w = ConversationWindow(conn, lambda: cfg, lambda: None)
    qtbot.addWidget(w)
    w.show()
    assert "no AI needed" in w.scenarios.item(0).data(BLOCK)
    assert w.start_button.isEnabled()                       # the script is chosen
    w.scenarios.setCurrentRow(1)                            # an AI scene: needs a model
    assert not w.start_button.isEnabled() and w.needs_key.isVisible()
    w.scenarios.setCurrentRow(0)
    assert w.start_button.isEnabled() and not w.needs_key.isVisible()
    w.start()
    assert w.pages.currentIndex() == 1 and w.lines.count() == 1
    assert "Barista" in w.lines.item(0).data(BLOCK)
    assert "Nem értem" in w.status_label.text() and "Piper" in w.status_label.text()
    assert not w.ask_button.isVisible()
    for text in ("Kávét kérek.", "Egyet, köszönöm.", "Köszönöm.", "Szia!"):
        w.input.setText(text)
        w._typed()
    assert w.end_button.text() == "See how it went"
    w.end()
    summary = w.summary_text.text()
    assert "You ordered a coffee in Hungarian." in summary
    assert "different number" in summary and "corrected 1" in summary
    assert w.words.count() >= 2
    # Typed from start to end with no voice: the sound system was never asked.
    assert w._player is None and w.recorder._player is None
    w.release()


# What the lessons teach works where a learner would say it.
@pytest.mark.parametrize("order, then", [
    ("Szeretnék egy kávét.", "Tessék, egy kávé."),
    ("Szeretnék egy kávét, kérem.", "Tessék, egy kávé."),
    ("Csak egy kávét kérek.", "Tessék, egy kávé."),
    ("Egy kávét kérek.", "Tessék, egy kávé."),              # first step 3
    ("Egy kávét kérek szépen.", "Tessék, egy kávé."),       # the number said: one
    ("Jó napot kívánok! Szeretnék egy kávét.", "Tessék, egy kávé."),
    ("Kérek egy kávét.", "Tessék, egy kávé."),
    ("Szeretnék két kávét.", "Tessék, két kávé."),
    ("Szia! Két kávét kérek.", "Tessék, két kávé."),
    ("Kávét kérek szépen.", "Egyet vagy kettőt?"),           # no number: asked
    ("Szeretnék kávét.", "Egyet vagy kettőt?"),
])
def test_every_taught_way_of_ordering_works(cafe, order, then):
    run, c = cafe
    run.start(c)
    lines, _ = said(run, c, order)
    assert lines[-1] == ("character", then) and not c.corrections


def test_a_numbered_order_also_answers_how_many(cafe):
    run, _ = cafe
    for reply in run.step.replies:
        if reply.next in ("here_one", "here_two"):
            for order in (reply.hu, *reply.also):
                c = conversation.Conversation(run.script.scenario())
                scene = scripted.Run(run.script)
                scene.start(c)
                said(scene, c, "Kávét kérek.")
                said(scene, c, order)
                assert scene.step.key == reply.next and not c.corrections, order


def test_what_doesnt_fit_says_how_to_go_on_not_that_it_is_wrong(cafe):
    run, c = cafe
    run.start(c)
    lines, _ = said(run, c, "Hol van a mosdó?")
    who, text = lines[-1]
    assert who == "teacher" and text.startswith("To go on, try one of these replies.")
    assert "Kávét kérek." in text and "doesn't fit" not in text
