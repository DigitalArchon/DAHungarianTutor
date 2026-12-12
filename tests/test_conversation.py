# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conversation practice: the turns, the transcriber, the phone line, the window."""
import array
import io
import json
import math
import wave

import pytest
from PySide6.QtCore import Qt

from dateacher import config, conversation
from dateacher.ai import transcribe as tr
from dateacher.ai.client import AIError
from test_grammar import seed


def reply(**over):
    data = {"correction": {"said": "", "better": "", "why": ""}, "teacher": "",
            "reply_hu": "Jó estét! Hány főre?", "reply_en": "Good evening! For how many?",
            "suggestions": [{"hu": "Két főre.", "en": "For two."},
                            {"hu": "Egy főre.", "en": "For one."}],
            "new_words": [{"hu": "fő", "en": "person (when counting)"}], "scene_over": False}
    data.update(over)
    return data


# -- turns -------------------------------------------------------------------------

def test_the_prompt_carries_the_scene_the_level_and_what_was_said(conn, tmp_path):
    seed(conn, tmp_path)
    level = conversation.learner_level(conn)
    assert "orvos" in level.words and level.grammar_todo
    c = conversation.Conversation(conversation.SCENARIOS[0])
    system = conversation.system_prompt(c, level)
    assert "the waiter" in system and "orvos" in system and "formally (ön" in system
    assert "Fill `correction` whenever" in system
    quiet = conversation.Conversation(conversation.SCENARIOS[0], live_corrections=False)
    assert "collected for the end" in conversation.system_prompt(quiet, level)
    conversation.apply(c, "start", "", reply())
    user = conversation.user_prompt(c, "spoke", "Ket fore")
    assert '"character": "Jó estét! Hány főre?"' in user and '"Ket fore"' in user
    assert "machine-transcribed" in user


def test_a_turn_adds_the_learners_line_the_correction_and_the_reply():
    c = conversation.Conversation(conversation.SCENARIOS[0])
    assert [ln.who for ln in conversation.apply(c, "start", "", reply())] == ["character"]
    added = conversation.apply(c, "spoke", "Két fő", reply(
        correction={"said": "Két fő", "better": "Két főre.", "why": "-re: for how many"},
        reply_hu="Erre tessék.", reply_en="This way, please.", scene_over=False))
    assert [ln.who for ln in added] == ["learner", "teacher", "character"]
    assert added[1].correction["better"] == "Két főre." and c.corrections
    assert c.new_words == {"fő": "person (when counting)"}
    # A question in English: the teacher answers, the character waits.
    added = conversation.apply(c, "asked", "How do I say menu?", reply(
        teacher="Menu is étlap: Kérem az étlapot.", reply_hu="", reply_en=""))
    assert [ln.who for ln in added] == ["learner", "teacher"]
    assert c.last_character_line().text == "Erre tessék."
    conversation.apply(c, "typed", "Köszönöm, viszontlátásra!", reply(scene_over=True))
    assert c.over
    assert "Köszönöm" in c.heard_so_far() and "How do I say" not in c.heard_so_far()


def test_a_long_conversation_sends_only_its_latest_lines():
    c = conversation.Conversation(conversation.SCENARIOS[0])
    for turn in range(60):
        conversation.apply(c, "typed", f"Mondat {turn}.", reply(reply_hu=f"Válasz {turn}."))
    user = conversation.user_prompt(c, "typed", "Köszönöm.")
    assert user.count('"learner"') + user.count('"character"') == conversation.HISTORY_LINES
    assert "Válasz 59." in user and "Válasz 0." not in user and "earlier lines left out" in user


def test_corrections_kept_for_the_end_are_not_shown_on_the_way():
    c = conversation.Conversation(conversation.SCENARIOS[0], live_corrections=False)
    added = conversation.apply(c, "spoke", "Két fő", reply(
        correction={"said": "Két fő", "better": "Két főre.", "why": "-re"}))
    assert [ln.who for ln in added] == ["learner", "character"] and len(c.corrections) == 1


def test_a_described_situation_and_its_phone():
    s = conversation.custom_scenario("Calling a plumber about a leaking tap")
    assert s.key == "custom" and s.phone and s.register == "either"


def test_the_answer_schema_is_one_the_api_accepts():
    from test_explain import closed_objects
    assert closed_objects(conversation.SCHEMA)


# -- the transcriber ---------------------------------------------------------------

