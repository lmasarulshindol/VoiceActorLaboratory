import numpy as np

from stream_soundboard.monitor_buffer import MonitorBuffer
from stream_soundboard.audio_mixer import AudioMixer


def test_monitor_fifo_wrap_overflow_and_zero_padding():
    ring = MonitorBuffer(4, 1)
    assert ring.push(np.array([[1], [2], [3]], dtype=np.float32)) == 0
    out = np.empty((2, 1), dtype=np.float32)
    assert ring.pop_into(out) == 2
    np.testing.assert_array_equal(out[:, 0], [1, 2])
    assert ring.push(np.array([[4], [5], [6], [7]], dtype=np.float32)) == 1
    out = np.empty((6, 1), dtype=np.float32)
    assert ring.pop_into(out) == 4
    np.testing.assert_array_equal(out[:, 0], [4, 5, 6, 7, 0, 0])
    assert ring.size == 0


def test_monitor_fifo_stereo_wrap_and_clear():
    ring = MonitorBuffer(4, 2)
    data = np.arange(12, dtype=np.float32).reshape(6, 2)
    ring.push(data[:3])
    out = np.empty((2, 2), dtype=np.float32)
    ring.pop_into(out)
    ring.push(data[3:])
    out = np.empty((4, 2), dtype=np.float32)
    ring.pop_into(out)
    np.testing.assert_array_equal(out, data[2:])
    ring.push(data)
    ring.clear()
    assert ring.pop_into(out) == 0
    assert not out.any()


def test_monitor_stop_clears_buffer():
    mixer = AudioMixer(sample_rate=16, channels=1, blocksize=2)
    mixer._monitor_stream = object()
    mixer._push_monitor(np.ones((4, 1), dtype=np.float32))
    mixer.stop_all_playback()
    assert not mixer._pop_monitor(4).any()


def test_performance_view_switch_and_pad_source_index(widget, tmp_path, monkeypatch):
    b = widget
    for i in (2, 5, 12, 15, 18, 21, 24, 27, 30):
        p = tmp_path / f"{i}.wav"
        p.touch()
        b.store.assign_slot(i, str(p))
    b.performance.change_mode("リハーサル")
    live = b.live_list
    live.view.set("パッド")
    live.change_view()
    assert live.pad_indices == [2, 5, 12, 15, 18, 21, 24, 27]
    live.turn_page(1)
    assert live.pad_indices == [30]
    seen = []
    monkeypatch.setattr(b, "_play_slot", lambda i: seen.append(i))
    live.play_pad(0)
    assert seen == [30]
    live.view.set("キュー")
    live.change_view()
    assert len(live.cue_list.get_children()) == 9
    b.performance.change_mode("準備")
    live.play_pad(0)
    assert seen == [30]
    assert b._section_frame.winfo_manager() == "pack"



def test_view_and_buffer_settings_roundtrip_and_invalid_defaults(tmp_path):
    import json
    from stream_soundboard.config_store import ConfigStore
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()
    store.state.live_view = "パッド"
    store.state.blocksize = 256
    store.save()
    reopened = ConfigStore(path)
    reopened.load()
    assert reopened.state.live_view == "パッド"
    assert reopened.state.blocksize == 256
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.update(live_view=["invalid"], blocksize=129)
    path.write_text(json.dumps(payload), encoding="utf-8")
    reopened.load()
    assert reopened.state.live_view == "一覧"
    assert reopened.state.blocksize == 1024


def test_blocksize_change_reaches_stream_and_rejects_live_change():
    import sys
    import pytest
    from unittest.mock import MagicMock, patch
    from stream_soundboard.audio_mixer import AudioMixerError
    mixer = AudioMixer()
    hardware = MagicMock()
    with patch.dict(sys.modules, {"sounddevice": hardware}):
        mixer.configure_blocksize(256)
        mixer.start(1, 2)
        assert hardware.Stream.call_args.kwargs["blocksize"] == 256
        with pytest.raises(AudioMixerError):
            mixer.configure_blocksize(512)
        mixer.stop()
    with pytest.raises(ValueError):
        mixer.configure_blocksize(129)
    assert mixer.blocksize == 256


