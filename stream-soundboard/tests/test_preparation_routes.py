"""Behavior of route labels through device selection and actual mixer callbacks."""

import errno
import os
import queue
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from stream_soundboard.audio_devices import DeviceInfo
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.cues import CueRunner
from stream_soundboard.performance import PerformancePanel
from stream_soundboard.widget_gui import MONITOR_OFF, StreamSoundboardWidget, messagebox


MIC = DeviceInfo(2, "USB Mic", 1, 0, 48000)
ALT_MIC = DeviceInfo(3, "Internal Mic", 1, 0, 48000)
CABLE = DeviceInfo(4, "CABLE Input", 0, 2, 48000)
SPEAKER = DeviceInfo(5, "Default Speaker", 0, 2, 48000)
HEADSET = DeviceInfo(6, "Headset", 0, 2, 48000)


class Var:
    def __init__(self, value=None):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


@pytest.fixture
def setup(tmp_path, monkeypatch):
    # Use the mixer and widget callbacks; stub PortAudio and the Tk controls only.
    stream = Mock(return_value=Mock(active=True))
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(Stream=stream))
    b = StreamSoundboardWidget.__new__(StreamSoundboardWidget)
    b.store = ConfigStore(tmp_path / "config.json")
    b._startup_pending = None
    b._startup_after = None
    b._startup_closed = threading.Event()
    b._startup_results = queue.SimpleQueue()
    b._startup_done = Mock()
    b._settings_toggle = Mock()
    b.root = Mock()
    b.library = Mock()
    b.mixer = AudioMixer()
    b.player = Mock()
    b._stop_playback = Mock()
    b._connected_audio_route = None
    b._output_fallback = None
    b._record_diagnostic = None
    for field in ("input", "output", "monitor", "status"):
        setattr(b, f"_{field}_var", Var(""))
    b._mic_mute_var = Var(False)
    b._mix_enabled_var = Var(True)
    b._voice_var = Var(False)
    b._voice_semi_var = Var(0)
    b._voice_formant_var = Var(0)
    b.input_combo, b.output_combo, b.monitor_combo = {}, {}, {}
    panel = PerformancePanel.__new__(PerformancePanel)
    b.performance = panel
    panel.board = b
    panel.send_test = Var(True)
    panel.mode = "準備"
    panel.fault = panel.channel_note = panel.buffer_note = ""
    panel.route, panel.cue_text = Var(""), Var("")
    panel.runner = CueRunner()
    b._apply_device_snapshot(([MIC], [CABLE, SPEAKER, HEADSET], MIC, SPEAKER, CABLE))
    yield b, stream
    b.mixer.stop()


def test_unconnected_does_not_claim_mic_mix_even_if_enabled(setup):
    board, stream = setup
    board.performance.refresh()
    view = board.performance.route.get()
    assert "マイク選択: USB Mic" in view
    assert "ミックス出力: 未接続（選択: CABLE Input）" in view
    assert "マイクに合成" not in view
    assert "自己モニター: 未接続" in view
    stream.assert_not_called()


def test_preview_uses_default_output_not_a_stale_cable_selection(setup):
    board, stream = setup
    board.store.state.mix_enabled = False
    board.performance.refresh()
    view = board.performance.route.get()
    assert "ミックス出力: 停止" in view
    assert "既定出力で試聴" in view
    assert "CABLE Input" not in view
    stream.assert_not_called()


def test_actual_opened_output_and_lazy_monitor_are_distinct(setup):
    board, stream = setup
    board._monitor_var.set("Headset")
    board._start_mix()
    view = board.performance.route.get()
    assert "ミックス出力: CABLE Input" in view
    assert "自己モニター: Headset（再生時のBGM/SEのみ）" in view
    assert "配信先への到達は未確認" in view
    assert stream.call_args.kwargs["device"] == (MIC.index, CABLE.index)
    assert stream.call_count == 1  # Reading the route never opens the monitor stream.


@pytest.mark.parametrize("monitor", [MONITOR_OFF, "CABLE Input", "Missing Headset"])
def test_inactive_monitor_never_appears_as_listening_destination(setup, monitor):
    board, stream = setup
    board._monitor_var.set(monitor)
    board._start_mix()
    board.performance.send_test.set(False)
    board.performance.toggle_test()
    view = board.performance.route.get()
    assert "ミックス出力: CABLE Input" in view
    assert "マイクのみ・BGM/SEなし" in view
    assert "自己モニター: なし" in view
    assert "BGM/SEの試聴先なし" in view
    assert "自己モニター試聴" not in view
    assert stream.call_count == 1


