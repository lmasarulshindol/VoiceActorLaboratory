"""File-dialog and Explorer edit paths with real settings, WAV decoding and button refresh."""

import errno
import os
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
