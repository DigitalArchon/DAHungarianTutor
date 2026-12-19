# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › AI: what each role needs, the key rows (Remove, Test), what costs money,
and voices that can't speak without a key. The keyring is a stand-in throughout."""
import threading

import pytest

from dateacher import config
from dateacher.ai import keys
from dateacher.gui import settings_dialog
from dateacher.gui.settings_dialog import SettingsDialog


@pytest.fixture
def keyring_says(monkeypatch):
    """What the stand-in keyring holds, and the keys Settings stores or removes."""
    states = {"anthropic": keys.NONE, "nanogpt": keys.NONE, "openrouter": keys.NONE,
              "azure": keys.NONE}
    stored = []
    monkeypatch.setattr(keys, "state", lambda name: states[name])
    monkeypatch.setattr(keys, "set", lambda name, key, limit=3.0: stored.append((name, key)))
    return states, stored


def opened(qtbot):
    d = SettingsDialog(config.Config())
    qtbot.addWidget(d)
    qtbot.waitUntil(lambda: all(r.found for r in d.key_rows.values()), timeout=3000)
    return d


def test_the_panel_says_what_each_role_needs_with_the_keys_there_are(qtbot, keyring_says):
    states, _stored = keyring_says
    states["nanogpt"] = keys.STORED
    d = opened(qtbot)
    panel = d.roles_panel.text()
    assert "claude-opus-5.5 through NanoGPT" in panel and "needs a" not in panel
    d.key_rows["nanogpt"].remove_button.setChecked(True)     # as it would be once saved
    assert "Grammar needs a key" in d.roles_panel.text()
    d.key_rows["nanogpt"].remove_button.setChecked(False)
    d.key_rows["anthropic"].field.setText("sk-a")
    d.key_rows["nanogpt"].remove_button.setChecked(True)
    assert "aren't cross-checked" in d.roles_panel.text()
    assert "NanoGPT or OpenRouter key" in d.roles_panel.text()


def test_a_key_is_removed_with_its_button_and_an_empty_field_keeps_it(qtbot, keyring_says):
    states, stored = keyring_says
    states["anthropic"] = states["openrouter"] = keys.STORED
    d = opened(qtbot)
    assert d.key_rows["anthropic"].remove_button.isEnabled()
    assert not d.key_rows["nanogpt"].remove_button.isEnabled()
    d.key_rows["anthropic"].remove_button.setChecked(True)
    assert "will be removed" in d.key_rows["anthropic"].state.text()
    d.key_rows["nanogpt"].field.setText("  sk-new  ")
    d._save()
    assert sorted(stored) == [("anthropic", ""), ("nanogpt", "sk-new")]


def test_a_key_is_tested_off_the_gui_thread_and_the_dialog_stops_waiting(qtbot, keyring_says,
                                                                          monkeypatch):
    release = threading.Event()
    asked = []

    def try_key(provider, key, model, region=""):
        asked.append((provider, key, model, threading.current_thread().name))
        if provider == "openrouter":
            release.wait(5)
        return "Works: answered in 0.1 s."
    monkeypatch.setattr(settings_dialog, "try_key", try_key)
    d = opened(qtbot)
    d.key_rows["nanogpt"].field.setText("sk-typed")
    d.key_rows["nanogpt"].test_button.click()
    qtbot.waitUntil(lambda: "Works" in d.key_rows["nanogpt"].state.text(), timeout=3000)
    provider, key, model, thread = asked[0]
    assert (provider, key) == ("nanogpt", "sk-typed") and thread != "MainThread"
    assert model.startswith("nanogpt:")
    d.test_limit = 0.2
    d.key_rows["openrouter"].test_button.click()
    qtbot.waitUntil(lambda: "No answer" in d.key_rows["openrouter"].state.text(),
                    timeout=3000)
    release.set()