@pytest.mark.parametrize("default", [SPEAKER, None], ids=["default", "first-candidate"])
def test_existing_speaker_fallback_is_disclosed_without_changing_it(setup, default):
    board, stream = setup
    board._apply_device_snapshot(([MIC], [SPEAKER, HEADSET], MIC, default, None))
    board._start_mix()
    expected_origin = "既定出力を自動選択" if default else "候補を自動選択"
    assert f"CABLE系なし・{expected_origin}" in board.performance.route.get()
    assert "ミックス出力: Default Speaker" in board.performance.route.get()
    assert stream.call_args.kwargs["device"] == (MIC.index, SPEAKER.index)


def test_failed_monitor_is_not_claimed_as_working(setup):
    board, _ = setup
    board._start_mix()
    board.mixer.monitor_error = "Monitor open failed"
    board.performance.refresh()
    assert "自己モニター: 接続できません" in board.performance.route.get()
    assert "ミックス出力: CABLE Input" in board.performance.route.get()


def test_rescan_does_not_confuse_the_open_stream_with_the_next_selection(setup):
    board, stream = setup
    board._monitor_var.set("Headset")
    board._start_mix()
    board._apply_device_snapshot(([ALT_MIC], [SPEAKER], ALT_MIC, SPEAKER, None))
    view = board.performance.route.get()
    assert "マイク選択: Internal Mic（使用中: USB Mic）" in view
    assert "ミックス出力: CABLE Input" in view and "次の選択: Default Speaker" in view
    assert "自己モニター: Headset" in view
    assert stream.call_count == 1
    board._stop_mix()
    after = board.performance.route.get()
    assert "ミックス出力: 未接続" in after
    assert "CABLE Input" not in after
    assert "CABLE系なし・既定出力" in after


def test_queued_start_captures_devices_at_start_not_at_result_display(setup, monkeypatch):
    board, stream = setup

    def run_task(kind, operation):
        board._startup_pending = kind
        board._startup_results.put((kind, operation(), None))
        board.performance.refresh()

    monkeypatch.setattr(board, "_begin_startup_task", run_task)
    board._start_mix(background=True)
    assert "音声機器を確認中" in board.performance.route.get()
    assert "マイクに合成" not in board.performance.route.get()
    board._output_var.set("Default Speaker")
    board._poll_startup()
    assert "ミックス出力: CABLE Input" in board.performance.route.get()
    assert "次の選択: Default Speaker" in board.performance.route.get()
    assert stream.call_count == 1
    board._startup_done.assert_called_once()


def test_fault_remains_the_first_message(setup):
    board, stream = setup
    board._device_failure(OSError("PortAudio failure"))
    view = board.performance.route.get()
    assert view.startswith("機器一覧の取得失敗")
    assert "再接続してください" in view
    assert "マイクに合成" not in view
    stream.assert_not_called()


def test_preparation_keeps_current_values_on_unconnected_selection(setup):
    board, stream = setup
    board._input_var.set("Different Mic")
    board._output_var.set("Headset")
    board._on_devices_changed()
    assert "マイク選択: Different Mic" in board.performance.route.get()
    assert "ミックス出力: 未接続（選択: Headset）" in board.performance.route.get()
    stream.assert_not_called()


def test_compact_preparation_keeps_route_and_controls_visible(widget):
    # Executed only with a Tk display (e.g., the Windows validation runner).
    root = widget.root
    root.deiconify()
    root.geometry("640x840+0+0")
    widget._apply_device_snapshot(([MIC], [SPEAKER, HEADSET], MIC, SPEAKER, None))
    widget.appearance.compact.set(True)
    widget.appearance.scale.set(1.5)
    widget.appearance.update()
    root.update()
    assert "マイク選択:" in widget.performance.route.get()
    from types import SimpleNamespace
    canvas = widget._controls_canvas
    route = widget.performance.route_label
    assert route.winfo_viewable() and route.winfo_height() > 12
    # Enlarged labels can exceed the viewport width: both horizontal ends
    # must be reachable, rather than pretending the entire row fits.
    canvas.xview_moveto(0)
    root.update_idletasks()
    assert route.winfo_rootx() >= canvas.winfo_rootx()
    canvas.xview_moveto(1)
    root.update_idletasks()
    assert route.winfo_rootx() + route.winfo_width() <= canvas.winfo_rootx() + canvas.winfo_width() + 2
    for control in widget.performance.cue_row.winfo_children():
        widget._reveal_control(SimpleNamespace(widget=control))
        root.update_idletasks()
        assert control.winfo_width() > 12 and control.winfo_height() > 12
        assert canvas.winfo_rootx() - 2 <= control.winfo_rootx()
        assert control.winfo_rootx() + control.winfo_width() <= canvas.winfo_rootx() + canvas.winfo_width() + 2
        assert canvas.winfo_rooty() - 2 <= control.winfo_rooty()
        assert control.winfo_rooty() + control.winfo_height() <= canvas.winfo_rooty() + canvas.winfo_height() + 2
    panic = widget.performance.panic
    assert panic.winfo_viewable() and panic.winfo_rootx() + panic.winfo_width() <= root.winfo_rootx() + root.winfo_width()