def test_view_preference_saved_without_switching_performance_mode(widget):
    from stream_soundboard.config_store import ConfigStore
    widget.live_list.view.set("キュー")
    widget.live_list.change_view()
    assert widget.performance.mode == "準備"
    assert widget._section_frame.winfo_manager() == "pack"
    reopened = ConfigStore(widget.store.path)
    reopened.load()
    assert reopened.state.live_view == "キュー"



def test_mixer_view_reuses_controls_and_meter_snapshot(widget, monkeypatch):
    b = widget
    view = b.mixer_view
    seen = []
    monkeypatch.setattr(b.performance, "panic_stop", lambda: seen.append("stop"))
    view.open()
    first = view.window
    view.open()
    assert view.window is first
    view.mute.invoke()
    assert b._mic_mute_var.get()
    b.mixer.set_mic_muted.assert_called_with(True)
    b._bgm_vol_var.set(42)
    b._on_bgm_volume()
    assert view.sliders["BGM"].get() == 42
    b.mixer.set_bgm_volume.assert_called_with(0.42)
    b.performance.bars["MIX"]["value"] = 37
    b.performance.meter_labels["MIX"].configure(text="MIX -23 / -5 dB CLIP")
    view.refresh()
    assert float(view.bars["MIX"]["value"]) == 37
    assert "CLIP" in view.labels["MIX"].cget("text")
    view.panic.invoke()
    assert view.emergency() == "break"
    assert seen == ["stop", "stop"]
    view.close()
    assert view.window is None
    view.open()
    assert view.window is not first


def test_play_owns_writable_samples():
    mixer = AudioMixer()
    source = np.full(4, 0.25, dtype=np.float32)
    mixer.play(source)
    source.fill(0)
    np.testing.assert_allclose(mixer._mix_block(np.zeros(4)).ravel(), 0.25)


def test_callback_prepares_voice_outside_mix_lock_and_honors_stop(monkeypatch):
    mixer = AudioMixer()
    mixer.play(np.ones(4, dtype=np.float32))
    prepare = mixer._prepare_mic
    def before_mix(data):
        # A stop during microphone preprocessing must take effect in this block.
        from threading import Thread
        thread = Thread(target=mixer.stop_all_playback, daemon=True)
        thread.start()
        thread.join(timeout=1)
        assert not thread.is_alive()
        return prepare(data)
    monkeypatch.setattr(mixer, "_prepare_mic", before_mix)
    out = np.empty((4, 1), dtype=np.float32)
    mixer._stream_callback(np.zeros((4, 1), dtype=np.float32), out, 4, None, None)
    assert not out.any()



def test_quality_resample_rejects_above_nyquist():
    from stream_soundboard.sample_loader import _quality_resample
    t = np.arange(48000) / 48000
    tone = np.sin(2*np.pi*1000*t).astype("float32")
    high = np.sin(2*np.pi*14000*t).astype("float32")
    low_out = _quality_resample(tone, 48000, 16000)[100:-100]
    high_out = _quality_resample(high, 48000, 16000)[100:-100]
    assert np.sqrt(np.mean(low_out**2)) > .65
    assert np.sqrt(np.mean(high_out**2)) < .005


def test_stream_resample_matches_whole_file(tmp_path):
    import tempfile
    import soundfile as sf
    from stream_soundboard.sample_loader import _stream_resampled, _quality_resample
    rng = np.random.default_rng(123)
    data = rng.normal(0, .1, (22051, 2)).astype("float32")
    path = tmp_path / "resample.wav"
    sf.write(path, data, 44100, subtype="FLOAT")
    with sf.SoundFile(path) as source, tempfile.TemporaryFile() as pcm:
        n = _stream_resampled(source, 48000, 2, pcm, chunk=701)
        pcm.seek(0)
        actual = np.frombuffer(pcm.read(), dtype="float32").reshape(n, 2)
    expected = _quality_resample(data, 44100, 48000)
    np.testing.assert_allclose(actual, expected, atol=2e-6)


