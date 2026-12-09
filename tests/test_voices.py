# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which voices another speaker can be, how long making one may take, and which
rendering is a word's own (tts/cache.py)."""
from dateacher import db, paths
from dateacher.tts import azure, cache, nanogpt, piper

MAI = ["hu-HU-Lilla:MAI-Voice-2.1-Flash", "hu-HU-Bence:MAI-Voice-2.1-Flash"]


def _made(conn, text, voice, when):
    name = f"tts/{voice}.wav"
    paths.ensure_dir(paths.media_dir() / "tts")
    (paths.media_dir() / name).write_bytes(b"RIFF")
    conn.execute("INSERT INTO audio_cache(hash, text, voice, path, created_at) VALUES(?, ?, "
                 "?, ?, ?)", (cache.key(text, voice), text, voice, name, when))
    return name


def test_a_words_own_voice_is_the_first_made(conn):
    first = _made(conn, "kutya", "hu_HU-imre-medium", "2026-12-01T00:00:00+00:00")
    _made(conn, "kutya", "hu_HU-anna-medium", db.iso(db.now()))       # another speaker's
    _made(conn, "kutya", MAI[0], db.iso(db.now()))                     # after a switch
    assert cache.lookup(conn, "kutya") == first


def test_each_engine_has_its_own_limit():
    assert cache.render_limit("piper") == piper.RENDER_LIMIT
    assert cache.render_limit("nanogpt") == nanogpt.TIMEOUT
    assert cache.render_limit("azure") == azure.TIMEOUT


def test_after_a_switch_the_piper_voices_installed_are_still_speakers(monkeypatch):
    monkeypatch.setattr(piper, "binary", lambda: paths.media_dir())     # exists
    monkeypatch.setattr(piper, "installed_voices", lambda: ["hu_HU-imre-medium",
                                                            "hu_HU-anna-medium"])
    paths.ensure_dir(paths.media_dir())
    mai = cache.Engine("nanogpt", MAI)
    voices = cache.other_voices(mai)
    assert [v for v, _ in voices] == [*MAI, "hu_HU-imre-medium", "hu_HU-anna-medium"]
    assert [e.engine for _, e in voices] == ["nanogpt", "nanogpt", "piper", "piper"]
    # Piper chosen: its ticked voices only, as before; speech off: none at all.
    ticked = cache.Engine("piper", ["hu_HU-imre-medium"])
    assert [v for v, _ in cache.other_voices(ticked)] == ["hu_HU-imre-medium"]
    assert cache.other_voices(None) == []
