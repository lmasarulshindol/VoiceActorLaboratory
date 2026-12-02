from concurrent.futures import Future
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from stream_soundboard.audio_cache import AudioCache
from stream_soundboard.audio_dsp import Dynamics, DynamicsSettings
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import SlotConfig
from stream_soundboard.sound_library import drop_assignments, matches
from tests.test_widget_gui import tk_root, widget


def test_UX_001_UX_011_combined_filters():
    slot = SlotConfig(label="遠雷", audio_path=r"C:\sounds\Rain.wav", description="幕が開く",
                      end_description="暗転", category="嵐", favorite=True, shortcut="q")
    assert matches(slot, "RAIN 暗転", "嵐", True)
    assert not matches(slot, "雷", "春", True)
    slot.favorite = False
    assert not matches(slot, "幕", "嵐", True)


def test_UX_001_slot_shortcut(widget):
    from unittest.mock import patch
    widget.store.get_slots()[7].shortcut = "q"
    event = SimpleNamespace(keysym="q", state=0, widget=widget.root)
    with patch.object(widget, "_play_slot") as play:
        assert widget.performance._key(event) == "break"
        play.assert_called_once_with(7)
        event.widget = widget.library.search
        assert widget.performance._key(event) is None


def test_UX_005_cache_coalesces_bounds_and_retries(tmp_path):
    release = Event()
    calls = []
    def decode(path, rate, channels):
        calls.append(path)
        assert release.wait(2)
        if path.name == "bad":
            raise ValueError("broken")
        return np.ones(8, dtype="float32")
    cache = AudioCache(32, decode)
    try:
        a, b = tmp_path/"a", tmp_path/"b"
        a.touch()
        b.touch()
        key = cache.key(a, 48000, 1)
        first = cache.request(key)
        assert cache.request(key) is first
        release.set()
        first.result(2)
        cache.request(cache.key(b, 48000, 1)).result(2)
        assert len(calls) == 2 and cache.state(key) == "確認済・再読込"
        a.write_bytes(b"new")
        assert cache.key(a, 48000, 1) != key
        bad = tmp_path/"bad"
        bad.touch()
        for _ in range(2):
            with pytest.raises(ValueError):
                cache.request(cache.key(bad, 1, 1)).result(2)
    finally:
        cache.close()


def test_UX_005_stop_during_decode(widget, tmp_path):
    path = tmp_path/"delay.wav"
    path.touch()
    widget.store.assign_slot(0, str(path))
    widget.mixer.is_running.return_value = True
    widget.store.state.confirm_before_play = False
    future = Future()
    widget.cache.request.return_value = future
    widget._play_slot(0)
    assert not widget.player.play.called
    widget.performance.panic_stop()
    future.set_result(np.ones(2))
    widget.library.poll()
    assert not widget.player.play.called


def test_FUNC_002_real_stereo_decode_output_and_monitor(tmp_path):
    path = tmp_path / "stereo.wav"
    signal = np.tile([.25, -.5], (64, 1)).astype("float32")
    sf.write(path, signal, 48000, subtype="FLOAT")
    cache = AudioCache()
    try:
        samples = cache.request(cache.key(path, 48000, 2)).result(2)
        m = AudioMixer(channels=2)
        m._monitor_stream = object()
        m.play(samples)
        out = np.zeros_like(signal)
        m._stream_callback(np.full((64, 1), .1), out, 64, None, None)
        np.testing.assert_allclose(out, signal+.1, atol=1e-6)
        m._monitor_callback(out, 64, None, None)
        np.testing.assert_allclose(out, signal)
        m._monitor_stream = None
        assert m.configure_channels(2, 1) == 1
    finally:
        cache.close()


def test_FUNC_004_duck_affects_only_bgm_and_recovers():
    m = AudioMixer(sample_rate=1000)
    m.dynamics.settings = DynamicsSettings(duck=True, duck_db=20, duck_release_ms=20)
    m.play(np.full(100, .2), kind="bgm", loop=True)
    m.play(np.full(100, .1), kind="se", loop=True)
    m._mix_block(np.ones(100)*.3)
    assert m._last_monitor_block[-1,0] == pytest.approx(.12, abs=.002)
    m._mix_block(np.zeros(200))
    assert m._last_monitor_block[-1,0] == pytest.approx(.3, abs=.002)


def test_FUNC_005_gate_attack_and_release():
    dsp = Dynamics(1000)
    dsp.settings = DynamicsSettings(gate=True, attack_ms=10, release_ms=20)
    mic = np.ones((100,1), np.float32)
    onset, _ = dsp.process(mic, mic)
    assert onset[0] == 0 and onset[-1] > .99
    quiet, _ = dsp.process(mic*.001, mic)
    assert 0 < quiet[-1] < quiet[0]*.01


def test_FUNC_006_compressor_bypass_and_ratio():
    dsp = Dynamics(48000)
    mic = np.array([[.01],[1]], np.float32)
    np.testing.assert_equal(dsp.process(mic, mic)[0], mic)
    dsp.settings = DynamicsSettings(compressor=True, comp_threshold=-20, ratio=2)
    out, bgm = dsp.process(mic, mic)
    np.testing.assert_allclose(out[:,0], [.01, .1**.5])
    np.testing.assert_equal(bgm, mic)


def test_FUNC_010_multi_drop_is_atomic_and_locked(widget, tmp_path):
    a, b = tmp_path/"a b.wav", tmp_path/"b.mp3"
    a.touch()
    b.touch()
    event = SimpleNamespace(x_root=0, y_root=0, data=widget.root.tk.call("list", str(a), str(b)))
    assert widget.library.drop(event) == "copy"
    assert [s.audio_path for s in widget.store.get_slots()[:2]] == [str(a),str(b)]
    with pytest.raises(ValueError):
        drop_assignments(widget.store.get_slots(), [a,b], 39)
    widget.performance.change_mode("リハーサル")
    assert widget.library.drop(event) == "refuse_drop"

