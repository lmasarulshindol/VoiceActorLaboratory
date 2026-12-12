"""Persistent panel selection and draggable sound column sizing."""
from types import SimpleNamespace

from stream_soundboard.config_store import ConfigStore


def test_layout_settings_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    store = ConfigStore(path)
    store.load()
    store.state.hidden_panels = ["meters", "wave", "voice"]
    store.state.slot_width_ratio = .72
    store.save()
    state = ConfigStore(path).load()
    assert state.hidden_panels == ["meters", "wave", "voice"]
    assert state.slot_width_ratio == .72


def test_independent_panels_and_reset(widget):
    b = widget
    b.root.deiconify()
    b.root.geometry("900x700+0+0")
    b.root.update()
    a = b.appearance
    for key in ("wave", "volume", "voice", "transport", "presets", "devices"):
        a.panel_vars[key].set(False)
    a.update_panels()
    b.root.update()
    assert not b.wave.frame.winfo_manager()
    assert not b._volume_bank.winfo_manager()
    assert not b._transport_frame.winfo_manager()
    assert not b._settings_toggle.winfo_manager()
    assert b.performance.panic.winfo_ismapped()
    assert b._section_frame.winfo_manager() == "pack"
    b.performance.change_mode("リハーサル")
    b.performance.change_mode("準備")
    b.root.update()
    assert not b._voice_frame.winfo_manager()
    assert not b._volume_bank.winfo_manager()
    assert not b._transport_frame.winfo_manager()
    a.panel_vars["presets"].set(True)
    a.update_panels()
    b.root.update()
    assert all(w.winfo_manager() == "pack" for w, _ in b._preset_rows)
    a.reset_panels()
    b.root.update()
    assert b._voice_frame.winfo_manager() == "pack"
    assert b._transport_frame.winfo_manager() == "pack"
    assert b._volume_bank.winfo_manager() == "pack"
    assert not b.store.state.hidden_panels
    assert b.store.state.slot_width_ratio == .60


def test_slot_grip_changes_all_rows_and_saves(widget):
    b = widget
    b.root.deiconify()
    b.root.geometry("1000x800+0+0")
    b.root.update()
    b._controls_canvas.yview_moveto(1)
    b.root.update()
    old = b._slot_buttons[0].winfo_width()
    x = b._slot_grip.winfo_rootx()
    b._begin_slot_resize(SimpleNamespace(x_root=x))
    b._end_slot_resize(SimpleNamespace(x_root=x+90))
    b.root.update()
    assert b.store.state.slot_width_ratio > .60
    assert b._slot_buttons[0].winfo_width() > old
    assert b._slot_buttons[0].winfo_width() == b._slot_buttons[1].winfo_width()
    assert ConfigStore(b.store.path).load().slot_width_ratio == b.store.state.slot_width_ratio


def test_display_presets_switch_and_preserve_settings(widget):
    b = widget
    a = b.appearance
    state = b.store.state
    state.slot_width_ratio = .72
    b.root.deiconify()
    b.root.update()
    a.compact.set(True)
    a.update()
    a.set_display_preset("simple")
    b.root.update()
    expected_hidden = {"cues", "wave", "devices", "voice", "presets"}
    assert set(state.hidden_panels) == expected_hidden
    assert not state.compact
    for key, widgets in a.panel_widgets.items():
        assert a.panel_vars[key].get() == (key not in expected_hidden)
        assert all(bool(w.winfo_manager()) == (key not in expected_hidden) for w in widgets)
    assert state.slot_width_ratio == .72
    assert b.performance.panic.winfo_ismapped()
    assert b._section_frame.winfo_manager() == "pack"
    assert set(ConfigStore(b.store.path).load().hidden_panels) == expected_hidden
    a.set_display_preset("all")
    b.root.update()
    assert state.hidden_panels == []
    assert all(v.get() for v in a.panel_vars.values())
    assert all(w.winfo_manager() == "pack" for ws in a.panel_widgets.values() for w in ws)
    assert state.slot_width_ratio == .72
    assert ConfigStore(b.store.path).load().hidden_panels == []
    a.panel_vars["wave"].set(False)
    a.update_panels()
    assert state.hidden_panels == ["wave"]
