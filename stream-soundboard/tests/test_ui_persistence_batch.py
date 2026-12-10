"""Settings edits stay usable on a blocked disk, without treating exports as saved."""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from stream_soundboard import audio_settings, mic_effects_ui
from stream_soundboard.appearance import Appearance
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.cues import Cue
from stream_soundboard.edit_actions import EditActions, filedialog
from stream_soundboard.live_list import LiveSlots
from stream_soundboard.performance import PerformancePanel
from stream_soundboard.profile_io import export_profile
from stream_soundboard.show_controls import ShowControls, simpledialog
from stream_soundboard.widget_gui import StreamSoundboardWidget
from tests.test_slot_media_io import board, fault, wav, button_text


class Variable:
    def __init__(self, master=None, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Tree:
    def __init__(self):
        self.selected = ()
        self.rows = {}

    def selection(self):
        return self.selected

    def selection_set(self, selected):
        self.selected = (selected,) if isinstance(selected, str) else tuple(selected)

    def get_children(self):
        return tuple(self.rows)

    def delete(self, *keys):
        for key in keys:
            del self.rows[key]

    def insert(self, _where, _end, *, iid, values):
        self.rows[iid] = values

    def exists(self, key):
        return key in self.rows

    def winfo_exists(self):
        return True


@pytest.fixture
def actions(board):
    b = board
    b._armed_slot = {}
    b._pending_setting_saves = {}
    b._stop_playback = Mock()
    b._refresh_listener_combo = Mock()
    b._refresh_preset_buttons = Mock()
    b._show_help_window = Mock()
    b.wave = Mock()
    actions = EditActions.__new__(EditActions)
    actions.board = b
    return actions


def cues_for(board, tmp_path):
    for i in range(3):
        slot = board.store.assign_slot(i, str(wav(tmp_path, f"cue {i}")))
        board.store.cues().append(Cue(slot.slot_id, scene=f"Scene {i}"))
    board.store.save()
    sheet = ShowControls.__new__(ShowControls)
    sheet.board = board
    sheet.sheet_window = Mock()
    sheet.tree = Tree()
    sheet.active = {}
    board.show = sheet
    board.live_list = Mock()
    board.performance.refresh.side_effect = lambda: board.performance.runner.sync(board.store.sequence())
    board.performance.refresh()
    sheet.render()
    return sheet


def test_cue_changes_have_current_visuals_and_pending_safety_when_save_fails(board, fault, monkeypatch, tmp_path):
    sheet = cues_for(board, tmp_path)
    first, second, third = board.store.cues()
    old = board.store.path.read_bytes()
    board._preview_ticket = None
    board._armed_slot = {}
    ticket = board.performance.runner.begin()
    media = Path(board.store.get_slots()[0].audio_path)
    board._queue_after_fade("bgm", 0, media, False, "stale", ticket=ticket)
    monkeypatch.setattr(simpledialog, "askstring", Mock(side_effect=["new scene", "new line"]))
    sheet.tree.selected = (first.cue_id,)

    with monkeypatch.context() as patch:
        failures = fault(patch)
        sheet.edit_script()
        assert board.performance.runner.pending == ticket
        assert sheet.tree.rows[first.cue_id][0:3:2] == ("new scene", "new line")
        sheet.move(1)
        assert board.performance.runner.pending is None
        assert not board._queued_play
        assert list(sheet.tree.rows) == [second.cue_id, first.cue_id, third.cue_id]
        sheet.tree.selected = (second.cue_id,)
        sheet.move(0)
        assert list(sheet.tree.rows) == [first.cue_id, third.cue_id]
        sheet.append_cue()
        assert len(sheet.tree.rows) == 3 and len(failures) == 4

    assert board.live_list.refresh_cues.call_count == 4
    assert board.store.path.read_bytes() == old
    assert "設定を保存できませんでした" in board._status_var.get()
    board._start_playback_now.assert_not_called()
    board.player.stop.assert_not_called()


def test_clamped_implicit_sheet_move_has_no_hidden_edit(board, tmp_path):
    board.store.assign_slot(0, str(wav(tmp_path, "first")))
    sheet = ShowControls.__new__(ShowControls)
    sheet.board = board
    sheet.tree = Tree()
    sheet.tree.selected = (board.store.sequence()[0].cue_id,)
    sheet.move(-1)
    assert not board.store.cues()


def test_multiple_unsaved_edits_undo_and_redo_individually(board, actions, fault, monkeypatch, tmp_path):
    board.store.assign_slot(0, str(wav(tmp_path, "start")), label="start")
    board.store.save()
    old = board.store.path.read_bytes()
    monkeypatch.setattr(simpledialog, "askstring", Mock(side_effect=["first", "second"]))
    with monkeypatch.context() as patch:
        fails = fault(patch)
        board._menu_rename()
        board._menu_rename()
        assert button_text(board).startswith("second")
        board._pending_setting_saves["_desc_save_after"] = "pending-note-save"
        actions.restore(-1)
        assert button_text(board).startswith("first")
        assert "元に戻しました" in board._status_var.get()
        actions.restore(-1)
        assert button_text(board).startswith("start")
        actions.restore(1)
        assert button_text(board).startswith("first")
        actions.restore(1)
        assert button_text(board).startswith("second")
        assert "やり直しました" in board._status_var.get()
        assert len(fails) in (5, 6)  # Returning to the exact original can skip the backup write.

    board.root.after_cancel.assert_any_call("pending-note-save")
    assert board.store.path.read_bytes() == old
    assert "設定を保存できませんでした" in board._status_var.get()
    board._toggle_slot_loop(0)
    assert "設定を保存できませんでした" not in board._status_var.get()
    reloaded = ConfigStore(board.store.path)
    reloaded.load()
    assert reloaded.get_slots()[0].label == "second"
    assert reloaded.get_slots()[0].loop


def test_debounced_save_warns_through_playback_and_clears_after_disk_recovers(board, actions, tmp_path):
    board.store.assign_slot(0, str(wav(tmp_path, "note")))
    board.store.save()
    old = board.store.path.read_bytes()
    after = {}

    def schedule(delay, callback):
        assert delay == 400
        key = f"callback-{len(after)}"
        after[key] = callback
        return key

    board.root.after.side_effect = schedule
    blocked = board.store.path.with_suffix(".previous.json")
    blocked.rename(blocked.with_suffix(".bak-fixture"))
    blocked.mkdir()  # Real disk collision instead of mocking the writer.
    board.store.set_slot_description(0, "one")
    board._schedule_save("_desc_save_after")
    board.store.set_slot_description(0, "two")
    board._schedule_save("_desc_save_after")
    board.root.after_cancel.assert_called_once_with("callback-0")
    after["callback-1"]()
    assert board.store.path.read_bytes() == old
    assert not board._pending_setting_saves
    board._set_status("再生中")
    assert "再生中" in board._status_var.get() and "設定を保存できませんでした" in board._status_var.get()
    blocked.rename(blocked.with_suffix(".collision-fixture"))
    board._schedule_save("_desc_save_after")
    after["callback-2"]()
    assert board._status_var.get() == "再生中"
    reloaded = ConfigStore(board.store.path)
    reloaded.load()
    assert reloaded.get_slots()[0].description == "two"


def test_import_applies_in_memory_without_hiding_missing_media_or_export_errors(board, actions, fault, monkeypatch, tmp_path):
    source = ConfigStore(tmp_path / "other-settings.json")
    source.set_current_listener("Imported")
    source.assign_slot(0, str(tmp_path / "missing.wav"), label="imported slot")
    profile = tmp_path / "profile.json"
    export_profile(source, profile)
    old = board.store.path.read_bytes()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(profile))
    with monkeypatch.context() as patch:
        writes = fault(patch)
        actions.load()
    assert len(writes) == 1
    assert board.store.state.current_listener == "Imported"
    assert button_text(board).startswith("imported slot")
    assert board.store.path.read_bytes() == old
    assert "不足音源 1件" in board._status_var.get()
    assert "設定を保存できませんでした" in board._status_var.get()
    board._show_help_window.assert_called_once()
    profile.write_text("{bad", encoding="utf-8")
    before = list(board.store.state.listeners)
    actions.load()
    assert board.store.state.listeners == before
    assert "読込失敗" in board._status_var.get()
    impossible = tmp_path / "export-directory.json"
    impossible.mkdir()
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(impossible))
    actions.export()
    assert impossible.is_dir()
    assert "書き出し失敗" in board._status_var.get()
    assert "書き出しました" not in board._status_var.get()


