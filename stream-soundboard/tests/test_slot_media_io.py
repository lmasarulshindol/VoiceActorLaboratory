"""File-dialog and Explorer edit paths with real settings, WAV decoding and button refresh."""

import errno
import os
import queue
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from stream_soundboard.audio_cache import AudioCache
from stream_soundboard.config_store import SLOT_COUNT, ConfigStore
from stream_soundboard.cues import Cue, CueRunner
from stream_soundboard.sound_library import SoundLibrary
from stream_soundboard.widget_gui import StreamSoundboardWidget, filedialog, messagebox


class TextVariable:
    def __init__(self):
        self.text = ""

    def set(self, text):
        self.text = text

    def get(self):
        return self.text


def wav(tmp_path, name, value=1024):
    path = tmp_path / f"{name}.wav"
    with wave.open(str(path), "wb") as sound:
        sound.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        sound.writeframes(value.to_bytes(2, "little", signed=True) * 32)
    return path


@pytest.fixture
def board(tmp_path):
    b = StreamSoundboardWidget.__new__(StreamSoundboardWidget)
    b.root = Mock()
    b.root.after.return_value = "fade-after"
    b._status_var = TextVariable()
    b.store = ConfigStore(tmp_path / "config.json")
    b.store.state.confirm_before_play = False
    b.store.save()
    b.player = Mock(sample_rate=48000, channels=1)
    b.mixer = Mock()
    b.mixer.is_running.return_value = True
    b.performance = Mock(mode="準備", fault="")
    b.performance.runner = CueRunner()
    b.cache = AudioCache()
    b.library = SoundLibrary.__new__(SoundLibrary)
    b.library.board = b
    b.library.cache = b.cache
    b.library.jobs, b.library.loading, b.library.serial = {}, {}, 0
    b.library.filter = Mock()
    b._section_frame = Mock()
    b._slot_buttons = [Mock() for _ in range(SLOT_COUNT)]
    b._kind_buttons = [Mock() for _ in range(SLOT_COUNT)]
    b._loop_buttons = [Mock() for _ in range(SLOT_COUNT)]
    b._description_entries = b._description_vars = [None] * SLOT_COUNT
    b._end_description_entries = b._end_description_vars = [None] * SLOT_COUNT
    b._sync_note = Mock()
    b._sync_slot_volume = Mock()
    b._paint_repeat = Mock()
    b._show_span = Mock()
    b._start_playback_now = Mock()
    b._slot_at_pointer = Mock(return_value=0)
    b._playing_slots, b._queued_play, b._fading, b._switch_after = {}, {}, {}, {}
    b._context_index = 0
    b._record_diagnostic = Mock()
    b._refresh_buttons()
    yield b
    b.library.close()


@pytest.fixture(params=[errno.EACCES, errno.ENOSPC], ids=["backup-permission", "primary-full"])
def fault(board, request):
    path = board.store.path
    blocked = path.with_suffix(".previous.json") if request.param == errno.EACCES else path

    def install(patch):
        old_replace = os.replace
        attempts = []

        def replace(source, dest):
            if Path(dest) == blocked:
                attempts.append(Path(dest))
                raise OSError(request.param, "blocked in regression", str(dest))
            return old_replace(source, dest)

        patch.setattr(os, "replace", replace)
        return attempts

    return install


def finish_decoding(board):
    # The cache has one worker. A barrier behind decode also waits for its completion callback.
    board.cache.worker.submit(lambda: None).result(timeout=3)
    board.library.poll()


def button_text(board, index=0):
    return board._slot_buttons[index].configure.call_args.kwargs["text"]