@pytest.mark.parametrize("engine, region, typed, words", [
    ("nanogpt", "", "", "need your NanoGPT key"),
    ("azure", "", "", "region"),
    ("azure", "westeurope", "", "Azure Speech key"),
    ("nanogpt", "", "sk-n", ""),
])
def test_voices_that_cant_speak_without_a_key_are_refused(qtbot, keyring_says, engine,
                                                          region, typed, words):
    d = opened(qtbot)
    d.engine.setCurrentIndex(d.engine.findData(engine))
    d.azure_region.setText(region)
    d.key_rows["nanogpt"].field.setText(typed)
    d._save()
    if words:
        assert words in d.error.text()
    else:
        assert d.error.text() == "" and config.load().tts.engine == engine


def test_speech_with_no_voice_ticked_is_refused(qtbot, keyring_says):
    d = opened(qtbot)
    d.engine.setCurrentIndex(d.engine.findData("piper"))
    for box in d.voice_boxes.values():
        box.setChecked(False)
    d._save()
    assert "at least one of its voices" in d.error.text()


def test_automatic_speech_needs_a_nanogpt_or_piper_voice(qtbot, keyring_says):
    """Automatic reads with NanoGPT's voices or Piper's: unticking Piper's alone is fine,
    unticking both is refused."""
    d = opened(qtbot)
    assert d.engine.currentData() == "auto"
    for box in d.voice_boxes.values():
        box.setChecked(False)
    for box in d.nanogpt_boxes.values():
        box.setChecked(False)
    d._save()
    assert "NanoGPT's or Piper's voices" in d.error.text()
    d.nanogpt_boxes["hu-HU-Lilla:MAI-Voice-2.1-Flash"].setChecked(True)
    d.another_voice.setCurrentIndex(d.another_voice.findData("free"))
    d._save()
    assert d.error.text() == ""
    saved = config.load().tts
    assert saved.engine == "auto" and saved.another_voice == "free"


def test_what_costs_money_is_said_and_the_calls_so_far_are_shown(qtbot, keyring_says):
    from dateacher.ai import usage
    usage.record("nanogpt:z-ai/glm-5.3", 1200, 300)
    usage.record("nanogpt:z-ai/glm-5.3", 800, 200)
    d = opened(qtbot)
    qtbot.waitUntil(lambda: "glm-5.3" in d.usage_label.text(), timeout=3000)
    assert "2 calls, 2,000 tokens in, 500 out" in d.usage_label.text()
    texts = " ".join(w.text() for w in d.findChildren(settings_dialog.QLabel))
    assert "What costs money" in texts and "in the background" in texts


def test_how_soon_grammar_comes_is_a_setting(qtbot, keyring_says):
    d = opened(qtbot)
    assert "learned label" in d.grammar_known.toolTip()
    assert "next lesson" not in d.grammar_known.toolTip()
    assert "new grammar only" in d.gate.toolTip()
    assert (d.words_per_point.value(), d.early_grammar.value()) == (10, 3)   # the defaults
    d.words_per_point.setValue(4)
    d.early_grammar.setValue(6)
    d._save()
    lr = config.load().learning
    assert (lr.words_per_grammar_point, lr.early_grammar_per_day) == (4, 6)


def test_new_words_share_of_the_days_cards_is_a_setting(qtbot, keyring_says):
    d = opened(qtbot)
    assert d.new_word_share.value() == 15 and "reviews wait longer" in d.new_word_share.toolTip()
    d.new_word_share.setValue(30)
    d._save()
    assert config.load().learning.new_word_share == 0.3
    cfg = config.Config()
    cfg.learning.new_word_share = 1.5
    assert cfg.validate() == ["learning.new_word_share must be 0-1"]
    assert cfg.learning.new_word_share == 0.15
    from dateacher import selector
    assert selector.Mix().new_word_share == config.Learning.new_word_share


def test_a_grammar_pace_out_of_range_falls_back_to_its_default():
    cfg = config.Config()
    cfg.learning.words_per_grammar_point = -1
    cfg.learning.early_grammar_per_day = 999
    assert len(cfg.validate()) == 2
    assert (cfg.learning.words_per_grammar_point, cfg.learning.early_grammar_per_day) == (10, 3)
