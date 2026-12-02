"""The five dictation tones synthesized in code (port of DictationTones.swift) and the tone policy.

FM "tine" + band-passed noise tick (5–14 kHz), 48 kHz mono, normalized to momentary loudness
(BS.1770 K-weighting, 400 ms window) then soft-limited to a −1.5 dBFS ceiling.
"""
from __future__ import annotations

import math
import struct
from functools import lru_cache

import numpy as np

SAMPLE_RATE = 48_000
CEILING = 10 ** (-1.5 / 20)
TONES = ("start", "stop", "done", "cancel", "error")
LOUDNESS = {"start": -25.5, "stop": -27.0, "done": -27.0, "cancel": -26.5, "error": -26.5}

K_SHELF = (1.53512485958697, -2.69169618940638, 1.19839281085285, -1.69065929318241, 0.73248077421585)
K_HIGHPASS = (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621)


def _biquad(x: np.ndarray, s: tuple[float, float, float, float, float]) -> np.ndarray:
    b0, b1, b2, a1, a2 = s
    y = np.empty_like(x)
    z1 = z2 = 0.0
    for n in range(x.size):
        i = x[n]
        out = b0 * i + z1
        z1 = b1 * i - a1 * out + z2
        z2 = b2 * i - a2 * out
        y[n] = out
    return y


def _filter(x: np.ndarray, sections) -> np.ndarray:
    try:
        from scipy.signal import lfilter  # optional speed-up
        for b0, b1, b2, a1, a2 in sections:
            x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
        return x
    except ImportError:
        for s in sections:
            x = _biquad(x, s)
        return x


def _butterworth_bandpass(low: float, high: float, sr: float) -> list[tuple[float, ...]]:
    fs = 2.0
    warped = [2 * fs * math.tan(math.pi * (f / (sr / 2)) / fs) for f in (low, high)]
    wo = math.sqrt(warped[0] * warped[1])
    bw = warped[1] - warped[0]
    half = math.sqrt(0.5)
    low_pass = complex(-half, -half) * complex(bw / 2, 0)
    root = (low_pass * low_pass - complex(wo * wo, 0)) ** 0.5
    if root.imag < 0 and (low_pass * low_pass - complex(wo * wo, 0)).imag >= 0:
        root = -root
    fs2 = complex(2 * fs, 0)
    gain = bw * bw * 16
    sections = []
    for pole in (low_pass + root, low_pass - root):
        digital = (fs2 + pole) / (fs2 - pole)
        distance = abs(fs2 - pole)
        gain /= distance * distance
        sections.append([1.0, 0.0, -1.0, -2 * digital.real, digital.real ** 2 + digital.imag ** 2])
    sections[0][0] *= gain
    sections[0][2] *= gain
    return [tuple(s) for s in sections]


TICK_BAND = _butterworth_bandpass(5000, 14000, SAMPLE_RATE)


class _Noise:
    """SplitMix64 + Box–Muller, same sequence as ToneNoise."""
    MASK = (1 << 64) - 1

    def __init__(self, state: int):
        self.state = state

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & self.MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & self.MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & self.MASK
        return z ^ (z >> 31)

    def uniform(self) -> float:
        return (self.next() >> 11) * 2.0 ** -53

    def normal(self) -> float:
        u1 = 1 - self.uniform()
        u2 = self.uniform()
        return math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * u2)


def _hz(semitones: float) -> float:
    return 440 * 2 ** (semitones / 12)


def _axis(duration: float) -> int:
    return int(duration * SAMPLE_RATE)


def _attack(count: int, milliseconds: float) -> np.ndarray:
    a = np.ones(count)
    k = min(count, max(1, int(milliseconds / 1000 * SAMPLE_RATE)))
    a[:k] = 0.5 - 0.5 * np.cos(np.pi * np.arange(k) / k)
    return a


def _tine(noise: _Noise, freq: float, duration: float, tau: float, amp: float = 1, index: float = 2.2,
          index_tau: float = 0.014, ratio: float = 4, tick: float = 0.25) -> np.ndarray:
    count = _axis(duration)
    t = np.arange(count) / SAMPLE_RATE
    mod = index * np.exp(-t / index_tau) * np.sin(2 * np.pi * freq * ratio * t)
    x = np.sin(2 * np.pi * freq * t + mod) * np.exp(-t / tau)
    if tick != 0:
        white = np.array([noise.normal() for _ in range(count)])
        band = _filter(white, TICK_BAND)
        n = band * np.exp(-t / 0.0007)
        peak = float(np.max(np.abs(n))) if n.size else 0.0
        x = x + tick * n / (peak + 1e-12)
    return amp * x * _attack(count, 1.5)