@pytest.mark.parametrize("replace_existing", [False, True], ids=["new", "replace"])
def test_file_dialog_assignment_refreshes_current_session_on_disk_error(
    board, fault, monkeypatch, tmp_path, replace_existing
):
    original_media = wav(tmp_path, "before")
    new = wav(tmp_path, "after with spaces", 4096)
    if replace_existing:
        board.store.assign_slot(0, str(original_media), label="場面転換")
        board.store.assign_slot(1, str(original_media), label="別のキュー")
        board.store.save()
        board.library.preload()
        finish_decoding(board)
        assert "準備済" in button_text(board)
    slot_id = board.store.get_slots()[0].slot_id
    before = board.store.path.read_bytes()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(new))
    board._playing_slots["bgm"] = 8

    with monkeypatch.context() as patch:
        blocked = fault(patch)
        board._menu_assign()

    assert len(blocked) == 1
    assert board.store.path.read_bytes() == before and not board.store.read_only
    slot = board.store.get_slots()[0]
    assert (slot.slot_id, slot.audio_path) == (slot_id, str(new))
    assert button_text(board) == ("場面転換" if replace_existing else "after with spaces") + "  [未読込]"
    assert "after with spaces.wav" in board._status_var.get()
    assert "設定を保存できませんでした" in board._status_var.get()
    assert "音源割当変更時" in board._record_diagnostic.call_args.args[0]
    assert board._playing_slots == {"bgm": 8}
    board.player.stop.assert_not_called()
    if replace_existing:
        assert board.cache.state(board.library.key(original_media)) == "準備済"
        assert "別のキュー  [準備済]" == button_text(board, 1)

    board.library.preload()
    finish_decoding(board)
    assert "準備済" in button_text(board)
    assert board._play_slot(0)
    finish_decoding(board)
    assert board._start_playback_now.call_args.args[2] == new
    board.store.save()
    assert ConfigStore(board.store.path).load().slots_by_listener[board.store.state.current_listener][0].audio_path == str(new)


def test_clear_keeps_existing_cue_id_and_repaints_empty_on_disk_error(board, fault, monkeypatch, tmp_path):
    path = wav(tmp_path, "to clear")
    slot_id = board.store.assign_slot(0, str(path), kind="bgm").slot_id
    cue = Cue(slot_id=slot_id, scene="先の場面")
    board.store.cues().append(cue)
    board.store.save()
    before = board.store.path.read_bytes()
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **kw: True)
    no_media = Mock()
    monkeypatch.setattr(messagebox, "showinfo", no_media)

    with monkeypatch.context() as patch:
        blocked = fault(patch)
        board._menu_clear()

    assert len(blocked) == 1
    assert board.store.path.read_bytes() == before
    cleared = board.store.get_slots()[0]
    assert cleared.slot_id == slot_id and cleared.kind == "bgm" and not cleared.is_assigned()
    assert board.store.sequence() == [cue]
    assert button_text(board) == "枠 1"
    assert "割当解除" in board._status_var.get() and "設定を保存できませんでした" in board._status_var.get()
    board._play_slot(0)
    no_media.assert_called_once()
    board._start_playback_now.assert_not_called()
    assert path.is_file()


def test_drop_remains_copy_and_refreshes_both_slots_on_disk_error(board, fault, monkeypatch, tmp_path):
    first, second = wav(tmp_path, "雨の 音"), wav(tmp_path, "チャイム")
    event = SimpleNamespace(x_root=10, y_root=10, data="drop payload")
    board.root.tk.splitlist.return_value = [str(first), str(second)]
    before = board.store.path.read_bytes()

    with monkeypatch.context() as patch:
        blocked = fault(patch)
        assert board.library.drop(event) == "copy"

    assert len(blocked) == 1
    assert board.store.path.read_bytes() == before
    assert button_text(board) == "雨の 音  [未読込]"
    assert button_text(board, 1) == "チャイム  [未読込]"
    assert "2音源を登録" in board._status_var.get()
    assert "設定を保存できませんでした" in board._status_var.get()


