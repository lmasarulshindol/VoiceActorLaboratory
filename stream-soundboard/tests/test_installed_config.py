"""Exercise the installed app's settings boundary through its Python entry point."""

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

import main as app_main


@pytest.fixture
def installed(tmp_path, monkeypatch):
    exe = tmp_path / "Program Files" / "StreamSoundboard" / "StreamSoundboard.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    local = tmp_path / "Per User Local App Data"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    exe.with_name("installed-mode.flag").touch()
    return exe.with_name("config.json"), local / "StreamSoundboard" / "config.json"


@pytest.mark.parametrize("mode", ["source", "portable", "installed"])
def test_configuration_locations(mode, installed, monkeypatch, tmp_path):
    legacy, user_config = installed
    if mode == "portable":
        legacy.with_name("installed-mode.flag").unlink()
    if mode == "source":
        monkeypatch.setattr(sys, "frozen", False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
    expected = {
        "source": tmp_path / ".stream_soundboard" / "config.json",
        "portable": legacy,
        "installed": user_config,
    }[mode]
    assert app_main.default_config_path() == expected
    assert not expected.exists()


@pytest.mark.parametrize("value", [None, "relative-dir", ""])
def test_invalid_localappdata_uses_profile_home(value, installed, monkeypatch, tmp_path):
    import os

    if value is None:
        monkeypatch.delenv("LOCALAPPDATA")
    else:
        monkeypatch.setenv("LOCALAPPDATA", value)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    base = tmp_path / "AppData" / "Local" if os.name == "nt" else tmp_path
    assert app_main.default_config_path() == base / "StreamSoundboard" / "config.json"


@pytest.mark.parametrize("safe", [False, True])
def test_installed_entry_point_migrates_edits_and_reopens(safe, installed, monkeypatch):
    from tkinterdnd2 import TkinterDnD

    legacy, user_config = installed
    old = b'{"listeners":["live"], "volume":0.37}'
    legacy.write_bytes(old)
    monkeypatch.setattr(sys, "argv", [sys.executable] + (["--safe-startup"] if safe else []))
    window = MagicMock()
    widget = MagicMock()
    monkeypatch.setattr(app_main.tk, "Tk", lambda: window)
    monkeypatch.setattr(TkinterDnD, "require", lambda _: None)
    monkeypatch.setattr(app_main, "StreamSoundboardWidget", widget)

    app_main.main()
    store = widget.call_args.args[1]
    assert widget.call_args.kwargs["safe_startup"] is safe
    window.mainloop.assert_called_once()
    assert store.path == user_config and store.state.se_volume == 0.37
    assert user_config.with_suffix(".bak").read_bytes() == old
    store.assign_slot(0, "cue.wav")
    store.save()

    app_main.main()
    assert widget.call_args.args[1].get_slots()[0].audio_path == "cue.wav"
    assert legacy.read_bytes() == old


@pytest.mark.parametrize("old_suffix", [".previous.json", ".bak"])
def test_valid_old_backup_is_copied_without_touching_originals(installed, old_suffix):
    legacy, user_config = installed
    legacy.write_bytes(b"{broken")
    backup = legacy.with_suffix(old_suffix)
    backup.write_bytes(b'{"schema_version":1, "listeners":["recovered"]}')
    if old_suffix == ".bak":
        legacy.with_suffix(".previous.json").write_bytes(b"broken")
    store = app_main.load_config(user_config)
    assert store.state.current_listener == "recovered"
    assert old_suffix in store.notice
    assert user_config.read_bytes() == backup.read_bytes()
    assert legacy.read_bytes() == b"{broken"


@pytest.mark.parametrize("existing", [b'{"schema_version":1,"listeners":["new"]}', b"{bad"])
def test_existing_user_config_even_if_invalid_is_not_replaced(installed, existing):
    legacy, user_config = installed
    legacy.write_bytes(b'{"schema_version":1,"listeners":["old"]}')
    user_config.parent.mkdir(parents=True)
    user_config.write_bytes(existing)
    store = app_main.load_config(user_config)
    assert user_config.read_bytes() == existing
    assert store.state.current_listener != "old"


def test_user_backup_takes_priority_over_install_directory(installed):
    legacy, user_config = installed
    legacy.write_bytes(b'{"schema_version":1,"listeners":["obsolete"]}')
    backup = user_config.with_suffix(".previous.json")
    backup.parent.mkdir(parents=True)
    backup.write_bytes(b'{"schema_version":1,"listeners":["keep this"]}')
    store = app_main.load_config(user_config)
    assert store.state.current_listener == "keep this"
    assert user_config.read_bytes() == backup.read_bytes()


def test_concurrent_save_cannot_be_overwritten(installed, monkeypatch):
    from stream_soundboard import config_location

    legacy, user_config = installed
    legacy.write_bytes(b'{"schema_version":1,"listeners":["old"]}')
    competing = b'{"schema_version":1,"listeners":["concurrent"]}'
    original_write = config_location.atomic_bytes

    def racing_write(path, content, *, overwrite):
        path.parent.mkdir(parents=True)
        path.write_bytes(competing)
        original_write(path, content, overwrite=overwrite)

    monkeypatch.setattr(config_location, "atomic_bytes", racing_write)
    store = app_main.load_config(user_config)
    assert store.state.current_listener == "concurrent"
    assert user_config.read_bytes() == competing
    assert list(user_config.parent.glob("*.tmp")) == []


def test_bad_user_directory_keeps_legacy_and_starts_read_only(installed):
    legacy, user_config = installed
    old = b'{"schema_version":1,"listeners":["old"]}'
    legacy.write_bytes(old)
    user_config.parent.parent.mkdir(parents=True)
    user_config.parent.write_bytes(b"not a directory")
    store = app_main.load_config(user_config)
    assert store.read_only and "保存を停止" in store.notice
    store.save()
    assert user_config.parent.read_bytes() == b"not a directory"
    assert legacy.read_bytes() == old


def test_installed_external_control_uses_user_directory_without_migration(installed, monkeypatch):
    from stream_soundboard import control_api

    legacy, user_config = installed
    legacy.write_bytes(b'{"schema_version":1}')
    send_action = MagicMock()
    monkeypatch.setattr(control_api, "send_action", send_action)
    monkeypatch.setattr(sys, "argv", [sys.executable, "--control", "next"])
    app_main.main()
    send_action.assert_called_once_with(user_config.with_name("control.json"), "next")
    assert not user_config.parent.exists()


@pytest.mark.parametrize("old", [None, b"{broken"])
def test_fresh_user_config_can_be_saved_without_mutating_installation(installed, old):
    legacy, user_config = installed
    if old is not None:
        legacy.write_bytes(old)
    store = app_main.load_config(user_config)
    assert bool(store.notice) == (old is not None)
    assert not store.read_only
    store.assign_slot(0, "first-cue.wav")
    store.save()
    assert app_main.load_config(user_config).get_slots()[0].audio_path == "first-cue.wav"
    if old is None:
        assert not legacy.exists()
    else:
        assert legacy.read_bytes() == old


def test_failed_copy_stops_saving_and_keeps_legacy(installed, monkeypatch):
    from stream_soundboard import config_location

    legacy, user_config = installed
    old = b'{"schema_version":1,"listeners":["old"]}'
    legacy.write_bytes(old)

    def locked(*args, **kwargs):
        raise PermissionError("target cannot be written")

    monkeypatch.setattr(config_location, "atomic_bytes", locked)
    store = app_main.load_config(user_config)
    assert store.read_only and "保存を停止" in store.notice
    store.save()
    assert not user_config.exists()
    assert legacy.read_bytes() == old
