# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One sound when the learner first needs it: sz on Szia!, then s on sok, beside Szia!."""
import json
from datetime import UTC, datetime

from conftest import easy
from dateacher import lessons, sounds, srs
from dateacher.anki import importer

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


class Media:
    def media_bytes(self, name):
        return b"ID3 a recording"


def _new(conn, key):
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                        "(SELECT id FROM vocab WHERE key=?)", (key,)).fetchone()[0]
    return lessons.build(conn, item, new=True)


def test_a_sound_is_taught_once_and_its_lookalike_named(conn, tmp_path):
    importer.import_notes(conn, [easy(1, "Szia!", "Hi!"), easy(2, "sok", "many"),
                                 easy(3, "Szép.", "Nice.")], Media(), tmp_path / "m")
    conn.execute("UPDATE vocab SET audio=? WHERE key='szia'", (json.dumps(["szia.mp3"]),))
    szia = _new(conn, "szia")
    assert "Sound: sz sounds like the s in 'see'." in szia.instruction
    assert szia.highlight[0] == "sz"
    szia.shown_at = NOW
    lessons.record(conn, szia, "Szia!", srs.make_scheduler(fuzz=False), NOW)
    assert sounds.met(conn)["sz"] == "Szia!"
    sok = _new(conn, "sok")
    assert ("s sounds like the sh in 'shop', not like sz in Szia! (Ctrl+Space plays "
            "Szia! to compare, then this word again)" in sok.instruction)
    assert sok.compare_audio == ["szia.mp3"]            # played after it
    assert "szia.mp3" not in sok.audio                  # not one of sok's speakers
    assert "Sound: sz" not in _new(conn, "szép").instruction   # sz: met already
