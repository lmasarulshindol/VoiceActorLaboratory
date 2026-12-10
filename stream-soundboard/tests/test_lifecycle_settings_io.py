"""Run actual GUI lifecycle callbacks with a real store and isolated Tk/audio edges."""

import errno
import os
import queue
import sys
import threading
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from stream_soundboard.config_store import ConfigStore
from stream_soundboard.performance import ConnectedRoute
from stream_soundboard.widget_gui import StreamSoundboardWidget


class Variable:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


@pytest.fixture
def board(tmp_path):
    # Tk and audio are unavailable on some CI hosts; use the real callbacks,
    # file writer and config loader, with fakes only at their external edges.
    board = StreamSoundboardWidget.__new__(StreamSoundboardWidget)
    board.store = ConfigStore(tmp_path / "config.json")
    board.store.state.mix_enabled = False
    board.store.save()
    board._record_diagnostic = Mock()
    board._startup_done = Mock()
    board._startup_pending = "mix"
    board._startup_after = "startup-callback"
    board._startup_closed = threading.Event()
    board._startup_results = queue.SimpleQueue()
    board._startup_results.put(("mix", (1, None, "Monitor", ConnectedRoute("Mic", "Output", "")), None))
    board._settings_toggle = Mock()
    board._mix_enabled_var = Variable(False)
    board._status_var = Variable("接続中")
    board.performance = Mock(mode="準備", fault="以前の接続エラー")
    board.mixer = Mock(channels=1, channel_notice="")
    board.player = Mock()
    board.library = Mock()
    board.mixer_view = Mock()
    board.editing = Mock()
    board._cancel_volume_fade = Mock()
    board._cancel_switch_after = Mock()
    board._poll_after = "periodic-callback"
    board._help_windows = [Mock()]
    board.root = Mock()
    board.root.winfo_ismapped.return_value = True
    board.root.winfo_width.return_value = 640
    board.root.winfo_height.return_value = 480
    return board


@pytest.fixture(params=[errno.EACCES, errno.ENOSPC], ids=["backup-permission", "primary-full"])
def blocked_replace(board, monkeypatch, request):
    """Permission failure backing up or disk full after making the prior snapshot."""
    code = request.param
    store = board.store
    phase = store.path.with_suffix(".previous.json") if code == errno.EACCES else store.path
    original_replace = os.replace

    def replace(source, destination):
        if Path(destination) == phase:
            raise OSError(code, "test cannot replace configuration", str(destination))
        original_replace(source, destination)

    monkeypatch.setattr(os, "replace", replace)
    return phase, code


@pytest.mark.parametrize("status_source", ["long notice", "preload"])
def test_ready_callback_survives_settings_write_failure(board, blocked_replace, status_source):
    current = board.store.path.read_bytes()
    phase, code = blocked_replace
    if status_source == "long notice":
        board.store.notice = "以前の設定を復元しました" + ("。" * 480)
    else:
        board.library.preload.side_effect = lambda: board._set_status("音源の読み込みをスキップ")

    board._poll_startup()

    assert board._startup_pending is None
    board._startup_done.assert_called_once()
    board._settings_toggle.configure.assert_called_with(state="normal")
    board.performance.apply_send_route.assert_called_once()
    board.mixer.stop.assert_not_called()
    assert board.performance.fault == ""
    assert board.store.state.mix_enabled and board._mix_enabled_var.get()
    status = board._status_var.get()
    prefix = "以前の設定を復元しました" if status_source == "long notice" else "音源の読み込みをスキップ"
    assert status.startswith(prefix) and "設定を保存できませんでした" in status
    assert "書き込み権限" in status and len(status) <= 500
    message = board._record_diagnostic.call_args.args[0]
    # OSError renders its filename with repr(), escaping Windows path separators.
    assert "ミックス接続時" in message and repr(str(phase)) in message and f"Errno {code}" in message
    assert board.store.path.read_bytes() == current
    assert not board.store.read_only