@pytest.fixture(params=[errno.EACCES, errno.ENOSPC], ids=["backup-permission", "primary-full"])
def fail_device_save(setup, request):
    board, _ = setup
    path = board.store.path
    blocked_path = path.with_suffix(".previous.json") if request.param == errno.EACCES else path

    def replace_hook(patch):
        prior = os.replace
        blocked = []

        def replace(src, dest):
            if Path(dest) == blocked_path:
                blocked.append(Path(dest))
                raise OSError(request.param, "fixture cannot replace config", str(dest))
            return prior(src, dest)

        patch.setattr(os, "replace", replace)
        return blocked

    return replace_hook


def test_approved_switch_applies_once_even_if_settings_cannot_be_saved(
    setup, fail_device_save, monkeypatch
):
    board, stream = setup
    board._start_mix()
    original = board.store.path.read_bytes()
    old_route = board.performance.route.get()
    confirm = Mock(return_value=True)
    monkeypatch.setattr(messagebox, "askokcancel", confirm)
    board._output_var.set(SPEAKER.name)
    evt = SimpleNamespace(widget=board.output_combo)

    with monkeypatch.context() as patch:
        blocked = fail_device_save(patch)
        board._on_devices_changed(evt)

    assert len(blocked) == 1
    confirm.assert_called_once()
    board._stop_playback.assert_called_once()
    assert stream.call_count == 2 and stream.call_args.kwargs["device"] == (MIC.index, SPEAKER.index)
    assert board.mixer.is_running() and not board.performance.fault
    assert "CABLE Input" in old_route
    assert "ミックス出力: Default Speaker" in board.performance.route.get()
    assert board.store.state.output_device_name == SPEAKER.name
    assert board._status_var.get().count("設定を保存できませんでした") == 1
    assert board.store.path.read_bytes() == original and not board.store.read_only

    # A later confirmed retry persists the accepted choice rather than resetting it.
    board._on_devices_changed(evt)
    assert "設定を保存できませんでした" not in board._status_var.get()
    assert ConfigStore(board.store.path).load().output_device_name == SPEAKER.name


@pytest.mark.parametrize("turn_on", [False, True], ids=["switch-off", "switch-on"])
def test_mix_toggle_takes_effect_even_if_settings_cannot_be_saved(
    setup, fail_device_save, monkeypatch, turn_on
):
    board, stream = setup
    if turn_on:
        board.store.set_mix_enabled(False)
        board.store.save()
    else:
        board._start_mix()
    original = board.store.path.read_bytes()
    board._mix_enabled_var.set(turn_on)

    with monkeypatch.context() as patch:
        blocked = fail_device_save(patch)
        board._toggle_mix_enabled()

    assert len(blocked) == 1
    assert board.mixer.is_running() is turn_on
    stream.assert_called_once()
    assert stream.return_value.stop.call_count == (0 if turn_on else 1)
    assert stream.return_value.close.call_count == (0 if turn_on else 1)
    assert board.store.state.mix_enabled is turn_on
    assert board._mix_enabled_var.get() is turn_on
    assert board.store.path.read_bytes() == original
    assert "設定を保存できませんでした" in board._status_var.get()
    expected_route = "ミックス出力: CABLE Input" if turn_on else "ミックス出力: 停止"
    assert expected_route in board.performance.route.get()


