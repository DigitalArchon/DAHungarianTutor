# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""M5: Piper install and rendering (with a stand-in Piper), the cache, Azure, listening."""
import hashlib
import io
import json
import threading

import pytest

from conftest import core100, magyarok
from dateacher import paths
from dateacher.anki import importer
from dateacher.tts import azure, cache, piper


def test_render_and_cache(conn, fake_piper):
    engine = cache.Engine("piper", ["hu_HU-anna-medium", "hu_HU-imre-medium"])
    assert piper.ready() and cache.available_voices(engine) == engine.voices
    name = cache.speak(conn, "A házban vagyok.", engine)
    assert name.startswith("tts/") and (paths.media_dir() / name).read_bytes()[:4] == b"RIFF"
    fake_piper.write_text("raise SystemExit(1)")              # a second render would fail
    assert cache.speak(conn, "A  házban vagyok.", engine) == name   # cached (spaces folded)
    voices = {cache.pick_voice(f"mondat {i}", engine.voices) for i in range(20)}
    assert voices == set(engine.voices)                     # both voices get used


def test_render_has_a_time_limit(fake_piper, monkeypatch):
    monkeypatch.setenv("SLEEP", "5")
    with pytest.raises(piper.TTSError, match="longer than"):
        piper.render("szia", "hu_HU-anna-medium", paths.media_dir() / "x.wav", limit=0.3)
    assert not (paths.media_dir() / "x.wav").exists()


def test_speech_off_or_missing_voices(conn):
    assert cache.speak(conn, "szia", cache.Engine("off", [])) is None
    assert cache.speak(conn, "szia", cache.Engine("piper", ["hu_HU-anna-medium"])) is None


class FakeResponse(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_downloads_are_checked_and_never_half_left(monkeypatch, tmp_path):
    data = b"voice model bytes"
    monkeypatch.setattr(piper.netpolicy._opener, "open", lambda *a, **k: FakeResponse(data))
    target = tmp_path / "v.onnx"
    stop = threading.Event()
    piper._download("https://example.org/v", target, hashlib.sha256(data).hexdigest(),
                    lambda *a: None, "v", stop)
    assert target.read_bytes() == data
    with pytest.raises(piper.TTSError, match="checksum"):
        piper._download("https://example.org/v", tmp_path / "w.onnx", "0" * 64,
                        lambda *a: None, "w", stop)
    stop.set()
    with pytest.raises(piper.Cancelled):
        piper._download("https://example.org/v", tmp_path / "c.onnx",
                        hashlib.sha256(data).hexdigest(), lambda *a: None, "c", stop)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.onnx"]
    with pytest.raises(Exception, match="only https"):
        piper._download("http://example.org/v", tmp_path / "h", "0", lambda *a: None, "h",
                        threading.Event())


def test_pinned_voices_and_urls():
    assert {v.gender for v in piper.VOICES.values()} == {"female", "male"}
    for v in piper.VOICES.values():
        for url, _name, sha in v.urls():
            assert url.startswith("https://huggingface.co/") and len(sha) == 64


def test_voice_downloads_enforce_the_cap_without_a_content_length(monkeypatch, tmp_path):
    response = FakeResponse(b"sample")
    response.headers.clear()
    monkeypatch.setattr(piper.netpolicy._opener, "open", lambda *a, **k: response)
    monkeypatch.setattr(piper, "MAX_DOWNLOAD_BYTES", 4)
    with pytest.raises(piper.TTSError, match="too large"):
        piper._download("https://example.org/v", tmp_path / "voice", "", lambda *a: None,
                        "voice", threading.Event())
    assert not list(tmp_path.iterdir())


def test_azure_request(monkeypatch, tmp_path):
    seen = {}

    def urlopen(request, timeout):
        seen["url"], seen["body"] = request.full_url, request.data
        seen["key"] = request.headers.get("Ocp-apim-subscription-key")
        return FakeResponse(b"RIFFaudio")

    monkeypatch.setattr(azure.netpolicy._opener, "open", urlopen)
    monkeypatch.setenv("DATEACHER_AZURE_API_KEY", "k")
    azure.render("Hova mész? <b>", "hu-HU-TamasNeural", "West Europe", tmp_path / "a.wav")
    assert seen["url"] == "https://westeurope.tts.speech.microsoft.com/cognitiveservices/v1"
    assert b"Hova m\xc3\xa9sz? &lt;b&gt;" in seen["body"] and seen["key"] == "k"
    assert (tmp_path / "a.wav").read_bytes() == b"RIFFaudio"
    with pytest.raises(piper.TTSError, match="region"):
        azure.endpoint("")


# -- listening ------------------------------------------------------------------------

class Media:
    def media_bytes(self, name):
        return b"ID3 audio"


def test_listening_vocab_lesson(conn, tmp_path):
    from dateacher import lessons
    importer.import_notes(conn, [core100(1, "kutya", "dog"), magyarok(2, "macska", "~k", "cat",
                                                                     audio="")],
                          Media(), tmp_path / "media")
    with_audio = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                              "(SELECT id FROM vocab WHERE key='kutya')").fetchone()[0]
    lesson = lessons.build(conn, with_audio, listen=True)
    assert lesson.mode == "listen" and lesson.accepted[0] == "kutya" and lesson.audio
    assert not lesson.english_answer and "kutya" not in lesson.prompt
    without = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                           "(SELECT id FROM vocab WHERE key='macska')").fetchone()[0]
    assert lessons.build(conn, without, listen=True).mode == "hu_en"