def _mix(events: list[tuple[float, np.ndarray]], duration: float) -> np.ndarray:
    out = np.zeros(_axis(duration))
    for at, signal in events:
        sig = signal.copy()
        f = min(sig.size // 3, int(0.008 * SAMPLE_RATE))
        if f:
            sig[-f:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(f) / f)
        start = int(at * SAMPLE_RATE)
        n = min(sig.size, out.size - start)
        if n > 0:
            out[start:start + n] += sig[:n]
    return out


def _signature(noise: _Noise) -> dict[str, np.ndarray]:
    d4, bb4, d5, a5, b5, d6 = _hz(-7), _hz(1), _hz(5), _hz(12), _hz(14), _hz(17)
    sounds: dict[str, np.ndarray] = {}
    first, second = _tine(noise, d5, 0.05, 0.02, amp=0.75), _tine(noise, b5, 0.076, 0.026)
    sounds["start"] = _mix([(0, first), (0.04, second)], 0.116)
    first, second = _tine(noise, b5, 0.07, 0.026, amp=0.8), _tine(noise, a5, 0.17, 0.05)
    sounds["stop"] = _mix([(0, first), (0.06, second)], 0.23)
    first, second = _tine(noise, d6, 0.32, 0.08), _tine(noise, a5, 0.32, 0.075, amp=0.45, tick=0)
    sounds["done"] = _mix([(0, first), (0.006, second)], 0.33)
    first, second = _tine(noise, b5, 0.07, 0.025, amp=0.8, index=1.4), _tine(noise, d5, 0.17, 0.045, index=1.2)
    sounds["cancel"] = _mix([(0, first), (0.055, second)], 0.225)
    e1 = _tine(noise, d4, 0.09, 0.03, amp=0.8, index=1, tick=0.15)
    e2 = _tine(noise, d4, 0.19, 0.05, index=1, tick=0.15)
    e3 = _tine(noise, bb4, 0.19, 0.05, amp=0.7, index=1, tick=0)
    sounds["error"] = _mix([(0, e1), (0.09, e2), (0.09, e3)], 0.28)
    return sounds


def max_momentary_loudness(x: np.ndarray) -> float:
    window = int(0.4 * SAMPLE_RATE)
    pad = np.zeros(window)
    weighted = _filter(np.concatenate([pad, x, pad]), [K_SHELF, K_HIGHPASS])
    cumulative = np.concatenate([[0.0], np.cumsum(weighted * weighted)])
    idx = np.arange(0, cumulative.size - window, SAMPLE_RATE // 100)
    loudest = float(np.max((cumulative[idx + window] - cumulative[idx]) / window)) if idx.size else 0.0
    return -0.691 + 10 * math.log10(loudest + 1e-20)


def _soft_limit(x: np.ndarray, ceiling: float = CEILING, knee: float = 0.7) -> np.ndarray:
    k = knee * ceiling
    a = np.abs(x)
    limited = k + (ceiling - k) * np.tanh((a - k) / (ceiling - k))
    return np.where(a > k, np.sign(x) * limited, x)


def _trim_tail(x: np.ndarray) -> np.ndarray:
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    threshold = peak * 10 ** (-60 / 20)
    above = np.nonzero(np.abs(x) > threshold)[0]
    if above.size == 0:
        return x
    y = x[:min(x.size, int(above[-1]) + int(0.010 * SAMPLE_RATE))].copy()
    f = min(y.size // 4, int(0.006 * SAMPLE_RATE))
    if f:
        y[-f:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(f) / f)
    if y.size:
        y[-1] = 0
    return y


def _finish(raw: np.ndarray, target: float) -> np.ndarray:
    x = _trim_tail(raw)
    if x.size == 0:
        return x
    x[0] = 0
    for _ in range(6):
        x = x * 10 ** ((target - max_momentary_loudness(x)) / 20)
        if float(np.max(np.abs(x))) <= CEILING:
            return x
        x = _soft_limit(x)
    return x


@lru_cache(maxsize=1)
def tones() -> dict[str, np.ndarray]:
    """float64 samples per tone (computed once, ~50 ms)."""
    noise = _Noise(6)
    return {name: _finish(raw, LOUDNESS[name]) for name, raw in _signature(noise).items()}


def duration(tone: str) -> float:
    return tones()[tone].size / SAMPLE_RATE


def pcm(tone: str, volume: float = 1.0) -> np.ndarray:
    gain = min(max(volume, 0.0), 1.0)
    return np.round(np.clip(tones()[tone] * gain, -1, 1) * 32767).astype("<i2")


def wav(tone: str, volume: float = 1.0) -> bytes:
    data = pcm(tone, volume).tobytes()
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, SAMPLE_RATE, SAMPLE_RATE * 2, 2, 16) + b"data"
            + struct.pack("<I", len(data)) + data)


class TonePolicy:
    """DictationTonePolicy: a start tone inside the 40 ms chord grace can still be dropped; a sounding one is
    retracted with a 20 ms fade; players are released after 5 minutes idle."""
    CHORD_GRACE = 0.04
    RETRACT_FADE = 0.02
    IDLE_RELEASE = 300.0