@pytest.mark.parametrize("edit", ["replace", "clear"])
@pytest.mark.parametrize("save_fails", [False, True], ids=["writable", "full"])
def test_edited_queued_sound_cannot_start_after_fade(board, edit, save_fails, monkeypatch, tmp_path):
    old = wav(tmp_path, "queued old")
    new = wav(tmp_path, "replacement")
    slot = board.store.assign_slot(0, str(old), kind="bgm")
    cue = Cue(slot_id=slot.slot_id)
    board.store.cues().append(cue)
    board.performance.runner.sync([cue])
    ticket = board.performance.runner.begin()
    board._playing_slots.update(bgm=4, se=6)
    board._queue_after_fade("bgm", 0, old, True, "queued old", ticket=ticket)
    if save_fails:
        board.store.save()
        origin = os.replace

        def deny_primary(source, dest):
            if Path(dest) == board.store.path:
                raise OSError(errno.ENOSPC, "primary config write failed")
            return origin(source, dest)

        monkeypatch.setattr(os, "replace", deny_primary)

    if edit == "replace":
        monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(new))
        board._menu_assign()
    else:
        monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **kw: True)
        board._menu_clear()
    board._finish_fade("bgm")

    board._start_playback_now.assert_not_called()
    board.player.stop.assert_not_called()
    assert board._playing_slots == {"se": 6}
    assert board.performance.runner.pending is None
    assert board.performance.runner.states[cue.cue_id] == "エラー"
    assert ("設定を保存できませんでした" in board._status_var.get()) is save_fails


def test_an_unmodified_queued_sound_still_starts(board, tmp_path):
    media = wav(tmp_path, "valid queue")
    board.store.assign_slot(0, str(media), kind="bgm")
    board._queue_after_fade("bgm", 0, media, False, "valid queue")
    board._finish_fade("bgm")
    board._start_playback_now.assert_called_once_with(0, "bgm", media, False, "valid queue", None, None)


@pytest.mark.parametrize("mode", ["リハーサル", "本番"])
def test_media_edit_paths_remain_locked_outside_preparation(board, monkeypatch, mode):
    board.performance.mode = mode
    choose = Mock()
    confirm = Mock()
    save = Mock(wraps=board.store.save)
    monkeypatch.setattr(filedialog, "askopenfilename", choose)
    monkeypatch.setattr(messagebox, "askokcancel", confirm)
    monkeypatch.setattr(board.store, "save", save)
    board._menu_assign()
    board._menu_clear()
    assert board.library.drop(None) == "refuse_drop"
    choose.assert_not_called()
    confirm.assert_not_called()
    save.assert_not_called()


def test_cancelled_dialog_and_invalid_drop_do_not_mutate_or_save(board, monkeypatch, tmp_path):
    media = wav(tmp_path, "untouched")
    old = board.store.assign_slot(0, str(media))
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: "")
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **kw: False)
    save = Mock(wraps=board.store.save)
    monkeypatch.setattr(board.store, "save", save)
    board._menu_assign()
    board._menu_clear()
    board.root.tk.splitlist.return_value = [str(media), str(tmp_path / "invalid.txt")]
    assert board.library.drop(SimpleNamespace(x_root=0, y_root=0, data="files")) == "refuse_drop"
    assert "対応する音声ファイル" in board._status_var.get()
    assert board.store.get_slots()[0] is old
    assert not board.store.get_slots()[1].is_assigned()
    save.assert_not_called()


def test_read_only_assignment_shows_unsaved_without_fake_disk_failure(board, monkeypatch, tmp_path):
    media = wav(tmp_path, "read only")
    original = board.store.path.read_bytes()
    board.store.read_only = True
    board.store.notice = "未対応の設定バージョン。保存を停止しました"
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(media))
    board._menu_assign()
    assert board.store.path.read_bytes() == original
    assert "read only" in button_text(board)
    assert "読み取り専用" in board._status_var.get()
    assert "未対応" in board.store.notice
    board._record_diagnostic.assert_not_called()


def test_non_io_save_error_is_not_hidden(board, monkeypatch, tmp_path):
    media = wav(tmp_path, "unexpected")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(media))
    monkeypatch.setattr(board.store, "save", Mock(side_effect=ValueError("invalid setting")))
    with pytest.raises(ValueError, match="invalid setting"):
        board._menu_assign()
    board._record_diagnostic.assert_not_called()


