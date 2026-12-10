"""Behavior of route labels through device selection and actual mixer callbacks."""

import queue
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from stream_soundboard.audio_devices import DeviceInfo
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.cues import CueRunner
from stream_soundboard.performance import PerformancePanel
from stream_soundboard.widget_gui import MONITOR_OFF, StreamSoundboardWidget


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
    for control in (widget.performance.route_label, widget.performance.panic, widget.performance.cue_row):
        assert control.winfo_viewable()
        assert control.winfo_width() > 12 and control.winfo_height() > 12
        assert control.winfo_rootx() + control.winfo_width() <= root.winfo_rootx() + root.winfo_width()
        assert control.winfo_rooty() + control.winfo_height() <= root.winfo_rooty() + root.winfo_height()
