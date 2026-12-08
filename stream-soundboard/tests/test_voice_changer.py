"""VoiceChanger のテスト。"""

from __future__ import annotations

import numpy as np

from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.voice_changer import VoiceChanger, clamp_semitones


def _pulses(freq: float, sr: int = 48000, seconds: float = 1.0) -> np.ndarray:
    """声帯のパルス列。周期を変えれば高さが変わる。"""
    n = int(sr * seconds)
    y = np.zeros(n, dtype=np.float64)
    period = max(1, int(round(sr / freq)))
    y[::period] = 1.0
    decay = np.exp(-np.arange(period, dtype=np.float64) / (period * 0.12))
    y = np.convolve(y, decay)[:n]
    peak = float(np.max(np.abs(y))) + 1e-8
    return (0.5 * y / peak).astype(np.float32)


def _sine(freq: float, sr: int = 48000, seconds: float = 1.0) -> np.ndarray:
    t = np.arange(int(sr * seconds), dtype=np.float32) / sr
    return (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _peak_hz(samples: np.ndarray, sr: int = 48000) -> float:
    window = np.hanning(samples.shape[0]).astype(np.float32)
    spec = np.abs(np.fft.rfft(samples * window))
    freqs = np.fft.rfftfreq(samples.shape[0], 1.0 / sr)
    return float(freqs[int(np.argmax(spec[1:]) + 1)])


def _vowel(f0: float, formant_hz: float, sr: int = 48000, seconds: float = 1.0) -> np.ndarray:
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float64) / sr
    y = np.zeros(n, dtype=np.float64)
    k = 1
    while k * f0 < 4000:
        freq = k * f0
        amp = np.exp(-((freq - formant_hz) / 180.0) ** 2)
        y += amp * np.sin(2 * np.pi * freq * t)
        k += 1
    y *= 0.4 / (np.max(np.abs(y)) + 1e-8)
    return y.astype(np.float32)


def _envelope_peak(samples: np.ndarray, sr: int) -> float:
    seg = np.asarray(samples, dtype=np.float64)
    spec = np.abs(np.fft.rfft(seg * np.hanning(seg.shape[0])))
    cep = np.fft.irfft(np.log(spec + 1e-8), n=seg.shape[0])
    env_cep = np.zeros_like(cep)
    keep = 40
    env_cep[0] = cep[0]
    env_cep[1:keep] = cep[1:keep]
    env_cep[-keep + 1 :] = cep[-keep + 1 :]
    env = np.exp(np.fft.rfft(env_cep).real)
    freqs = np.fft.rfftfreq(seg.shape[0], 1.0 / sr)
    mask = freqs > 250
    return float(freqs[mask][int(np.argmax(env[mask]))])


def _f0(samples: np.ndarray, sr: int, max_hz: float = 300.0) -> float:
    seg = np.asarray(samples, dtype=np.float64)
    seg = seg - np.mean(seg)
    corr = np.correlate(seg, seg, mode="full")[seg.shape[0] - 1 :]
    lo, hi = int(sr / max_hz), int(sr / 70)
    lag = lo + int(np.argmax(corr[lo:hi]))
    return float(sr / lag)


def _process_blocks(vc: VoiceChanger, samples: np.ndarray, block: int = 1024) -> np.ndarray:
    out = np.empty_like(samples)
    for i in range(0, samples.shape[0], block):
        chunk = samples[i : i + block]
        out[i : i + block] = vc.process(chunk)
    return out


class TestVoiceChanger:
    def test_無効なら入力のまま(self):
        vc = VoiceChanger()
        src = _sine(200, seconds=0.1)
        out = vc.process(src)
        assert np.allclose(out, src)

    def test_1オクターブ上は約2倍の周波数(self):
        sr = 48000
        vc = VoiceChanger(sample_rate=sr)
        vc.configure(enabled=True, semitones=12, mode="pitch")
        out = _process_blocks(vc, _pulses(200, sr=sr))
        heard = _f0(out[sr // 2 : sr // 2 + 8192], sr, max_hz=500)
        assert 330 <= heard <= 480

    def test_1オクターブ下は約半分の周波数(self):
        sr = 48000
        vc = VoiceChanger(sample_rate=sr)
        vc.configure(enabled=True, semitones=-12, mode="pitch")
        out = _process_blocks(vc, _pulses(200, sr=sr))
        heard = _f0(out[sr // 2 : sr // 2 + 8192], sr)
        assert 80 <= heard <= 130

    def test_音程を上げても母音の響きは大きく動かない(self):
        sr = 48000
        vc = VoiceChanger(sample_rate=sr)
        vc.configure(enabled=True, semitones=5, mode="pitch", formant=0)
        src = _vowel(f0=140, formant_hz=800, sr=sr)
        out = _process_blocks(vc, src)
        mid = slice(sr // 2, sr // 2 + 8192)
        assert _f0(out[mid], sr) > _f0(src[mid], sr) * 1.2
        assert abs(_envelope_peak(out[mid], sr) - _envelope_peak(src[mid], sr)) < 300

    def test_ロボットは入力と違う(self):
        vc = VoiceChanger()
        vc.configure(enabled=True, semitones=0, mode="robot")
        src = _sine(200, seconds=0.2)
        out = vc.process(src)
        assert out.shape == src.shape
        assert not np.allclose(out, src)

    def test_声質を上げても高さを保つ(self):
        sr = 48000
        vc = VoiceChanger(sample_rate=sr)
        vc.configure(enabled=True, semitones=0, mode="pitch", formant=12)
        src = _vowel(f0=140, formant_hz=700, sr=sr)
        out = _process_blocks(vc, src)
        mid = slice(sr // 2, sr // 2 + 4096)
        assert 110 <= _f0(out[mid], sr) <= 175
        moved = _envelope_peak(out[mid], sr)
        assert moved > _envelope_peak(src[mid], sr) + 200

    def test_半音は12で頭打ち(self):
        assert clamp_semitones(20) == 12
        assert clamp_semitones(-20) == -12


class TestVoiceConfig:
    def test_保存して読める(self, tmp_path):
        path = tmp_path / "voice.json"
        store = ConfigStore(path)
        store.load()
        store.set_voice_enabled(True)
        store.set_voice_semitones(15)
        store.set_voice_formant(-8)
        store.set_voice_mode("robot")
        store.save()
        again = ConfigStore(path)
        again.load()
        assert again.state.voice_enabled is True
        assert again.state.voice_semitones == 12
        assert again.state.voice_formant == -8
        assert again.state.voice_mode == "robot"


class TestMixerVoice:
    def test_無効時はマイクがそのまま(self):
        mixer = AudioMixer(sample_rate=48000, channels=1, blocksize=8)
        mixer.set_voice(enabled=False, semitones=12, mode="pitch")
        mic = np.full(8, 0.25, dtype=np.float32)
        out = mixer._mix_block(mic)
        assert np.allclose(out.ravel(), 0.25)

    def test_有効でもBGMのサンプルは変えない(self):
        mixer = AudioMixer(sample_rate=48000, channels=1, blocksize=8)
        mixer.set_mic_volume(0.0)
        mixer.set_voice(enabled=True, semitones=12, mode="robot")
        mixer.play(np.full(8, 0.4, dtype=np.float32), kind="bgm")
        out = mixer._mix_block(np.zeros(8, dtype=np.float32))
        assert np.allclose(out.ravel(), 0.4)
