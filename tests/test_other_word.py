# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""EN -> HU, when another word means the same: szia on the card for helló's "Hello!" isn't
a miss (and isn't kept as helló's answer); the card asks again for its own word."""
import json

import pytest

from conftest import easy
from dateacher import lessons
from dateacher.anki import importer
from test_gui import ctl  # noqa: F401 - the lesson controller fixture


class NoMedia:
    def media_bytes(self, name):
        return None


def _greetings(conn, tmp_path):
    importer.import_notes(conn, [easy(10, "Szia!", "Hi!"), easy(11, "Helló!", "Hello!"),
                                 easy(12, "Kutyus", "Doggy")], NoMedia(), tmp_path / "m")
    conn.execute("UPDATE vocab SET en=?, meanings=? WHERE key='szia'",
                 ("Hi! / Bye! (informal, to one person)",
                  json.dumps(["Hi!", "Bye!", "Hello"])))
    conn.commit()


def _card(conn, key, direction="en_hu"):
    item = conn.execute("SELECT id FROM items WHERE direction=? AND ref_id="
                        "(SELECT id FROM vocab WHERE key=?)", (direction, key)).fetchone()[0]
    return lessons.build(conn, item)


def test_another_word_that_means_it_too_is_found(conn, tmp_path):
    _greetings(conn, tmp_path)
    hello = _card(conn, "helló")
    assert lessons.rival(conn, hello, "szia") == "Szia!"
    assert lessons.rival(conn, hello, "Szia!") == "Szia!"
    assert lessons.rival(conn, hello, "kutyus") is None      # a word, but not this one
    assert lessons.rival(conn, hello, "helo") is None        # no such word
    assert lessons.rival(conn, _card(conn, "helló", "hu_en"), "szia") is None


def test_its_own_bracket_doesnt_stop_the_match(conn, tmp_path):
    """The other way: helló typed on szia's card ("Hi! / Bye! (…)": its "Hi" part)."""
    _greetings(conn, tmp_path)
    conn.execute("UPDATE vocab SET meanings=? WHERE key='helló'",
                 (json.dumps(["Hello!", "Hi!"]),))
    assert lessons.rival(conn, _card(conn, "szia"), "helló") == "Helló!"


@pytest.fixture
def greeted(ctl, tmp_path):  # noqa: F811
    _greetings(ctl.conn, tmp_path)
    return ctl


def test_the_card_asks_again_without_a_miss_or_the_grader(greeted, monkeypatch):
    from dateacher.gui import app as app_module
    c = greeted
    asked = []
    monkeypatch.setattr(app_module.ai_grader, "grade", lambda *a, **k: asked.append(1))
    c._present(_card(c.conn, "helló"))
    reviews = c.conn.execute("SELECT count(*) FROM reviews").fetchone()[0]
    c.window.answer.setText("szia")
    c.window._enter()
    assert not c.window.answered and not c.window.waiting and not asked
    assert "Szia! means that too" in c.window.result.text()
    assert c.conn.execute("SELECT count(*) FROM reviews").fetchone()[0] == reviews
    c.window.answer.setText("helló")                       # its own word: right
    c.window._enter()
    assert c.window.answered and c.window.result.property("grade") == "correct"


def test_a_real_miss_is_still_a_miss(greeted, monkeypatch):
    from dateacher.ai import roles
    from dateacher.gui import app as app_module
    c = greeted
    monkeypatch.setattr(app_module.ai_keys, "peek", lambda provider: False)
    monkeypatch.setattr(roles, "key_state", lambda provider: False)
    c._present(_card(c.conn, "helló"))
    c.window.answer.setText("kutyus")
    c.window._enter()
    assert c.window.answered and c.window.result.property("grade") == "wrong"