class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_speech_goes_to_the_transcriber_as_a_wav_upload(monkeypatch):
    sent = {}

    def open_(request, timeout):
        sent.update(url=request.full_url, body=request.data, timeout=timeout,
                    auth=request.headers.get("Authorization"),
                    kind=request.headers.get("Content-type"))
        return Response(json.dumps({"text": " Két főre. "}).encode())

    monkeypatch.setattr(tr.netpolicy._opener, "open", open_)
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "k")
    text = tr.transcribe("nanogpt:Whisper-Large-V3", b"RIFFwav", language="hu",
                         prompt="Jó estét!")
    assert text == "Két főre."
    assert sent["url"] == "https://nano-gpt.com/api/v1/audio/transcriptions"
    assert sent["auth"] == "Bearer k" and sent["kind"].startswith("multipart/form-data")
    body = sent["body"]
    assert b'name="model"\r\n\r\nWhisper-Large-V3' in body and b'name="language"\r\n\r\nhu' in body
    assert b'filename="speech.wav"' in body and b"RIFFwav" in body
    assert "Jó estét!".encode() in body


def test_the_transcriber_refuses_what_it_cant_do(monkeypatch):
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "")         # and the keyring has none
    with pytest.raises(AIError, match="no API key"):
        tr.transcribe("nanogpt:Whisper-Large-V3", b"x")
    with pytest.raises(AIError, match="doesn't transcribe"):
        tr.transcribe("anthropic:claude-sonnet-5-5", b"x")


# -- the phone line ----------------------------------------------------------------

def tone_power(path, freq):
    with wave.open(str(path)) as w:
        rate = w.getframerate()
        s = array.array("h")
        s.frombytes(w.readframes(w.getnframes()))
    re_ = sum(x * math.cos(2 * math.pi * freq * i / rate) for i, x in enumerate(s))
    im = sum(x * math.sin(2 * math.pi * freq * i / rate) for i, x in enumerate(s))
    return math.hypot(re_, im) / len(s)


def test_the_phone_line_keeps_the_voice_band(tmp_path):
    rate = 22050
    n = rate // 2
    samples = array.array("h", (int(8000 * math.sin(2 * math.pi * 100 * i / rate)
                                     + 8000 * math.sin(2 * math.pi * 1000 * i / rate))
                                 for i in range(n)))
    path = tmp_path / "line.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    before = tone_power(path, 100) / tone_power(path, 1000)
    conversation.phone_line(path)
    after = tone_power(path, 100) / tone_power(path, 1000)
    assert before > 0.9 and after < 0.15                  # the 100 Hz hum is mostly gone
    with wave.open(str(path)) as w:
        assert w.getnframes() == n and w.getframerate() == rate


def test_the_character_speaks_with_a_voice_of_their_own(tmp_path, fake_piper):
    from dateacher.tts.cache import Engine
    engine = Engine("piper", ["hu_HU-anna-medium", "hu_HU-imre-medium"])
    assert conversation.pick_voice(engine, "male") == "hu_HU-imre-medium"
    assert conversation.pick_voice(engine, "female") == "hu_HU-anna-medium"
    assert conversation.pick_voice(Engine("piper", []), "male") == ""
    out = conversation.speak("Jó estét!", engine, "hu_HU-anna-medium", tmp_path / "a.wav")
    assert out.read_bytes()[:4] == b"RIFF"


# -- the window --------------------------------------------------------------------

@pytest.fixture
def window(conn, tmp_path, qtbot, monkeypatch):
    from dateacher.gui import theme
    from dateacher.gui.conversation_window import SCRIPTS, ConversationWindow
    seed(conn, tmp_path)
    turns, replies = [], []

    def take_turn(model, c, level, kind, text="", timeout=60.0):
        turns.append((model, kind, text))
        return replies.pop(0) if replies else reply()

    monkeypatch.setattr(conversation, "take_turn", take_turn)
    cfg = config.Config()
    w = ConversationWindow(conn, lambda: cfg, lambda: None)      # no speech in tests
    w.scenarios.setCurrentRow(len(SCRIPTS))                       # the first the AI plays
    w.setStyleSheet(theme.stylesheet())
    qtbot.addWidget(w)
    w.show()
    w.turns, w.replies, w.cfg = turns, replies, cfg
    yield w
    w.release()            # as quitting does: the speech folder goes


