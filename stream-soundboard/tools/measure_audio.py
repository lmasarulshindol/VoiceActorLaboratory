"""Reproduce software-only timing and signal measurements; no audio device is opened."""

import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_soundboard.audio_cache import AudioCache
from stream_soundboard.audio_dsp import DynamicsSettings, Limiter
from stream_soundboard.audio_mixer import AudioMixer


def summary(values):
    return dict(
        n=len(values),
        min_ms=round(min(values), 4),
        median_ms=round(statistics.median(values), 4),
        p95_ms=round(float(np.percentile(values, 95)), 4),
        max_ms=round(max(values), 4),
    )


def benchmark(minutes, repeats):
    rate, block = 48000, 1024
    mic = np.zeros((block, 1), np.float32)
    mixer = AudioMixer(rate, 2, block)
    tone = np.sin(np.arange(rate) * 2 * np.pi * 1000 / rate).astype(np.float32)
    cache = AudioCache()
    reads, warm, stops = [], [], []
    try:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tone.wav"
            sf.write(path, 0.25 * tone, rate, subtype="FLOAT")
            for _ in range(repeats):
                cold = AudioCache()
                start = time.perf_counter_ns()
                cold.request(cold.key(path, rate, 2)).result()
                elapsed = (time.perf_counter_ns() - start) / 1e6
                reads.append(elapsed)
                cold.close()
            key = cache.key(path, rate, 2)
            samples = cache.request(key).result()
            for _ in range(repeats):
                start = time.perf_counter_ns()
                mixer.play(cache.request(key).result())
                out = mixer._mix_block(mic)
                warm.append((time.perf_counter_ns() - start) / 1e6)
                assert out.max() > 0.2
                start = time.perf_counter_ns()
                mixer.stop_all_playback()
                out = mixer._mix_block(mic)
                stops.append((time.perf_counter_ns() - start) / 1e6)
                assert not out.any()
        for kind in ("bgm", "se", "se"):
            mixer.play(samples, kind=kind, loop=True)
        mixer.dynamics.settings = DynamicsSettings(gate=True, compressor=True, duck=True)
        mic[:] = 0.12
        count = round(minutes * 60 * rate / block)
        durations = []
        peak = 0.0
        start_cpu, start_wall = time.process_time(), time.perf_counter()
        for _ in range(count):
            start = time.perf_counter_ns()
            out = mixer._mix_block(mic)
            durations.append((time.perf_counter_ns() - start) / 1e6)
            peak = max(peak, float(np.max(np.abs(out))))
        wall, cpu = time.perf_counter() - start_wall, time.process_time() - start_cpu
        # A coherent sine hit with constant over-ceiling gain. Remove DC and fundamental for residual.
        limited = Limiter(rate).process(2 * tone, 0.9)
        spectrum = np.abs(np.fft.rfft(limited.astype(np.float64))) ** 2
        fundamental = spectrum[1000]
        spectrum[[0, 1000]] = 0.0
        return {
            "backend": "offline NumPy mixer blocks; no PortAudio stream, driver, microphone or operator",
            "python": platform.python_version(),
            "os": platform.system() + " " + platform.machine(),
            "numpy": np.__version__,
            "sample_rate_hz": rate,
            "output_channels": 2,
            "block_frames": block,
            "seed_signal": "1 kHz float32 WAV, 1 second, peak 0.25",
            "cold_decode_to_ready": summary(reads),
            "warm_cache_to_first_rendered_block": summary(warm),
            "stop_to_first_silent_rendered_block": summary(stops),
            "accelerated_audio": {
                "audio_minutes": minutes,
                "blocks": count,
                "wall_seconds": round(wall, 3),
                "process_cpu_seconds": round(cpu, 3),
                "block_timing": summary(durations),
                "blocks_over_21_33ms": sum(n > 1000 * block / rate for n in durations),
                "max_output": round(peak, 6),
            },
            "software_limiter": {
                "ceiling": 0.9,
                "sine_peak": round(float(np.max(np.abs(limited))), 7),
                "sine_thd_plus_noise_db": round(
                    float(10 * np.log10(spectrum.sum() / fundamental)), 2
                ),
                "lookahead_frames": 0,
            },
        }
    finally:
        cache.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, default=60)
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args()
    if args.minutes < 1 or args.repeats < 1:
        parser.error("minutes and repeats must be positive")
    print(json.dumps(benchmark(args.minutes, args.repeats), indent=2, ensure_ascii=False))
