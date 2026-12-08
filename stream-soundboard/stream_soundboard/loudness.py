"""Offline mono/stereo K-weighted gated loudness and bounded normalization."""
from __future__ import annotations

import math
import tempfile

import numpy as np
from scipy.signal import sosfilt


def k_weighting(rate):
    # BS.1770-style pre-filter and RLB high-pass, bilinear transform.
    k = math.tan(math.pi * 1681.974450955533 / rate)
    q = 0.7071752369554196
    vh = 10 ** (3.999843853973347 / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k*k
    shelf = [(vh + vb*k/q + k*k)/a0, 2*(k*k-vh)/a0,
             (vh-vb*k/q+k*k)/a0, 1, 2*(k*k-1)/a0, (1-k/q+k*k)/a0]
    k = math.tan(math.pi * 38.13547087602444 / rate)
    q = 0.5003270373238773
    a0 = 1 + k/q + k*k
    highpass = [1, -2, 1, 1, 2*(k*k-1)/a0, (1-k/q+k*k)/a0]
    return np.asarray([shelf, highpass], dtype=np.float64)


def measure(data, rate):
    """Return integrated loudness estimate (LUFS) and sample peak.

    400 ms blocks with 100 ms hop, absolute -70 LUFS and relative -10 LU gates.
    Shorter signals use their whole duration without the 400 ms window.
    This is not a certified meter or a true-peak measurement.
    """
    if rate < 4000:
        raise ValueError("ラウドネス測定には4 kHz以上が必要です")
    audio = np.asarray(data)
    if audio.ndim == 1:
        audio = audio[:, None]
    if audio.ndim != 2 or audio.shape[1] not in (1, 2):
        raise ValueError("モノラル・ステレオのみ対応")
    sos = k_weighting(rate)
    zi = np.zeros((len(sos), 2, audio.shape[1]))
    hop = max(1, round(rate * 0.1))
    energies = []
    total_energy = 0.0
    peak = 0.0
    for start in range(0, len(audio), hop * 64):
        block = audio[start:start + hop * 64]
        if not np.isfinite(block).all():
            raise ValueError("音源に非有限値があります")
        peak = max(peak, float(np.max(np.abs(block), initial=0)))
        filtered, zi = sosfilt(sos, block, axis=0, zi=zi)
        power = np.sum(filtered * filtered, axis=1)
        total_energy += float(power.sum())
        n = len(power) // hop
        if n:
            energies.extend(power[:n*hop].reshape(n, hop).mean(axis=1))
    if len(energies) >= 4:
        blocks = np.convolve(energies, np.ones(4) / 4, mode="valid")
    elif len(audio):
        blocks = np.array([total_energy / len(audio)])
    else:
        return -math.inf, peak
    absolute = blocks[blocks >= 10 ** ((-70 + 0.691) / 10)]
    if not len(absolute):
        return -math.inf, peak
    gated = absolute[absolute >= absolute.mean() / 10]
    return -0.691 + 10 * math.log10(float(gated.mean())), peak


def normalization_gain(data, rate, target=-18.0):
    loudness, peak = measure(data, rate)
    if not math.isfinite(loudness) or peak <= 0:
        return 1.0
    requested = 10 ** (min(12.0, target - loudness) / 20)
    return min(requested, 10 ** (-1 / 20) / peak)


def normalize(data, rate, target=-18.0):
    """Apply constant gain outside playback. Keep long files disk-backed."""
    gain = normalization_gain(data, rate, target)
    if abs(gain - 1.0) < 1e-7:
        return data
    if isinstance(data, np.memmap):
        with tempfile.TemporaryFile() as pcm:
            for start in range(0, len(data), 65536):
                pcm.write((data[start:start + 65536] * np.float32(gain)).astype("float32").tobytes())
            result = np.memmap(pcm, dtype="float32", mode="r", shape=data.shape)
    else:
        result = data * np.float32(gain)
    result.flags.writeable = False
    return result
