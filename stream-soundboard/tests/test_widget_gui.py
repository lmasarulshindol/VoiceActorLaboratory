"""StreamSoundboardWidget のテスト。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from stream_soundboard import help_content
from stream_soundboard.widget_gui import StreamSoundboardWidget


class TestWidgetInit:
    def test_枠は40個で先頭に種別アイコン(self, widget: StreamSoundboardWidget):
        assert len(widget._slot_buttons) == 40
        assert len(widget._kind_buttons) == 40
        assert len(widget._description_entries) == 40
        assert len(widget._end_description_entries) == 40
        assert widget._section_frame.cget("text").startswith("音声")
        assert widget._kind_buttons[0].cget("text") == "◆"

    def test_初期ステータス(self, widget: StreamSoundboardWidget):
        assert widget._status_var.get() in (
            "準備完了",
            "デバイス一覧を更新",
            "起動中…",
        )

    def test_未割当ボタン表示(self, widget: StreamSoundboardWidget):
        text = widget._slot_buttons[0].cget("text")
        assert "枠 1" in text
        assert widget._kind_buttons[0].cget("text") == "◆"


class TestLeftClickPlay:
    def test_未割当はinfoダイアログ(self, widget: StreamSoundboardWidget):
        with patch("stream_soundboard.widget_gui.messagebox.showinfo") as info:
            widget._on_left_click(0)
            info.assert_called_once()
        widget.player.play.assert_not_called()

    def test_キャンセルなら再生しない(self, widget: StreamSoundboardWidget, tmp_path: Path):
        wav = tmp_path / "hi.wav"
        wav.write_bytes(b"RIFF")
        widget.store.assign_slot(0, str(wav), label="挨拶")
        with patch(
            "stream_soundboard.widget_gui.messagebox.askokcancel", return_value=False
        ):
            widget._on_left_click(0)
        widget.player.play.assert_not_called()
        assert widget._status_var.get() == "キャンセル"

    def test_OKなら再生する(self, widget: StreamSoundboardWidget, tmp_path: Path):
        wav = tmp_path / "hi.wav"
        wav.write_bytes(b"RIFF")
        widget.store.assign_slot(0, str(wav), label="挨拶")
        with patch(
            "stream_soundboard.widget_gui.messagebox.askokcancel", return_value=True
        ):
            widget._on_left_click(0)
        widget.player.play.assert_called_once()
        assert widget.player.play.call_args.kwargs["kind"] == "se"
        assert "再生中" in widget._status_var.get()

    def test_欠落ファイルはエラー(self, widget: StreamSoundboardWidget):
        widget.store.assign_slot(0, str(Path("Z:/no/such/file.wav")), label="欠")
        with patch("stream_soundboard.widget_gui.messagebox.showerror") as err:
            widget._on_left_click(0)
            err.assert_called_once()
        widget.player.play.assert_not_called()


class TestRightClickMenus:
    def test_割当(self, widget: StreamSoundboardWidget, tmp_path: Path):
        path = str(tmp_path / "a.mp3")
        Path(path).write_bytes(b"x")
        widget._context_index = 2
        with patch(
            "stream_soundboard.widget_gui.filedialog.askopenfilename",
            return_value=path,
        ):
            widget._menu_assign()
        slot = widget.store.get_slots()[2]
        assert slot.audio_path == path
        assert widget._kind_buttons[2].cget("text") == "◆"
        widget._context_index = 2
        widget._menu_set_bgm()
        assert widget.store.get_slots()[2].audio_path == path
        assert widget.store.get_slots()[2].kind == "bgm"
        assert widget._kind_buttons[2].cget("text") == "♪"

    def test_割当キャンセル(self, widget: StreamSoundboardWidget):
        widget._context_index = 0
        with patch(
            "stream_soundboard.widget_gui.filedialog.askopenfilename",
            return_value="",
        ):
            widget._menu_assign()
        assert widget.store.get_slots()[0].is_assigned() is False

    def test_ラベル変更(self, widget: StreamSoundboardWidget, tmp_path: Path):
        widget.store.assign_slot(1, str(tmp_path / "x.wav"))
        widget._context_index = 1
        with patch(
            "stream_soundboard.widget_gui.simpledialog.askstring",
            return_value="カスタム",
        ):
            widget._menu_rename()
        assert widget.store.get_slots()[1].label == "カスタム"

    def test_割当削除(self, widget: StreamSoundboardWidget, tmp_path: Path):
        widget.store.assign_slot(0, str(tmp_path / "x.wav"), label="消す")
        widget._context_index = 0
        with patch("stream_soundboard.widget_gui.messagebox.askokcancel", return_value=False):
            widget._menu_clear()
        assert widget.store.get_slots()[0].is_assigned() is True
        with patch("stream_soundboard.widget_gui.messagebox.askokcancel", return_value=True):
            widget._menu_clear()
        assert widget.store.get_slots()[0].is_assigned() is False


class TestListenerUI:
    def test_リスナー切替でボタン更新(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        widget.store.assign_slot(0, str(tmp_path / "a.wav"), label="A音")
        widget.store.add_listener("ゲスト")
        widget.store.set_current_listener("ゲスト")
        widget.store.assign_slot(0, str(tmp_path / "b.wav"), label="B音")
        widget.store.set_current_listener("デフォルト")
        widget._listener_var.set("デフォルト")
        widget._on_listener_selected()
        assert "A音" in widget._slot_buttons[0].cget("text")

    def test_リスナー追加(self, widget: StreamSoundboardWidget):
        with patch(
            "stream_soundboard.widget_gui.simpledialog.askstring",
            return_value="新規リスナー",
        ):
            widget._add_listener()
        assert "新規リスナー" in widget.store.state.listeners
        assert widget.store.state.current_listener == "新規リスナー"


class TestOptions:
    def test_停止ボタン(self, widget: StreamSoundboardWidget):
        widget._stop_playback()
        widget.player.stop.assert_called()
        assert "停止" in widget._status_var.get()

    def test_最前面トグル(self, widget: StreamSoundboardWidget):
        # A withdrawn X11 window has no window-manager state. Check Tk requests there.
        original = widget.root.attributes
        calls = []
        def attributes(*args):
            calls.append(args)
            return original(*args)
        widget.root.attributes = attributes
        widget._always_on_top_var.set(False)
        widget._toggle_always_on_top()
        assert widget.store.state.always_on_top is False
        assert widget._status_var.get() == "最前面: OFF"
        assert ("-topmost", False) in calls
        calls.clear()

        widget._always_on_top_var.set(True)
        widget._toggle_always_on_top()
        assert widget.store.state.always_on_top is True
        assert widget._status_var.get() == "最前面: ON"
        assert calls[-1] == ("-topmost", True)
        if widget.root.tk.call("tk", "windowingsystem") == "win32":
            assert original("-topmost") in (1, True, "1")


class TestHelpMenu:
    def test_ヘルプメニューが存在する(self, widget: StreamSoundboardWidget):
        end = widget._menubar.index("end")
        assert end is not None
        labels = [
            widget._menubar.entrycget(i, "label")
            for i in range(int(end) + 1)
            if widget._menubar.type(i) == "cascade"
        ]
        assert "ヘルプ" in labels

    def test_ヘルプウィンドウを開ける(self, widget: StreamSoundboardWidget):
        widget._show_help_window("テスト", "本文サンプル")
        assert len(widget._help_windows) == 1
        win = widget._help_windows[0]
        assert win.winfo_exists()
        widget._on_help_close(win)
        assert widget._help_windows == []

    def test_VB_CABLEサイトを開く(self, widget: StreamSoundboardWidget):
        with patch("stream_soundboard.widget_gui.webbrowser.open") as open_url:
            widget._open_vb_cable_site()
            open_url.assert_called_once_with(help_content.VB_CABLE_URL)
        assert "VB-CABLE" in widget._status_var.get()


class _Pointer:
    def __init__(self, x: int = 0, y: int = 0):
        self.x_root = x
        self.y_root = y


class TestDragReorder:
    def test_クリックのままなら再生する(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        wav = tmp_path / "hi.wav"
        wav.write_bytes(b"RIFF")
        widget.store.state.confirm_before_play = False
        widget.store.assign_slot(0, str(wav), label="挨拶", kind="se")
        widget._on_slot_press(_Pointer(), 0)
        widget._on_slot_release(_Pointer())
        widget.player.play.assert_called_once()
        assert widget.player.play.call_args.kwargs["kind"] == "se"

    def test_ドラッグで並べ替えても種別は付いていく(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        widget.store.assign_slot(
            0, str(tmp_path / "hit.wav"), label="拍手", kind="se", description="入場"
        )
        widget.store.assign_slot(1, str(tmp_path / "song.wav"), label="朝", kind="bgm")
        widget._press = (0, 0, 0)
        widget._drag_active = True
        widget._drop_target = 1
        widget._on_slot_release(_Pointer(40, 40))
        assert widget.store.get_slots()[0].label == "朝"
        assert widget.store.get_slots()[0].kind == "bgm"
        assert widget.store.get_slots()[1].label == "拍手"
        assert widget.store.get_slots()[1].description == "入場"
        assert widget.store.get_slots()[1].kind == "se"
        assert widget._kind_buttons[0].cget("text") == "♪"
        assert widget._kind_buttons[1].cget("text") == "◆"


class TestLayoutAndVolume:
    def test_説明欄が保存され件数表示が変わる(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        widget.store.assign_slot(0, str(tmp_path / "a.wav"), label="挨拶", kind="se")
        widget._description_vars[0].set("入室したとき")
        widget._end_description_vars[0].set("退室したとき")
        assert widget.store.get_slots()[0].description == "入室したとき"
        assert widget.store.get_slots()[0].end_description == "退室したとき"
        widget._refresh_buttons()
        assert widget._description_vars[0].get() == "入室したとき"
        assert widget._end_description_vars[0].get() == "退室したとき"
        assert widget._section_frame.cget("text").startswith("音声  1/40")
        widget._context_index = 0
        with patch(
            "stream_soundboard.widget_gui.simpledialog.askstring",
            return_value="拍手のあと",
        ):
            widget._menu_edit_description()
        assert widget.store.get_slots()[0].description == "拍手のあと"
        assert widget._description_vars[0].get() == "拍手のあと"

    def test_ボイスチェンジは設定を隠しても見える(self, widget: StreamSoundboardWidget):
        assert widget._voice_frame.master == widget._live_controls
        assert widget._voice_frame.winfo_manager() == "pack"
        widget._settings_frame.pack_forget()
        assert widget._settings_frame.winfo_manager() == ""
        assert widget._voice_frame.winfo_manager() == "pack"
        with patch("tkinter.messagebox.askokcancel", return_value=True):
            widget.performance.change_mode("リハーサル")
        assert widget._voice_frame.winfo_manager() == ""
        widget.performance.change_mode("準備")
        assert widget._voice_frame.winfo_manager() == "pack"
        slaves = widget._live_controls.pack_slaves()
        assert slaves.index(widget._voice_frame) == slaves.index(widget._volume_rows[0].master) + 1

    def test_マイク種類でゲインが切り替わる(self, widget: StreamSoundboardWidget):
        assert widget._mic_gain_var.get() == 0
        assert widget._mic_type_buttons["condenser"].cget("bg") == "#2f6b4f"
        widget._on_mic_type("dynamic")
        assert widget.store.state.mic_type == "dynamic"
        assert widget._mic_gain_var.get() == 24
        widget.mixer.set_mic_gain_db.assert_called_with(24)
        widget._mic_gain_var.set(30)
        widget._on_mic_gain()
        assert widget.store.state.mic_gain_dynamic_db == pytest.approx(30.0)
        widget._on_mic_type("condenser")
        assert widget._mic_gain_var.get() == 0
        assert widget.store.state.mic_gain_dynamic_db == pytest.approx(30.0)
        widget._mic_gain_var.set(40)
        widget._on_mic_gain()
        assert widget._mic_gain_var.get() == 36
        assert widget.store.current_mic_gain_db() == pytest.approx(36.0)

    def test_音量は0から100(self, widget: StreamSoundboardWidget):
        widget._mic_vol_var.set(150)
        widget._on_mic_volume()
        assert widget._mic_vol_var.get() == 100
        assert widget.store.state.mic_volume == pytest.approx(1.0)
        widget._se_vol_var.set(-4)
        widget._on_se_volume()
        assert widget._se_vol_var.get() == 0
        assert widget.store.state.se_volume == pytest.approx(0.0)

    def test_音量パターンはBGMとSEで別(self, widget: StreamSoundboardWidget):
        assert len(widget._preset_buttons["bgm"]) == 5
        assert len(widget._preset_buttons["se"]) == 5
        widget.store.set_mic_volume(0.25)
        widget.store.set_bgm_volume(0.5)
        widget.store.set_se_volume(0.75)
        widget.store.record_volume_preset(0, name="小さめ", kind="bgm")
        widget.store.record_volume_preset(0, name="大きめ", kind="se")
        widget._refresh_preset_buttons()
        widget.store.set_mic_volume(1.0)
        widget.store.set_bgm_volume(1.0)
        widget.store.set_se_volume(1.0)
        widget._mic_vol_var.set(100)
        widget._bgm_vol_var.set(100)
        widget._se_vol_var.set(100)
        widget._apply_volume_preset("bgm", 0)
        assert widget.store.state.mic_volume == pytest.approx(1.0)
        assert widget.store.state.bgm_volume == pytest.approx(0.5)
        assert widget.store.state.se_volume == pytest.approx(1.0)
        assert "bgm" in widget._volume_fades
        while "bgm" in widget._volume_fades:
            widget._advance_volume_fade()
        assert widget._bgm_vol_var.get() == 50
        assert widget._se_vol_var.get() == 100
        widget.mixer.set_bgm_volume.assert_called()
        widget._apply_volume_preset("se", 0)
        while "se" in widget._volume_fades:
            widget._advance_volume_fade()
        assert widget._se_vol_var.get() == 75
        assert widget._bgm_vol_var.get() == 50
        widget._apply_volume_preset("bgm", 1)
        assert widget.store.state.bgm_volume == pytest.approx(0.5)
        assert "未記録" in widget._status_var.get()


class TestPlaybackControls:
    def test_BGM再生は繰り返してSEを触らない(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        wav = tmp_path / "bgm.wav"
        wav.write_bytes(b"RIFF")
        widget.store.state.confirm_before_play = False
        widget.store.assign_slot(0, str(wav), label="曲")
        widget.store.set_slot_kind(0, "bgm")
        widget._bgm_repeat_var.set(True)
        widget._play_kind("bgm")
        kwargs = widget.player.play.call_args.kwargs
        assert kwargs["kind"] == "bgm"
        assert kwargs["loop"] is True
        widget.player.fade_out.reset_mock()
        widget._stop_kind("se")
        widget.player.fade_out.assert_called_once_with(kind="se", seconds=2.0)
        assert 0 in widget._playing_slots.values()
        widget._stop_kind("bgm")
        assert widget._playing_slots == {}
        assert widget._status_var.get() == "BGM停止"

    def test_稼働中の停止は2秒フェード(self, widget: StreamSoundboardWidget, tmp_path: Path):
        wav = tmp_path / "bgm.wav"
        wav.write_bytes(b"RIFF")
        widget.store.state.confirm_before_play = False
        widget.store.assign_slot(0, str(wav), label="曲")
        widget.store.set_slot_kind(0, "bgm")
        widget.mixer.is_running.return_value = True
        widget._play_kind("bgm")
        widget.player.fade_out.reset_mock()
        widget.player.stop.reset_mock()
        widget._stop_kind("bgm")
        widget.player.fade_out.assert_called_once_with(kind="bgm", seconds=2.0)
        widget.player.stop.assert_not_called()
        assert widget._playing_slots["bgm"] == 0
        assert widget._fading["bgm"] is True
        assert widget._status_var.get() == "BGMをフェードアウト"
        widget._stop_kind("bgm")
        widget.player.stop.assert_called_once_with(kind="bgm")
        assert widget._playing_slots == {}
        assert widget._status_var.get() == "BGM停止"

    def test_フェード完了で停止表示(self, widget: StreamSoundboardWidget):
        widget._playing_slots["se"] = 1
        widget._fading["se"] = True
        widget._on_play_finished(1)
        assert widget._playing_slots == {}
        assert widget._fading["se"] is False
        assert widget._status_var.get() == "SE停止"

    def test_繰り返しは枠ごとでシークできる(self, widget: StreamSoundboardWidget):
        widget.store.assign_slot(0, "a.wav", label="曲", kind="bgm")
        widget.store.assign_slot(1, "b.wav", label="効果")
        widget.store.assign_slot(2, "c.wav", label="夜", kind="bgm")
        widget.store.set_slot_loop(2, False)
        widget._refresh_buttons()
        assert widget._repeat_buttons["bgm"].cget("text") == "↻"
        assert widget._loop_buttons[0].cget("bg") != widget._loop_buttons[1].cget("bg")
        assert widget.store.get_slots()[0].loop is True
        assert widget.store.get_slots()[2].loop is False
        widget._toggle_slot_loop(1)
        assert widget.store.get_slots()[1].loop is True
        assert "bgm" in widget._seek_scales
        widget.mixer.is_running.return_value = True
        widget._seek_drag["bgm"] = True
        widget._on_seek_moved("bgm", "250")
        widget.mixer.seek_kind.assert_called_once_with("bgm", 0.25)

    def test_SEは初期状態で繰り返さない(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        wav = tmp_path / "se.wav"
        wav.write_bytes(b"RIFF")
        widget.store.state.confirm_before_play = False
        widget.store.assign_slot(1, str(wav), label="効果")
        widget._on_left_click(1)
        assert widget.player.play.call_args.kwargs["loop"] is False
        assert widget.player.play.call_args.kwargs["kind"] == "se"
        assert widget.player.play.call_args.kwargs["gain"] == pytest.approx(1.0)
        widget.store.set_slot_volume(1, 0.4)
        widget.player.play.reset_mock()
        widget.mixer.set_se_volume.reset_mock()
        widget._on_left_click(1)
        assert widget.player.play.call_args.kwargs["gain"] == pytest.approx(1.0)
        assert widget.store.state.se_volume == pytest.approx(0.4)
        assert widget._se_vol_var.get() == 40
        widget.mixer.set_se_volume.assert_called_with(pytest.approx(0.4))
        widget._volume_vars[1].set(15)
        assert widget.store.get_slots()[1].volume == pytest.approx(0.15)
        assert widget._se_vol_var.get() == 15

    def test_別のBGMはフェードしてから再生する(
        self, widget: StreamSoundboardWidget, tmp_path: Path
    ):
        first = tmp_path / "a.wav"
        second = tmp_path / "b.wav"
        first.write_bytes(b"RIFF")
        second.write_bytes(b"RIFF")
        widget.store.state.confirm_before_play = False
        widget.store.assign_slot(0, str(first), label="朝", kind="bgm")
        widget.store.assign_slot(1, str(second), label="夜", kind="bgm")
        widget.mixer.is_running.return_value = True
        widget._play_slot(0, "bgm")
        widget.player.play.reset_mock()
        widget.player.fade_out.reset_mock()
        widget._play_slot(1, "bgm")
        widget.player.fade_out.assert_called_once_with(kind="bgm", seconds=2.0)
        widget.player.play.assert_not_called()
        assert widget._queued_play["bgm"]["label"] == "夜"
        widget._start_queued("bgm")
        widget.player.play.assert_called_once()
        assert widget.player.play.call_args.args[0] == second
        assert widget._playing_slots["bgm"] == 1
        assert "夜" in widget._status_var.get()


class TestVoiceGui:
    def test_高めプリセットがミキサーへ渡る(self, widget: StreamSoundboardWidget):
        widget.mixer.set_voice.reset_mock()
        widget._apply_voice_preset("high")
        widget.mixer.set_voice.assert_called_with(
            enabled=True, semitones=3.0, formant=0.0, mode="pitch"
        )
        assert widget.store.state.voice_enabled is True
        assert widget.store.state.voice_semitones == 3
        assert widget.store.state.voice_formant == 0
        assert widget._voice_var.get() is True

    def test_音程を動かしてもオフのまま(self, widget: StreamSoundboardWidget):
        widget._voice_var.set(False)
        widget.store.set_voice_enabled(False)
        widget._voice_semi_var.set(5)
        widget._on_voice_semitones()
        widget._voice_formant_var.set(-4)
        widget._on_voice_formant()
        assert widget.store.state.voice_enabled is False
        assert widget._voice_var.get() is False
        assert widget.store.state.voice_semitones == 5
        assert widget.store.state.voice_formant == -4


def test_reconnect_drops_missing_mic_and_reopens(widget: StreamSoundboardWidget, monkeypatch):
    from stream_soundboard.audio_devices import DeviceInfo
    from stream_soundboard import widget_gui as gui

    mic = DeviceInfo(7, "Test Mic", 1, 0, 48000.0)
    cable = DeviceInfo(8, "CABLE Input", 0, 2, 48000.0)
    monkeypatch.setattr(gui, "reset_portaudio", lambda: None)
    monkeypatch.setattr(gui, "list_input_devices", lambda: [mic])
    monkeypatch.setattr(gui, "list_output_devices", lambda: [cable])
    monkeypatch.setattr(gui, "get_default_input_device", lambda: mic)
    monkeypatch.setattr(gui, "get_default_output_device", lambda: cable)
    monkeypatch.setattr(gui, "find_device_by_name", lambda *args, **kwargs: cable)
    widget.store.state.input_device_name = "消えたマイク"
    widget.store.state.output_device_name = "CABLE Input"
    widget.performance.fault = "ミックス出力が停止しました"
    widget.mixer.is_running.return_value = True
    widget.performance.reconnect()
    assert widget.mixer.start.call_args.args[:2] == (7, 8)
    assert widget._input_var.get() == "Test Mic"
    assert widget.performance.fault == ""


def test_startup_device_worker_does_not_block_tk(widget, monkeypatch):
    import threading
    import time
    from stream_soundboard.audio_devices import DeviceInfo
    entered, release = threading.Event(), threading.Event()
    mic = DeviceInfo(1, "Delayed mic", 1, 0, 48000)
    cable = DeviceInfo(2, "CABLE Input", 0, 2, 48000)
    def slow_query():
        entered.set()
        assert release.wait(3)
        return [mic], [cable], mic, cable, cable
    monkeypatch.setattr(widget, "_query_devices", slow_query)
    widget._background_startup = True
    widget.store.state.mix_enabled = False
    widget._deferred_startup()
    try:
        assert entered.wait(2)
        assert widget._startup_pending == "devices"
        ticks = []
        widget.root.after(0, lambda: ticks.append(True))
        widget.root.update()
        assert ticks == [True]
    finally:
        release.set()
    deadline = time.monotonic() + 3
    while widget._startup_pending and time.monotonic() < deadline:
        widget.root.update()
        time.sleep(.01)
    assert widget._startup_pending is None
    assert widget._input_var.get() == "Delayed mic"
    assert widget._output_var.get() == "CABLE Input"


def test_safe_startup_skips_audio_devices(widget, monkeypatch):
    from unittest.mock import Mock
    query = Mock(side_effect=AssertionError("must not query"))
    monkeypatch.setattr(widget, "_query_devices", query)
    widget._safe_startup = True
    widget.store.state.mix_enabled = True
    widget._deferred_startup()
    query.assert_not_called()
    assert not widget.store.state.mix_enabled
    assert not widget._mix_enabled_var.get()