def test_loudness_target_and_sample_peak_limit():
    from stream_soundboard.loudness import measure, normalize
    t = np.arange(48000) / 48000
    tone = (.08*np.sin(2*np.pi*1000*t)).astype("float32")
    result = normalize(tone, 48000, -18)
    assert abs(measure(result, 48000)[0] + 18) < .1
    transient = tone.copy()
    transient[4000] = 1.0
    limited = normalize(transient, 48000, -14)
    assert np.max(np.abs(limited)) <= 10**(-1/20) + 1e-6
    silence = np.zeros(100, dtype="float32")
    np.testing.assert_array_equal(normalize(silence, 48000), silence)


def test_loudness_cache_is_opt_in_and_keeps_original_file(tmp_path):
    import soundfile as sf
    from stream_soundboard.audio_cache import AudioCache
    from stream_soundboard.loudness import measure
    t = np.arange(48000) / 48000
    samples = (.08*np.sin(2*np.pi*1000*t)).astype("float32")
    path = tmp_path / "tone.wav"
    sf.write(path, samples, 48000, subtype="FLOAT")
    before = path.read_bytes()
    cache = AudioCache()
    try:
        raw = cache.request(cache.key(path, 48000, 1)).result(10)
        tuned = cache.request(cache.key(path, 48000, 1, -18)).result(10)
        np.testing.assert_array_equal(raw, samples)
        assert abs(measure(tuned, 48000)[0] + 18) < .1
        assert not tuned.flags.writeable
        assert path.read_bytes() == before
    finally:
        cache.close()


def test_mic_effects_disabled_and_bypass_is_exact():
    from stream_soundboard.mic_effects import MicEffects
    x = np.arange(64, dtype=np.float32).reshape(-1, 1)/100
    assert MicEffects(48000).process(x) is x


def test_mic_eq_changes_low_and_high_bands():
    from stream_soundboard.mic_effects import MicEffects, MicEffectsSettings
    t = np.arange(48000)/48000
    settings = MicEffectsSettings(eq=True, low_db=6, high_db=-6)
    for hz, low, high in ((40, 1.7, 2.2), (12000, .45, .65)):
        tone = (.1*np.sin(2*np.pi*hz*t)).astype("float32")
        fx = MicEffects(48000, settings)
        y = np.concatenate([fx.process(x) for x in np.array_split(tone, 48)])
        ratio = np.sqrt(np.mean(y[5000:]**2)/np.mean(tone[5000:]**2))
        assert low < ratio < high


def test_mic_noise_learns_quiet_but_preserves_loud_signal():
    from stream_soundboard.mic_effects import MicEffects, MicEffectsSettings
    rng = np.random.default_rng(43)
    fx = MicEffects(48000, MicEffectsSettings(noise=True, noise_reduction=12))
    quiet = rng.normal(0, .001, (480, 1)).astype("float32")
    for _ in range(80):
        y = fx.process(quiet)
    assert np.sqrt(np.mean(y*y)) < .5*np.sqrt(np.mean(quiet*quiet))
    loud = quiet*100
    for _ in range(15):
        y = fx.process(loud)
    assert np.sqrt(np.mean(y*y)) > .95*np.sqrt(np.mean(loud*loud))


def test_mic_deesser_reduces_high_tone_but_not_low_tone():
    from stream_soundboard.mic_effects import MicEffects, MicEffectsSettings
    t = np.arange(48000)/48000
    for hz, low, high in ((300, .98, 1.02), (9000, .25, .8)):
        x = (.3*np.sin(2*np.pi*hz*t)).astype("float32")
        fx = MicEffects(48000, MicEffectsSettings(deess=True, deess_reduction=9))
        y = np.concatenate([fx.process(block) for block in np.array_split(x, 48)])
        ratio = np.sqrt(np.mean(y[5000:]**2)/np.mean(x[5000:]**2))
        assert low < ratio < high


def test_mic_effects_do_not_change_application_audio_or_mute():
    from stream_soundboard.audio_mixer import AudioMixer
    from stream_soundboard.mic_effects import MicEffectsSettings
    m = AudioMixer()
    m.mic_effects.settings = MicEffectsSettings(eq=True, low_db=12, noise=True, deess=True)
    m.set_mic_muted(True)
    source = np.full((1024, 1), .1, dtype=np.float32)
    m.play(source, loop=True)
    mixed = m._mix_block(source)
    np.testing.assert_allclose(mixed, source, atol=1e-6)
    np.testing.assert_allclose(m._last_monitor_block, source, atol=1e-6)


