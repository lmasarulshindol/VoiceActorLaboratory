"""リスナー別スロット割当の永続化。

JSONでリスナー一覧と、各リスナーのスロット40個
（ラベル・開始/終了の説明・音声パス・BGMかSEか）を保存する。
"""

from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Optional

from stream_soundboard.edit_history import EditHistory
from stream_soundboard.cues import Cue, new_id
from stream_soundboard.persistence import atomic_bytes, read_object, write_json
from stream_soundboard.audio_dsp import DynamicsSettings
from stream_soundboard.mic_effects import MicEffectsSettings
from stream_soundboard.voice_changer import clamp_semitones, normalize_voice_mode


SLOT_COUNT = 40
LEGACY_BANK_COUNT = 20
SLOT_KINDS = ("bgm", "se")
PRESET_COUNT = 5
MIC_TYPES = ("condenser", "dynamic")
MIC_GAIN_MAX_DB = 36.0
DEFAULT_LISTENERS = ["デフォルト"]


@dataclass
class SlotConfig:
    """1スロット分の設定。"""

    label: str = ""
    audio_path: str = ""
    description: str = ""  # 開始の説明
    end_description: str = ""  # 終了の説明
    kind: str = "se"  # "bgm" または "se"。先頭アイコンで示す
    loop: bool = False  # この枠だけ繰り返す
    volume: float = 1.0  # この枠の初期音量。BGM/SE音量に掛ける

    category: str = ""
    favorite: bool = False
    shortcut: str = ""
    slot_id: str = field(default_factory=new_id)
    loop_start: float = 0.0
    loop_end: float = 1.0

    def is_assigned(self) -> bool:
        """音声ファイルが割り当て済みか。"""
        return bool(self.audio_path)

    def display_label(self, index: int) -> str:
        """ボタン表示用ラベル。未設定時は「枠 N」。"""
        if self.label.strip():
            return self.label.strip()
        if self.audio_path:
            return PureWindowsPath(self.audio_path).stem
        return f"枠 {index + 1}"


@dataclass
class VolumePreset:
    """BGM または SE の音量パターン。"""

    name: str = ""
    volume: float = 1.0
    saved: bool = False

    def display_name(self, index: int) -> str:
        """ボタン表示名。未記録は番号だけ。"""
        if self.name.strip():
            return self.name.strip()
        if self.saved:
            return f"パターン{index + 1}"
        return str(index + 1)


@dataclass
class SoundboardState:
    """アプリ全体の状態。"""

    listeners: list[str] = field(default_factory=lambda: list(DEFAULT_LISTENERS))
    current_listener: str = DEFAULT_LISTENERS[0]
    # listener_name -> list[SlotConfig]（長さ SLOT_COUNT）
    slots_by_listener: dict[str, list[SlotConfig]] = field(default_factory=dict)
    always_on_top: bool = True
    volume: float = 1.0  # 0.0〜1.0（playback_volume のエイリアス）
    input_device_name: str = ""  # 空ならOSデフォルト
    output_device_name: str = ""  # 空ならOSデフォルト（仮想ケーブル名を保存する想定）
    monitor_device_name: str = ""  # 空なら自動。"（なし）" でモニターしない
    mic_volume: float = 1.0  # 0.0-1.0
    mic_type: str = "condenser"  # condenser または dynamic
    mic_gain_condenser_db: float = 0.0  # 0〜36。音量の前に掛ける
    mic_gain_dynamic_db: float = 24.0  # ダイナミックは出力が小さいので最初から持ち上げる
    playback_volume: float = 1.0  # 0.0-1.0（SE音量のエイリアス）
    bgm_volume: float = 1.0  # 0.0-1.0
    se_volume: float = 1.0  # 0.0-1.0
    mix_enabled: bool = True  # ミックス出力ON
    profile_types: dict[str, str] = field(default_factory=dict)
    cue_sheets: dict[str, list[Cue]] = field(default_factory=dict)
    multi_se: bool = False
    crossfade: bool = False
    fade_seconds: float = 2.0
    contrast: bool = False
    compact: bool = False
    font_scale: float = 1.0
    hidden_panels: list[str] = field(default_factory=list)
    slot_width_ratio: float = 0.60
    live_view: str = "一覧"
    blocksize: int = 1024
    loudness_target: float | None = None
    window_size: list[int] = field(default_factory=list)
    channels: int = 1
    dynamics: DynamicsSettings = field(default_factory=DynamicsSettings)
    mic_effects: MicEffectsSettings = field(default_factory=MicEffectsSettings)
    limiter_ceiling: float | None = 1.0
    confirm_before_play: bool = True  # 再生前確認ダイアログ
    bgm_repeat: bool = True  # BGMは繰り返す
    se_repeat: bool = False  # SEは1回
    voice_enabled: bool = False
    voice_semitones: float = 0.0  # -12〜+12。声の高さ
    voice_formant: float = 0.0  # -12〜+12。マイナスで太く、プラスで細く
    voice_mode: str = "pitch"  # pitch または robot
    bgm_presets: list[VolumePreset] = field(default_factory=lambda: _empty_presets())
    se_presets: list[VolumePreset] = field(default_factory=lambda: _empty_presets())


