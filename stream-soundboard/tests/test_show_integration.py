"""Real Tk, file decoder, cache, player and mixer. Only physical audio devices are replaced."""

import sys
import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import soundfile as sf

from stream_soundboard.audio_devices import DeviceInfo
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.cues import Cue
from stream_soundboard.widget_gui import StreamSoundboardWidget


def pump(root, until, timeout=5):
    deadline = time.monotonic() + timeout
    while not until():
        root.update()
        if time.monotonic() > deadline:
            pytest.fail("Tk operation timed out")
        time.sleep(0.005)


def make_show(root, folder, monkeypatch):
    from stream_soundboard import widget_gui as gui

    store = ConfigStore(folder / "config.json")
    store.set_current_listener("星明かりの劇場")
    store.state.profile_types[store.state.current_listener] = "声劇"
    store.state.confirm_before_play = False
    store.state.channels = 2
    store.state.multi_se = True
    slots = []
    for i, (name, kind, scene, line) in enumerate(
        (
            ("雨の夜道", "bgm", "第一幕", "街灯が消える"),
            ("古い扉", "se", "第一幕", "「誰かいるの？」のあと"),
            ("足音", "se", "第二幕", "舞台奥に人影"),
        )
    ):
        path = folder / f"sound-{i}.wav"
        t = np.arange(48000) / 48000.0
        signal = (
            0.14
            * np.sin(2 * np.pi * (100 + i * 125) * t)
            * (0.55 + 0.45 * np.sin(2 * np.pi * 3 * t))
        )
        sf.write(path, np.column_stack([signal, signal * 0.5]), 48000, subtype="FLOAT")
        slot = store.assign_slot(i, str(path), name, kind=kind, description=line)
        slot.category = "情景" if i == 0 else "効果"
        slot.favorite = i == 0
        slots.append(slot)
        store.cues().append(Cue(slot.slot_id, scene=scene, line=line))
    mic = DeviceInfo(0, "テストマイク", 1, 0, 48000)
    out = DeviceInfo(1, "CABLE Input（検証用）", 0, 2, 48000)
    mon = DeviceInfo(2, "ヘッドホン（検証用）", 0, 2, 48000)
    for key, answer in (
        ("list_input_devices", [mic]),
        ("list_output_devices", [out, mon]),
        ("get_default_input_device", mic),
        ("get_default_output_device", mon),
        ("find_device_by_name", out),
    ):
        monkeypatch.setattr(gui, key, lambda *args, val=answer, **kwargs: val)
    sd = MagicMock()
    sd.Stream.return_value.active = True
    sd.OutputStream.return_value.active = True
    sd.query_devices.return_value = {"max_output_channels": 2}
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr(gui.messagebox, "askokcancel", lambda *a, **k: True)
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *a, **k: None)
    monkeypatch.setattr(gui.messagebox, "showwarning", lambda *a, **k: None)
    board = StreamSoundboardWidget(root, store, mixer=AudioMixer())
    root.update_idletasks()
    pump(
        root,
        lambda: all(board.cache.state(board.library.key(s.audio_path)) == "準備済" for s in slots),
    )
    board.library.poll()
    return board, sd


def test_real_show_from_preload_to_reconnection(tk_root, tmp_path, monkeypatch):
    b, sd = make_show(tk_root, tmp_path, monkeypatch)
    try:
        root = tk_root
        root.deiconify()
        root.update()
        b.performance.change_mode("本番")
        assert b.performance.mode == "本番"
        b.performance.next_cue()
        b.performance.next_cue()
        b.performance.next_cue()
        assert b.performance.runner.cursor == 3
        assert b.mixer.active_playback_count() == 3
        b.show.tick()
        assert len(b.show.sounds["values"]) == 2
        b.show.stop_one()
        assert b.mixer.active_playback_count() == 2
        b.performance.mute()
        audio = np.zeros((256, 2), np.float32)
        b.mixer._stream_callback(np.ones((256, 1), np.float32), audio, 256, None, None)
        assert audio.max() > 0.01 and np.max(np.abs(audio)) < 0.5
        sd.Stream.return_value.active = False
        b.performance.tick()
        assert b.mixer.active_playback_count() == 0 and "再接続" in b.performance.route.get()
        sd.Stream.return_value.active = True
        b.performance.reconnect()
        assert b.mixer.is_running() and not b.mixer.active_playback_count()
        b.performance.replay()
        assert b.mixer.active_playback_count() == 1
        b.performance.panic_stop()
        assert not b.mixer.active_playback_count()
    finally:
        b._on_close()


def test_key_events_reach_board_and_respect_text_input(tk_root, tmp_path, monkeypatch):
    b, _ = make_show(tk_root, tmp_path, monkeypatch)
    try:
        tk_root.deiconify()
        tk_root.update()
        b.performance.change_mode("本番")
        b.library.search.focus_force()
        tk_root.update()
        b.library.search.event_generate("<KeyPress-m>")
        assert not b._mic_mute_var.get() and b.library.query.get() == "m"
        b.library.search.event_generate("<KeyPress-space>")
        assert not b.mixer.active_playback_count()
        b.performance.next_cue()
        b.library.search.event_generate("<KeyPress-Escape>")
        assert not b.mixer.active_playback_count()
        b.root.focus_force()
        b.root.event_generate("<KeyPress-space>")
        assert b.mixer.active_playback_count() == 1
        b.root.event_generate("<KeyPress-m>")
        assert b._mic_mute_var.get()
    finally:
        b._on_close()


