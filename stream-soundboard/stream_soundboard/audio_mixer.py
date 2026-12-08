"""リアルタイム・オーディオミキサー。

マイク入力と再生サンプルをミックスし、出力デバイスへ送る。
sounddevice は遅延 import する。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from stream_soundboard.audio_dsp import Dynamics, Limiter, Meters, peak
from stream_soundboard.voice_changer import VoiceChanger
from stream_soundboard.monitor_buffer import MonitorBuffer
from stream_soundboard.mic_effects import MicEffects


class AudioMixerError(Exception):
    """ミキサーの開始・操作に失敗したとき。"""


@dataclass
class _Playback:
    """1本の再生キュー。"""

    play_id: int
    samples: np.ndarray  # float32, shape (N, channels)
    position: int = 0
    loop: bool = False
    gain: float = 1.0
    kind: str = "se"
    finished: bool = False
    fade_samples_left: int = 0
    fade_samples_total: int = 0
    fade_in_total: int = 0
    fade_in_done: int = 0
    loop_start: int = 0
    loop_end: int = 0


class AudioMixer:
    """マイクと再生サンプルをリアルタイムでミックスする。

    Attributes:
        sample_rate: サンプリングレート (Hz)
        channels: チャンネル数
        blocksize: コールバックのブロックサイズ
    """

    def __init__(
        self,
        sample_rate: int = 48000,
        channels: int = 1,
        blocksize: int = 1024,
    ) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate は正の整数である必要があります")
        if channels <= 0:
            raise ValueError("channels は正の整数である必要があります")
        if blocksize <= 0:
            raise ValueError("blocksize は正の整数である必要があります")

        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.blocksize = int(blocksize)

        self.meters = Meters()
        self.dynamics = Dynamics(self.sample_rate)
        self.ceiling = 1.0
        self._send_app = True
        self._limit_mix = Limiter(self.sample_rate)
        self._limit_monitor = Limiter(self.sample_rate)
        self.channel_notice = ""
        self.buffer_events = 0
        self.last_stream_status = ""
        self._mic_volume = 1.0
        self._mic_gain_db = 0.0
        self._playback_volume = 1.0
        self._bgm_volume = 1.0
        self._se_volume = 1.0
        self._mic_muted = False
        self._voice = VoiceChanger(sample_rate=self.sample_rate)
        self.mic_effects = MicEffects(self.sample_rate)

        self._lock = threading.RLock()
        self._playbacks: dict[int, _Playback] = {}
        self._next_play_id = 1
        self._stream: Any = None
        self._running = False
        self._monitor_stream: Any = None
        self._monitor_device: int | None = None
        self._monitor_generation = 0
        self._monitor_timer: threading.Timer | None = None
        self._monitor_lock = threading.Lock()
        self._monitor_buffer = self._new_monitor_buffer()
        self.monitor_dropped_frames = 0
        self._last_monitor_block = np.zeros((0, self.channels), dtype=np.float32)
        self.monitor_error: str | None = None

    def _new_monitor_buffer(self):
        return MonitorBuffer(max(self.blocksize * 8, self.sample_rate // 4), self.channels)

    def set_mic_volume(self, v: float) -> float:
        """マイク音量を設定（0.0〜1.0）。"""
        clipped = float(np.clip(v, 0.0, 1.0))
        with self._lock:
            self._mic_volume = clipped
        return clipped

    def set_mic_gain_db(self, db: float) -> float:
        """マイクの入力ゲイン（0〜36 dB）。音量より前に掛け、マイクだけ 1.0 で切る。"""
        with self._lock:
            self._mic_gain_db = float(np.clip(db, 0.0, 36.0))
            return self._mic_gain_db

    def set_playback_volume(self, v: float) -> float:
        """BGM と SE の音量を同じ値にする（0.0〜1.0）。"""
        clipped = float(np.clip(v, 0.0, 1.0))
        with self._lock:
            self._playback_volume = clipped
            self._bgm_volume = clipped
            self._se_volume = clipped
            return clipped

    def set_bgm_volume(self, v: float) -> float:
        """BGM 音量を設定（0.0〜1.0）。再生中の BGM にも効く。"""
        clipped = float(np.clip(v, 0.0, 1.0))
        with self._lock:
            self._bgm_volume = clipped
        return clipped

    def set_se_volume(self, v: float) -> float:
        """SE 音量を設定（0.0〜1.0）。再生中の SE にも効く。"""
        clipped = float(np.clip(v, 0.0, 1.0))
        with self._lock:
            self._se_volume = clipped
        return clipped

    def set_kind_gain(self, kind: str, gain: float) -> float:
        """再生中の BGM か SE に、枠ごとの初期音量を掛ける。"""
        play_kind = kind if kind in ("bgm", "se") else "se"
        clipped = float(np.clip(gain, 0.0, 1.0))
        with self._lock:
            for playback in self._playbacks.values():
                if playback.kind == play_kind:
                    playback.gain = clipped
        return clipped

    def set_mic_muted(self, muted: bool) -> None:
        """マイクのミュート状態を設定。"""
        with self._lock:
            self._mic_muted = bool(muted)

    def set_voice(
        self,
        *,
        enabled: bool,
        semitones: float,
        mode: str,
        formant: float = 0.0,
    ) -> None:
        """マイクのボイスチェンジを設定する。BGM / SE には効かない。"""
        self._voice.configure(
            enabled=enabled, semitones=semitones, mode=mode, formant=formant
        )

    def configure_blocksize(self, blocksize: int) -> None:
        """Change the callback block size only when the stream is stopped."""
        if type(blocksize) is not int or blocksize not in (128, 256, 512, 1024, 2048):
            raise ValueError("対応するバッファサイズを選択してください")
        with self._lock:
            if self._running:
                raise AudioMixerError("音声ストリーム停止中のみ変更できます")
            with self._monitor_lock:
                self.blocksize = blocksize
                self._monitor_buffer = self._new_monitor_buffer()

    def configure_channels(self, requested, output_capacity):
        self.stop()
        self.channels = 2 if requested == 2 and output_capacity >= 2 else 1
        self._monitor_buffer = self._new_monitor_buffer()
        return self.channels

    def set_send_app(self, enabled: bool) -> None:
        with self._lock:
            self._send_app = bool(enabled)

    def read_levels(self):
        with self._lock:
            return self.meters.read()

    def stream_fault(self) -> str:
        """Inspect PortAudio on the UI thread. A disconnected stream needs explicit restart."""
        with self._lock:
            main = self._stream
        with self._monitor_lock:
            monitor = self._monitor_stream
        for name, stream in (("ミックス出力", main), ("自己モニター", monitor)):
            try:
                if stream is not None and not stream.active:
                    return f"{name}が停止しました"
            except Exception as exc:
                return f"{name}を確認できません: {exc}"
        return self.monitor_error or ""

    def is_running(self) -> bool:
        """ストリームが動作中か。"""
        with self._lock:
            return self._running

    def start(
        self,
        input_device: int | None,
        output_device: int | None,
        monitor_device: int | None = None,
    ) -> None:
        """デュプレックス・ストリームを開始する。

        monitor_device を渡すと、アプリ再生中だけその出力へコピーする。
        喋っているあいだはヘッドホン出力を開かない。マイク音声はモニターへ出さない。
        既に動いていれば一度 stop してから再開する。
        ミックス本体の失敗時は AudioMixerError を送出する。
        モニターだけ失敗した場合はミックスを続行し、monitor_error に理由を入れる。
        """
        if self.is_running():
            self.stop()
        self.monitor_error = None
        self.last_stream_status = ""
        self.buffer_events = 0
        self.monitor_dropped_frames = 0
        stream = None

        try:
            import sounddevice as sd
        except (ImportError, OSError) as exc:
            raise AudioMixerError(
                "sounddevice がインストールされていません"
            ) from exc

        self.channel_notice = ""
        requested = self.channels
        for count in ((2, 1) if requested == 2 else (requested,)):
            self.channels = count
            self.mic_effects = MicEffects(self.sample_rate, self.mic_effects.settings)
            self._monitor_buffer = self._new_monitor_buffer()
            stream = None
            try:
                stream = sd.Stream(
                    device=(input_device, output_device), samplerate=self.sample_rate,
                    channels=1 if count == 1 else (1, count), blocksize=self.blocksize,
                    dtype="float32", callback=self._stream_callback,
                )
                stream.start()
                break
            except Exception as exc:
                if stream is not None:
                    self._close_stream(stream)
                if count != 2:
                    raise AudioMixerError(f"ストリームの開始に失敗しました: {exc}") from exc
                self.channel_notice = f"ステレオ接続失敗・モノラル使用: {exc}"

        kept_monitor = (
            monitor_device
            if monitor_device is not None and monitor_device != output_device
            else None
        )
        with self._lock:
            self._stream = stream
            self._monitor_device = kept_monitor
            self._running = True

    def stop(self) -> None:
        """ストリームを停止する。"""
        with self._lock:
            stream = self._stream
            self._stream = None
            self._monitor_device = None
            self._monitor_generation += 1
            self._running = False
            self._playbacks.clear()
            self.meters = Meters()
        self._cancel_monitor_timer()
        monitor = self._take_monitor_stream()
        with self._monitor_lock:
            self._monitor_buffer.clear()

        for target in (stream, monitor):
            if target is None:
                continue
            try:
                target.stop()
            except Exception:
                pass
            try:
                target.close()
            except Exception:
                pass

    def _ensure_monitor(self) -> None:
        """再生が始まるときだけ、耳への出力を開く。"""
        with self._lock:
            device = self._monitor_device
            running = self._running
        if device is None or not running:
            return
        with self._monitor_lock:
            already_open = self._monitor_stream is not None
        if already_open:
            self._schedule_monitor_idle_check()
            return
        try:
            import sounddevice as sd

            stream = self._open_monitor(sd, device)
        except Exception as exc:
            self.monitor_error = f"自分へのモニターを開始できませんでした: {exc}"
            return
        with self._lock:
            stopped = self._monitor_device is None or not self._running
        if stopped:
            self._close_stream(stream)
            return
        with self._monitor_lock:
            previous = self._monitor_stream
            self._monitor_stream = stream
        self.monitor_error = None
        if previous is not None:
            self._close_stream(previous)
        self._schedule_monitor_idle_check()

    def _schedule_monitor_idle_check(self) -> None:
        self._cancel_monitor_timer()
        generation = self._monitor_generation
        timer = threading.Timer(0.35, self._close_monitor_if_idle, args=(generation,))
        timer.daemon = True
        with self._monitor_lock:
            self._monitor_timer = timer
        timer.start()

    def _cancel_monitor_timer(self) -> None:
        with self._monitor_lock:
            timer = self._monitor_timer
            self._monitor_timer = None
        if timer is not None:
            timer.cancel()

    def _close_monitor_if_idle(self, generation: int) -> None:
        """再生が終わったらヘッドホン出力を閉じて、声の戻りを止める。"""
        if generation != self._monitor_generation:
            return
        with self._lock:
            busy = bool(self._playbacks)
        with self._monitor_lock:
            pending = self._monitor_buffer.size > 0
            if busy or pending:
                self._monitor_timer = None
                rearm = True
                stream = None
            else:
                stream = self._monitor_stream
                self._monitor_stream = None
                self._monitor_timer = None
                rearm = False
        if stream is not None:
            self._close_stream(stream)
        if rearm:
            self._schedule_monitor_idle_check()

    def _take_monitor_stream(self) -> Any:
        with self._monitor_lock:
            stream = self._monitor_stream
            self._monitor_stream = None
            return stream

    @staticmethod
    def _close_stream(stream: Any) -> None:
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def _open_monitor(self, sd: Any, device: int) -> Any:
        """アプリ音のコピー用出力を開く。"""
        try:
            info = sd.query_devices(device)
            max_ch = int(info["max_output_channels"])
        except Exception:
            max_ch = 2
        candidates = [2, 1] if max_ch >= 2 else [max(1, max_ch)]
        last_error: Exception | None = None
        for channels in candidates:
            stream = None
            try:
                stream = sd.OutputStream(
                    device=device,
                    samplerate=self.sample_rate,
                    channels=channels,
                    blocksize=self.blocksize,
                    dtype="float32",
                    callback=self._monitor_callback,
                )
                stream.start()
                return stream
            except Exception as exc:
                if stream is not None:
                    self._close_stream(stream)
                last_error = exc
        raise AudioMixerError(str(last_error) if last_error else "モニターを開けません")

    def play(
        self,
        samples: np.ndarray,
        *,
        loop: bool = False,
        gain: float = 1.0,
        kind: str = "se",
        crossfade: float = 0.0,
        loop_range=(0.0, 1.0),
    ) -> int:
        """float32 の (N,) または (N, C) を再生キューに追加する。

        Returns:
            再生ID（複数同時再生可能）
        """
        arr = np.asarray(samples, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        elif arr.ndim != 2:
            raise AudioMixerError(
                f"samples は 1D または 2D である必要があります: ndim={arr.ndim}"
            )
        if arr.shape[0] == 0:
            raise AudioMixerError("空のサンプルは再生できません")

        arr = self._match_channels(arr)
        # Large writable input copies must not block the real-time callback.
        arr = arr.copy() if arr.flags.writeable else arr
        play_kind = kind if kind in ("bgm", "se") else "se"
        self._ensure_monitor()
        if self.monitor_error and not self._send_app:
            raise AudioMixerError(self.monitor_error)
        start = min(len(arr)-1, max(0, int(loop_range[0]*len(arr))))
        end = min(len(arr), max(start+1, round(loop_range[1]*len(arr))))

        with self._lock:
            fade_in = 0
            if crossfade > 0 and play_kind == "bgm" and any(p.kind == "bgm" for p in self._playbacks.values()):
                self.fade_out_kind("bgm", crossfade)
                fade_in = max(1, round(self.sample_rate * crossfade))
            play_id = self._next_play_id
            self._next_play_id += 1
            self._playbacks[play_id] = _Playback(
                play_id=play_id,
                fade_in_total=fade_in,
                samples=arr,
                position=start if loop else 0,
                loop_start=start, loop_end=end,
                loop=bool(loop),
                gain=float(gain),
                kind=play_kind,
            )
            return play_id

    def set_play_gain(self, play_id, gain):
        clipped = float(np.clip(gain, 0, 1))
        with self._lock:
            playback = self._playbacks.get(play_id)
            if playback:
                playback.gain = clipped

    def stop_play(self, play_id: int) -> None:
        """指定した再生IDを停止する。"""
        with self._lock:
            self._playbacks.pop(int(play_id), None)

    def stop_kind(self, kind: str) -> None:
        """BGM か SE の再生だけ止める。"""
        play_kind = kind if kind in ("bgm", "se") else "se"
        with self._lock:
            dead = [
                play_id
                for play_id, pb in self._playbacks.items()
                if pb.kind == play_kind
            ]
            for play_id in dead:
                self._playbacks.pop(play_id, None)

    def fade_out_kind(self, kind: str, seconds: float = 1.0) -> None:
        """BGM か SE を、指定秒数で音量0まで下げてから止める。

        すでにフェード中のものは、音量が戻らないよう残り時間を維持する。
        """
        play_kind = kind if kind in ("bgm", "se") else "se"
        if float(seconds) <= 0:
            self.stop_kind(play_kind)
            return
        fade_len = max(1, int(round(self.sample_rate * float(seconds))))
        with self._lock:
            for pb in self._playbacks.values():
                if pb.kind != play_kind or pb.fade_samples_left > 0:
                    continue
                pb.fade_samples_total = fade_len
                pb.fade_samples_left = fade_len

    def seek_kind(self, kind: str, ratio: float) -> bool:
        """BGM か SE の再生位置を 0.0〜1.0 で移動する。フェード中なら解除する。"""
        play_kind = kind if kind in ("bgm", "se") else "se"
        ratio = float(np.clip(ratio, 0.0, 1.0))
        moved = False
        with self._lock:
            for pb in self._playbacks.values():
                if pb.kind != play_kind:
                    continue
                length = int(pb.samples.shape[0])
                if length <= 0:
                    continue
                pb.position = min(length - 1, int(ratio * length))
                if pb.loop:
                    pb.position = min(pb.loop_end-1, max(pb.loop_start, pb.position))
                pb.fade_samples_left = 0
                pb.fade_samples_total = 0
                moved = True
        return moved

    def playback_span(self, kind: str) -> tuple[int, int] | None:
        """再生中の (位置サンプル, 長さサンプル)。無ければ None。"""
        play_kind = kind if kind in ("bgm", "se") else "se"
        with self._lock:
            for pb in reversed(self._playbacks.values()):
                if pb.kind == play_kind:
                    return int(pb.position), int(pb.samples.shape[0])
        return None

    def stop_all_playback(self) -> None:
        """すべての再生を停止する。"""
        with self._lock:
            self._playbacks.clear()
            with self._monitor_lock:
                self._monitor_buffer.clear()

    def active_playback_count(self) -> int:
        """再生中の本数。"""
        with self._lock:
            return len(self._playbacks)

    def is_play_active(self, play_id: int) -> bool:
        """指定の再生IDがまだキューにあるか。"""
        with self._lock:
            return int(play_id) in self._playbacks

    def _match_channels(self, block: np.ndarray) -> np.ndarray:
        """チャンネル数を self.channels に合わせる。

        モノラル→マルチ: 複製拡張。
        マルチ→少ない: 平均してから必要なら拡張。
        """
        block = np.asarray(block, dtype=np.float32)
        if block.ndim == 1:
            block = block.reshape(-1, 1)

        src_ch = block.shape[1]
        dst_ch = self.channels

        if src_ch == dst_ch:
            return block

        if src_ch == 1:
            return np.repeat(block, dst_ch, axis=1)

        # 複数ch → モノラル平均 → 必要なら拡張
        mono = np.mean(block, axis=1, keepdims=True, dtype=np.float32)
        if dst_ch == 1:
            return mono
        return np.repeat(mono, dst_ch, axis=1)

    def _read_playback_block(self, frames: int) -> tuple[np.ndarray, np.ndarray]:
        """再生中サンプルを合算して frames 分返す（gain 込み、playback_vol 前）。"""
        mixed = np.zeros((frames, self.channels), dtype=np.float32)
        effects = np.zeros_like(mixed)
        finished_ids: list[int] = []

        for play_id, pb in self._playbacks.items():
            remaining = frames
            write_pos = 0
            while remaining > 0:
                end = pb.loop_end if pb.loop else len(pb.samples)
                available = end - pb.position
                if available <= 0:
                    if pb.loop:
                        pb.position = pb.loop_start
                        available = end - pb.position
                    else:
                        finished_ids.append(play_id)
                        break

                n = min(remaining, available)
                if pb.fade_samples_total > 0:
                    n = min(n, max(1, pb.fade_samples_left))
                chunk = pb.samples[pb.position : pb.position + n]
                if pb.fade_in_done < pb.fade_in_total:
                    env = np.minimum(1., (pb.fade_in_done + np.arange(n, dtype=np.float32)) / pb.fade_in_total)
                    chunk = chunk * env.reshape(-1, 1)
                    pb.fade_in_done += n
                if pb.fade_samples_total > 0:
                    idx = np.arange(n, dtype=np.float32)
                    env = (pb.fade_samples_left - idx) / np.float32(pb.fade_samples_total)
                    chunk = chunk * env.reshape(-1, 1)
                    pb.fade_samples_left -= n
                kind_vol = self._bgm_volume if pb.kind == "bgm" else self._se_volume
                bus = mixed if pb.kind == "bgm" else effects
                bus[write_pos : write_pos + n] += chunk * np.float32(pb.gain * kind_vol)
                pb.position += n
                write_pos += n
                remaining -= n

                if pb.fade_samples_total > 0 and pb.fade_samples_left <= 0:
                    finished_ids.append(play_id)
                    break
                if pb.position >= pb.samples.shape[0] and not pb.loop:
                    finished_ids.append(play_id)
                    break

        for play_id in finished_ids:
            self._playbacks.pop(play_id, None)

        return mixed, effects

    def _prepare_mic(self, mic_block: np.ndarray) -> np.ndarray:
        """マイクブロックを整形し、ボイス処理を行う。

        Args:
            mic_block: float32 の (frames,) または (frames, C)

        Returns:
            float32 (frames, channels)、クリップ済み
        """
        mic = np.asarray(mic_block, dtype=np.float32)
        if mic.ndim == 1:
            mic = mic.reshape(-1, 1)
        elif mic.ndim != 2:
            raise AudioMixerError(f"不正な mic_block: ndim={mic.ndim}")

        mic = self._match_channels(mic)
        return self._voice.process(self.mic_effects.process(mic))

    def _mix_block(self, mic_block: np.ndarray) -> np.ndarray:
        """Offline/test entry; prepare microphone before entering the mix lock."""
        mic = self._prepare_mic(mic_block)
        with self._lock:
            return self._mix_prepared(mic)

    def _mix_prepared(self, mic):
        """Caller holds the mix lock through output publication."""
        frames = mic.shape[0]
        mic_vol = 0.0 if self._mic_muted else self._mic_volume
        bgm, se = self._read_playback_block(frames)
        if self._mic_gain_db:
            gain = np.float32(10 ** (self._mic_gain_db / 20))
            mic = np.clip(mic * gain, -1.0, 1.0)
        mic = mic * np.float32(mic_vol)
        mic, bgm = self.dynamics.process(mic, bgm)
        app_audio = bgm + se
        self._last_monitor_block = self._limit_monitor.process(app_audio, self.ceiling)
        raw = mic + app_audio if self._send_app else mic
        out = self._limit_mix.process(raw, self.ceiling)
        for name, signal in (("MIC", mic), ("BGM", bgm), ("SE", se)):
            self.meters.measure(name, signal)
        self.meters.measure("MIX", out, overload=peak(raw) > (self.ceiling or 1.0))
        return out

    def _push_monitor(self, block: np.ndarray) -> None:
        """アプリ音をモニター用バッファへ積む。マイクは含めない。"""
        if self._monitor_stream is None:
            return
        audio = np.asarray(block, dtype=np.float32)
        audio = self._match_channels(audio)
        if audio.size == 0:
            return
        with self._monitor_lock:
            self.monitor_dropped_frames += self._monitor_buffer.push(audio)

    def _pop_monitor(self, frames: int) -> np.ndarray:
        """モニター出力へ渡す frames 分。足りなければ無音。"""
        out = np.zeros((frames, self.channels), dtype=np.float32)
        with self._monitor_lock:
            self._monitor_buffer.pop_into(out)
        return out

    def _stream_callback(
        self,
        indata: np.ndarray,
        outdata: np.ndarray,
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        """sounddevice コールバック。"""
        del frames, time_info
        mic = self._prepare_mic(indata)
        with self._lock:
            if status:
                self.buffer_events += 1
                self.last_stream_status = str(status)
            outdata[:] = self._mix_prepared(mic)
            self._push_monitor(self._last_monitor_block)

    def _monitor_callback(
        self,
        outdata: np.ndarray,
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        """スピーカー側。アプリで再生した音だけを出す。"""
        del time_info
        if status:
            self.buffer_events += 1
            self.last_stream_status = f"モニター: {status}"
        target = outdata.reshape(-1, 1) if outdata.ndim == 1 else outdata
        if target.shape[1] == self.channels:
            with self._monitor_lock:
                self._monitor_buffer.pop_into(target)
        else:
            audio = self._pop_monitor(frames)
            if target.shape[1] == 1:
                target[:, 0] = audio.mean(axis=1)
            else:
                target[:] = self._match_channels(audio)