def test_profile_switch_and_topmost_finish_even_on_blocked_settings(board, actions, fault, monkeypatch):
    old = board.store.path.read_bytes()
    board._listener_var = Variable(value="Show")
    board._always_on_top_var = Variable(value=False)
    board.player.is_playing.return_value = False
    board.library.category = Variable(value="")
    with monkeypatch.context() as patch:
        writes = fault(patch)
        board._on_listener_selected()
        board._toggle_always_on_top()
    assert len(writes) == 2
    assert board.store.state.current_listener == "Show"
    assert not board.store.state.always_on_top
    board.root.attributes.assert_called_with("-topmost", False)
    assert "最前面: OFF" in board._status_var.get()
    assert "設定を保存できませんでした" in board._status_var.get()
    assert board.store.path.read_bytes() == old


def test_live_view_appearance_and_limiter_apply_despite_disk_error(board, fault, monkeypatch):
    view = LiveSlots.__new__(LiveSlots)
    view.board = board
    view.view = Variable(value="パッド")
    view._show_panel, view.refresh, view.indices = Mock(), Mock(), [0]
    appearance = Appearance.__new__(Appearance)
    appearance.board = board
    appearance.high, appearance.compact, appearance.scale = Variable(value=True), Variable(value=True), Variable(value=1.25)
    appearance.apply = Mock()
    limits = PerformancePanel.__new__(PerformancePanel)
    limits.board, limits.mode, limits.limit = board, "準備", Variable(value="1.0")
    old = board.store.path.read_bytes()
    with monkeypatch.context() as patch:
        attempts = fault(patch)
        view.change_view()
        appearance.update()
        limits.set_limit(.9)
    view.refresh.assert_called_once_with([0])
    appearance.apply.assert_called_once()
    assert len(attempts) == 3
    assert (board.store.state.live_view, board.store.state.compact, limits.limit.get()) == ("パッド", True, "0.9")
    assert board.mixer.ceiling == .9
    assert board.store.path.read_bytes() == old
    assert "設定を保存できませんでした" in board._status_var.get()