def test_mic_effects_settings_roundtrip_and_invalid_values(tmp_path):
    from stream_soundboard.config_store import ConfigStore
    from stream_soundboard.mic_effects import MicEffectsSettings
    config = ConfigStore(tmp_path/"config.json")
    config.load()
    config.state.mic_effects = MicEffectsSettings(eq=True, low_db=4)
    config.save()
    reopened = ConfigStore(config.path)
    reopened.load()
    assert reopened.state.mic_effects == config.state.mic_effects
    invalid = MicEffectsSettings.from_dict({"eq":"yes", "low_db":99, "high_db":"nan"})
    assert invalid.eq is False and invalid.low_db == 12 and invalid.high_db == 0


def test_mic_effects_stereo_and_variable_block_sizes():
    from stream_soundboard.mic_effects import MicEffects, MicEffectsSettings
    fx = MicEffects(48000, MicEffectsSettings(eq=True, mid_db=3, noise=True, deess=True))
    rng = np.random.default_rng(3)
    for size in (128, 256, 512, 1024, 2048, 128):
        x = rng.normal(0, .02, (size, 2)).astype("float32")
        y = fx.process(x)
        assert y.shape == x.shape and y.dtype == np.float32 and np.isfinite(y).all()


def test_mic_effects_dialog_apply_validation_reset_and_lock(widget):
    import tkinter as tk
    from tkinter import ttk
    from stream_soundboard.mic_effects import MicEffectsSettings
    from stream_soundboard.mic_effects_ui import show_mic_effects
    from stream_soundboard.config_store import ConfigStore
    b = widget
    parent = tk.Toplevel(b.root)
    try:
        win = show_mic_effects(b, parent)
        def descendants(w):
            for child in w.winfo_children():
                yield child
                yield from descendants(child)
        widgets = list(descendants(win))
        buttons = {w.cget("text"): w for w in widgets if isinstance(w, ttk.Button)}
        checks = {w.cget("text"): w for w in widgets if isinstance(w, ttk.Checkbutton)}
        spins = [w for w in widgets if isinstance(w, ttk.Spinbox)]
        def put(spin, value):
            spin.delete(0, "end")
            spin.insert(0, value)
        checks["3バンドEQ"].invoke()
        put(spins[0], "99")
        buttons["適用"].invoke()
        assert win.winfo_exists() and not b.store.state.mic_effects.eq
        put(spins[0], "5")
        buttons["適用"].invoke()
        assert not win.winfo_exists()
        assert b.store.state.mic_effects.eq and b.store.state.mic_effects.low_db == 5
        assert b.mixer.mic_effects.settings == b.store.state.mic_effects
        reopened = ConfigStore(b.store.path)
        reopened.load()
        assert reopened.state.mic_effects == b.store.state.mic_effects
        win = show_mic_effects(b, parent)
        buttons = {w.cget("text"): w for w in descendants(win) if isinstance(w, ttk.Button)}
        buttons["初期値"].invoke()
        buttons["適用"].invoke()
        assert b.store.state.mic_effects == MicEffectsSettings()
        b.performance.change_mode("リハーサル")
        assert show_mic_effects(b, parent) is None
    finally:
        if parent.winfo_exists():
            parent.grab_release()
            parent.destroy()


def test_monitor_callback_stereo_upmix_and_overflow_counter():
    from stream_soundboard.audio_mixer import AudioMixer
    mixer = AudioMixer(sample_rate=48000, channels=1, blocksize=128)
    mixer._monitor_stream = object()
    capacity = mixer._monitor_buffer.capacity
    mixer._push_monitor(np.full((capacity+3, 1), .25, dtype=np.float32))
    assert mixer.monitor_dropped_frames == 3
    out = np.zeros((128, 2), dtype=np.float32)
    mixer._monitor_callback(out, 128, None, None)
    np.testing.assert_allclose(out, .25)
    mixer.stop_all_playback()
    mixer._monitor_callback(out, 128, None, None)
    assert not out.any()
