# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""One sound when the learner first needs it: sz on Szia!, then s on sok, beside Szia!."""
import json
from datetime import UTC, datetime

from conftest import easy
from dateacher import lessons, sounds, srs
from dateacher.anki import importer
from test_gui import _silent_wav

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


class Media:
    def media_bytes(self, name):
        return _silent_wav()


def _new(conn, key):
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                        "(SELECT id FROM vocab WHERE key=?)", (key,)).fetchone()[0]
    return lessons.build(conn, item, new=True)


def test_a_sound_is_taught_once_and_its_lookalike_named(conn, tmp_path):
    importer.import_notes(conn, [easy(1, "Szia!", "Hi!"), easy(2, "sok", "many"),
                                 easy(3, "Szép.", "Nice.")], Media(), tmp_path / "m")
    for key in ("szia", "sok"):
        name = f"{key}.wav"
        (tmp_path / name).write_bytes(_silent_wav())
        conn.execute("UPDATE vocab SET audio=? WHERE key=?", (json.dumps([name]), key))
    szia = _new(conn, "szia")
    assert "Sound: sz sounds like the s in 'see'." in szia.instruction
    assert szia.highlight[0] == "sz"
    szia.shown_at = NOW
    lessons.record(conn, szia, "Szia!", srs.make_scheduler(fuzz=False), NOW)
    assert sounds.met(conn)["sz"] == "Szia!"
    sok = _new(conn, "sok")
    assert "s sounds like the sh in 'shop'. Compare sz in Szia!" in sok.instruction
    assert "Ctrl+Space" in sok.instruction
    assert sok.compare_audio == ["szia.wav"]            # played after it
    assert "szia.wav" not in sok.audio                  # not one of sok's speakers
    assert "Sound: sz" not in _new(conn, "szép").instruction   # sz: met already

    for missing in ("szia", "sok"):
        conn.execute("UPDATE vocab SET audio='[]' WHERE key=?", (missing,))
        silent = _new(conn, "sok")
        assert "Compare sz in Szia!" in silent.instruction
        assert "Ctrl+Space" not in silent.instruction and not silent.compare_audio
        conn.execute("UPDATE vocab SET audio=? WHERE key=?",
                     (json.dumps([missing + ".wav"]), missing))


def test_doubled_hungarian_letters_are_one_sound():
    assert sounds.spellings("dzsessz") == ["dzs", "sz"]
    assert sounds.spellings("busszal") == ["sz", "a"]
    assert sounds.spellings("meggy") == ["gy"]