def _empty_slots() -> list[SlotConfig]:
    return [SlotConfig(kind="se") for _ in range(SLOT_COUNT)]


def _empty_presets() -> list[VolumePreset]:
    return [VolumePreset() for _ in range(PRESET_COUNT)]


def _bounded(value, low, high, default):
    try:
        number = float(value)
        return max(low, min(high, number)) if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _clamp_volume(value: float) -> float:
    return _bounded(value, 0.0, 1.0, 1.0)


def _slot_volume(item: dict) -> float:
    if "volume" not in item:
        return 1.0
    try:
        return _clamp_volume(item.get("volume", 1.0))
    except (TypeError, ValueError):
        return 1.0


def _normalize_kind(value: object) -> str:
    kind = str(value or "se").strip().lower()
    return kind if kind in ("bgm", "se") else "se"


class ConfigStore:
    """サウンドボード設定の読み書き。"""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.notice = ""
        self.read_only = False
        self.original = {}
        self.state = SoundboardState()
        self._ensure_listener(self.state.current_listener)
        self.history = EditHistory(self.state)

    def _stop_saving(self, reason: str, error: OSError) -> None:
        self.read_only = True
        self.notice = f"{self.notice}　{reason}。保存を停止しました: {error}".strip()

    def load(self) -> SoundboardState:
        """JSONから読み込み。無い/壊れている場合は初期状態。"""
        if not self.path.exists():
            self._ensure_listener(self.state.current_listener)
            return self.state

        try:
            content = self.path.read_bytes()
        except OSError as exc:
            self.read_only = True
            self.notice = f"設定を読めません。保存を停止しました: {exc}"
            return self.state
        try:
            raw = read_object(content)
        except (ValueError, UnicodeError):
            try:
                atomic_bytes(self.path.with_suffix(".corrupt"), content)
            except OSError as exc:
                # Never replace the only copy, even if a readable backup is found.
                self._stop_saving("破損した設定を退避できません", exc)
            for backup in (self.path.with_suffix(".previous.json"), self.path.with_suffix(".bak")):
                try:
                    content = backup.read_bytes()
                    raw = read_object(content)
                    self.notice = f"{self.notice}　設定破損。バックアップ {backup.name} を読み込みました".strip()
                    break
                except (OSError, ValueError):
                    continue
            else:
                if not self.read_only:
                    self.notice = "設定破損。元データを .corrupt に保管しました"
                return self.state
        version = raw.get("schema_version", 0)
        if not isinstance(version, int) or version > 1:
            self.notice = "未対応の設定バージョン。保存を停止しました"
            self.read_only = True
        elif version < 1 and not self.read_only and not self.path.with_suffix(".bak").is_file():
            try:
                atomic_bytes(self.path.with_suffix(".bak"), content)
            except OSError as exc:
                self._stop_saving("旧設定のバックアップを作成できません", exc)
        self.original = raw

        listeners = raw.get("listeners") or list(DEFAULT_LISTENERS)
        if not isinstance(listeners, list) or not listeners:
            listeners = list(DEFAULT_LISTENERS)
        listeners = list(dict.fromkeys(str(x) for x in listeners if str(x).strip())) or list(DEFAULT_LISTENERS)

        current = str(raw.get("current_listener") or listeners[0])
        if current not in listeners:
            current = listeners[0]

        slots_raw = raw.get("slots_by_listener") or {}
        if not isinstance(slots_raw, dict):
            slots_raw = {}
        slots_by_listener: dict[str, list[SlotConfig]] = {}
        for name in listeners:
            slots = slots_by_listener[name] = self._parse_slots(slots_raw.get(name))
            seen = set()
            for slot in slots:
                if slot.slot_id in seen:
                    slot.slot_id = new_id()
                seen.add(slot.slot_id)
                if slot.loop_end <= slot.loop_start:
                    slot.loop_start, slot.loop_end = 0., 1.
        types = raw.get("profile_types") or {}
        sheets = raw.get("cue_sheets") or {}
        profile_types = {n: str(types.get(n) or "リスナー") if isinstance(types, dict) else "リスナー" for n in listeners}
        cue_sheets = {}
        for name in listeners:
            entries = sheets.get(name, []) if isinstance(sheets, dict) else []
            parsed = []
            seen = set()
            for item in entries if isinstance(entries, list) else ():
                if isinstance(item, dict) and item.get("slot_id"):
                    cue = Cue.parse(item)
                    if cue.cue_id in seen:
                        cue.cue_id = new_id()
                    seen.add(cue.cue_id)
                    parsed.append(cue)
            cue_sheets[name] = parsed

        always_on_top = bool(raw.get("always_on_top", True))

        # playback_volume 優先。無ければ旧 volume を使う
        if "playback_volume" in raw:
            playback_volume = _clamp_volume(raw.get("playback_volume", 1.0))
        else:
            playback_volume = _clamp_volume(raw.get("volume", 1.0))
        if "se_volume" in raw:
            se_volume = _clamp_volume(raw.get("se_volume", playback_volume))
        else:
            se_volume = playback_volume
        if "bgm_volume" in raw:
            bgm_volume = _clamp_volume(raw.get("bgm_volume", se_volume))
        else:
            bgm_volume = se_volume
        playback_volume = se_volume

        mic_volume = _clamp_volume(raw.get("mic_volume", 1.0))
        mic_type = raw.get("mic_type") if raw.get("mic_type") in MIC_TYPES else "condenser"
        mic_gain_condenser_db = _bounded(raw.get("mic_gain_condenser_db"), 0, MIC_GAIN_MAX_DB, 0)
        mic_gain_dynamic_db = _bounded(raw.get("mic_gain_dynamic_db"), 0, MIC_GAIN_MAX_DB, 24)
        input_device_name = str(raw.get("input_device_name") or "")
        output_device_name = str(raw.get("output_device_name") or "")
        monitor_device_name = str(raw.get("monitor_device_name") or "")
        mix_enabled = bool(raw.get("mix_enabled", True))
        confirm_before_play = bool(raw.get("confirm_before_play", True))
        bgm_repeat = bool(raw.get("bgm_repeat", True))
        se_repeat = bool(raw.get("se_repeat", False))
        voice_enabled = bool(raw.get("voice_enabled", False))
        voice_semitones = _bounded(raw.get("voice_semitones"), -12, 12, 0)
        voice_formant = _bounded(raw.get("voice_formant"), -12, 12, 0)
        voice_mode = normalize_voice_mode(raw.get("voice_mode", "pitch"))
        bgm_presets, se_presets = self._parse_preset_banks(raw.get("volume_presets"))

        self.state = SoundboardState(
            listeners=listeners,
            current_listener=current,
            slots_by_listener=slots_by_listener,
            always_on_top=always_on_top,
            volume=playback_volume,
            input_device_name=input_device_name,
            output_device_name=output_device_name,
            monitor_device_name=monitor_device_name,
            mic_volume=mic_volume,
            mic_type=mic_type,
            mic_gain_condenser_db=mic_gain_condenser_db,
            mic_gain_dynamic_db=mic_gain_dynamic_db,
            playback_volume=playback_volume,
            bgm_volume=bgm_volume,
            se_volume=se_volume,
            mix_enabled=mix_enabled,
            profile_types=profile_types, cue_sheets=cue_sheets,
            multi_se=raw.get("multi_se") is True, crossfade=raw.get("crossfade") is True,
            fade_seconds=_bounded(raw.get("fade_seconds"), 0, 15, 2),
            contrast=raw.get("contrast") is True, compact=raw.get("compact") is True,
            font_scale=_bounded(raw.get("font_scale"), .85, 1.5, 1),
            hidden_panels=[key for key in raw.get("hidden_panels", []) if isinstance(key, str)]
                          if isinstance(raw.get("hidden_panels"), list) else [],
            slot_width_ratio=_bounded(raw.get("slot_width_ratio"), .20, .85, .60),
            live_view=raw["live_view"] if raw.get("live_view") in ("一覧", "パッド", "キュー") else "一覧",
            blocksize=raw["blocksize"] if type(raw.get("blocksize")) is int
                      and raw["blocksize"] in (128, 256, 512, 1024, 2048) else 1024,
            window_size=raw["window_size"] if isinstance(raw.get("window_size"), list)
                        and len(raw["window_size"]) == 2 and all(type(n) is int and n > 0 for n in raw["window_size"]) else [],
            loudness_target=(float(raw["loudness_target"]) if type(raw.get("loudness_target")) in (int, float)
                             and -24 <= raw["loudness_target"] <= -14 else None),
            channels=2 if raw.get("channels") == 2 else 1,
            dynamics=DynamicsSettings.from_dict(raw.get("dynamics")),
            mic_effects=MicEffectsSettings.from_dict(raw.get("mic_effects")),
            limiter_ceiling=(None if raw.get("limiter_ceiling", 1.0) is None
                             else max(0.1, _clamp_volume(raw.get("limiter_ceiling", 1.0)))),
            confirm_before_play=confirm_before_play,
            bgm_repeat=bgm_repeat,
            se_repeat=se_repeat,
            voice_enabled=voice_enabled,
            voice_semitones=voice_semitones,
            voice_formant=voice_formant,
            voice_mode=voice_mode,
            bgm_presets=bgm_presets,
            se_presets=se_presets,
        )
        self.history = EditHistory(self.state)
        if version == 0 and not self.read_only:
            try:
                self.save()
            except OSError as exc:
                self._stop_saving("旧設定を更新できません", exc)
        return self.state

    def save(self) -> None:
        """現在の状態をJSONに保存。"""
        if self.read_only:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # volume / playback_volume は SE 音量と同じ値で保存（後方互換）
        self.state.playback_volume = self.state.se_volume
        self.state.volume = self.state.se_volume
        payload = {
            **self.original,
            "schema_version": 1, "contrast": self.state.contrast, "compact": self.state.compact,
            "font_scale": self.state.font_scale, "window_size": self.state.window_size,
            "hidden_panels": self.state.hidden_panels, "slot_width_ratio": self.state.slot_width_ratio,
            "live_view": self.state.live_view, "blocksize": self.state.blocksize,
            "loudness_target": self.state.loudness_target,
            "profile_types": self.state.profile_types,
            "cue_sheets": {name: [asdict(c) for c in cues] for name, cues in self.state.cue_sheets.items()},
            "multi_se": self.state.multi_se, "crossfade": self.state.crossfade,
            "fade_seconds": self.state.fade_seconds,
            "listeners": self.state.listeners,
            "current_listener": self.state.current_listener,
            "slots_by_listener": {
                name: [asdict(slot) for slot in slots]
                for name, slots in self.state.slots_by_listener.items()
            },
            "always_on_top": self.state.always_on_top,
            "volume": self.state.se_volume,
            "input_device_name": self.state.input_device_name,
            "output_device_name": self.state.output_device_name,
            "monitor_device_name": self.state.monitor_device_name,
            "mic_volume": self.state.mic_volume,
            "mic_type": self.state.mic_type,
            "mic_gain_condenser_db": self.state.mic_gain_condenser_db,
            "mic_gain_dynamic_db": self.state.mic_gain_dynamic_db,
            "playback_volume": self.state.se_volume,
            "bgm_volume": self.state.bgm_volume,
            "se_volume": self.state.se_volume,
            "mix_enabled": self.state.mix_enabled,
            "channels": self.state.channels,
            "dynamics": asdict(self.state.dynamics),
            "mic_effects": asdict(self.state.mic_effects),
            "limiter_ceiling": self.state.limiter_ceiling,
            "confirm_before_play": self.state.confirm_before_play,
            "bgm_repeat": self.state.bgm_repeat,
            "se_repeat": self.state.se_repeat,
            "voice_enabled": self.state.voice_enabled,
            "voice_semitones": self.state.voice_semitones,
            "voice_formant": self.state.voice_formant,
            "voice_mode": self.state.voice_mode,
            "volume_presets": {
                "bgm": [asdict(preset) for preset in self.state.bgm_presets],
                "se": [asdict(preset) for preset in self.state.se_presets],
            },
        }
        if self.path.exists():
            previous = self.path.read_bytes()
            try:
                previous_data = read_object(previous)
            except ValueError:
                previous_data = {}
            if previous_data.get("schema_version") == 1 and previous_data != payload:
                atomic_bytes(self.path.with_suffix(".previous.json"), previous)
        write_json(self.path, payload)
        self.history.record(self.state)

    def cues(self):
        return self.state.cue_sheets.setdefault(self.state.current_listener, [])

    def sequence(self):
        return self.cues() or [Cue(s.slot_id, s.slot_id) for s in self.get_slots() if s.is_assigned()]

    def get_slots(self, listener: Optional[str] = None) -> list[SlotConfig]:
        """指定リスナー（省略時は現在）のスロット一覧。"""
        name = listener or self.state.current_listener
        self._ensure_listener(name)
        return self.state.slots_by_listener[name]

    def set_current_listener(self, name: str) -> None:
        """現在のリスナーを切り替え。未登録なら追加。"""
        name = name.strip()
        if not name:
            raise ValueError("リスナー名が空です")
        if name not in self.state.listeners:
            self.add_listener(name)
        self.state.current_listener = name

    def add_listener(self, name: str) -> None:
        """リスナーを追加（重複は無視）。"""
        name = name.strip()
        if not name:
            raise ValueError("リスナー名が空です")
        if name not in self.state.listeners:
            self.state.listeners.append(name)
        self._ensure_listener(name)

    def remove_listener(self, name: str) -> None:
        """リスナーを削除。最後の1人は削除不可。"""
        if name not in self.state.listeners:
            raise KeyError(f"リスナーが存在しません: {name}")
        if len(self.state.listeners) <= 1:
            raise ValueError("最後のリスナーは削除できません")
        self.state.profile_types.pop(name, None)
        self.state.cue_sheets.pop(name, None)
        self.state.listeners.remove(name)
        self.state.slots_by_listener.pop(name, None)
        if self.state.current_listener == name:
            self.state.current_listener = self.state.listeners[0]

    def assign_slot(
        self,
        index: int,
        audio_path: str,
        label: Optional[str] = None,
        listener: Optional[str] = None,
        *,
        kind: Optional[str] = None,
        description: Optional[str] = None,
    ) -> SlotConfig:
        """スロットに音声を割り当て。kind を渡したときだけ種別を変える。"""
        self._validate_index(index)
        slots = self.get_slots(listener)
        path = str(audio_path).strip()
        if not path:
            raise ValueError("音声パスが空です")
        slots[index].audio_path = path
        if kind is not None:
            new_kind = _normalize_kind(kind)
            if slots[index].kind != new_kind:
                slots[index].loop = new_kind == "bgm"
            slots[index].kind = new_kind
        if label is not None:
            slots[index].label = label.strip()
        elif not slots[index].label:
            slots[index].label = PureWindowsPath(path).stem
        if description is not None:
            slots[index].description = description.strip()
        return slots[index]

    def clear_slot(
        self, index: int, listener: Optional[str] = None, *, kind: str = "se"
    ) -> SlotConfig:
        """スロットの割当を解除。種別（アイコン）は残す。"""
        del kind
        self._validate_index(index)
        slots = self.get_slots(listener)
        kept = slots[index].kind
        kept_loop = slots[index].loop
        kept_volume = slots[index].volume
        slots[index] = SlotConfig(kind=kept, loop=kept_loop, volume=kept_volume, slot_id=slots[index].slot_id)
        return slots[index]

    def set_slot_label(
        self,
        index: int,
        label: str,
        listener: Optional[str] = None,
        *,
        kind: str = "se",
    ) -> SlotConfig:
        """スロットの表示ラベルだけ変更。"""
        del kind
        self._validate_index(index)
        slots = self.get_slots(listener)
        slots[index].label = label.strip()
        return slots[index]

    def set_slot_description(
        self,
        index: int,
        description: str,
        listener: Optional[str] = None,
        *,
        kind: str = "se",
    ) -> SlotConfig:
        """スロットの説明文を変更。"""
        del kind
        self._validate_index(index)
        slots = self.get_slots(listener)
        slots[index].description = str(description).strip()
        return slots[index]

    def set_slot_end_description(
        self,
        index: int,
        description: str,
        listener: Optional[str] = None,
        *,
        kind: str = "se",
    ) -> SlotConfig:
        """スロットの終了説明を変更。"""
        del kind
        self._validate_index(index)
        slots = self.get_slots(listener)
        slots[index].end_description = str(description).strip()
        return slots[index]

    def set_volume(self, volume: float) -> float:
        """音量を 0.0〜1.0 にクランプして設定（playback_volume と同期）。"""
        return self.set_playback_volume(volume)

    def set_input_device_name(self, name: str) -> str:
        """入力デバイス名を設定。空文字はOSデフォルト。"""
        self.state.input_device_name = str(name).strip()
        return self.state.input_device_name

    def set_output_device_name(self, name: str) -> str:
        """出力デバイス名を設定。空文字はOSデフォルト。"""
        self.state.output_device_name = str(name).strip()
        return self.state.output_device_name

    def set_monitor_device_name(self, name: str) -> str:
        """自分へのモニター出力名。空文字は自動選択。"""
        self.state.monitor_device_name = str(name).strip()
        return self.state.monitor_device_name

    def set_mic_volume(self, v: float) -> float:
        """マイク音量を 0.0〜1.0 にクランプして設定。"""
        self.state.mic_volume = _clamp_volume(v)
        return self.state.mic_volume

    def set_mic_type(self, mic_type: str) -> str:
        """知らない種類はコンデンサーに戻す。ゲインは種類ごとに覚えている。"""
        self.state.mic_type = mic_type if mic_type in MIC_TYPES else "condenser"
        return self.state.mic_type

    def current_mic_gain_db(self) -> float:
        if self.state.mic_type == "dynamic":
            return self.state.mic_gain_dynamic_db
        return self.state.mic_gain_condenser_db

    def set_mic_gain_db(self, db: float) -> float:
        """今のマイク種類の入力ゲインを 0〜36 dB で設定する。"""
        value = _bounded(db, 0, MIC_GAIN_MAX_DB, self.current_mic_gain_db())
        if self.state.mic_type == "dynamic":
            self.state.mic_gain_dynamic_db = value
        else:
            self.state.mic_gain_condenser_db = value
        return value

    def set_playback_volume(self, v: float) -> float:
        """SE音量を 0.0〜1.0 にクランプして設定（volume と同期）。"""
        return self.set_se_volume(v)

    def set_bgm_volume(self, v: float) -> float:
        """BGM音量を 0.0〜1.0 にクランプして設定。"""
        self.state.bgm_volume = _clamp_volume(v)
        return self.state.bgm_volume

    def set_se_volume(self, v: float) -> float:
        """SE音量を 0.0〜1.0 にクランプして設定（playback_volume と同期）。"""
        clamped = _clamp_volume(v)
        self.state.se_volume = clamped
        self.state.playback_volume = clamped
        self.state.volume = clamped
        return clamped

    def set_slot_kind(
        self,
        index: int,
        kind: str,
        listener: Optional[str] = None,
        *,
        source: Optional[str] = None,
    ) -> SlotConfig:
        """その場で BGM / SE を切り替える。並びは動かさない。"""
        del source
        self._validate_index(index)
        slot = self.get_slots(listener)[index]
        new_kind = _normalize_kind(kind)
        if slot.kind != new_kind:
            slot.loop = new_kind == "bgm"
        slot.kind = new_kind
        return slot

    def set_slot_loop(
        self,
        index: int,
        enabled: bool,
        listener: Optional[str] = None,
    ) -> bool:
        """その枠だけ繰り返すかを保存する。"""
        self._validate_index(index)
        slot = self.get_slots(listener)[index]
        slot.loop = bool(enabled)
        return slot.loop

    def set_slot_volume(
        self,
        index: int,
        volume: float,
        listener: Optional[str] = None,
    ) -> float:
        """その枠の初期音量を 0.0〜1.0 で保存する。"""
        self._validate_index(index)
        slot = self.get_slots(listener)[index]
        slot.volume = _clamp_volume(volume)
        return slot.volume

    def move_slot(
        self,
        source_index: int,
        target_index: int,
        listener: Optional[str] = None,
        *,
        source: str = "se",
        target: Optional[str] = None,
    ) -> SlotConfig:
        """スロットを別の位置へ移す。種別はスロットに付いたまま。"""
        del source, target
        self._validate_index(source_index)
        self._validate_index(target_index)
        slots = self.get_slots(listener)
        if source_index == target_index:
            return slots[source_index]
        item = slots.pop(source_index)
        slots.insert(target_index, item)
        return item

    def set_mix_enabled(self, enabled: bool) -> bool:
        """ミックス出力のON/OFF。"""
        self.state.mix_enabled = bool(enabled)
        return self.state.mix_enabled

    def set_confirm_before_play(self, enabled: bool) -> bool:
        """再生前確認ダイアログのON/OFF。"""
        self.state.confirm_before_play = bool(enabled)
        return self.state.confirm_before_play

    def set_bgm_repeat(self, enabled: bool) -> bool:
        """BGMを繰り返すか。"""
        self.state.bgm_repeat = bool(enabled)
        return self.state.bgm_repeat

    def set_se_repeat(self, enabled: bool) -> bool:
        """SEを繰り返すか。"""
        self.state.se_repeat = bool(enabled)
        return self.state.se_repeat

    def set_voice_enabled(self, enabled: bool) -> bool:
        """ボイスチェンジのON/OFF。"""
        self.state.voice_enabled = bool(enabled)
        return self.state.voice_enabled

    def set_voice_semitones(self, semitones: float) -> float:
        """マイクの音程を半音で設定（-12〜+12）。"""
        self.state.voice_semitones = clamp_semitones(semitones)
        return self.state.voice_semitones

    def set_voice_formant(self, formant: float) -> float:
        """声質（喉の太さ）を半音で設定。マイナスで太く、プラスで細い。"""
        self.state.voice_formant = clamp_semitones(formant)
        return self.state.voice_formant

    def set_voice_mode(self, mode: str) -> str:
        """pitch（音程）か robot（リング変調）。"""
        self.state.voice_mode = normalize_voice_mode(mode)
        return self.state.voice_mode

    def presets(self, kind: str) -> list[VolumePreset]:
        """BGM または SE の音量パターン。"""
        if _normalize_kind(kind) == "bgm":
            return self.state.bgm_presets
        return self.state.se_presets

    def record_volume_preset(
        self, index: int, name: Optional[str] = None, *, kind: str = "bgm"
    ) -> VolumePreset:
        """今の BGM または SE 音量だけをパターンへ記録する。"""
        self._validate_preset_index(index)
        channel = _normalize_kind(kind)
        preset = self.presets(channel)[index]
        preset.volume = (
            self.state.bgm_volume if channel == "bgm" else self.state.se_volume
        )
        preset.saved = True
        if name is not None:
            preset.name = str(name).strip()
        return preset

    def rename_volume_preset(
        self, index: int, name: str, *, kind: str = "bgm"
    ) -> VolumePreset:
        """パターンの表示名だけ変える。"""
        self._validate_preset_index(index)
        preset = self.presets(kind)[index]
        preset.name = str(name).strip()
        return preset

    def clear_volume_preset(self, index: int, *, kind: str = "bgm") -> VolumePreset:
        """パターンの記録を消す。"""
        self._validate_preset_index(index)
        presets = self.presets(kind)
        presets[index] = VolumePreset()
        return presets[index]

    def snapshot(self) -> SoundboardState:
        """状態のディープコピー。"""
        return deepcopy(self.state)

    def _ensure_listener(self, name: str) -> None:
        self.state.profile_types.setdefault(name, "リスナー")
        self.state.cue_sheets.setdefault(name, [])
        slots = self.state.slots_by_listener.get(name)
        if not isinstance(slots, list):
            self.state.slots_by_listener[name] = _empty_slots()
            return
        while len(slots) < SLOT_COUNT:
            slots.append(SlotConfig(kind="se"))
        if len(slots) > SLOT_COUNT:
            del slots[SLOT_COUNT:]
        for slot in slots:
            slot.kind = _normalize_kind(slot.kind)

    @staticmethod
    def _parse_preset_banks(raw: object) -> tuple[list[VolumePreset], list[VolumePreset]]:
        """新形式（bgm/se）と、まとめて保存していた旧形式の両方を読む。"""
        if isinstance(raw, dict):
            return (
                ConfigStore._parse_channel_presets(raw.get("bgm"), "bgm"),
                ConfigStore._parse_channel_presets(raw.get("se"), "se"),
            )
        bgm = _empty_presets()
        se = _empty_presets()
        if isinstance(raw, list):
            for i, item in enumerate(raw[:PRESET_COUNT]):
                if not isinstance(item, dict):
                    continue
                bgm[i] = ConfigStore._preset_from_dict(item, "bgm")
                se[i] = ConfigStore._preset_from_dict(item, "se")
        return bgm, se

    @staticmethod
    def _parse_channel_presets(raw: object, channel: str) -> list[VolumePreset]:
        presets = _empty_presets()
        if not isinstance(raw, list):
            return presets
        for i, item in enumerate(raw[:PRESET_COUNT]):
            if not isinstance(item, dict):
                continue
            presets[i] = ConfigStore._preset_from_dict(item, channel)
        return presets

    @staticmethod
    def _preset_from_dict(item: dict, channel: str) -> VolumePreset:
        if "volume" in item:
            volume = _clamp_volume(item.get("volume", 1.0))
        elif channel == "bgm":
            volume = _clamp_volume(item.get("bgm_volume", 1.0))
        else:
            volume = _clamp_volume(item.get("se_volume", 1.0))
        return VolumePreset(
            name=str(item.get("name") or ""),
            volume=volume,
            saved=bool(item.get("saved", False)),
        )

    def _validate_preset_index(self, index: int) -> None:
        if not isinstance(index, int) or index < 0 or index >= PRESET_COUNT:
            raise IndexError(f"音量パターンは 0〜{PRESET_COUNT - 1} です: {index}")

    @staticmethod
    def _parse_slots(raw: object) -> list[SlotConfig]:
        """一覧、または旧形式（bgm/se の区画）を40枠の一覧にする。"""
        slots = _empty_slots()
        if isinstance(raw, dict):
            pos = 0
            for kind in SLOT_KINDS:
                items = raw.get(kind) or []
                if not isinstance(items, list):
                    continue
                for item in items[:LEGACY_BANK_COUNT]:
                    if pos >= SLOT_COUNT:
                        break
                    if isinstance(item, dict):
                        item_kind = _normalize_kind(item.get("kind") or kind)
                        slots[pos] = ConfigStore._slot_from_dict(item, item_kind)
                    else:
                        slots[pos] = SlotConfig(kind=kind)
                    pos += 1
            return slots
        if isinstance(raw, list):
            for i, item in enumerate(raw[:SLOT_COUNT]):
                if not isinstance(item, dict):
                    continue
                kind = _normalize_kind(item.get("kind"))
                slots[i] = ConfigStore._slot_from_dict(item, kind)
            return slots
        return slots

    @staticmethod
    def _slot_from_dict(item: dict, kind: str) -> SlotConfig:
        return SlotConfig(
            label=str(item.get("label") or ""),
            audio_path=str(item.get("audio_path") or ""),
            description=str(item.get("description") or ""),
            end_description=str(item.get("end_description") or ""),
            kind=kind,
            loop=bool(item["loop"]) if "loop" in item else kind == "bgm",
            volume=_slot_volume(item),
            category=str(item.get("category") or ""),
            favorite=bool(item.get("favorite", False)),
            shortcut=str(item.get("shortcut") or "").lower(),
            slot_id=str(item.get("slot_id") or new_id()),
            loop_start=_bounded(item.get("loop_start"), 0, .999999, 0),
            loop_end=_bounded(item.get("loop_end"), .000001, 1, 1),
        )

    @staticmethod
    def _validate_index(index: int) -> None:
        if not isinstance(index, int) or index < 0 or index >= SLOT_COUNT:
            raise IndexError(f"スロット番号は 0〜{SLOT_COUNT - 1} です: {index}")
