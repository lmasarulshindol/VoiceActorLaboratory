"""Optional streaming microphone EQ, adaptive noise attenuation and de-essing."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.signal import butter, sosfilt


RANGES = (
    ("low_db", -12, 12), ("mid_db", -12, 12), ("high_db", -12, 12),
    ("noise_threshold", -65, -25), ("noise_reduction", 0, 18),
    ("deess_threshold", -45, -10), ("deess_reduction", 0, 12),
)


@dataclass(frozen=True)
class MicEffectsSettings:
    eq: bool = False
    low_db: float = 0.0
    mid_db: float = 0.0
    high_db: float = 0.0
    noise: bool = False
    noise_threshold: float = -45.0
    noise_reduction: float = 9.0
    deess: bool = False
    deess_threshold: float = -28.0
    deess_reduction: float = 6.0

    @classmethod
    def from_dict(cls, raw):
        raw = raw if isinstance(raw, dict) else {}
        values = {k: raw.get(k) is True for k in ("eq", "noise", "deess")}
        for key, lo, hi in RANGES:
            try:
                value = float(raw.get(key, getattr(cls(), key)))
                if math.isfinite(value):
                    values[key] = max(lo, min(hi, value))
            except (TypeError, ValueError, OverflowError):
                pass
        return cls(**values)


def biquad(rate, frequency, gain, kind):
    """RBJ shelving/peaking EQ, Q=0.8, shelf slope=1."""
    a = 10 ** (gain / 40)
    w = 2 * math.pi * min(frequency, rate * .45) / rate
    c, s = math.cos(w), math.sin(w)
    if kind == "peak":
        alpha = s / 1.6
        b = [1 + alpha*a, -2*c, 1-alpha*a]
        d = [1+alpha/a, -2*c, 1-alpha/a]
    else:
        t = math.sqrt(2*a)*s
        if kind == "low":
            b = [a*((a+1)-(a-1)*c+t), 2*a*((a-1)-(a+1)*c), a*((a+1)-(a-1)*c-t)]
            d = [(a+1)+(a-1)*c+t, -2*((a-1)+(a+1)*c), (a+1)+(a-1)*c-t]
        else:
            b = [a*((a+1)+(a-1)*c+t), -2*a*((a-1)+(a+1)*c), a*((a+1)+(a-1)*c-t)]
            d = [(a+1)-(a-1)*c+t, 2*((a-1)-(a+1)*c), (a+1)-(a-1)*c-t]
    return np.asarray([*b, *d], dtype=np.float64) / d[0]


def power(x):
    return float(np.mean(np.square(x, dtype=np.float64))) if x.size else 0.0


class MicEffects:
    """One callback owns filter histories. UI swaps a frozen settings snapshot."""
    def __init__(self, rate, settings=None):
        self.rate = rate
        self.settings = settings or MicEffectsSettings()
        self._active = None

    def _setup(self, s, channels):
        self._active = (s, channels)
        self._filters = {}
        if s.eq:
            self._filters["eq"] = np.stack([
                biquad(self.rate, 120, s.low_db, "low"),
                biquad(self.rate, 1500, s.mid_db, "peak"),
                biquad(self.rate, 6000, s.high_db, "high"),
            ])
        if s.noise:
            self._filters["low"] = butter(2, min(300, self.rate*.2), fs=self.rate, output="sos")
            self._filters["mid"] = butter(2, min(3500, self.rate*.45), fs=self.rate, output="sos")
        if s.deess:
            self._filters["sibilance"] = butter(2, min(5000, self.rate*.4), fs=self.rate, output="sos")
        self._zi = {k: np.zeros((len(v), 2, channels)) for k, v in self._filters.items()}
        self._floor = None
        self._noise_gain = np.ones(3)
        self._deess_gain = 1.0

    def _filter(self, name, x):
        y, self._zi[name] = sosfilt(self._filters[name], x, axis=0, zi=self._zi[name])
        return y

    def _smooth(self, previous, target, length, attack, release):
        ms = attack if target < previous else release
        end = target + (previous-target)*math.exp(-length/(self.rate*ms*.001))
        return end, np.linspace(previous, end, length, dtype=np.float32)[:, None]

    def process(self, samples):
        s = self.settings
        if not (s.eq or s.noise or s.deess) or not samples.size:
            self._active = None
            return samples
        one_dim = samples.ndim == 1
        x = samples[:, None] if one_dim else samples
        if self._active != (s, x.shape[1]):
            self._setup(s, x.shape[1])
        n = len(x)
        if s.noise:
            low = self._filter("low", x)
            mid = self._filter("mid", x)
            bands = (low, mid-low, x-mid)
            levels = np.array([power(b) for b in bands])
            # Learn only from low-level blocks, not loud speech. Until a quiet
            # reference is observed, pass audio without attenuation.
            if power(x) <= 10 ** (s.noise_threshold/10):
                if self._floor is None:
                    self._floor = levels.copy()
                else:
                    alpha = 1-math.exp(-n/(self.rate*.7))
                    self._floor += alpha*(levels-self._floor)
            if self._floor is not None:
                minimum = 10 ** (-s.noise_reduction/20)
                targets = np.clip(1-self._floor/np.maximum(levels, 1e-15), minimum, 1)
                y = np.zeros_like(x, dtype=np.float64)
                for i, (band, target) in enumerate(zip(bands, targets)):
                    self._noise_gain[i], envelope = self._smooth(
                        self._noise_gain[i], float(target), n, 40, 12)
                    y += band*envelope
                x = y
        if s.eq:
            x = self._filter("eq", x)
        if s.deess:
            low = self._filter("sibilance", x)
            high = x-low
            high_power = power(high)
            threshold = 10 ** (s.deess_threshold/10)
            # Reduce only a sibilant-dominant high-frequency component.
            if high_power > threshold and high_power > .18*power(x):
                excess_db = 10*math.log10(high_power/threshold)
                target = 10 ** (-min(s.deess_reduction, excess_db*.6)/20)
            else:
                target = 1.0
            self._deess_gain, envelope = self._smooth(self._deess_gain, target, n, 5, 90)
            x = low + high*envelope
        x = x.astype(np.float32, copy=False)
        return x[:, 0] if one_dim else x