def test_failed_reconnect_and_failed_save_both_stay_visible(setup, fail_device_save, monkeypatch):
    board, stream = setup
    board._start_mix()
    original = board.store.path.read_bytes()
    monkeypatch.setattr(messagebox, "askokcancel", lambda *args, **kwargs: True)
    stream.side_effect = RuntimeError("fixture device open denied")
    board._output_var.set(SPEAKER.name)

    with monkeypatch.context() as patch:
        blocked = fail_device_save(patch)
        board._on_devices_changed(SimpleNamespace(widget=board.output_combo))

    assert len(blocked) == 1
    assert not board.mixer.is_running()
    assert board.store.state.output_device_name == SPEAKER.name
    assert "再接続してください" in board.performance.route.get()
    assert "ミックス出力: 未接続" in board.performance.route.get()
    assert "fixture device open denied" in board._status_var.get()
    assert "設定を保存できませんでした" in board._status_var.get()
    assert board.store.path.read_bytes() == original


def test_cancelled_switch_restores_last_choice_without_refreshing_or_touching_audio(setup, monkeypatch):
    board, stream = setup
    # Started without the cable. A fresh scan would now choose it, which is
    # not what cancelling the user's combobox choice means.
    board._apply_device_snapshot(([MIC], [SPEAKER, HEADSET], MIC, SPEAKER, None))
    board._start_mix()
    before = board.store.path.read_bytes()
    monkeypatch.setattr(messagebox, "askokcancel", lambda *args, **kwargs: False)
    query = Mock(return_value=([MIC], [CABLE, SPEAKER, HEADSET], MIC, SPEAKER, CABLE))
    monkeypatch.setattr(board, "_query_devices", query)
    board._output_var.set(HEADSET.name)

    board._on_devices_changed(SimpleNamespace(widget=board.output_combo))

    assert board._output_var.get() == SPEAKER.name
    assert "次の選択" not in board.performance.route.get()
    assert board.store.path.read_bytes() == before
    assert board.store.state.output_device_name == ""
    query.assert_not_called()
    board._stop_playback.assert_not_called()
    stream.assert_called_once()
    stream.return_value.stop.assert_not_called()


def test_read_only_profile_warns_while_switching_for_this_session(setup, monkeypatch):
    board, stream = setup
    board._start_mix()
    original = board.store.path.read_bytes()
    board.store.read_only = True
    board.store.notice = "未対応の設定バージョン。保存を停止しました"
    monkeypatch.setattr(messagebox, "askokcancel", lambda *args, **kwargs: True)
    board._output_var.set(SPEAKER.name)

    board._on_devices_changed(SimpleNamespace(widget=board.output_combo))

    assert stream.call_args.kwargs["device"] == (MIC.index, SPEAKER.index)
    assert board.store.state.output_device_name == SPEAKER.name
    assert "読み取り専用" in board._status_var.get()
    assert "未対応" in board.store.notice
    assert board.store.path.read_bytes() == original


def test_successful_confirmed_device_change_writes_configuration_only_once(setup, monkeypatch):
    board, _ = setup
    board._start_mix()
    save = Mock(wraps=board.store.save)
    monkeypatch.setattr(board.store, "save", save)
    monkeypatch.setattr(messagebox, "askokcancel", lambda *args, **kwargs: True)
    board._output_var.set(SPEAKER.name)

    board._on_devices_changed(SimpleNamespace(widget=board.output_combo))

    save.assert_called_once()
    assert ConfigStore(board.store.path).load().output_device_name == SPEAKER.name
    assert "設定を保存できませんでした" not in board._status_var.get()


def test_unexpected_device_save_exception_is_not_swallowed(setup, monkeypatch):
    board, _ = setup
    monkeypatch.setattr(board.store, "save", Mock(side_effect=ValueError("invalid config")))
    with pytest.raises(ValueError, match="invalid config"):
        board._on_devices_changed()
    assert "設定を保存できませんでした" not in board._status_var.get()


def test_unconnected_choice_is_kept_without_opening_a_stream_when_save_fails(
    setup, fail_device_save, monkeypatch
):
    board, stream = setup
    board.store.save()
    original = board.store.path.read_bytes()
    confirm = Mock()
    monkeypatch.setattr(messagebox, "askokcancel", confirm)
    board._output_var.set(HEADSET.name)

    with monkeypatch.context() as patch:
        blocked = fail_device_save(patch)
        board._on_devices_changed(SimpleNamespace(widget=board.output_combo))

    assert len(blocked) == 1
    assert not board.mixer.is_running()
    stream.assert_not_called()
    confirm.assert_not_called()
    assert board.store.state.output_device_name == HEADSET.name
    assert "ミックス出力: 未接続（選択: Headset）" in board.performance.route.get()
    assert "設定を保存できませんでした" in board._status_var.get()
    assert board.store.path.read_bytes() == original