def drag(board, start, end, *, release_mode=None):
    board._slot_canvas = None
    pointer = SimpleNamespace(x_root=50, y_root=40)
    board._on_slot_press(SimpleNamespace(x_root=0, y_root=0), start)
    board._slot_at_pointer.return_value = end
    board._on_slot_motion(pointer)
    if release_mode is not None:
        board.performance.mode = release_mode
    board._on_slot_release(pointer)


@pytest.mark.parametrize("start,end,order", [(0, 3, [1, 2, 3, 0, 4]), (3, 0, [3, 0, 1, 2, 4])])
def test_reorder_keeps_active_and_armed_slot_identity_on_disk_error(
    board, fault, monkeypatch, tmp_path, start, end, order
):
    names = ["playing bgm", "armed se", "playing se", "armed bgm", "untouched se"]
    kinds = ["bgm", "se", "se", "bgm", "se"]
    original_slots = [
        board.store.assign_slot(i, str(wav(tmp_path, name)), kind=kind)
        for i, (name, kind) in enumerate(zip(names, kinds))
    ]
    playing = {"bgm": 0, "se": 2}
    armed = {"bgm": 3, "se": 1}
    board._playing_slots.update(playing)
    board._armed_slot = dict(armed)
    board.show = SimpleNamespace(active={932: original_slots[0], 933: original_slots[2]})
    cue = Cue(slot_id=original_slots[3].slot_id)
    board.store.cues().append(cue)
    board.performance.runner.sync([cue])
    board.store.save()
    original_bytes = board.store.path.read_bytes()

    with monkeypatch.context() as patch:
        blocked = fault(patch)
        drag(board, start, end)

    assert len(blocked) == 1
    expected = [original_slots[i].slot_id for i in order]
    assert [s.slot_id for s in board.store.get_slots()[:5]] == expected
    assert board._playing_slots == {kind: order.index(i) for kind, i in playing.items()}
    assert board._armed_slot == {kind: order.index(i) for kind, i in armed.items()}
    assert board.store.get_slots()[board._slot_for_kind("bgm")].slot_id == original_slots[3].slot_id
    assert board.store.get_slots()[board._slot_for_kind("se")].slot_id == original_slots[1].slot_id
    for kind, index in board._playing_slots.items():
        slot = board.show.active[932 if kind == "bgm" else 933]
        assert board.store.get_slots()[index] is slot
        assert button_text(board, index) == f"{names[playing[kind]]}  [再生中]"
    assert board.store.sequence() == [cue]
    assert board.performance.runner.current == cue.cue_id
    assert board.store.path.read_bytes() == original_bytes and not board.store.read_only
    assert "設定を保存できませんでした" in board._status_var.get()
    assert "音源並べ替え時" in board._record_diagnostic.call_args.args[0]
    board.player.stop.assert_not_called()
    board.player.play.assert_not_called()
    board.mixer.stop.assert_not_called()
    board.store.save()
    reloaded = ConfigStore(board.store.path)
    reloaded.load()
    assert [s.slot_id for s in reloaded.get_slots()[:5]] == expected


def test_waiting_fade_follows_original_slot_after_reorder(board, fault, monkeypatch, tmp_path):
    shared = wav(tmp_path, "same file two slots")
    original_slot = board.store.assign_slot(0, str(shared), label="target", kind="bgm")
    duplicate = board.store.assign_slot(1, str(shared), label="not target", kind="bgm")
    cue = Cue(slot_id=original_slot.slot_id)
    board.store.cues().append(cue)
    board.performance.runner.sync([cue])
    board.store.save()
    board._armed_slot = {"bgm": 0}
    board._playing_slots = {"bgm": 1, "se": 7}
    ticket = board.performance.runner.begin()
    board._queue_after_fade("bgm", 0, shared, False, "target", "decoded data", ticket)

    with monkeypatch.context() as patch:
        fault(patch)
        drag(board, 0, 2)
        board._finish_fade("bgm")

    assert board.store.get_slots()[0] is duplicate
    assert board.store.get_slots()[2] is original_slot
    assert board._armed_slot == {"bgm": 2}
    assert board._playing_slots == {"se": 7}
    board._start_playback_now.assert_called_once_with(2, "bgm", shared, False, "target", "decoded data", ticket)
    board.player.stop.assert_not_called()