def test_UX_006_all_edit_entry_points_stay_locked(tk_root, tmp_path, monkeypatch):
    b, _ = make_show(tk_root, tmp_path, monkeypatch)
    try:
        b.performance.change_mode("本番")
        before = b.store.snapshot()
        b._context_index = 0
        for method in (
            b._menu_assign,
            b._menu_clear,
            b._menu_rename,
            b._menu_set_se,
            b._menu_set_bgm,
            b._menu_edit_description,
            b._menu_toggle_loop,
            b._menu_record_preset,
            b._menu_rename_preset,
            b._menu_clear_preset,
            b._add_listener,
            b._remove_listener,
            b._on_listener_selected,
            b._on_devices_changed,
            b._toggle_confirm,
            b._toggle_mix_enabled,
            b._toggle_voice,
            b._on_voice_semitones,
            b._on_voice_formant,
            b.show.append_cue,
            b.show.profile_type,
            b.show.fade_time,
            b.library.edit_tags,
            b.library.favorite,
            b.editing.load,
            b.editing.export,
        ):
            method()
        b._toggle_slot_kind(0)
        b._toggle_slot_loop(0)
        b._volume_vars[0].set(19)
        b._description_vars[0].set("edit")
        b._end_description_vars[0].set("edit")
        b._apply_voice_preset("robot")
        b._press, b._drag_active, b._drop_target = (1, 1, 0), True, 3
        b._on_slot_release(None)
        b.editing.restore(-1)
        assert b.store.state == before
    finally:
        b._on_close()


def test_FUNC_012_stereo_rejected_same_device_mono_reconnect():
    hardware = MagicMock()
    stream = MagicMock()
    hardware.Stream.side_effect = [RuntimeError("unsupported stereo"), stream]
    with patch.dict(sys.modules, {"sounddevice": hardware}):
        m = AudioMixer(channels=2)
        m.start(1, 2)
        assert m.channels == 1 and "モノラル" in m.channel_notice
        assert [c.kwargs["device"] for c in hardware.Stream.call_args_list] == [(1, 2), (1, 2)]
        m.stop()


def test_FUNC_010_native_drop_registration(tk_root, tmp_path, monkeypatch):
    from tkinterdnd2 import TkinterDnD

    TkinterDnD.require(tk_root)
    b, _ = make_show(tk_root, tmp_path, monkeypatch)
    try:
        assert b._section_frame.dnd_bind("<<Drop>>")
    finally:
        b._on_close()


@pytest.mark.parametrize("width,height,scale", [(760, 960, 1.0), (640, 840, 1.25), (640, 840, 1.5)])
def test_UX_012_UX_014_performance_controls_remain_visible(
    tk_root, tmp_path, monkeypatch, width, height, scale
):
    b, _ = make_show(tk_root, tmp_path, monkeypatch)
    try:
        tk_root.deiconify()
        tk_root.geometry(f"{width}x{height}+0+0")
        b.performance.change_mode("本番")
        b.appearance.compact.set(True)
        b.appearance.scale.set(scale)
        b.appearance.update()
        tk_root.update()
        b._controls_canvas.yview_moveto(1)
        tk_root.update_idletasks()
        tree = b.live_list.list
        first = tree.get_children()[0]
        _, top, _, row_height = tree.bbox(first)
        assert top + row_height <= tree.winfo_height()
        assert tree.identify_row(top + row_height // 2) == first
        for row in b._volume_rows:
            assert row.grid_info()["row"] == 0
            assert all(w.winfo_viewable() and w.winfo_width() >= 12 for w in row.winfo_children())
        for w in (b.performance.panic, tree):
            assert w.winfo_viewable() and w.winfo_height() > 12
            assert w.winfo_rooty() + w.winfo_height() <= tk_root.winfo_rooty() + height
        assert b.performance.panic.winfo_rootx() + b.performance.panic.winfo_width() <= tk_root.winfo_rootx() + width
        # At enlarged fonts, cue buttons may require horizontal scrolling.
        # Each must be reachable individually while the emergency stop stays fixed.
        from types import SimpleNamespace
        canvas = b._controls_canvas
        for button in b.performance.cue_row.winfo_children():
            b._reveal_control(SimpleNamespace(widget=button))
            tk_root.update_idletasks()
            assert button.winfo_width() > 12
            assert button.winfo_rootx() >= canvas.winfo_rootx() - 2
            assert button.winfo_rootx() + button.winfo_width() <= canvas.winfo_rootx() + canvas.winfo_width() + 2
            assert button.winfo_rooty() >= canvas.winfo_rooty() - 2
            assert button.winfo_rooty() + button.winfo_height() <= canvas.winfo_rooty() + canvas.winfo_height() + 2
    finally:
        b._on_close()