def test_volume_preset_audible_fade_runs_once_and_does_not_claim_saved(board, fault, monkeypatch):
    board.store.set_bgm_volume(.3)
    board.store.record_volume_preset(0, name="quiet", kind="bgm")
    board.store.set_bgm_volume(.8)
    board.store.save()
    old = board.store.path.read_bytes()
    board._shown_volumes = Mock(return_value=(1., .8, 1.))
    board._start_channel_fade = Mock()
    with monkeypatch.context() as patch:
        attempts = fault(patch)
        board._apply_volume_preset("bgm", 0)
    assert len(attempts) == 1
    board._start_channel_fade.assert_called_once_with("bgm", .8, .3)
    assert board.store.state.bgm_volume == .3
    assert board.store.path.read_bytes() == old
    assert "設定を保存できませんでした" in board._status_var.get()


def mock_form(module, monkeypatch):
    controls = {}
    window = Mock()

    def factory(_parent, **kwargs):
        if "text" in kwargs:
            controls[kwargs["text"]] = kwargs
        return Mock()

    monkeypatch.setattr(module.tk, "Toplevel", lambda *args, **kw: window)
    for var in ("StringVar", "BooleanVar", "IntVar"):
        monkeypatch.setattr(module.tk, var, Variable)
    for name in ("Frame", "Label", "Checkbutton", "Radiobutton", "Combobox", "Button", "Spinbox"):
        monkeypatch.setattr(module.ttk, name, factory)
    return controls, window


@pytest.mark.parametrize("reconnect_fails", [False, True])
def test_dsp_apply_reconnects_and_reports_disk_error_without_double_write(
    board, fault, monkeypatch, reconnect_fails
):
    controls, window = mock_form(audio_settings, monkeypatch)
    audio_settings.show_audio_settings(board)
    controls["ステレオ"]["variable"].set(2)
    board.mixer.is_running.return_value = True
    assert board.store.state.channels == 1

    def reconnect():
        assert board.store.state.channels == 2
        if not reconnect_fails:
            return board._save_ui_settings("ミックス接続時")
        board._set_status("fixture reconnect failed")
        return None

    board.performance.reconnect.side_effect = reconnect
    old = board.store.path.read_bytes()
    with monkeypatch.context() as patch:
        attempts = fault(patch)
        controls["適用"]["command"]()
    assert len(attempts) == 1
    assert board.store.state.channels == 2
    board.performance.reconnect.assert_called_once()
    window.destroy.assert_called_once()
    assert board.store.path.read_bytes() == old
    assert "設定を保存できませんでした" in board._status_var.get()
    if reconnect_fails:
        assert "fixture reconnect failed" in board._status_var.get()


def test_mic_dsp_apply_closes_dialog_and_retains_applied_setting(board, fault, monkeypatch):
    controls, window = mock_form(mic_effects_ui, monkeypatch)
    parent = Mock()
    parent.winfo_exists.return_value = True
    mic_effects_ui.show_mic_effects(board, parent)
    controls["3バンドEQ"]["variable"].set(True)
    with monkeypatch.context() as patch:
        attempts = fault(patch)
        controls["適用"]["command"]()
    assert len(attempts) == 1
    assert board.store.state.mic_effects.eq
    assert board.mixer.mic_effects.settings is board.store.state.mic_effects
    window.destroy.assert_called_once()
    parent.grab_set.assert_called_once()
    assert "設定を保存できませんでした" in board._status_var.get()


def test_production_ui_has_one_narrow_settings_write_boundary():
    directory = Path(__file__).resolve().parents[1] / "stream_soundboard"
    raw = []
    for path in directory.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "save":
                if isinstance(node.value, ast.Attribute) and node.value.attr == "store":
                    raw.append((path.name, node.lineno))
    assert [name for name, _ in raw] == ["widget_gui.py"]
    source = ast.parse((directory / "widget_gui.py").read_text(encoding="utf-8"))
    boundary = next(node for node in ast.walk(source)
                    if isinstance(node, ast.FunctionDef) and node.name == "_save_ui_settings")
    assert boundary.lineno < raw[0][1] <= boundary.end_lineno