def test_factory_gives_ready_exercises_a_voice(conn, tmp_path, monkeypatch, fake_piper):
    from dateacher.grammar import factory, generator
    from test_grammar import cloze, seed
    seed(conn, tmp_path, known=True)
    monkeypatch.setattr(factory, "generate", lambda conn_, point, model, **kw:
                        generator.Generated("cloze_suffix", cloze(grammar_id=point.key), model))
    engine = cache.Engine("piper", ["hu_HU-anna-medium"])
    f = factory.Factory(lambda: factory.Settings("anthropic:x", 1, "", engine))
    for _ in range(100):          # the seeded words without a recording are spoken first
        f.step(conn)
        if conn.execute("SELECT 1 FROM exercises").fetchone():
            break
    name = conn.execute("SELECT audio_hash FROM exercises").fetchone()[0]
    assert name and (paths.media_dir() / name).exists()
    from dateacher import lessons, selector
    choice = selector.next_item(conn, __import__("datetime").datetime.now().astimezone(),
                                selector.Mix(0, 1.0, words_per_point=0))
    lesson = lessons.build(conn, choice.item_id, exercise_id=choice.exercise_id)
    assert lesson.audio == [name]
    # Introduce it, then it can come back as listening.
    conn.execute("UPDATE items SET fsrs_state='{}' WHERE id=?", (choice.item_id,))
    heard = lessons.build(conn, choice.item_id, exercise_id=choice.exercise_id, listen=True)
    assert heard.mode == "listen" and heard.accepted == ["Az orvos a kórházban dolgozik."]
    assert json.loads(conn.execute("SELECT payload FROM exercises").fetchone()[0])


# -- words without a recording --------------------------------------------------------

@pytest.mark.parametrize("hu, said", [
    ("kutya", "kutya"), ("baj, -t", "baj"), ("eper, epret", "eper, epret"),
    ("du. (délután)", "délután"), ("Idő(járás)", "Időjárás"), ("hoz (valamit)", "hoz"),
    ("Még egyszer,  kérem!", "Még egyszer, kérem!"), ("pl.", "például"), ("Em.", "emelet")])
def test_what_is_said_for_a_word(hu, said):
    assert cache.word_text(hu) == said


def test_words_without_a_recording_get_pipers_voice(conn, tmp_path, fake_piper):
    from dateacher import lessons
    from dateacher.grammar import factory
    importer.import_notes(conn, [core100(1, "kutya", "dog"),
                                 magyarok(2, "macska", "~k", "cat", audio=""),
                                 magyarok(3, "ló", "lovat", "horse", audio="")],
                          Media(), tmp_path / "media")
    conn.execute("UPDATE vocab SET known=1 WHERE key='ló'")
    assert factory.words_needing_speech(conn) == ["macska"]   # recorded or Known: no
    item = conn.execute("SELECT id FROM items WHERE direction='hu_en' AND ref_id="
                        "(SELECT id FROM vocab WHERE key='macska')").fetchone()[0]
    assert lessons.build(conn, item).audio == []          # not made yet: a lesson won't wait
    engine = cache.Engine("piper", ["hu_HU-anna-medium"])
    f = factory.Factory(lambda: factory.Settings("", 1, "", engine))   # no AI at all
    assert f.step(conn) == 0
    assert factory.words_needing_speech(conn) == []
    heard = lessons.build(conn, item, listen=True)
    assert heard.mode == "listen" and heard.audio[0].startswith("tts/")
    assert (paths.media_dir() / heard.audio[0]).exists()


