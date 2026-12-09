# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sentence timing in course recordings: decoding, cutting at pauses, the quality score.

All audio here is made up: tone bursts for words, silences between them. A 'sentence' is a few
bursts with short gaps (the pauses inside a sentence, which must not become cuts); sentences are
separated by longer silences of varying length.
"""
import math
import random
import wave
from array import array

import pytest

from dateacher.courses import align

RATE = 8000


def write_wav(path, parts, rate=RATE, channels=1, noise_db=None, seed=0):
    """parts: (seconds, amplitude) pieces; amplitude 0 is silence. Optional noise floor."""
    rng = random.Random(seed)
    noise = 10 ** (noise_db / 20) * 32767 if noise_db is not None else 0
    samples = array("h")
    t = 0
    for seconds, amp in parts:
        n = round(seconds * rate)
        if not amp and not noise:
            samples.extend(array("h", [0]) * (n * channels))
            t += n
            continue
        ramp = max(1, round(0.01 * rate))
        for i in range(n):
            x = 0.0
            if amp:
                env = min(1.0, i / ramp, (n - i) / ramp)
                x = amp * env * math.sin(2 * math.pi * 330 * (t + i) / rate) * 32767
            if noise:
                x += rng.gauss(0, noise)
            v = max(-32768, min(32767, round(x)))
            samples.extend([v] * channels)
        t += n
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def recording(seed=1, sentences=24, intro=None, quiet_every=0):
    """A made-up reading: returns (parts, truth, weights). truth = (start, end) of each sentence;
    weights = its speech length give or take 15 %, like a letter count."""
    rng = random.Random(seed)
    parts, truth, weights = [], [], []
    t = 0.0

    def add(seconds, amp):
        nonlocal t
        parts.append((seconds, amp))
        t += seconds

    add(0.8, 0)
    if intro:
        add(intro, 0.4)             # music: no pauses at all
        add(2.5, 0)
    for s in range(sentences):
        start = t
        speech = 0.0
        words = rng.randint(1, 9)
        level = 0.1 if quiet_every and s % quiet_every == 0 else 0.5
        for wd in range(words):
            if wd:
                # mostly the tiny gaps between words, now and then a comma pause
                add(rng.choice([0.03, 0.05, 0.08, 0.12, 0.25]), 0)
            length = rng.uniform(0.15, 0.6)
            add(length, level * rng.uniform(0.6, 1.0))
            speech += length
        truth.append((start, t))
        weights.append(round(speech * 14 * rng.uniform(0.85, 1.15)))
        add(rng.uniform(0.45, 1.0), 0)
    add(1.0, 0)
    return parts, truth, weights


def check(spans, truth, tolerance=0.12):
    assert len(spans) == len(truth)
    for (a, b), (ta, tb) in zip(spans, truth, strict=True):
        # each span holds its sentence with about PAD_MS to spare, and nothing of the next
        assert ta - 0.1 - tolerance <= a <= ta, (a, ta)
        assert tb <= b <= tb + 0.1 + tolerance, (b, tb)
    starts = [a for a, _ in spans]
    assert starts == sorted(starts)
    assert all(spans[i][1] <= spans[i + 1][0] for i in range(len(spans) - 1))


@pytest.fixture
def app(qapp):
    # envelope() makes a QCoreApplication when there is none; in the test process the GUI tests
    # need a QApplication, so make sure that one exists first.
    return qapp


def test_envelope_frames_and_levels(app, tmp_path):
    path = tmp_path / "a.wav"
    write_wav(path, [(0.5, 0.5), (0.3, 0), (0.25, 0.5)])
    env = align.envelope(path)
    assert len(env) == 105
    assert all(-10 < x < -8 for x in env[5:45])          # a 0.5 sine: mean square 1/8, -9 dB
    assert all(x == align.SILENT_DB for x in env[52:78])
    assert len(align.envelope(path, frame_ms=20)) == 52


def test_envelope_stereo_and_other_rates(app, tmp_path):
    path = tmp_path / "s.wav"
    write_wav(path, [(0.4, 0.5), (0.4, 0)], rate=22050, channels=2)
    env = align.envelope(path)
    assert len(env) == 80
    assert -10 < env[20] < -8 and env[60] == align.SILENT_DB


def test_envelope_refuses_what_it_cant_decode(app, tmp_path):
    bad = tmp_path / "not-audio.mp3"
    bad.write_text("this is not a recording\n" * 50)
    with pytest.raises(align.AlignError):
        align.envelope(bad)
    with pytest.raises(align.AlignError):
        align.envelope(tmp_path / "missing.mp3")


def test_envelope_has_a_time_limit(app, tmp_path):
    path = tmp_path / "long.wav"
    write_wav(path, [(600, 0)])              # ten minutes take far longer than a millisecond
    with pytest.raises(align.AlignError, match="longer than"):
        align.envelope(path, limit_s=0.001)


def test_sentences_found_at_their_pauses(app, tmp_path):
    parts, truth, weights = recording(seed=1)
    path = tmp_path / "r.wav"
    write_wav(path, parts)
    spans = align.align(align.envelope(path), weights)
    check(spans, truth)
    assert align.quality(spans, weights) > align.TRUSTED


@pytest.mark.parametrize("seed", [2, 3, 4])
def test_comma_pauses_dont_become_cuts(seed):
    # Straight from the parts (no decoding): many sentences, many comma pauses as long as
    # the shortest sentence breaks.
    parts, truth, weights = recording(seed=seed, sentences=40)
    spans = align.align(envelope_of(parts), weights)
    check(spans, truth)


def test_noise_floor_and_quiet_sentences(app, tmp_path):
    parts, truth, weights = recording(seed=5, quiet_every=4)
    path = tmp_path / "n.wav"
    write_wav(path, parts, noise_db=-45)
    spans = align.align(align.envelope(path), weights)
    check(spans, truth)


def test_an_intro_the_text_doesnt_have_is_left_out(app, tmp_path):
    parts, truth, weights = recording(seed=6, intro=8.0)
    path = tmp_path / "i.wav"
    write_wav(path, parts)
    spans = align.align(align.envelope(path), weights)
    check(spans, truth)


def test_wrong_text_scores_low():
    parts, truth, weights = recording(seed=7, sentences=30)
    env = envelope_of(parts)
    right = align.quality(align.align(env, weights), weights)
    other = recording(seed=8, sentences=30)[2]
    wrong = align.quality(align.align(env, other), other)
    shuffled = weights[:]
    random.Random(9).shuffle(shuffled)
    assert right > align.TRUSTED
    assert wrong < align.TRUSTED
    assert align.quality(align.align(env, shuffled), shuffled) < align.TRUSTED


def test_edge_cases():
    env = envelope_of([(1.0, 0), (2.0, 0.5), (1.0, 0)])
    assert align.align(env, []) == []
    ((a, b),) = align.align(env, [10])
    assert 0.85 <= a <= 1.0 and 3.0 <= b <= 3.15
    # more sentences than pauses: still one span each, in order, not overlapping, and
    # quality() knows they are a guess
    spans = align.align(env, [5, 5, 5])
    assert len(spans) == 3
    assert all(x[0] <= x[1] <= y[0] for x, y in zip(spans, spans[1:], strict=False))
    assert align.quality(spans, [5, 5, 5]) == 0.0
    assert len(align.align(env, [0, 3, 0])) == 3          # a sentence of no letters
    silent = [align.SILENT_DB] * 300
    spans = align.align(silent, [3, 4, 5])
    assert len(spans) == 3 and align.quality(spans, [3, 4, 5]) == 0.0
    assert align.quality([(0, 1)], [3]) == 0.0


def envelope_of(parts, frame_ms=10):
    """What envelope() gives for these parts, without writing and decoding a file."""
    env = []
    t = 0.0
    for seconds, amp in parts:
        t += seconds
        frames = round(t * 1000 / frame_ms) - len(env)      # no drift from rounding each part
        for i in range(frames):
            # the bursts' 10 ms ramps make their first and last frames quieter
            edge = 6.0 if i in (0, frames - 1) else 0.0
            env.append(10 * math.log10(amp * amp / 2) - edge if amp else align.SILENT_DB)
    return env
