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
        self.levels = dict.fromkeys(("MIC", "BGM", "SE", "MIX"), Level())

    def measure(self, name, samples, *, overload=False):
        previous = self.levels[name]
        high = peak(samples)
        rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size else 0.0
        self.levels[name] = Level(rms, max(high, previous.peak),
                                  overload or high > 1.0 or previous.clipped)

    def read(self):
        result = self.levels.copy()
        self.levels = {name: Level(level.rms) for name, level in result.items()}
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

