from unittest.mock import patch

import numpy as np
import pytest

from stream_soundboard import __version__, help_content
from stream_soundboard.audio_devices import DeviceInfo
from stream_soundboard.audio_dsp import Limiter
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.performance import action_for_key


def test_FUNC_014_version():
    assert help_content.APP_VERSION == __version__


def test_UX_004_FUNC_003_meter_and_linked_limiter():
    limiter = Limiter(48000)
    signal = np.array([[2, -1], [0.4, 0.2]], np.float32)
    np.testing.assert_allclose(limiter.process(signal, 0.8), signal * 0.4)
    m = AudioMixer()
    m.play(np.ones(8), kind="bgm")
    m.play(np.full(8, .5), kind="se")
    out = m._mix_block(np.full(8, .25))
    levels = m.read_levels()
    assert levels["MIX"].clipped and np.max(out) <= 1
    assert [levels[n].rms for n in ("MIC", "BGM", "SE")] == [.25, 1., .5]
    assert not m.read_levels()["MIX"].clipped


def test_prep_mixes_bgm_and_se_onto_mic(widget):
    assert widget.performance.mode == "準備"
    assert widget.performance.send_test.get() is True
    widget.store.state.mix_enabled = True
    # A route label describes a connected stream, not the intended checkbox state.
    widget.mixer.is_running.return_value = True
    widget.mixer.monitor_error = None
    widget._output_devices.append(DeviceInfo(3, "Headphones", 0, 2, 48000))
    widget._monitor_var.set("Headphones")
    widget._start_mix()
    widget.mixer.set_send_app.reset_mock()
    widget.performance.apply_send_route()
    widget.mixer.set_send_app.assert_called_with(True)
    widget.performance.refresh()
    assert "マイクに合成" in widget.performance.route.get()
    widget.performance.send_test.set(False)
    widget.performance.apply_send_route()
    widget.mixer.set_send_app.assert_called_with(False)
    widget.performance.refresh()
    assert "自己モニター試聴" in widget.performance.route.get()
    widget.performance.change_mode("リハーサル")
    widget.mixer.set_send_app.assert_called_with(False)
    widget.performance.send_test.set(True)
    widget.mixer.is_running.return_value = True
    widget.performance.toggle_test()
    widget.mixer.set_send_app.assert_called_with(True)


def test_UX_006_UX_007_routes_and_stop():
    m = AudioMixer()
    m.set_send_app(False)
    m.play(np.full(4, .25), loop=True)
    np.testing.assert_allclose(m._mix_block(np.full(4, .1)), .1)
    np.testing.assert_allclose(m._last_monitor_block, .25)
    m.set_send_app(True)
    m.set_mic_muted(True)
    np.testing.assert_allclose(m._mix_block(np.ones(4)), .25)
    m.set_mic_muted(False)
    m.stop_all_playback()
    np.testing.assert_allclose(m._mix_block(np.full(4, .1)), .1)


@pytest.mark.parametrize("key,action", [("space","next"), ("Escape","stop_all"), ("F1","stop_bgm"),
                                       ("F2","stop_se"), ("M","mute"), ("1","slot:1")])
def test_UX_003_shortcuts_and_input(key, action):
    assert action_for_key(key, "Frame", alt=True) == action
    assert action_for_key(key, "Entry", alt=True) == ("stop_all" if key == "Escape" else None)


def test_UX_002_UX_006_live_actions(widget, tmp_path):
    wav = tmp_path / "test.wav"
    wav.touch()
    widget.store.assign_slot(0, str(wav))
    widget.mixer.is_running.return_value = True
    with patch("tkinter.messagebox.askokcancel", return_value=True) as confirm:
        widget.performance.change_mode("本番")
        widget.performance.next_cue()
        assert confirm.call_count == 1
    assert widget.performance.runner.cursor == 1
    widget._toggle_slot_kind(0)
    widget._description_vars[0].set("blocked")
    assert widget.store.get_slots()[0].kind == "se"
    assert widget.store.get_slots()[0].description == ""
    widget._queued_play["bgm"] = {"index": 0}
    widget.performance.panic_stop()
    assert not widget._queued_play and not widget._playing_slots


def test_FUNC_012_disconnected_stream_never_resumes(widget):
    widget.mixer.stream_fault.return_value = "出力切断"
    widget.performance.tick()
    assert "再接続" in widget.performance.route.get()
    widget.player.stop.assert_called()
    widget.mixer.stop.assert_called()
    widget.player.play.assert_not_called()

