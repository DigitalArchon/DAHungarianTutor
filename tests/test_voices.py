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


def test_automatic_speech_is_nanogpts_with_a_key_and_pipers_without():
    from dateacher.config import TTS
    t = TTS()
    assert t.engine == "auto" and t.another_voice == "ask"
    assert cache.chosen(t, True) == cache.Engine("nanogpt", t.nanogpt_voices)
    assert cache.chosen(t, False) == cache.Engine("piper", ["hu_HU-imre-medium"])
    assert cache.chosen(t, None).engine == "piper"          # the keyring hasn't said yet
    t.nanogpt_voices, t.voices = [], []                      # left empty: their defaults
    assert cache.chosen(t, True).voices == TTS().nanogpt_voices
    assert cache.chosen(t, False).voices == TTS().voices
    t.engine = "piper"                                       # chosen: whatever the key
    assert cache.chosen(t, True).engine == "piper"
    t.engine = "off"
    assert cache.chosen(t, True) is None


def test_nanogpts_voices_are_other_speakers_with_a_key(monkeypatch):
    """Piper reads the sentences: with a NanoGPT key, NanoGPT's voices come after Piper's
    own, as paid extras; free only, no key, or NanoGPT chosen anyway: none added."""
    from dateacher.config import TTS
    paths.ensure_dir(paths.media_dir())
    monkeypatch.setattr(piper, "binary", lambda: paths.media_dir())     # exists
    monkeypatch.setattr(piper, "installed_voices", lambda: ["hu_HU-imre-medium"])
    t = TTS(engine="piper", nanogpt_voices=list(MAI))
    imre = cache.chosen(t, True)
    paid = cache.paid_voices(t, imre, True)
    voices = cache.other_voices(imre, paid)
    assert [v for v, _ in voices] == ["hu_HU-imre-medium", *MAI]
    assert [cache.is_paid_extra(imre, e) for _, e in voices] == [False, True, True]
    assert cache.paid_voices(t, imre, False) is None
    assert cache.paid_voices(t, imre, None) is None
    t.another_voice = "free"
    assert cache.paid_voices(t, imre, True) is None
    t.another_voice = "make"
    assert cache.paid_voices(t, imre, True) is not None
    mai = cache.Engine("nanogpt", MAI)
    assert cache.paid_voices(t, mai, True) is None          # its own voices, chosen
    assert not cache.is_paid_extra(mai, mai)
    assert cache.paid_voices(t, None, True) is None         # speech off