def test_a_conversation_from_start_to_summary(window, qtbot, conn):
    w = window
    w.start()
    qtbot.waitUntil(lambda: w.lines.count() == 1, timeout=3000)
    assert w.pages.currentIndex() == 1 and w.turns[0] == ("anthropic:claude-sonnet-5-5",
                                                           "start", "")
    assert "Waiter" in w.lines.item(0).data(conversation_block())
    assert "Good evening" not in w.lines.item(0).data(conversation_block())
    w.english.setChecked(True)                    # translations on
    assert "Good evening" in w.lines.item(0).data(conversation_block())
    assert w.suggestion_buttons[0].text() == "Két főre." and w.suggest_bar.isVisible()
    w.suggestion_buttons[0].click()
    assert w.input.text() == "Két főre."
    w.replies.append(reply(
        correction={"said": "Ket fore", "better": "Két főre.", "why": "accents: fő"},
        reply_hu="Erre tessék.", reply_en="This way, please.", scene_over=True))
    w.input.setText("Ket fore")
    w._typed()
    qtbot.waitUntil(lambda: w.lines.count() == 4, timeout=3000)
    assert w.turns[1][1:] == ("typed", "Ket fore") and w.input.text() == ""
    assert "icon-pencil-" in w.lines.item(2).data(conversation_block())   # the correction
    assert w.end_button.text() == "See how it went"
    w.end()
    assert w.pages.currentIndex() == 2 and "corrected 1" in w.summary_text.text()
    assert w.words.count() == 1 and w.words.item(0).text().startswith("fő")
    w.add_words_button.click()
    row = conn.execute("SELECT en, choice FROM vocab WHERE key='fő'").fetchone()
    assert row["en"] == "person (when counting)" and "conversation" in row["choice"]
    assert conn.execute("SELECT count(*) FROM items WHERE kind='vocab' AND ref_id=(SELECT "
                        "id FROM vocab WHERE key='fő')").fetchone()[0] == 2
    assert not w.add_words_button.isEnabled()


def test_typing_after_start_answers_the_character(window, qtbot):
    """Start clicked, the opening comes, and what's typed next is the reply: the cursor
    is in the box. It was left on the hidden chooser (Windows), so the reply went
    nowhere and Enter started the scene again."""
    w = window
    w.activateWindow()
    qtbot.mouseClick(w.start_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.lines.count() == 1 and not w.busy, timeout=3000)
    assert w.focusWidget() is w.input
    qtbot.keyClicks(w.focusWidget(), "Ket fore.")
    qtbot.keyClick(w.focusWidget(), Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: w.lines.count() == 3 and not w.busy, timeout=3000)
    assert [t[1:] for t in w.turns] == [("start", ""), ("typed", "Ket fore.")]
    assert w.focusWidget() is w.input                  # ready for the next line


def conversation_block():
    from dateacher.gui.course_window import BLOCK
    return BLOCK


def test_a_failed_turn_keeps_what_was_typed_and_cancel_drops_a_late_reply(window, qtbot,
                                                                          monkeypatch):
    w = window
    w.start()
    qtbot.waitUntil(lambda: w.lines.count() == 1, timeout=3000)

    def failing(*a, **k):
        raise AIError("no API key for Anthropic (Claude) (Settings › AI)")

    monkeypatch.setattr(conversation, "take_turn", failing)
    w.input.setText("Két főre.")
    w._typed()
    qtbot.waitUntil(lambda: "No reply" in w.status_label.text(), timeout=3000)
    assert w.input.text() == "Két főre." and "Settings › AI" in w.status_label.text()
    # A reply that comes after Cancel is dropped.
    w._set_busy("thinking")
    serial = w.serial
    w.cancel()
    w._replied(serial, ("typed", "x", reply(reply_hu="Késő.")))
    assert w.lines.count() == 1 and not w.busy


