# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where each sentence of a course text lies in its recording.

The audio courses come with their texts but with no timings. Loudness is enough to find them:
a reader pauses between sentences, and a sentence takes about as long to say as it has letters.
envelope() measures the loudness, align() finds the dips in it and picks, by dynamic
programming, the dips that best fit both: each sentence's share of the speech time close to its
share of the letters, and the cuts in the deepest, longest pauses. quality() says whether the
result is worth using.

Pure Python plus Qt's own decoder (PySide6 ships FFmpeg), so the AppImage needs no audio tools.
A five-minute chapter takes well under a second: about 0.5 s to decode, 0.15 s to align.
"""

from __future__ import annotations

import math
import time
from array import array
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat


class AlignError(Exception):
    pass


SILENT_DB = -100.0      # an all-zero frame; log10 of zero has no value
PAD_MS = 100            # kept before and after each sentence, so soft first and last sounds stay

# A frame's pause weight goes from 0 to 1 as it falls from DIP_DB to DIP_DB + FULL_DB below the
# loudest sound around it. Quiet recordings with a noise floor get smaller steps (see _Dips).
DIP_DB = 15.0
FULL_DB = 16.0
NEAR_S = 2.5            # "around it": the loudest frame within this many seconds
DIP_WEIGHT = 0.5        # a dip: a run of frames at least this much pause (on a 50 ms average)
MIN_DIP_MS = 20         # and at least this long
SPREAD = 0.15           # a sentence's speech time may differ from its letters' share by ~15 %,
SPREAD_MS = 400         # and by ~0.4 s for a short one (an exclamation is said slowly)
PAUSE_GAIN = 4.0        # cost units a cut earns in a pause as strong as a typical sentence break
PAUSE_CAP = 2.0         # a pause twice that strong earns no more: one long pause is not two
BAND_S = 30.0           # how far a cut may drift from where the letters alone would put it
INTRO_MIN_S = 1.5       # a pause this long, and twice the sentence breaks, may end an intro
INTRO_SHARE = 0.3       # that the text doesn't have (music, an announcement) in the first 30 %
INTRO_COST = 2.0        # cost of leaving out an intro, plus INTRO_COST_S per second of it
INTRO_COST_S = 0.25

SOFT_S = 0.3            # quality(): lengths compared on log(seconds + SOFT_S)
# quality() of an alignment worth offering sentence by sentence. On the courses: every story
# chapter is above it, so are most slow and medium dialogues; most normal-speed dialogues (one
# sentence in ten off) are below, and so are 75 of 83 recordings paired with the wrong text.
TRUSTED = 0.85

_app: QCoreApplication | None = None

# Qt sample format -> (array typecode, full scale, value of silence)
_FORMATS = {
    QAudioFormat.SampleFormat.UInt8: ("B", 128.0, 128),
    QAudioFormat.SampleFormat.Int16: ("h", 32768.0, 0),
    QAudioFormat.SampleFormat.Int32: ("i", 2147483648.0, 0),
    QAudioFormat.SampleFormat.Float: ("f", 1.0, 0),
}


def envelope(path: Path, frame_ms: int = 10, limit_s: float = 120.0) -> list[float]:
    """Loudness per frame of an audio file (MP3 or WAV), decoded with Qt's own QAudioDecoder
    (PySide6 ships FFmpeg), so no external tools are needed. Raises AlignError if it can't
    decode, or if it takes longer than limit_s.

    The values are dB below full scale (mean square of the frame), SILENT_DB for digital
    silence. Meant for a worker process: it runs a local event loop until the decoder is done,
    and a decoder stuck on a dead network share can't be stopped from here, only killed with
    its process.
    """
    global _app
    if QCoreApplication.instance() is None:
        _app = QCoreApplication([])
    meter = _Meter(frame_ms)
    dec = QAudioDecoder()
    # No setAudioFormat(): with Qt 6.11's FFmpeg backend, asking for another sample rate stalls
    # the decoder after one empty buffer. The native rate, any sample format and any number of
    # channels are handled by _Meter instead (a frame's energy over all its channels).
    dec.setSource(QUrl.fromLocalFile(str(Path(path).absolute())))   # absolute(): no disk access
    state = {"done": False, "error": ""}

    def ready() -> None:
        while dec.bufferAvailable() and not state["error"]:
            buf = dec.read()
            if buf.isValid() and buf.byteCount():
                state["error"] = meter.feed(buf.format(), buf.constData())

    def finished() -> None:
        state["done"] = True

    def failed(_code) -> None:
        state["error"] = state["error"] or dec.errorString() or "can't decode"

    dec.bufferReady.connect(ready)
    dec.finished.connect(finished)
    dec.error.connect(failed)
    # Our own loop rather than exec()/quit(): a quit that comes before exec() starts would be
    # lost. The ticker wakes it at least every 50 ms to look at the clock.
    loop = QEventLoop()
    ticker = QTimer()
    ticker.start(50)
    deadline = time.monotonic() + limit_s
    dec.start()
    while not state["done"] and not state["error"]:
        if time.monotonic() > deadline:
            state["error"] = f"decoding took longer than {limit_s:g} s"
            break
        loop.processEvents(QEventLoop.ProcessEventsFlag.WaitForMoreEvents)
    ticker.stop()
    dec.stop()
    if state["error"]:
        raise AlignError(f"{Path(path).name}: {state['error']}")
    if not meter.out:
        raise AlignError(f"{Path(path).name}: no audio")
    return meter.out


class _Meter:
    """Turns decoded buffers into one loudness value per frame, as they come."""

    def __init__(self, frame_ms: int):
        self.frame_ms = frame_ms
        self.out: list[float] = []
        self.key: tuple | None = None
        self.pending = array("f")
        self.taken = 0            # samples already measured and dropped from pending

    def feed(self, fmt: QAudioFormat, data) -> str:
        key = (fmt.sampleFormat(), fmt.sampleRate(), fmt.channelCount())
        if self.key is None:
            if key[0] not in _FORMATS or key[1] <= 0 or key[2] <= 0:
                return f"unsupported sample format {key}"
            self.key = key
            self.pending = array(_FORMATS[key[0]][0])
        elif key != self.key:
            return "the sample format changed while decoding"
        self.pending.frombytes(bytes(data))
        sample_format, rate, channels = self.key
        _, scale, silence = _FORMATS[sample_format]
        pending, out = self.pending, self.out
        used = 0
        while True:
            # Frame k covers samples [k*rate*ms/1000, (k+1)*rate*ms/1000): exact for any rate.
            k = len(out)
            start = (k * rate * self.frame_ms // 1000) * channels - self.taken
            end = ((k + 1) * rate * self.frame_ms // 1000) * channels - self.taken
            if end > len(pending):
                break
            chunk = pending[start:end]
            n = len(chunk)
            energy = math.sumprod(chunk, chunk)
            if silence:          # unsigned samples: sum((x - s)^2) without a copy
                energy += silence * (silence * n - 2 * sum(chunk))
            mean = energy / (n * scale * scale)
            out.append(10 * math.log10(mean) if mean > 1e-10 else SILENT_DB)
            used = end
        if used:
            del pending[:used]
            self.taken += used
        return ""


@dataclass
class _Dip:
    start: int          # frames where the pause weight is at least DIP_WEIGHT
    end: int
    strength: float     # pause weights summed over the dip and its shallow edges
    core0: int          # its deepest stretch: the sentences around it are cut here
    core1: int


class _Dips:
    """Each frame's pause weight, the speech time before each frame, and the dips."""

    def __init__(self, env: list[float], frame_ms: int):
        n = len(env)
        self.n = n
        self.fps = 1000 / frame_ms
        # The loudest sound around each frame, from the peaks of quarter-second blocks.
        block = max(1, round(250 / frame_ms))
        peaks = [max(env[i:i + block]) for i in range(0, n, block)]
        r = max(1, round(NEAR_S * self.fps / block))
        near = [max(peaks[max(0, k - r):k + r + 1]) for k in range(len(peaks))]
        # A recording with a noise floor has less room between speech and pause than a studio
        # one with digital silence; its steps shrink with its loudness range.
        srt = sorted(env)
        top = srt[(95 * (n - 1)) // 100] if n else 0.0
        spread = top - srt[(5 * (n - 1)) // 100] if n else 0.0
        dip_db = min(DIP_DB, 0.4 * spread)
        full_db = max(1.0, min(FULL_DB, 0.5 * spread))
        w = [0.0] * n
        for i, x in enumerate(env):
            d = (near[i // block] - x - dip_db) / full_db
            if d > 0:
                w[i] = 1.0 if d > 1 else d
        self.weight = w
        # Speech is where nothing around is much louder, and not merely the loudest of the hiss
        # in a long silence.
        loud = [i for i in range(n) if w[i] == 0.0 and env[i] > top - 50]
        self.first = loud[0] if loud else 0
        self.last = loud[-1] + 1 if loud else 0
        # Speech time: a frame counts as much as it isn't pause. Comma pauses inside a sentence
        # then don't make it look longer than its letters.
        speech = [0.0] * (n + 1)
        acc = 0.0
        for i in range(n):
            speech[i] = acc
            if self.first <= i < self.last:
                acc += 1.0 - w[i]
        speech[n] = acc
        self.speech = speech
        self.dips = self._find(w, frame_ms)

    def _find(self, w: list[float], frame_ms: int) -> list[_Dip]:
        n = self.n
        min_len = max(1, round(MIN_DIP_MS / frame_ms))
        # Runs are found on a 50 ms average, so a click or a breath doesn't split a pause.
        h = max(1, round(20 / frame_ms))
        smooth = [0.0] * n
        acc = sum(w[0:h])
        for i in range(n):
            if i + h < n:
                acc += w[i + h]
            if i - h - 1 >= 0:
                acc -= w[i - h - 1]
            smooth[i] = acc / (min(n, i + h + 1) - max(0, i - h))
        dips = []
        i = self.first
        while i < self.last:
            if smooth[i] < DIP_WEIGHT:
                i += 1
                continue
            j = i
            while j < self.last and smooth[j] >= DIP_WEIGHT:
                j += 1
            if j - i >= min_len and j < self.last:
                a, b = i, j
                while a > self.first and 0 < smooth[a - 1] < DIP_WEIGHT:
                    a -= 1
                while b < self.last and 0 < smooth[b] < DIP_WEIGHT:
                    b += 1
                # The cut goes in the part that is all pause; a dip without one (a quick breath
                # between sentences) is cut at its deepest frame.
                core = [k for k in range(i, j) if smooth[k] >= 0.95]
                if core:
                    c0, c1 = core[0], core[-1] + 1
                else:
                    c0 = max(range(i, j), key=smooth.__getitem__)
                    c1 = c0 + 1
                dips.append(_Dip(i, j, sum(w[a:b]), c0, c1))
            i = j
        return dips


def align(env: list[float], weights: list[float], frame_ms: int = 10) -> list[tuple[float, float]]:
    """(start, end) in seconds for each of len(weights) sentences, in order. weights are each
    sentence's expected relative length (the caller passes character counts of the text).
    Boundaries go in pauses.

    The text must cover everything said, to the end, except an intro (music, an announcement)
    that ends in a pause far longer than the sentence breaks: that may be left out.
    """
    k = len(weights)
    if k == 0:
        return []
    weights = [max(float(x), 1.0) for x in weights]   # even "–" takes a moment to say
    d = _Dips(env, frame_ms)
    fps = d.fps
    if d.last <= d.first:                              # nothing above the noise
        return [(0.0, len(env) / fps)] * k
    end = d.last
    best = None
    for start in _starts(d, k):
        cost, cuts = _best_cuts(d, weights, start, end)
        if start != d.first:
            cost += INTRO_COST + INTRO_COST_S * (d.speech[start] - d.speech[d.first]) / fps
        if best is None or cost < best[0]:
            best = (cost, start, cuts)
    _, start, cuts = best
    pad = PAD_MS / 1000 * fps
    spans = []
    for i in range(k):
        if i == 0:
            a, lo = start, (0 if start == d.first else start - pad)
        else:
            c = cuts[i - 1]
            a, lo = c.core1, (c.core0 + c.core1) / 2
        if i == k - 1:
            b, hi = end, d.n
        else:
            c = cuts[i]
            b, hi = c.core0, (c.core0 + c.core1) / 2
        spans.append((round(max(lo, a - pad) / fps, 3), round(min(hi, b + pad) / fps, 3)))
    return spans


def _starts(d: _Dips, k: int) -> list[int]:
    """Where the text may start: with the speech, or after an intro it doesn't have, which ends
    in a pause far longer than the sentence breaks, early in the recording."""
    lengths = sorted((x.end - x.start for x in d.dips), reverse=True)
    typical = lengths[min(len(lengths) - 1, (k - 1) // 2)] if lengths else 0
    need = max(INTRO_MIN_S * d.fps, 2 * typical)
    reach = d.first + INTRO_SHARE * (d.last - d.first)
    early = [x for x in d.dips if x.start < reach and x.end - x.start >= need]
    if not early:
        return [d.first]
    # The longest: music can have breaks of its own before the one that ends it.
    return [d.first, max(early, key=lambda x: x.end - x.start).core1]


def _best_cuts(d: _Dips, weights: list[float], start: int, end: int) -> tuple[float, list[_Dip]]:
    """The len(weights)-1 dips between start and end that fit best, and the cost of the fit."""
    k = len(weights)
    if k == 1:
        return 0.0, []
    total = d.speech[end] - d.speech[start]
    expect = [total * x / sum(weights) for x in weights]
    dips = [x for x in d.dips if x.start >= start and x.end <= end]
    if len(dips) >= k - 1:
        found = _path(d, dips, expect, start, end)
        if found[1]:
            return found
    # Too few pauses, or none where the letters need one (music, a long breathless run): cut
    # where the letters alone say. Those spans touch, so quality() scores them low.
    cuts = []
    target = d.speech[start]
    i = start
    for e in expect[:-1]:
        target += e
        while i < end - 1 and d.speech[i] < target:
            i += 1
        cuts.append(_Dip(i, i + 1, 0.0, i, i))
    return math.inf, cuts


def _path(d: _Dips, dips: list[_Dip], expect: list[float], start: int,
          end: int) -> tuple[float, list[_Dip]]:
    """Dynamic programming over the dips, cut by cut. A sentence costs the square of its speech
    time's distance from its share, over the variance that share allows; a cut earns its dip's
    strength. Cuts only look at dips within BAND_S of where the letters put them, which keeps
    this fast: a five-minute chapter has a few hundred dips."""
    k = len(expect)
    sp = d.speech
    strengths = sorted((x.strength for x in dips), reverse=True)
    typical = max(strengths[k - 2], 1e-6)
    gain = [PAUSE_GAIN * min(x.strength / typical, PAUSE_CAP) for x in dips]
    var = [(SPREAD * e) ** 2 + (SPREAD_MS / 1000 * d.fps) ** 2 for e in expect]
    band = BAND_S * d.fps
    before = [sp[x.core0] for x in dips]     # speech time up to the cut, and after it
    after = [sp[x.core1] for x in dips]
    s0 = sp[start]
    # cost[p]: the best cost of the sentences so far with the latest cut in dips[p]; -1 = start
    cost: dict[int, float] = {-1: 0.0}
    back: list[dict[int, int]] = []
    target = s0
    for j in range(k - 1):
        target += expect[j]
        e, v = expect[j], var[j]
        new: dict[int, float] = {}
        link: dict[int, int] = {}
        for p in range(len(dips)):
            if abs(before[p] - target) > band:
                continue
            best, arg = math.inf, None
            for q, c in cost.items():
                if q >= p:
                    continue
                seg = before[p] - (s0 if q < 0 else after[q])
                c += (seg - e) * (seg - e) / v
                if c < best:
                    best, arg = c, q
            if arg is not None:
                new[p] = best - gain[p]
                link[p] = arg
        if not new:
            return math.inf, []
        cost = new
        back.append(link)
    best, arg = math.inf, None
    for q, c in cost.items():
        seg = sp[end] - after[q]
        c += (seg - expect[-1]) ** 2 / var[-1]
        if c < best:
            best, arg = c, q
    chosen = []
    for j in range(k - 2, -1, -1):
        chosen.append(dips[arg])
        arg = back[j][arg]
    chosen.reverse()
    return best, chosen


def quality(spans, weights) -> float:
    """0..1: how well the spans fit the weights, so the importer can refuse an alignment that's
    clearly off (and then offer only whole-file playback).

    Two things must hold. The span lengths follow the weights: a correlation on a log scale, so
    that short sentences count as much as long ones (a plain correlation is ruled by the few
    longest). And the cuts are in clear pauses: where align() had to cut in a short dip, the
    spans touch, and such a cut is a guess. The second matters because the first is easy to
    satisfy: with enough dips to choose from, the cuts can be made to fit almost any weights.
    """
    n = len(spans)
    if n < 3 or len(weights) != n:
        return 0.0
    d = [max(b - a, 0.0) for a, b in spans]
    w = [max(float(x), 1.0) for x in weights]
    d_sum, w_sum = sum(d), sum(w)
    if d_sum <= 0:
        return 0.0
    # Lengths in seconds on both sides, softened by a third of a second: a one-word sentence's
    # length is mostly its padding and the way it is said.
    x = [math.log(v + SOFT_S) for v in d]
    y = [math.log(d_sum * v / w_sum + SOFT_S) for v in w]
    mx, my = sum(x) / n, sum(y) / n
    vx = sum((a - mx) ** 2 for a in x)
    vy = sum((b - my) ** 2 for b in y)
    if vx <= 0 or vy <= 0:
        return 0.0
    fit = max(0.0, sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / math.sqrt(vx * vy))
    clear = sum(1 for i in range(n - 1) if spans[i + 1][0] - spans[i][1] > 0.02) / (n - 1)
    return fit * math.sqrt(clear)
