"""マイク用のリアルタイム・ボイスチェンジャー。

音程と声質は Rubber Band（DAW でも使う時間伸縮）で加工する。
音程を動かしても喉の響きは残す。声質を動かしたときだけ喉の太さを変える。
重い計算はマイクのコールバックの外で回し、欠けた音が出ないようにする。
ロボットはリングモジュレーション。BGM / SE には掛けない。
"""

from __future__ import annotations

import math
import threading

import numpy as np
import pedalboard

# key, 表示名, 音程半音, 声質半音, mode, enabled
# 低め / 高め / 子供は音程だけ。声質を同時に動かすと加工感が出る。
VOICE_PRESETS: tuple[tuple[str, str, float, float, str, bool], ...] = (
    ("off", "オフ", 0.0, 0.0, "pitch", False),
    ("low", "低め", -3.0, 0.0, "pitch", True),
    ("high", "高め", 3.0, 0.0, "pitch", True),
    ("thick", "太め", 0.0, -6.0, "pitch", True),
    ("thin", "細め", 0.0, 5.0, "pitch", True),
    ("child", "子供", 7.0, 0.0, "pitch", True),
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

    def __init__(
        self,
        sample_rate: int = 48000,
        window: int = 2048,
        realtime: bool = False,
    ) -> None:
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
        self._robot_phase = 0.0
        self._robot_hz = 42.0
        self._pitch = _RubberPitch(sample_rate=self.sample_rate, realtime=realtime)

    def reset(self) -> None:
        """内部バッファを消す。"""
        self._robot_phase = 0.0
        self._pitch.reset()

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
            self.enabled = bool(enabled)
            self.semitones = semitones
            self.formant = formant
            self.mode = mode
            if switched:
                self._robot_phase = 0.0
                self._pitch.reset()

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
                semi = self.semitones
                formant = self.formant
                out = None
        if out is None:
            out = self._pitch.process(mono, semi, formant)
        if channels == 0:
            return out
        if channels == 1:
            return out.reshape(-1, 1)
        return np.repeat(out.reshape(-1, 1), channels, axis=1)

    def _robot(self, mono: np.ndarray) -> np.ndarray:
        """低い搬送波で符号を反転し、機械声にする。"""
        n = int(mono.shape[0])
        inc = self._robot_hz / self.sample_rate
        idx = self._robot_phase + np.arange(n, dtype=np.float64) * inc
        self._robot_phase = float((idx[-1] + inc) % 1.0)
        carrier = np.where(np.sin(math.tau * idx) >= 0.0, 1.0, -1.0).astype(np.float32)
        return mono * carrier


class _RubberPitch:
    """Rubber Band で音程と声質を変える。

    解析窓は 8192 サンプル。新しい 4096 サンプルが揃うたびに 1 回だけ回す。
    ライブ時はその計算を別スレッドに置き、マイク処理を止めない。
    """

    WINDOW = 8192
    HOP = 4096
    FADE = 256

    def __init__(self, sample_rate: int, realtime: bool) -> None:
        self.sr = int(sample_rate)
        self.realtime = bool(realtime)
        self._lock = threading.Lock()
        self._busy = threading.Lock()
        self._wake = threading.Event()
        self._stop = False
        self.semitones = 0.0
        self.formant = 0.0
        self.reset()
        self._thread: threading.Thread | None = None
        if self.realtime:
            self._thread = threading.Thread(
                target=self._loop, name="soundboard-voice", daemon=True
            )
            self._thread.start()

    def reset(self) -> None:
        with self._lock:
            self.samples = np.zeros(0, dtype=np.float32)
            self.cursor = 0
            self.out = np.zeros(0, dtype=np.float32)
            self.prev_end: np.ndarray | None = None

    def close(self) -> None:
        self._stop = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def process(self, mono: np.ndarray, semitones: float, formant: float) -> np.ndarray:
        incoming = np.asarray(mono, dtype=np.float32).reshape(-1)
        with self._lock:
            self.semitones = float(semitones)
            self.formant = float(formant)
            self.samples = (
                incoming
                if self.samples.size == 0
                else np.concatenate((self.samples, incoming))
            )
        if self.realtime:
            self._wake.set()
        else:
            self._produce()
        return self._pull(int(incoming.shape[0]))

    def _loop(self) -> None:
        while not self._stop:
            self._wake.wait(0.05)
            self._wake.clear()
            if self._stop:
                return
            self._produce()

    def _produce(self) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            while not self._stop:
                window, semi, formant = self._take_window()
                if window is None:
                    return
                rendered = self._render(window, semi, formant)
                hop = rendered[-self.HOP :]
                with self._lock:
                    if self.prev_end is not None:
                        hop = self._crossfade(self.prev_end, hop)
                    self.prev_end = hop[-self.FADE :].copy()
                    self.out = hop if self.out.size == 0 else np.concatenate((self.out, hop))
        finally:
            self._busy.release()

    def _take_window(self) -> tuple[np.ndarray | None, float, float]:
        with self._lock:
            end = self.cursor + self.HOP
            if end < self.WINDOW:
                end = self.WINDOW
            if end > int(self.samples.shape[0]):
                return None, 0.0, 0.0
            start = end - self.WINDOW
            window = self.samples[start:end].copy()
            self.cursor = end
            keep_from = max(0, self.cursor - self.WINDOW)
            if keep_from > 0:
                self.samples = self.samples[keep_from:]
                self.cursor -= keep_from
            return window, self.semitones, self.formant

    def _render(self, window: np.ndarray, semitones: float, formant: float) -> np.ndarray:
        """窓を元の長さのまま、音程と声質を変えて返す。"""
        audio = np.ascontiguousarray(window, dtype=np.float32)
        pitch = float(semitones)
        stretch = 1.0
        if abs(formant) >= 0.05:
            # 先に再生速度で喉の響きと高さを一緒に動かし、
            # そのあと響きを固定したまま高さだけ戻す。
            ratio = 2.0 ** (float(formant) / 12.0)
            new_n = max(16, int(round(len(audio) / ratio)))
            audio = np.interp(
                np.linspace(0.0, len(audio) - 1, new_n),
                np.arange(len(audio), dtype=np.float64),
                audio,
            ).astype(np.float32)
            stretch = new_n / float(len(window))
            pitch = float(semitones) - float(formant)
        rendered = pedalboard.time_stretch(
            audio,
            float(self.sr),
            stretch_factor=float(stretch),
            pitch_shift_in_semitones=float(pitch),
            high_quality=True,
            transient_mode="smooth",
            transient_detector="soft",
            use_long_fft_window=True,
            preserve_formants=True,
        )
        y = np.asarray(rendered, dtype=np.float32).reshape(-1)
        if y.shape[0] < self.WINDOW:
            y = np.pad(y, (self.WINDOW - int(y.shape[0]), 0))
        elif y.shape[0] > self.WINDOW:
            y = y[-self.WINDOW :]
        return y

    def _crossfade(self, prev_end: np.ndarray, hop: np.ndarray) -> np.ndarray:
        n = min(self.FADE, int(prev_end.shape[0]), int(hop.shape[0]))
        if n <= 1:
            return hop
        theta = np.linspace(0.0, math.pi / 2.0, n, dtype=np.float32)
        mixed = hop.copy()
        mixed[:n] = prev_end[-n:] * np.cos(theta) + hop[:n] * np.sin(theta)
        return mixed

    def _pull(self, n: int) -> np.ndarray:
        with self._lock:
            if self.out.shape[0] < n:
                missing = n - int(self.out.shape[0])
                pad = np.zeros(missing, dtype=np.float32)
                if self.out.size == 0:
                    return pad
                got = self.out
                self.out = np.zeros(0, dtype=np.float32)
                return np.concatenate((got, pad))
            got = self.out[:n].copy()
            self.out = self.out[n:]
            return got
