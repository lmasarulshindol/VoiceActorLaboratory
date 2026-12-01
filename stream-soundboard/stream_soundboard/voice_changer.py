"""マイク用のリアルタイム・ボイスチェンジャー。

音程と声質（喉の響き）を別々に動かす。音程だけだと自分の声が
高くなったり低くなったりするだけなので、声質をずらして別人に寄せる。
ロボットはリングモジュレーション。BGM / SE には掛けない。
"""

from __future__ import annotations

import math
import threading

import numpy as np

# key, 表示名, 音程半音, 声質半音, mode, enabled
# 声質がマイナスだと喉が太く、プラスだと細くなる。
VOICE_PRESETS: tuple[tuple[str, str, float, float, str, bool], ...] = (
    ("off", "オフ", 0.0, 0.0, "pitch", False),
    ("low", "低め", -3.0, -5.0, "pitch", True),
    ("high", "高め", 3.0, 4.0, "pitch", True),
    ("thick", "太め", 0.0, -6.0, "pitch", True),
    ("thin", "細め", 0.0, 5.0, "pitch", True),
    ("child", "子供", 7.0, 6.0, "pitch", True),
    ("robot", "ロボット", 0.0, 0.0, "robot", True),
)

_MIN_SEMITONES = -12.0
_MAX_SEMITONES = 12.0


def clamp_semitones(value: float) -> float:
    """音程を -12〜+12 半音に収める。"""
    return float(max(_MIN_SEMITONES, min(_MAX_SEMITONES, float(value))))


def normalize_voice_mode(value: object) -> str:
    mode = str(value or "pitch").strip().lower()
    return mode if mode in ("pitch", "robot") else "pitch"


