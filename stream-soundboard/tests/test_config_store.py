"""ConfigStore のテスト。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stream_soundboard.config_store import SLOT_COUNT, ConfigStore, SlotConfig


@pytest.fixture
def store(tmp_path: Path) -> ConfigStore:
    s = ConfigStore(tmp_path / "config.json")
    s.load()
    return s


class TestSlotConfig:
    def test_未割当はis_assignedがFalse(self):
        assert SlotConfig().is_assigned() is False

    def test_パスありはis_assignedがTrue(self):
        assert SlotConfig(audio_path="a.wav").is_assigned() is True

    def test_display_labelはカスタム優先(self):
        s = SlotConfig(label="挨拶", audio_path="x/hello.wav")
        assert s.display_label(0) == "挨拶"

    def test_display_labelはファイル名フォールバック(self):
        s = SlotConfig(audio_path="x/thanks.mp3")
        assert s.display_label(2) == "thanks"

    def test_display_labelはデフォルト番号(self):
        assert SlotConfig().display_label(4) == "枠 5"
        assert SlotConfig(kind="bgm").display_label(0) == "枠 1"


class TestConfigStore:
    def test_初期スロットは40個(self, store: ConfigStore):
        assert store.state.listeners == ["デフォルト"]
        assert store.state.current_listener == "デフォルト"
        slots = store.get_slots()
        assert len(slots) == SLOT_COUNT == 40
        assert all(s.kind == "se" for s in slots)

    def test_リスナー追加と切替(self, store: ConfigStore):
        store.add_listener("太郎")
        store.set_current_listener("太郎")
        assert store.state.current_listener == "太郎"
        assert len(store.get_slots("太郎")) == SLOT_COUNT

    def test_空のリスナー名はエラー(self, store: ConfigStore):
        with pytest.raises(ValueError):
            store.add_listener("  ")

    def test_最後のリスナーは削除不可(self, store: ConfigStore):
        with pytest.raises(ValueError):
            store.remove_listener("デフォルト")

    def test_リスナー削除でカレントが移る(self, store: ConfigStore):
        store.add_listener("花子")
        store.set_current_listener("花子")
        store.remove_listener("花子")
        assert store.state.current_listener == "デフォルト"
        assert "花子" not in store.state.listeners

    def test_スロット割当とクリア(self, store: ConfigStore):
        slot = store.assign_slot(0, r"C:\sounds\hello.wav")
        assert slot.audio_path.endswith("hello.wav")
        assert slot.label == "hello"
        store.clear_slot(0)
        assert store.get_slots()[0].is_assigned() is False

    def test_スロットラベル変更(self, store: ConfigStore):
        store.assign_slot(1, "a/b/c.mp3", label="旧")
        store.set_slot_label(1, "新ラベル")
        assert store.get_slots()[1].label == "新ラベル"

    def test_不正スロット番号(self, store: ConfigStore):
        with pytest.raises(IndexError):
            store.assign_slot(-1, "x.wav")
        with pytest.raises(IndexError):
            store.assign_slot(SLOT_COUNT, "x.wav")

    def test_空パス割当はエラー(self, store: ConfigStore):
        with pytest.raises(ValueError):
            store.assign_slot(0, "  ")

    def test_保存と読込(self, tmp_path: Path):
        path = tmp_path / "cfg.json"
        s1 = ConfigStore(path)
        s1.load()
        s1.add_listener("配信A")
        s1.set_current_listener("配信A")
        s1.assign_slot(3, "/tmp/se.wav", label="効果音")
        s1.set_volume(0.4)
        s1.state.always_on_top = False
        s1.save()

        s2 = ConfigStore(path)
        s2.load()
        assert s2.state.current_listener == "配信A"
        assert s2.state.volume == pytest.approx(0.4)
        assert s2.state.always_on_top is False
        slot = s2.get_slots()[3]
        assert slot.label == "効果音"
        assert slot.audio_path == "/tmp/se.wav"

    def test_壊れたJSONは初期化(self, tmp_path: Path):
        path = tmp_path / "bad.json"
        path.write_text("{broken", encoding="utf-8")
        s = ConfigStore(path)
        s.load()
        assert s.state.listeners == ["デフォルト"]

    def test_音量クランプ(self, store: ConfigStore):
        assert store.set_volume(1.5) == 1.0
        assert store.set_volume(-0.2) == 0.0

    def test_リスナー別スロットは独立(self, store: ConfigStore):
        store.assign_slot(0, "a.wav", label="A")
        store.add_listener("別")
        store.set_current_listener("別")
        store.assign_slot(0, "b.wav", label="B")
        assert store.get_slots("デフォルト")[0].label == "A"
        assert store.get_slots("別")[0].label == "B"

    def test_snapshotは独立コピー(self, store: ConfigStore):
        snap = store.snapshot()
        store.assign_slot(0, "x.wav")
        assert snap.slots_by_listener["デフォルト"][0].is_assigned() is False

    def test_説明の保存とBGMへの割当(self, tmp_path: Path):
        path = tmp_path / "desc.json"
        s1 = ConfigStore(path)
        s1.load()
        s1.assign_slot(
            4, "morning.wav", label="朝", kind="bgm", description="開店前のループ"
        )
        s1.set_slot_description(4, " 朝イチ用 ", kind="bgm")
        s1.save()

        s2 = ConfigStore(path)
        s2.load()
        slot = s2.get_slots()[4]
        assert slot.label == "朝"
        assert slot.audio_path == "morning.wav"
        assert slot.description == "朝イチ用"
        assert slot.end_description == ""
        assert slot.kind == "bgm"

    def test_旧フラット配列は同じ番号に残る(self, tmp_path: Path):
        path = tmp_path / "legacy-slots.json"
        path.write_text(
            '{"listeners": ["デフォルト"], "current_listener": "デフォルト",'
            ' "slots_by_listener": {"デフォルト": ['
            ' {"label": "曲", "audio_path": "a.wav", "kind": "bgm"},'
            ' {"label": "効果", "audio_path": "b.wav", "kind": "se"}'
            "]}}",
            encoding="utf-8",
        )
        s = ConfigStore(path)
        s.load()
        assert s.get_slots()[0].label == "曲"
        assert s.get_slots()[0].kind == "bgm"
        assert s.get_slots()[0].loop is True
        assert s.get_slots()[1].label == "効果"
        assert s.get_slots()[1].kind == "se"
        assert s.get_slots()[1].loop is False
        assert len(s.get_slots()) == SLOT_COUNT

    def test_旧区画はBGMのあとにSEが続く(self, tmp_path: Path):
        path = tmp_path / "banks.json"
        bgm = [{"label": "曲", "audio_path": "a.wav", "kind": "bgm"}]
        bgm.extend({} for _ in range(19))
        se = [{"label": "効果", "audio_path": "b.wav", "kind": "se"}]
        se.extend({} for _ in range(19))
        path.write_text(
            json.dumps(
                {
                    "listeners": ["デフォルト"],
                    "current_listener": "デフォルト",
                    "slots_by_listener": {"デフォルト": {"bgm": bgm, "se": se}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        s = ConfigStore(path)
        s.load()
        assert s.get_slots()[0].label == "曲"
        assert s.get_slots()[0].kind == "bgm"
        assert s.get_slots()[20].label == "効果"
        assert s.get_slots()[20].kind == "se"

    def test_同じ枠の並べ替えは間を詰める(self, store: ConfigStore):
        store.assign_slot(0, "a.wav", label="A", kind="se")
        store.assign_slot(1, "b.wav", label="B", kind="se")
        store.assign_slot(2, "c.wav", label="C", kind="se")
        store.move_slot(0, 2, source="se", target="se")
        assert [s.label for s in store.get_slots()[:3]] == ["B", "C", "A"]

    def test_並べ替えでも種別と説明は付いていく(self, store: ConfigStore):
        store.assign_slot(0, "a.wav", label="A", kind="se", description="メモ")
        store.assign_slot(1, "song.wav", label="朝", kind="bgm")
        moved = store.move_slot(0, 1)
        assert moved.label == "A"
        assert moved.kind == "se"
        assert store.get_slots()[0].label == "朝"
        assert store.get_slots()[0].kind == "bgm"
        assert store.get_slots()[1].label == "A"
        assert store.get_slots()[1].description == "メモ"
        assert len(store.get_slots()) == SLOT_COUNT

    def test_開始と終了の説明は別々に残る(self, tmp_path: Path):
        path = tmp_path / "ends.json"
        s1 = ConfigStore(path)
        s1.load()
        s1.assign_slot(1, "loop.wav", label="森", kind="bgm", description="鳥の声から")
        s1.set_slot_end_description(1, " 風がやむ ", kind="bgm")
        s1.save()
        s2 = ConfigStore(path)
        s2.load()
        slot = s2.get_slots()[1]
        assert slot.description == "鳥の声から"
        assert slot.end_description == "風がやむ"
        assert slot.kind == "bgm"

    def test_同じ位置への移動は変えない(self, store: ConfigStore):
        store.assign_slot(0, "a.wav", label="A", kind="se", description="メモ")
        store.move_slot(0, 0, source="se")
        slot = store.get_slots()[0]
        assert slot.label == "A"
        assert slot.description == "メモ"

    def test_種別はその場で切り替わる(self, store: ConfigStore):
        store.assign_slot(2, "bgm.wav", label="曲", kind="bgm", description="ループ")
        moved = store.set_slot_kind(2, "se")
        assert moved.label == "曲"
        assert moved.description == "ループ"
        assert moved.kind == "se"
        assert moved.loop is False
        assert store.get_slots()[2].audio_path == "bgm.wav"
        store.set_slot_loop(2, True)
        again = store.set_slot_kind(2, "se")
        assert again.loop is True

    def test_初期音量は枠ごとに残る(self, tmp_path: Path):
        path = tmp_path / "vol.json"
        s1 = ConfigStore(path)
        s1.load()
        s1.assign_slot(0, "a.wav", label="大声", kind="se")
        s1.assign_slot(1, "b.wav", label="小声", kind="bgm")
        assert s1.set_slot_volume(0, 1.4) == 1.0
        assert s1.set_slot_volume(1, 0.25) == pytest.approx(0.25)
        s1.save()
        s2 = ConfigStore(path)
        s2.load()
        assert s2.get_slots()[0].volume == pytest.approx(1.0)
        assert s2.get_slots()[1].volume == pytest.approx(0.25)
        assert s2.get_slots()[2].volume == pytest.approx(1.0)
        s2.clear_slot(1)
        assert s2.get_slots()[1].volume == pytest.approx(0.25)
        assert s2.get_slots()[1].is_assigned() is False

    def test_新フィールドの保存と読込(self, tmp_path: Path):
        path = tmp_path / "devices.json"
        s1 = ConfigStore(path)
        s1.load()
        assert s1.set_input_device_name("マイクA") == "マイクA"
        assert s1.set_output_device_name("CABLE Input") == "CABLE Input"
        assert s1.set_monitor_device_name("スピーカー") == "スピーカー"
        assert s1.set_mic_volume(0.55) == pytest.approx(0.55)
        assert s1.set_playback_volume(0.3) == pytest.approx(0.3)
        assert s1.set_mix_enabled(False) is False
        assert s1.set_confirm_before_play(False) is False
        s1.save()

        s2 = ConfigStore(path)
        s2.load()
        assert s2.state.input_device_name == "マイクA"
        assert s2.state.output_device_name == "CABLE Input"
        assert s2.state.monitor_device_name == "スピーカー"
        assert s2.state.mic_volume == pytest.approx(0.55)
        assert s2.state.playback_volume == pytest.approx(0.3)
        assert s2.state.volume == pytest.approx(0.3)
        assert s2.state.mix_enabled is False
        assert s2.state.confirm_before_play is False

        import json

        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["volume"] == pytest.approx(0.3)
        assert raw["playback_volume"] == pytest.approx(0.3)

    def test_旧JSONのvolumeからplayback_volumeへ移行(self, tmp_path: Path):
        path = tmp_path / "legacy.json"
        path.write_text(
            '{"listeners": ["デフォルト"], "current_listener": "デフォルト",'
            ' "slots_by_listener": {}, "always_on_top": true, "volume": 0.7}',
            encoding="utf-8",
        )
        s = ConfigStore(path)
        s.load()
        assert s.state.playback_volume == pytest.approx(0.7)
        assert s.state.bgm_volume == pytest.approx(0.7)
        assert s.state.se_volume == pytest.approx(0.7)
        assert s.get_slots()[0].kind == "se"
        assert s.state.volume == pytest.approx(0.7)
        # 新フィールドはデフォルト
        assert s.state.input_device_name == ""
        assert s.state.output_device_name == ""
        assert s.state.monitor_device_name == ""
        assert s.state.mic_volume == pytest.approx(1.0)
        assert s.state.mix_enabled is True
        assert s.state.confirm_before_play is True

        s.save()
        import json

        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["playback_volume"] == pytest.approx(0.7)
        assert raw["volume"] == pytest.approx(0.7)

    def test_playback_volume優先で旧volumeより勝つ(self, tmp_path: Path):
        path = tmp_path / "both.json"
        path.write_text(
            '{"listeners": ["デフォルト"], "current_listener": "デフォルト",'
            ' "slots_by_listener": {}, "volume": 0.2, "playback_volume": 0.9}',
            encoding="utf-8",
        )
        s = ConfigStore(path)
        s.load()
        assert s.state.playback_volume == pytest.approx(0.9)
        assert s.state.volume == pytest.approx(0.9)

    def test_マイク種類ごとの入力ゲイン(self, tmp_path: Path):
        path = tmp_path / "mic-gain.json"
        s1 = ConfigStore(path)
        s1.load()
        assert s1.state.mic_type == "condenser"
        assert s1.current_mic_gain_db() == pytest.approx(0.0)
        assert s1.state.mic_gain_dynamic_db == pytest.approx(24.0)
        assert s1.set_mic_type("dynamic") == "dynamic"
        assert s1.current_mic_gain_db() == pytest.approx(24.0)
        assert s1.set_mic_gain_db(30.4) == pytest.approx(30.4)
        assert s1.set_mic_gain_db(80) == pytest.approx(36.0)
        s1.set_mic_type("condenser")
        assert s1.current_mic_gain_db() == pytest.approx(0.0)
        assert s1.set_mic_gain_db(6) == pytest.approx(6.0)
        assert s1.set_mic_gain_db(-3) == pytest.approx(0.0)
        s1.set_mic_type("わけわからない")
        assert s1.state.mic_type == "condenser"
        s1.set_mic_type("dynamic")
        s1.save()

        s2 = ConfigStore(path)
        s2.load()
        assert s2.state.mic_type == "dynamic"
        assert s2.state.mic_gain_dynamic_db == pytest.approx(36.0)
        assert s2.state.mic_gain_condenser_db == pytest.approx(0.0)
        assert s2.current_mic_gain_db() == pytest.approx(36.0)

    def test_旧設定はコンデンサー0dBのまま(self, tmp_path: Path):
        path = tmp_path / "legacy-mic.json"
        path.write_text(
            '{"listeners": ["デフォルト"], "current_listener": "デフォルト",'
            ' "slots_by_listener": {}, "mic_volume": 0.8}',
            encoding="utf-8",
        )
        s = ConfigStore(path)
        s.load()
        assert s.state.mic_type == "condenser"
        assert s.state.mic_gain_condenser_db == pytest.approx(0.0)
        assert s.state.mic_gain_dynamic_db == pytest.approx(24.0)
        assert s.state.mic_volume == pytest.approx(0.8)

    def test_micとplaybackの音量クランプ(self, store: ConfigStore):
        assert store.set_mic_volume(1.8) == 1.0
        assert store.set_mic_volume(-0.5) == 0.0
        assert store.set_playback_volume(2.0) == 1.0
        assert store.set_playback_volume(-1.0) == 0.0
        # set_volume も playback と同期
        assert store.set_volume(0.25) == pytest.approx(0.25)
        assert store.state.playback_volume == pytest.approx(0.25)
        assert store.state.volume == pytest.approx(0.25)

    def test_音量パターンの記録と読込(self, tmp_path: Path):
        path = tmp_path / "presets.json"
        s1 = ConfigStore(path)
        s1.load()
        assert len(s1.state.bgm_presets) == 5
        assert len(s1.state.se_presets) == 5
        assert s1.state.bgm_presets[0].saved is False
        assert s1.state.se_presets[0].saved is False
        assert s1.state.bgm_repeat is True
        assert s1.state.se_repeat is False
        s1.set_mic_volume(0.2)
        s1.set_bgm_volume(0.4)
        s1.set_se_volume(0.6)
        s1.record_volume_preset(0, name="小さめ", kind="bgm")
        s1.record_volume_preset(0, name="大きめ", kind="se")
        s1.set_bgm_repeat(False)
        s1.set_se_repeat(True)
        s1.save()

        s2 = ConfigStore(path)
        s2.load()
        bgm = s2.state.bgm_presets[0]
        se = s2.state.se_presets[0]
        assert bgm.saved is True
        assert bgm.name == "小さめ"
        assert bgm.volume == pytest.approx(0.4)
        assert se.saved is True
        assert se.name == "大きめ"
        assert se.volume == pytest.approx(0.6)
        assert s2.state.mic_volume == pytest.approx(0.2)
        assert s2.state.bgm_repeat is False
        assert s2.state.se_repeat is True
        s2.clear_volume_preset(0, kind="bgm")
        assert s2.state.bgm_presets[0].saved is False
        assert s2.state.se_presets[0].saved is True

    def test_音量パターンの範囲外はエラー(self, store: ConfigStore):
        with pytest.raises(IndexError):
            store.record_volume_preset(5, kind="bgm")


def test_配布exeは隣の空設定を使う(monkeypatch, tmp_path: Path):
    import sys

    from main import default_config_path

    exe = tmp_path / "StreamSoundboard.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    path = default_config_path()
    assert path == tmp_path / "config.json"
    assert path.exists() is False
