"""Offline Phase 5 callback benchmark. No device, driver or real-time scheduling.

Timings are descriptive on shared CI runners, not hard pass/fail latency limits.
Signal integrity, emergency stop and monitor separation are checked as assertions.
"""
import argparse
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import scipy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measure_audio import summary
from stream_soundboard.audio_dsp import DynamicsSettings
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.mic_effects import MicEffectsSettings

RATE = 48000


def run_case(block, seconds, effects, voice=False):
    mixer = AudioMixer(RATE, 2, block)
    mixer.ceiling = .9
    # Use the actual callback paths but replace the hardware stream.
    mixer._monitor_stream = object()
    if effects:
        mixer.dynamics.settings = DynamicsSettings(gate=True, compressor=True, duck=True)
        mixer.mic_effects.settings = MicEffectsSettings(
            eq=True, low_db=2, mid_db=1, high_db=-1, noise=True, deess=True)
    if voice:
        mixer.set_voice(enabled=True, semitones=3, mode="pitch", formant=2)
    t = np.arange(RATE)/RATE
    tone = (.18*np.sin(2*np.pi*440*t)).astype(np.float32)
    for kind in ("bgm", "se", "se"):
        mixer.play(tone, kind=kind, loop=True)
    rng = np.random.default_rng(20261208)
    quiet = rng.normal(0, .001, (block, 1)).astype(np.float32)
    mic = (.1*np.sin(2*np.pi*220*np.arange(block)/RATE)).astype(np.float32)[:, None] + quiet
    out = np.empty((block, 2), dtype=np.float32)
    monitor = np.empty_like(out)

    def callback(signal):
        mixer._stream_callback(signal, out, block, None, None)
        mixer._monitor_callback(monitor, block, None, None)

    # First block includes filter setup. Train the noise estimator in silence.
    start = time.perf_counter_ns()
    callback(quiet)
    cold = (time.perf_counter_ns()-start)/1e6
    for _ in range(max(1, round(RATE/block))):
        callback(quiet)
    count = max(1, round(seconds*RATE/block))
    durations = []
    peak = 0.0
    bad = 0
    start = time.perf_counter()
    for i in range(count):
        signal = quiet if i % 19 == 0 else mic
        stamp = time.perf_counter_ns()
        callback(signal)
        durations.append((time.perf_counter_ns()-stamp)/1e6)
        peak = max(peak, float(np.max(np.abs(out))), float(np.max(np.abs(monitor))))
        bad += not (np.isfinite(out).all() and np.isfinite(monitor).all())
    elapsed = time.perf_counter()-start
    assert bad == 0 and peak <= .900001
    assert mixer.monitor_dropped_frames == 0
    mixer.stop_all_playback()
    callback(mic)
    assert not monitor.any(), "emergency stop must clear application audio"
    deadline = block/RATE*1000
    return {
        "block_frames": block, "deadline_ms": round(deadline, 4),
        "effects": effects, "voice_changer": voice,
        "audio_seconds": round(count*block/RATE, 4),
        "elapsed_seconds": round(elapsed, 4), "first_block_ms": round(cold, 4),
        "timing": summary(durations),
        "over_deadline": sum(x > deadline for x in durations),
        "peak": round(peak, 6), "nonfinite_blocks": bad,
        "monitor_dropped_frames": mixer.monitor_dropped_frames,
        "panic_monitor_silent": True,
    }


def benchmark(minutes, seconds):
    cases = []
    for block in (128, 256, 512, 1024, 2048):
        for effects, voice in ((False, False), (True, False), (True, True)):
            cases.append(run_case(block, seconds, effects, voice))
    # Voice changer is included in short cases; full DSP soak excludes it.
    soak = run_case(1024, minutes*60, True)
    return {
        "environment": {"os": platform.platform(), "python": platform.python_version(),
                        "numpy": np.__version__, "scipy": scipy.__version__},
        "method": "offline main + monitor callback; accelerated, no audio hardware",
        "sample_rate": RATE, "channels": 2, "cases": cases, "soak": soak,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, default=60)
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.minutes < 1 or args.seconds <= 0:
        parser.error("duration must be positive")
    result = json.dumps(benchmark(args.minutes, args.seconds), indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result + "\n", encoding="utf-8")
    print(result)