class VoiceChanger:
    """ブロック単位でマイク音声を加工する。"""

    def __init__(self, sample_rate: int = 48000, window: int = 2048) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate は正の整数である必要があります")
        if window < 256:
            raise ValueError("window は 256 以上である必要があります")
        self.sample_rate = int(sample_rate)
        self.window = int(window)
        self.enabled = False
        self.semitones = 0.0
        self.formant = 0.0
        self.mode = "pitch"
        self._lock = threading.Lock()
        self._buf = np.zeros(self.window, dtype=np.float32)
        self._write = 0
        self._phase = 0.0
        self._robot_phase = 0.0
        self._robot_hz = 42.0
        self._formant = _EnvelopeShifter(sample_rate=self.sample_rate)

    def reset(self) -> None:
        """内部バッファを消す。"""
        self._buf.fill(0.0)
        self._write = 0
        self._phase = 0.0
        self._robot_phase = 0.0
        self._formant.reset()

    def configure(
        self,
        *,
        enabled: bool,
        semitones: float,
        mode: str,
        formant: float = 0.0,
    ) -> None:
        """有効・音程・声質・種類をまとめて設定する。"""
        mode = normalize_voice_mode(mode)
        semitones = clamp_semitones(semitones)
        formant = clamp_semitones(formant)
        with self._lock:
            switched = bool(enabled) != self.enabled or mode != self.mode
            big_pitch = abs(semitones - self.semitones) >= 1.0
            self.enabled = bool(enabled)
            self.semitones = semitones
            self.formant = formant
            self.mode = mode
            if switched or big_pitch:
                self._buf.fill(0.0)
                self._write = 0
                self._phase = 0.0
                self._robot_phase = 0.0
            if switched:
                self._formant.reset()

    def process(self, samples: np.ndarray) -> np.ndarray:
        """マイクブロックを加工して同じ shape で返す。無効時はそのまま。"""
        audio = np.asarray(samples, dtype=np.float32)
        if audio.size == 0:
            return audio
        with self._lock:
            if not self.enabled:
                return audio
            if audio.ndim == 1:
                mono = audio
                channels = 0
            else:
                mono = (
                    audio[:, 0]
                    if audio.shape[1] == 1
                    else np.mean(audio, axis=1, dtype=np.float32)
                )
                channels = int(audio.shape[1])
            if self.mode == "robot":
                out = self._robot(mono)
            else:
                correction = self._formant_correction()
                if abs(self.semitones) < 0.05 and abs(correction - 1.0) < 0.015:
                    return audio
                out = mono
                if abs(self.semitones) >= 0.05:
                    out = self._pitch(out)
                if abs(correction - 1.0) >= 0.015:
                    out = self._formant.process(out, correction)
        if channels == 0:
            return out
        if channels == 1:
            return out.reshape(-1, 1)
        return np.repeat(out.reshape(-1, 1), channels, axis=1)

    def _formant_correction(self) -> float:
        """声質だけを狙った倍率。音程シフトが響きまで動かす分は打ち消す。"""
        formant_ratio = 2.0 ** (self.formant / 12.0)
        if abs(self.semitones) < 0.05:
            return formant_ratio
        pitch_ratio = 2.0 ** (self.semitones / 12.0)
        return formant_ratio / pitch_ratio

    def _pitch(self, mono: np.ndarray) -> np.ndarray:
        """半音分だけ音程を変える。速さは変えない。"""
        n = int(mono.shape[0])
        out = np.empty(n, dtype=np.float32)
        buf = self._buf
        size = self.window
        ratio = 2.0 ** (self.semitones / 12.0)
        step = (1.0 - ratio) / size
        w = self._write
        phase = self._phase
        for i in range(n):
            buf[w] = mono[i]
            phase2 = phase + 0.5
            if phase2 >= 1.0:
                phase2 -= 1.0
            s1 = _read(buf, w - phase * size, size)
            s2 = _read(buf, w - phase2 * size, size)
            # 端でゲインが 0 になる窓。足すと 1。
            cos_p = math.cos(math.tau * phase)
            gain1 = 0.5 * (1.0 - cos_p)
            gain2 = 0.5 * (1.0 + cos_p)
            out[i] = s1 * gain1 + s2 * gain2
            w += 1
            if w == size:
                w = 0
            phase += step
            if phase >= 1.0:
                phase -= 1.0
            elif phase < 0.0:
                phase += 1.0
        self._write = w
        self._phase = phase
        return out

    def _robot(self, mono: np.ndarray) -> np.ndarray:
        """低い搬送波で符号を反転し、機械声にする。"""
        n = int(mono.shape[0])
        inc = self._robot_hz / self.sample_rate
        idx = self._robot_phase + np.arange(n, dtype=np.float64) * inc
        self._robot_phase = float((idx[-1] + inc) % 1.0)
        carrier = np.where(np.sin(math.tau * idx) >= 0.0, 1.0, -1.0).astype(np.float32)
        return mono * carrier