@pytest.mark.parametrize("pending", ["mix", None], ids=["mix-still-pending", "no-startup-worker"])
def test_window_close_cleans_up_after_store_write_failure(board, blocked_replace, pending):
    board._startup_pending = pending
    original = board.store.path.read_bytes()
    help_window = board._help_windows[0]

    board._on_close()

    assert board._startup_closed.is_set()
    assert board.root.after_cancel.call_args_list == [call("startup-callback"), call("periodic-callback")]
    board.library.close.assert_called_once()
    board.player.stop.assert_called_once()
    assert board.mixer.stop.call_count == (0 if pending == "mix" else 1)
    board.editing.close.assert_called_once()
    help_window.destroy.assert_called_once()
    board.root.destroy.assert_called_once()
    assert board.store.path.read_bytes() == original
    assert not board.store.read_only
    assert "終了時" in board._record_diagnostic.call_args.args[0]


def test_normal_callbacks_still_save_and_do_not_emit_a_warning(board):
    board._poll_startup()
    board._startup_done.assert_called_once()
    assert board._status_var.get() == "ミックス稼働中"
    assert ConfigStore(board.store.path).load().monitor_device_name == "Monitor"
    board._on_close()
    assert ConfigStore(board.store.path).load().window_size == [640, 480]
    board.root.destroy.assert_called_once()
    board._record_diagnostic.assert_not_called()


def test_failure_does_not_disable_a_later_save(board, monkeypatch):
    original = os.replace
    path = board.store.path

    def locked(source, destination):
        if Path(destination) == path:
            raise PermissionError(errno.EACCES, "test file locked", str(destination))
        original(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", locked)
        board._poll_startup()
    board._on_close()
    state = ConfigStore(path).load()
    assert state.window_size == [640, 480]
    assert state.mix_enabled


def test_programming_errors_are_not_treated_as_disk_errors(board, monkeypatch):
    monkeypatch.setattr(board.store, "save", Mock(side_effect=ValueError("bad config")))
    with pytest.raises(ValueError, match="bad config"):
        board._poll_startup()
    board._record_diagnostic.assert_not_called()


@pytest.mark.parametrize("logging_fails", [False, True])
def test_entry_keeps_diagnostic_write_failures_nonfatal(tmp_path, monkeypatch, logging_fails):
    import main as app_main
    from tkinterdnd2 import TkinterDnD

    window = Mock()
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(app_main.tk, "Tk", lambda: window)
    monkeypatch.setattr(TkinterDnD, "require", lambda _: None)
    monkeypatch.setattr(app_main, "relaunch_if_store_python", lambda: None)
    monkeypatch.setattr(app_main, "default_config_path", lambda: tmp_path / "config.json")

    def widget(*args, startup_done, record_diagnostic, **kwargs):
        record_diagnostic("終了時: diagnostic fixture")
        startup_done()

    monkeypatch.setattr(app_main, "StreamSoundboardWidget", widget)
    log = tmp_path / "StreamSoundboard" / "startup.log"
    if logging_fails:
        original_open = Path.open
        unusable_log = Mock()
        unusable_log.write.side_effect = OSError(errno.ENOSPC, "cannot write")
        unusable_log.close.side_effect = OSError(errno.ENOSPC, "cannot flush on close")
        monkeypatch.setattr(Path, "open", lambda p, *a, **k: unusable_log if p == log else original_open(p, *a, **k))
        monkeypatch.setattr(app_main, "faulthandler", Mock())
    app_main.main()

    window.mainloop.assert_called_once()
    if logging_fails:
        assert unusable_log.write.call_args_list == [call("終了時: diagnostic fixture\n"), call("Startup completed.\n")]
        unusable_log.close.assert_called_once()
    else:
        assert log.read_text(encoding="utf-8").splitlines() == ["終了時: diagnostic fixture", "Startup completed."]
