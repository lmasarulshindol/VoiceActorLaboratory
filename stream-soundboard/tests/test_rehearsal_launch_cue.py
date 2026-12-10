"""Rehearsal positioning uses real cue IDs and does not touch audio or settings."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from stream_soundboard.cues import Cue, CueRunner
from stream_soundboard.live_list import LiveSlots
from stream_soundboard.performance import PerformancePanel
from stream_soundboard.show_controls import ShowControls
from tests.test_slot_media_io import board, TextVariable, wav
from tests.test_ui_persistence_batch import Tree


class CueTree(Tree):
    def __init__(self):
        super().__init__()
        self.selectmode = "none"
        self.visible = None

    def configure(self, *, selectmode):
        self.selectmode = selectmode

    def selection_remove(self, *items):
        self.selected = tuple(item for item in self.selected if item not in items)

    def item(self, iid, *, values):
        self.rows[iid] = values

    def move(self, iid, _parent, position):
        values = self.rows.pop(iid)
        ordered = list(self.rows.items())
        ordered.insert(position, (iid, values))
        self.rows = dict(ordered)

    def see(self, iid):
        self.visible = iid


@pytest.fixture
def rehearsal(board):
    panel = PerformancePanel.__new__(PerformancePanel)
    panel.board = board
    panel.mode = "リハーサル"
    panel.runner = CueRunner()
    panel.cue_text = TextVariable()
    panel.refresh_route = Mock()
    board.performance = panel
    board.cancel_cue_request = Mock()
    board._stop_playback = Mock()
    board._play_slot = Mock(return_value=True)

    live = LiveSlots.__new__(LiveSlots)
    live.board = board
    live.cue_list = CueTree()
    live.cue_start = Mock()
    live.cue_actions = Mock()
    live.cue_actions.winfo_manager.return_value = ""
    live.last_cue = None
    board.live_list = live
    board.library.filter.side_effect = live.refresh_cues

    sheet = ShowControls.__new__(ShowControls)
    sheet.board = board
    sheet.active = {}
    sheet.tree = CueTree()
    sheet.cue_start = Mock()
    board.show = sheet
    return board


def assert_no_audio(board):
    board._play_slot.assert_not_called()
    board._stop_playback.assert_not_called()
    board.cancel_cue_request.assert_not_called()
    board.player.play.assert_not_called()
    board.player.stop.assert_not_called()
    board.mixer.stop.assert_not_called()
    board.mixer.set_send_app.assert_not_called()
    board.mixer.set_mic_muted.assert_not_called()


def test_real_rehearsal_cue_list_selects_exact_repeat_without_playing(
    rehearsal, monkeypatch, tmp_path
):
    board = rehearsal
    bgm = board.store.assign_slot(0, str(wav(tmp_path, "ambience")), kind="bgm")
    shared = board.store.assign_slot(1, str(wav(tmp_path, "door")), label="扉")
    se = board.store.assign_slot(2, str(wav(tmp_path, "crowd")))
    cues = [Cue(shared.slot_id, scene=f"場面 {i:02}", line=f"合図 {i:02}") for i in range(1, 58)]
    board.store.cues().extend(cues)
    board.store.save()
    saved = board.store.path.read_bytes()
    save = Mock(wraps=board.store.save)
    monkeypatch.setattr(board.store, "save", save)
    board._refresh_buttons()
    runner = board.performance.runner
    runner.finish(runner.begin(), True)
    finished = runner.last
    previous = dict(runner.states)
    board._playing_slots.update(bgm=0, se=2)
    board.show.active = {101: bgm, 102: se}
    board._fading["bgm"] = True
    manual = {"ticket": None, "slot_id": bgm.slot_id}
    board._queued_play["bgm"] = manual

    chosen = cues[41]
    board.live_list.cue_list.selection_set(chosen.cue_id)
    assert board.live_list.choose_cue()

    assert (runner.current, runner.cursor, runner.last, runner.states) == (chosen.cue_id, 41, finished, previous)
    assert runner.pending is None
    assert "次 42/57" in board.performance.cue_text.get()
    assert "場面 42" in board.performance.cue_text.get() and "合図 42" in board.performance.cue_text.get()
    assert [iid for iid, values in board.live_list.cue_list.rows.items() if values[3].startswith("次")] == [chosen.cue_id]
    assert [iid for iid, values in board.show.tree.rows.items() if values[3].startswith("次")] == [chosen.cue_id]
    assert board.show.tree.rows[chosen.cue_id][4] == "42"
    assert board.live_list.cue_list.visible == chosen.cue_id
    assert "次は 42番" in board._status_var.get() and "再生・次へ" in board._status_var.get()
    assert board._playing_slots == {"bgm": 0, "se": 2}
    assert board.show.active == {101: bgm, 102: se}
    assert board._queued_play == {"bgm": manual} and board._fading == {"bgm": True}
    assert_no_audio(board)
    assert board.store.path.read_bytes() == saved
    save.assert_not_called()

    board.performance.next_cue()
    assert runner.pending is not None and runner.pending[1] == chosen.cue_id
    board._play_slot.assert_called_once_with(1, ticket=runner.pending)


def test_explicit_sheet_button_uses_implicit_slot_order_when_sheet_is_empty(rehearsal, tmp_path):
    board = rehearsal
    first = board.store.assign_slot(2, str(wav(tmp_path, "first")))
    second = board.store.assign_slot(19, str(wav(tmp_path, "second")))
    board._refresh_buttons()
    assert not board.store.cues()
    assert board.performance.runner.order == (first.slot_id, second.slot_id)
    board.show.tree.selection_set(second.slot_id)

    assert board.show.choose_cue()

    assert board.performance.runner.current == second.slot_id
    assert not board.store.cues()  # Merely rehearsing must not create an explicit sheet.
    assert board.show.tree.rows[second.slot_id][4] == "02"
    assert board.live_list.cue_list.rows[second.slot_id][3].startswith("次")
    assert_no_audio(board)


@pytest.mark.parametrize(
    "problem,notice",
    [
        ("no-selection", "キューの行を選んで"),
        ("stale", "キューは見つかりません"),
        ("missing-slot", "音源がありません"),
        ("empty-slot", "音源がありません"),
        ("missing-media", "音源が見つかりません"),
        ("os-error", "音源が見つかりません"),
        ("pending", "再生準備中"),
    ],
)
def test_unavailable_rehearsal_selection_preserves_position_and_active_request(
    rehearsal, monkeypatch, tmp_path, problem, notice
):
    board = rehearsal
    first = board.store.assign_slot(0, str(wav(tmp_path, "first")))
    second = board.store.assign_slot(1, str(wav(tmp_path, "second")))
    wanted = Cue(second.slot_id)
    if problem == "missing-slot":
        wanted.slot_id = "deleted-id"
    elif problem == "empty-slot":
        board.store.clear_slot(1)
    elif problem == "missing-media":
        second.audio_path = str(tmp_path / "absent.wav")
    elif problem == "os-error":
        original = Path.is_file

        def denied(path):
            if path == Path(second.audio_path):
                raise PermissionError("denied in this test")
            return original(path)

        monkeypatch.setattr(Path, "is_file", denied)
    board.store.cues().extend([Cue(first.slot_id), wanted])
    board._refresh_buttons()
    runner = board.performance.runner
    if problem == "pending":
        runner.begin()
        board._preview_ticket = runner.pending
    before = (runner.cursor, runner.last, dict(runner.states), runner.pending, runner.order)
    if problem != "no-selection":
        board.live_list.cue_list.selection_set("stale-target" if problem == "stale" else wanted.cue_id)

    assert not board.live_list.choose_cue()

    assert (runner.cursor, runner.last, runner.states, runner.pending, runner.order) == before
    assert notice in board._status_var.get()
    assert_no_audio(board)


def test_no_cues_rehearsal_feedback_does_not_mutate_or_make_a_file(rehearsal):
    board = rehearsal
    board._refresh_buttons()
    original = board.store.path.read_bytes()
    assert not board.show.choose_cue()
    assert "キューがありません" in board._status_var.get()
    assert not board.performance.runner.order and board.performance.runner.cursor == 0
    assert board.store.path.read_bytes() == original
    assert_no_audio(board)


@pytest.mark.parametrize("mode", ["準備", "本番"])
def test_rehearsal_actions_are_inaccessible_without_moving_a_live_cursor(rehearsal, tmp_path, mode):
    board = rehearsal
    first = board.store.assign_slot(0, str(wav(tmp_path, "first")))
    second = board.store.assign_slot(1, str(wav(tmp_path, "second")))
    board._refresh_buttons()
    board.performance.mode = mode
    board.live_list.cue_list.selection_set(second.slot_id)
    board.show.tree.selection_set(second.slot_id)
    board._refresh_buttons()
    assert board.live_list.cue_list.selectmode == "none"
    assert not board.live_list.cue_list.selection()
    board.live_list.cue_actions.pack_forget.assert_called()
    board.show.cue_start.configure.assert_called_with(state="disabled")
    # Even forced invocation from an outdated button or browser is guarded.
    assert not board.show.choose_cue()
    assert not board.live_list.choose_cue()
    assert board.performance.runner.current == first.slot_id
    assert "リハーサル中だけ" in board._status_var.get()
    assert_no_audio(board)


def test_native_rehearsal_buttons_select_without_autoplay(widget, monkeypatch, tmp_path):
    first = widget.store.assign_slot(0, str(wav(tmp_path, "first")))
    second = widget.store.assign_slot(1, str(wav(tmp_path, "second")))
    widget.performance.change_mode("リハーサル")
    widget.live_list.view.set("キュー")
    widget.live_list.change_view()
    widget.show.open_sheet()
    widget.root.deiconify()
    widget.root.geometry("640x840+0+0")
    widget.root.update()
    assert widget.live_list.cue_start.winfo_viewable()
    # Tcl/Tk may return an index object rather than a plain Python string.
    assert str(widget.live_list.cue_list.cget("selectmode")) == "browse"
    widget.live_list.cue_list.selection_set(second.slot_id)
    widget.player.reset_mock()
    widget.live_list.cue_start.invoke()
    assert widget.performance.runner.current == second.slot_id
    widget.show.tree.selection_set(first.slot_id)
    widget.show.cue_start.invoke()
    assert widget.performance.runner.current == first.slot_id
    widget.player.play.assert_not_called()
    widget.player.stop.assert_not_called()

    monkeypatch.setattr(widget.performance, "preflight", lambda: "")
    monkeypatch.setattr("stream_soundboard.performance.messagebox.askokcancel", lambda *a, **k: True)
    widget.performance.change_mode("本番")
    widget.root.update()
    assert not widget.live_list.cue_actions.winfo_manager()
    assert str(widget.live_list.cue_list.cget("selectmode")) == "none"
    assert widget.show.cue_start.instate(("disabled",))


@pytest.mark.parametrize("focus", ["cue_start", "cue_list"])
def test_space_on_rehearsal_selection_controls_does_not_dispatch_play(rehearsal, focus):
    panel = rehearsal.performance
    target = getattr(rehearsal.live_list, focus)
    target.winfo_class = Mock(return_value="TButton" if focus == "cue_start" else "Treeview")
    panel.dispatch = Mock()

    assert panel._key(SimpleNamespace(state=0, keysym="space", widget=target)) is None
    panel.dispatch.assert_not_called()
    assert panel._key(SimpleNamespace(state=0, keysym="Escape", widget=target)) == "break"
    panel.dispatch.assert_called_once_with("stop_all")


def test_space_remains_play_next_outside_rehearsal_selection_controls(rehearsal):
    panel = rehearsal.performance
    other = Mock(winfo_class=Mock(return_value="TButton"))
    panel.dispatch = Mock()

    assert panel._key(SimpleNamespace(state=0, keysym="space", widget=other)) == "break"
    panel.dispatch.assert_called_once_with("next")

    panel.dispatch.reset_mock()
    panel.mode = "本番"
    live_tree = rehearsal.live_list.cue_list
    live_tree.winfo_class = Mock(return_value="Treeview")
    assert panel._key(SimpleNamespace(state=0, keysym="space", widget=live_tree)) == "break"
    panel.dispatch.assert_called_once_with("next")