class _EnvelopeShifter:
    """倍音の位置は残して、喉の響きだけ周波数方向にずらす。"""

    def __init__(self, sample_rate: int, fft_size: int = 1024, hop: int = 256) -> None:
        if hop <= 0 or fft_size < hop * 2:
            raise ValueError("fft_size は hop の 2 倍以上である必要があります")
        self.sample_rate = int(sample_rate)
        self.fft_size = int(fft_size)
        self.hop = int(hop)
        self.window = np.hanning(self.fft_size).astype(np.float64)
        self.lifter = 40
        self.in_buf = np.zeros(self.fft_size, dtype=np.float64)
        self.ola = np.zeros(self.fft_size, dtype=np.float64)
        self.in_fifo = np.zeros(0, dtype=np.float64)
        self.out_fifo = np.zeros(0, dtype=np.float64)
        self._scale = self._overlap_scale()

    def reset(self) -> None:
        self.in_buf.fill(0.0)
        self.ola.fill(0.0)
        self.in_fifo = np.zeros(0, dtype=np.float64)
        self.out_fifo = np.zeros(0, dtype=np.float64)

    def _overlap_scale(self) -> float:
        acc = np.zeros(self.hop, dtype=np.float64)
        for k in range(self.fft_size // self.hop):
            acc += self.window[k * self.hop : (k + 1) * self.hop] ** 2
        return float(max(np.mean(acc), 1e-6))

    def process(self, mono: np.ndarray, ratio: float) -> np.ndarray:
        """ratio>1 で響きを高く（喉を細く）する。長さは入力と同じ。"""
        incoming = np.asarray(mono, dtype=np.float64).reshape(-1)
        if self.in_fifo.size:
            data = np.concatenate((self.in_fifo, incoming))
        else:
            data = incoming
        produced: list[np.ndarray] = []
        while data.shape[0] >= self.fft_size:
            produced.append(self._synthesize(data[: self.fft_size], ratio))
            data = data[self.hop :]
        self.in_fifo = data
        if produced:
            chunk = np.concatenate(produced)
            self.out_fifo = (
                np.concatenate((self.out_fifo, chunk)) if self.out_fifo.size else chunk
            )
        need = int(incoming.shape[0])
        if self.out_fifo.shape[0] < need:
            missing = need - int(self.out_fifo.shape[0])
            head = np.zeros(missing, dtype=np.float64)
            self.out_fifo = (
                np.concatenate((head, self.out_fifo)) if self.out_fifo.size else head
            )
        out = self.out_fifo[:need]
        self.out_fifo = self.out_fifo[need:]
        return out.astype(np.float32)

    def _synthesize(self, frame: np.ndarray, ratio: float) -> np.ndarray:
        spec = np.fft.rfft(frame * self.window)
        shifted = _shift_spectral_envelope(spec, ratio, self.lifter, self.fft_size)
        y = np.fft.irfft(shifted, n=self.fft_size).real * self.window
        y[: self.fft_size - self.hop] += self.ola[: self.fft_size - self.hop]
        hop = y[: self.hop] / self._scale
        self.ola = np.zeros(self.fft_size, dtype=np.float64)
        self.ola[: self.fft_size - self.hop] = y[self.hop :]
        dry = frame[: self.hop]
        rms_dry = float(np.sqrt(np.mean(dry * dry) + 1e-10))
        rms_wet = float(np.sqrt(np.mean(hop * hop) + 1e-10))
        if rms_dry > 1e-4 and rms_wet > 1e-8:
            hop = hop * (rms_dry / rms_wet)
        return hop

def _shift_spectral_envelope(
    spec: np.ndarray, ratio: float, lifter: int, fft_size: int
) -> np.ndarray:
    """倍音（励起）は残し、なだらかな響きだけを ratio 倍の位置へ動かす。"""
    mag = np.abs(spec) + 1e-8
    cep = np.fft.irfft(np.log(mag), n=fft_size)
    env_cep = np.zeros_like(cep)
    keep = max(2, min(lifter, fft_size // 8))
    env_cep[0] = cep[0]
    env_cep[1:keep] = cep[1:keep]
    env_cep[-keep + 1 :] = cep[-keep + 1 :]
    envelope = np.exp(np.fft.rfft(env_cep).real)
    excitation = spec / envelope
    bins = np.arange(envelope.shape[0], dtype=np.float64)
    src = np.clip(bins / max(float(ratio), 1e-3), 0.0, bins[-1])
    shifted = np.interp(src, bins, envelope)
    shifted *= float(np.mean(envelope) / (np.mean(shifted) + 1e-8))
    return excitation * shifted


def _read(buf: np.ndarray, pos: float, size: int) -> float:
    """円バッファを線形補間で読む。"""
    pos %= size
    i0 = int(pos)
    frac = pos - i0
    i1 = i0 + 1
    if i1 == size:
        i1 = 0
    return float(buf[i0] * (1.0 - frac) + buf[i1] * frac)
