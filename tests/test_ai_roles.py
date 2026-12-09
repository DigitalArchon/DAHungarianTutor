# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which model each AI role uses with the keys there are, the checker from another maker,
and what the app says when a role can't be used. Keys are stand-ins: no keyring."""
import logging

import pytest

from conftest import close_controller
from dateacher import config
from dateacher.ai import roles


def keys_for(*providers):
    return lambda p: p in providers


@pytest.mark.parametrize("a, b, same", [
    ("anthropic:claude-opus-5-5", "nanogpt:anthropic/claude-opus-5.5", True),
    ("nanogpt:anthropic/claude-opus-5.5", "openrouter:anthropic/claude-opus-5.5", True),
    ("nanogpt:openai/gpt-6.2-astra", "nanogpt:google/gemini-3.1-pro-preview", False),
    ("nanogpt:google/gemini-3.1-pro-preview", "openrouter:google/gemini-3.1-pro-preview",
     True),
    ("anthropic:claude-opus-5-5", "nanogpt:z-ai/glm-5.3", False),
    ("nanogpt:Whisper-Large-V3", "nanogpt:openai/gpt-6.2-astra", True),
])
def test_the_maker_counts_not_the_gateway(a, b, same):
    assert roles.same_maker(a, b) is same


def test_with_only_a_nanogpt_key_every_default_goes_through_nanogpt():
    ai = config.AI()
    has = keys_for("nanogpt")
    assert roles.model(ai, "generator", has) == "nanogpt:anthropic/claude-opus-5.5"
    assert roles.model(ai, "grader", has) == "nanogpt:anthropic/claude-opus-5.5"
    assert roles.model(ai, "explainer", has) == "nanogpt:anthropic/claude-opus-5.5"
    assert roles.model(ai, "conversation", has) == "nanogpt:anthropic/claude-sonnet-5.5"
    assert roles.checker(ai, has) == ("nanogpt:google/gemini-3.1-pro-preview", "")
    assert roles.status_line(ai, has) == ""
    assert ai == config.AI()                       # the config itself is left as it was


def test_with_only_an_anthropic_key_exercises_go_out_without_the_cross_check():
    ai = config.AI()
    has = keys_for("anthropic")
    assert roles.model(ai, "generator", has) == "anthropic:claude-opus-5-5"
    assert roles.checker(ai, has) == ("", roles.NO_KEY)
    assert "cross-checked" in roles.status_line(ai, has)
    panel = roles.describe(ai, has, lambda p: "")
    assert "NanoGPT or OpenRouter key" in panel and "needs a NanoGPT key" in panel


def test_a_model_the_user_chose_is_never_swapped():
    ai = config.AI(generator="anthropic:claude-sonnet-5-5")
    assert roles.model(ai, "generator", keys_for("nanogpt")) == "anthropic:claude-sonnet-5-5"
    assert "needs an AI key" in roles.status_line(ai, keys_for("nanogpt"))


def test_a_locked_keyring_holds_the_checker_rather_than_skip_it():
    ai = config.AI()
    assert roles.checker(ai, lambda p: None) == ("nanogpt:google/gemini-3.1-pro-preview", "")
    assert roles.available(ai, "grader", lambda p: None) is None
    assert roles.status_line(ai, lambda p: None) == ""


def test_a_hand_edited_checker_from_the_writers_maker_is_warned_about_and_not_used(
        tmp_path, caplog):
    path = tmp_path / "c.toml"
    path.write_text('[ai]\ngenerator = "anthropic:claude-opus-5-5"\n'
                    'validator = "nanogpt:anthropic/claude-opus-5.5"\n')
    with caplog.at_level(logging.WARNING):
        cfg = config.load(path)
    assert cfg.ai.validator == "nanogpt:anthropic/claude-opus-5.5"     # left as written
    assert "same maker" in caplog.text and "using the default" not in caplog.text
    assert roles.checker(cfg.ai, lambda p: True) == ("", roles.SAME_MAKER)
    assert "cross-checked" in roles.status_line(cfg.ai, lambda p: True)


def test_the_factory_gets_the_writer_and_checker_the_keys_allow(qapp, monkeypatch):
    from dateacher import db
    from dateacher.gui.app import Controller
    from dateacher.gui.desktop import Desktop
    conn = db.connect()
    c = Controller(qapp, config.Config(), conn, desktop=Desktop(start_service=False),
                   start_factory=False)
    try:
        c.timer.stop()
        monkeypatch.setenv("DATEACHER_ANTHROPIC_API_KEY", "sk-a")
        s = c._factory_settings()
        assert (s.generator, s.validator) == ("anthropic:claude-opus-5-5", "")
        monkeypatch.delenv("DATEACHER_ANTHROPIC_API_KEY")
        monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "sk-n")
        s = c._factory_settings()
        assert (s.generator, s.validator) == ("nanogpt:anthropic/claude-opus-5.5",
                                              "nanogpt:google/gemini-3.1-pro-preview")
        monkeypatch.delenv("DATEACHER_NANOGPT_API_KEY")
        s = c._factory_settings()
        assert s.generator == "" and "needs an API key" in s.off_reason
    finally:
        close_controller(c)


def test_ai_test_asks_each_roles_model_once(monkeypatch, capsys):
    import argparse

    from dateacher import __main__ as cli
    from dateacher.ai import client, transcribe
    from dateacher.ai.client import Reply
    asked = []

    def complete_json(model, system, user, schema, **kw):
        asked.append(model)
        return Reply({"hu": "ház"}, model, 0.1)

    def heard(model, wav, **kw):
        asked.append(model)
        assert wav.startswith(b"RIFF")
        return ""
    monkeypatch.setattr(client, "complete_json", complete_json)
    monkeypatch.setattr(transcribe, "transcribe", heard)
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "sk-n")
    assert cli.ai_test(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    for label in roles.LABELS.values():
        assert label in out
    assert sorted(asked) == sorted({"nanogpt:anthropic/claude-opus-5.5",
                                    "nanogpt:google/gemini-3.1-pro-preview",
                                    "nanogpt:anthropic/claude-sonnet-5.5",
                                    "nanogpt:Whisper-Large-V3"})
