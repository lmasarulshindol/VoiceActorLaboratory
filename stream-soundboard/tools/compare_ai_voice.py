"""CPU voice-conversion lab. No live microphone or network service is started.
Only a user-configured local REST server or local trusted engine is called.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from math import gcd

ENGINES = ("beatrice", "llvc", "meanvc2", "rvc")


def resample(audio, source_rate, rate):
    g = gcd(source_rate, rate)
    return resample_poly(audio, rate//g, source_rate//g, axis=0).astype(np.float32) if source_rate != rate else audio


def existing(value, label, directory=False):
    path = Path(value).expanduser().resolve()
    if not (path.is_dir() if directory else path.is_file()):
        raise FileNotFoundError(f"{label}: {path}")
    return path


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Redirects are not allowed for voice audio")


def local_rest(audio, rate, cfg):
    """w-okada /test PCM16 protocol. Server rate/model must be set by operator."""
    url = cfg["url"]
    parts = urlsplit(url)
    if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1")
            or parts.username or parts.password or parts.path != "/test"
            or parts.query or parts.fragment or parts.port is None):
        raise ValueError("Only explicit loopback http://127.0.0.1:PORT/test is supported")
    block = int(cfg.get("block_frames", 4800))
    if not 128 <= block <= rate or not 8000 <= rate <= 48000:
        raise ValueError("Invalid server rate/block")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    output = []
    times = []
    for i, start in enumerate(range(0, len(audio), block)):
        chunk = audio[start:start+block]
        pcm = np.round(np.clip(chunk, -1, 1)*32767).astype("<i2")
        pcm = np.pad(pcm, (0, block-len(pcm)))
        body = json.dumps({"timestamp": i, "buffer": base64.b64encode(pcm.tobytes()).decode("ascii")})
        req = urllib.request.Request(url, data=body.encode(), headers={"Content-Type":"application/json"})
        tick = time.perf_counter()
        with opener.open(req, timeout=10) as response:
            payload = json.loads(response.read(4*block+8192))
        times.append(time.perf_counter()-tick)
        if payload["timestamp"] != i:
            raise ValueError("Server response timestamp mismatch")
        raw = base64.b64decode(payload["changedVoiceBase64"], validate=True)
        if len(raw) != block*2:
            raise ValueError("Server output length mismatch; verify sample rate and block size")
        output.append(np.frombuffer(raw, "<i2").astype(np.float32)/32768)
    return np.concatenate(output)[:len(audio)], times


def run_command(cmd, cwd, env):
    result = subprocess.run([str(x) for x in cmd], cwd=cwd, env=env,
                            capture_output=True, text=True, errors="replace", timeout=900)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-2000:])


def file_engine(name, cfg, source, output):
    root = existing(cfg["repo"], "engine repository", True)
    python = existing(cfg["python"], "engine python")
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    if name == "meanvc2":
        target = existing(cfg["target_wav"], "consented target reference")
        script = existing(root/"runtime/run_rt.py", "MeanVC2 script")
        run_command([python, script, "--mode", "file", "--device", "cpu", "--model", "40ms",
                     "--target-spk", target, "--input", source, "--output", output], root, env)
    else:
        checkpoint = existing(cfg["checkpoint"], "trusted LLVC checkpoint")
        config = existing(cfg["config"], "LLVC configuration")
        script = existing(root/"infer.py", "LLVC script")
        with tempfile.TemporaryDirectory() as d:
            run_command([python, script, "-p", checkpoint, "-c", config, "-f", source,
                         "-o", d, "-s"], root, env)
            wavs = list(Path(d).rglob("*.wav"))
            if len(wavs) != 1:
                raise ValueError("Expected exactly one LLVC output WAV")
            output.write_bytes(wavs[0].read_bytes())
    return []


def convert(name, cfg, audio, rate, source, output):
    if cfg.get("transport") == "rest":
        if name not in ("beatrice", "rvc"):
            raise ValueError("REST transport is only supported for Beatrice/RVC")
        server_rate = int(cfg["rate"])
        converted, times = local_rest(resample(audio, rate, server_rate), server_rate, cfg)
        sf.write(output, converted, server_rate, subtype="FLOAT")
        return times
    if name in ("llvc", "meanvc2"):
        return file_engine(name, cfg, source, output)
    if name == "beatrice" and cfg.get("transport") == "vst3":
        # Optional host; never part of the core distribution.
        from pedalboard import load_plugin
        plugin = load_plugin(str(existing(cfg["plugin"], "Beatrice VST3", directory=Path(cfg["plugin"]).is_dir())))
        for key, value in cfg.get("parameters", {}).items():
            if key not in plugin.parameters:
                raise ValueError(f"Unknown VST3 parameter: {key}")
            setattr(plugin, key, value)
        # User must configure a valid model. Plugin may return silence without one.
        converted = plugin(audio[None, :], rate, reset=True)
        sf.write(output, np.asarray(converted).T, rate, subtype="FLOAT")
        return []
    raise ValueError("Unsupported transport; configure local REST or VST3")


def compare(source, configuration, directory):
    directory.mkdir(parents=True, exist_ok=True)
    x, rate = sf.read(source, dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if not len(x) or not np.isfinite(x).all() or np.max(np.abs(x)) < 1e-5:
        raise ValueError("Supply non-silent finite speech WAV")
    with tempfile.TemporaryDirectory() as d:
        mono = Path(d)/"source.wav"
        sf.write(mono, x, rate, subtype="FLOAT")
        results = {}
        for name in ENGINES:
            cfg = configuration.get(name)
            if not cfg or not cfg.get("enabled", False):
                results[name] = {"status":"not_configured"}
                continue
            out = directory/f"{name}.wav"
            out.unlink(missing_ok=True)
            start = time.perf_counter()
            try:
                times = convert(name, cfg, x, rate, mono, out)
                elapsed = time.perf_counter()-start
                y, yr = sf.read(out, dtype="float32", always_2d=True)
                if not len(y) or not np.isfinite(y).all() or np.max(np.abs(y)) < 1e-5:
                    raise ValueError("Empty, nonfinite or silent conversion")
                results[name] = {
                    "status":"converted_unverified", "wall_seconds":round(elapsed,4),
                    "wall_rtf":round(elapsed/(len(x)/rate),4),
                    "output_rate":yr, "output_seconds":round(len(y)/yr,4),
                    "peak":float(np.max(np.abs(y))),
                    "chunk_p95_ms":round(float(np.percentile(times,95))*1000,4) if times else None,
                    "output":str(out), "model_label":cfg.get("model_label","operator-selected"),
                }
            except Exception as exc:
                out.unlink(missing_ok=True)
                results[name] = {"status":"failed", "error":str(exc)}
    report = {"source_seconds":len(x)/rate, "source_rate":rate,
              "note":"Wall RTF includes setup/I/O, not end-to-end live latency; listening required.",
              "engines":results}
    (directory/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    report = compare(args.source.resolve(), json.loads(args.config.read_text(encoding="utf-8-sig")), args.output.resolve())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(r["status"] != "converted_unverified" for r in report["engines"].values()))


if __name__ == "__main__":
    sys.exit(main())