def test_word_speech_pauses_when_piper_fails(conn, tmp_path, fake_piper):
    from dateacher.grammar import factory
    importer.import_notes(conn, [magyarok(2, "macska", "~k", "cat", audio=""),
                                 magyarok(3, "kutya", "~k", "dog", audio="")],
                          Media(), tmp_path / "media")
    fake_piper.write_text("raise SystemExit(1)")
    f = factory.Factory(lambda: factory.Settings("", 1, "", cache.Engine(
        "piper", ["hu_HU-anna-medium"])))
    f.step(conn)
    f.step(conn)
    assert len(f.unspeakable) == 1          # tried once, then left alone for a while
    assert len(factory.words_needing_speech(conn)) == 2


def test_nanogpt_speech_request_and_what_is_kept(conn, monkeypatch):
    from dateacher import config, conversation
    from dateacher.tts import nanogpt
    seen = {}

    def urlopen(request, timeout):
        seen.update(url=request.full_url, body=json.loads(request.data),
                    auth=request.headers.get("Authorization"), timeout=timeout)
        return FakeResponse(b"RIFF" + bytes(2000))

    monkeypatch.setattr(nanogpt.netpolicy._opener, "open", urlopen)
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "k")
    engine = cache.Engine("nanogpt", list(config.TTS().nanogpt_voices))
    name = cache.speak(conn, "Jó estét!", engine)
    assert seen["url"] == "https://nano-gpt.com/api/v1/audio/speech" and seen["auth"] == "Bearer k"
    assert seen["body"]["model"] == nanogpt.MODEL and seen["body"]["input"] == "Jó estét!"
    assert seen["body"]["voice"] in nanogpt.VOICES and "speed" not in seen["body"]
    assert (paths.media_dir() / name).read_bytes()[:4] == b"RIFF"
    assert cache.speak(conn, "Jó estét!", engine) == name          # kept: asked once
    assert conversation.pick_voice(engine, "male") == "hu-HU-Bence:MAI-Voice-2.1-Flash"
    nanogpt.render("Szia!", "hu-HU-Reka:MAI-Voice-2.1", paths.media_dir() / "full.wav")
    assert seen["body"]["model"] == nanogpt.FULLER          # a 2.1 voice: its own model
    conversation.speak("Lassan.", engine, "hu-HU-Lilla:MAI-Voice-2.1-Flash",
                       paths.media_dir() / "slow.wav", slower=True)
    assert "speed" not in seen["body"]             # MAI-Voice has none: it's played slower


def test_nanogpt_speech_refuses_what_isnt_audio(monkeypatch, tmp_path):
    from dateacher.tts import nanogpt
    monkeypatch.setattr(nanogpt.netpolicy._opener, "open",
                        lambda request, timeout: FakeResponse(b'{"error": "nope"}'))
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "k")
    with pytest.raises(piper.TTSError, match="didn't send audio"):
        nanogpt.render("szia", "hu-HU-Lilla:MAI-Voice-2.1-Flash", tmp_path / "x.wav")
    assert not (tmp_path / "x.wav").exists()
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", "")
    monkeypatch.setattr(nanogpt.keys, "get", lambda provider: None)
    with pytest.raises(piper.TTSError, match="no NanoGPT key"):
        nanogpt.render("szia", "hu-HU-Lilla:MAI-Voice-2.1-Flash", tmp_path / "x.wav")


def test_speech_from_a_profile_with_accented_letters(tmp_path, monkeypatch):
    from pathlib import Path

    root = tmp_path / "ősz és űr α"
    monkeypatch.setenv("XDG_DATA_HOME", str(root))
    piper.binary().parent.mkdir(parents=True)
    piper.binary().touch()
    voice = "hu_HU-anna-medium"
    model = piper.voice_file(voice)
    model.parent.mkdir(parents=True)
    model.touch()

    def speak(command, *, cwd, **kwargs):
        relative_to = cwd or Path.cwd()
        if cwd is not None:
            assert cwd == piper.binary().parent
            assert all(arg.isascii() for arg in command[1:])
            assert command[command.index("--espeak_data") + 1] == "espeak-ng-data"
        assert (relative_to / command[command.index("--model") + 1]).samefile(model)
        output = relative_to / command[command.index("--output_file") + 1]
        output.write_bytes(bytes(1024))
        return piper.proc.Result(0, b"", b"")

    monkeypatch.setattr(piper.proc, "run", speak)
    target = root / "árvíz.wav"
    assert piper.render("Tűzoltó", voice, target) == target and target.exists()