def test_speaking_goes_through_the_transcriber(window, qtbot, monkeypatch, fake_mic):
    from dateacher.gui import conversation_window as cw
    from dateacher.gui import icons
    w = window
    w.start()
    qtbot.waitUntil(lambda: w.lines.count() == 1, timeout=3000)
    heard = []

    def fake_transcribe(model, wav, language="", prompt="", timeout=30.0):
        heard.append((model, language, wav[:4], prompt))
        return "Két főre."

    monkeypatch.setattr(cw, "transcribe", fake_transcribe)
    w._update_mics()
    assert w.speak_button.isEnabled()
    w._toggle_mic("spoke")
    assert w.recorder.recording() and w.speak_button.text() == "Done"
    assert icons.shown(w.speak_button) == "stop" and icons.shown(w.ask_button) == "mic"
    w.recorder._incoming += array.array("h", [9000, -9000] * 8000).tobytes()
    w._toggle_mic("spoke")                           # stop: transcribe, then the turn
    qtbot.waitUntil(lambda: w.lines.count() == 3, timeout=3000)
    assert heard[0][:3] == ("nanogpt:Whisper-Large-V3", "hu", b"RIFF")
    assert "Jó estét" in heard[0][3]                 # what was said helps the transcriber
    assert w.turns[-1][1:] == ("spoke", "Két főre.")
    assert w.mine_button.isVisible()                 # hear yourself again


def test_slower_is_spoken_slower_by_piper_and_played_slower_otherwise(window, monkeypatch,
                                                                     tmp_path):
    from dateacher.tts.cache import Engine
    w = window
    played = []
    monkeypatch.setattr(w, "_play", lambda path, rate=1.0: played.append((path, rate)))
    w.conv = conversation.Conversation(conversation.SCENARIOS[0])
    conversation.apply(w.conv, "start", "", reply())
    line = w.conv.last_character_line()
    w.speech_dir = tmp_path
    line.audio = str(w.speech_dir / "0.wav")
    w.voice = "hu-HU-Bence:MAI-Voice-2.1-Flash"
    w.engine = lambda: Engine("nanogpt", [w.voice])
    w._replay(slower=True)
    assert played == [(line.audio, 0.75)]           # the same recording, played slower
    w.engine = lambda: Engine("piper", ["hu_HU-imre-medium"])
    (w.speech_dir / "0-slow.wav").write_bytes(b"RIFF")
    w._replay(slower=True)
    assert played[-1] == (str(w.speech_dir / "0-slow.wav"), 1.0)   # Piper's slower one


def test_every_conversation_button_has_a_key(window, qtbot):
    from PySide6.QtCore import Qt
    w = window
    w.start()
    qtbot.waitUntil(lambda: w.lines.count() == 1, timeout=3000)
    keys = {b: b.shortcut().toString() for b in (w.help_button, w.repeat_button,
                                                 w.slower_button, w.mine_button,
                                                 *w.suggestion_buttons)}
    assert list(keys.values()) == ["F1", "Ctrl+Space", "Ctrl+Shift+Space", "Ctrl+M",
                                   "Ctrl+1", "Ctrl+2", "Ctrl+3"]
    assert "Ctrl+1" in w.suggestion_buttons[0].toolTip()
    alt = Qt.KeyboardModifier.AltModifier
    qtbot.keyClick(w.input, Qt.Key.Key_U, alt)
    qtbot.keyClick(w.input, Qt.Key.Key_U, alt)          # again: the next form
    assert w.input.text() == "ü"


def test_the_turn_marks_new_words_the_dictionary_rejects(monkeypatch):
    from dateacher.ai.client import Reply
    from dateacher.grammar import morph
    if morph.checker() is None:
        pytest.skip("no Hunspell (run tools/fetch_hunspell.py)")
    monkeypatch.setattr(conversation, "complete_json", lambda *a, **k: Reply(reply(
        new_words=[{"hu": "étlapp", "en": "menu"}, {"hu": "étlap", "en": "menu"}]), "m", 0.1))
    data = conversation.take_turn("m", conversation.Conversation(conversation.SCENARIOS[0]),
                                  conversation.Level([], [], []), "start")
    assert [w["misspelt"] for w in data["new_words"]] == [True, False]


def test_a_misspelt_new_word_is_offered_unticked(window):
    from PySide6.QtCore import Qt
    window.conv = conversation.Conversation(conversation.SCENARIOS[0])
    conversation.apply(window.conv, "start", "", reply(new_words=[
        {"hu": "étlapp", "en": "menu", "misspelt": True},
        {"hu": "étlap", "en": "menu", "misspelt": False}], scene_over=True))
    window.end()
    ticked = {window.words.item(i).data(Qt.ItemDataRole.UserRole)[0]:
              window.words.item(i).checkState() == Qt.CheckState.Checked
              for i in range(window.words.count())}
    assert ticked == {"étlap": True, "étlapp": False}
    assert "check the spelling" in window.words.item(1).text()