def test_delayed_local_preview_start_and_finish_follow_reordered_slot(board, monkeypatch, tmp_path):
    media = wav(tmp_path, "preview")
    label = "preview target"
    slot_id = board.store.assign_slot(0, str(media), label=label).slot_id
    board.store.save()
    board._armed_slot = {}
    board._finished_events = queue.SimpleQueue()
    board._preview_token = 0
    board._preview_ticket = None
    board.performance.generation = 1
    board.mixer.is_running.return_value = False
    board.store.set_mix_enabled(False)
    monkeypatch.setattr(board, "_apply_slot_volume_to_bar", Mock())
    StreamSoundboardWidget._start_playback_now(board, 0, "se", media, False, label)
    callbacks = board.player.play.call_args.kwargs
    callbacks["on_started"]()
    drag(board, 0, 3)
    board._drain_preview_events()

    assert board._playing_slots == {"se": 3}
    assert board._armed_slot == {"se": 3}
    assert board.store.get_slots()[3].slot_id == slot_id
    assert "端末試聴" in board._status_var.get()
    drag(board, 3, 1)
    assert board._playing_slots == {"se": 1}
    callbacks["on_finished"]()
    board._drain_preview_events()

    assert not board._playing_slots
    assert board._armed_slot == {"se": 1}
    assert board.store.get_slots()[1].slot_id == slot_id
    assert "[再生中]" not in button_text(board, 1)
    board.player.stop.assert_not_called()


@pytest.mark.parametrize(
    "target,mode", [(0, "準備"), (None, "準備"), (2, "本番"), (2, "リハーサル")],
    ids=["same-row", "outside", "mode-changed-live", "mode-changed-rehearsal"],
)
def test_cancelled_drag_does_not_touch_slots_or_audio(board, target, mode, monkeypatch, tmp_path):
    first = board.store.assign_slot(0, str(wav(tmp_path, "original")))
    board._armed_slot = {"se": 0}
    board._playing_slots = {"se": 0}
    save = Mock()
    monkeypatch.setattr(board.store, "save", save)
    drag(board, 0, target, release_mode=mode)
    assert board.store.get_slots()[0] is first
    assert board._playing_slots == board._armed_slot == {"se": 0}
    save.assert_not_called()
    board.player.stop.assert_not_called()


def test_read_only_reorder_keeps_session_references_and_warns(board, tmp_path):
    first = board.store.assign_slot(0, str(wav(tmp_path, "session only")))
    board.store.save()
    before = board.store.path.read_bytes()
    board.store.read_only = True
    board._armed_slot = {"se": 0}
    board._playing_slots = {"se": 0}
    drag(board, 0, 2)
    assert board.store.get_slots()[2] is first
    assert board._playing_slots == board._armed_slot == {"se": 2}
    assert board.store.path.read_bytes() == before
    assert "読み取り専用" in board._status_var.get()
    board._record_diagnostic.assert_not_called()


def test_waiting_fade_does_not_play_after_reorder_cancels_implicit_ticket(board, tmp_path):
    target = wav(tmp_path, "target")
    board.store.assign_slot(0, str(target), kind="bgm")
    board.store.assign_slot(1, str(wav(tmp_path, "intervening")))
    board.store.assign_slot(2, str(wav(tmp_path, "moved")))
    board.store.save()
    board._armed_slot = {}
    board.performance.refresh.side_effect = lambda: board.performance.runner.sync(board.store.sequence())
    board.performance.refresh()
    ticket = board.performance.runner.begin()
    board._queue_after_fade("bgm", 0, target, False, "target", ticket=ticket)
    assert board.performance.runner.pending == ticket

    # The target stays in the same row with the same file, but its old implicit
    # cue ticket is invalidated because the implicit sequence has changed.
    drag(board, 2, 1)
    assert board.performance.runner.pending is None
    board._finish_fade("bgm")
    board._start_playback_now.assert_not_called()
