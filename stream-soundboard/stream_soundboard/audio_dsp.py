"""Block DSP and read-and-reset meters. All amplitudes are linear full scale."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


def peak(block: np.ndarray) -> float:
    return float(np.max(np.abs(block), initial=0.0))


@dataclass(frozen=True)
class Level:
    rms: float = 0.0
    peak: float = 0.0
    clipped: bool = False


class Meters:
    def __init__(self):
        self.latest = dict.fromkeys(("MIC", "BGM", "SE", "MIX"), Level())
        self.levels = dict.fromkeys(("MIC", "BGM", "SE", "MIX"), Level())

    def measure(self, name, samples, *, overload=False):
        previous = self.levels[name]
        high = peak(samples)
        rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
        self.latest[name] = Level(rms, high)
        self.levels[name] = Level(
            rms, max(high, previous.peak), overload or high > 1.0 or previous.clipped
        )

    def read(self):
        result = {
            name: Level(self.latest[name].rms, max(item.peak, self.latest[name].peak), item.clipped)
            for name, item in self.levels.items()
        }
        self.levels = dict.fromkeys(result, Level())
        return result


class Limiter:
    """Stereo-linked peak gain with immediate attack and an 80 ms release."""

    def __init__(self, rate):
        self.rate = rate
        self.gain = 1.0

    def process(self, samples, ceiling):
        if ceiling is None:
            self.gain = 1.0
            return np.clip(samples, -1.0, 1.0)
        target = min(1.0, ceiling / max(peak(samples), 1e-12))
        release = math.exp(-len(samples) / (self.rate * 0.08))
        self.gain = min(target, 1.0 - (1.0 - self.gain) * release)
        return np.clip(samples * np.float32(self.gain), -ceiling, ceiling)


@dataclass(frozen=True)
class DynamicsSettings:
    gate: bool = False
    gate_threshold: float = -48.0
    attack_ms: float = 8.0
    release_ms: float = 150.0
    compressor: bool = False
    comp_threshold: float = -12.0
    ratio: float = 3.0
    duck: bool = False
    duck_threshold: float = -35.0
    duck_db: float = 12.0
    duck_release_ms: float = 400.0

    @classmethod
    def from_dict(cls, data):
        data = data if isinstance(data, dict) else {}
        defaults = cls()
        values = {}
        for name, low, high in DYNAMICS_RANGES:
            try:
                value = float(data.get(name, getattr(defaults, name)))
                if math.isfinite(value):
                    values[name] = max(low, min(high, value))
            except (ValueError, TypeError):
                pass
        for name in ("gate", "compressor", "duck"):
            values[name] = data.get(name) is True
        return cls(**values)


DYNAMICS_RANGES = (
    ("gate_threshold", -80, 0),
    ("attack_ms", 1, 200),
    ("release_ms", 5, 2000),
    ("comp_threshold", -60, 0),
    ("ratio", 1, 20),
    ("duck_threshold", -80, 0),
    ("duck_db", 0, 48),
    ("duck_release_ms", 5, 5000),
)


class Dynamics:
    def __init__(self, rate):
        self.rate = rate
        self.settings = DynamicsSettings()
        self.gate_gain = 0.0
        self.duck_gain = 1.0

    def _envelope(self, previous, target, ms, frames):
        end = target + (previous - target) * math.exp(-frames / (ms * 0.001 * self.rate))
        return end, np.linspace(previous, end, frames, dtype=np.float32).reshape(-1, 1)

    def process(self, mic, bgm):
        s = self.settings
        if not (s.gate or s.duck or s.compressor):
            return mic, bgm
        rms = float(np.sqrt(np.mean(mic * mic))) if mic.size else 0.0
        if s.duck:
            target = 10 ** (-s.duck_db / 20) if rms > 10 ** (s.duck_threshold / 20) else 1.0
            ms = 8 if target < self.duck_gain else s.duck_release_ms
            self.duck_gain, env = self._envelope(self.duck_gain, target, ms, len(mic))
            bgm = bgm * env
        if s.gate:
            target = float(rms >= 10 ** (s.gate_threshold / 20))
            ms = s.attack_ms if target > self.gate_gain else s.release_ms
            self.gate_gain, env = self._envelope(self.gate_gain, target, ms, len(mic))
            mic = mic * env
        if s.compressor:
            threshold = 10 ** (s.comp_threshold / 20)
            amplitude = np.max(np.abs(mic), axis=1, keepdims=True)
            gain = np.maximum(amplitude / threshold, 1.0) ** (1.0 / s.ratio - 1.0)
            mic = mic * gain
        return mic, bgm
