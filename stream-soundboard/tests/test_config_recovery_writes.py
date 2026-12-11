"""A locked save location must not stop the board before its window opens."""

import json

import pytest

from stream_soundboard.config_store import ConfigStore


@pytest.mark.parametrize("fallback", [None, ".previous.json", ".bak"])
def test_failed_quarantine_keeps_original_and_loads_available_profile(tmp_path, fallback):
    path = tmp_path / "config.json"
    original = b"{broken"
    path.write_bytes(original)
    # A directory at the quarantine destination fails on Windows and POSIX,
    # including when this test runs with elevated filesystem privileges.
    path.with_suffix(".corrupt").mkdir()
    if fallback:
        path.with_suffix(fallback).write_text(
            json.dumps({"schema_version": 1, "listeners": ["Live"]}), encoding="utf-8"
        )

    store = ConfigStore(path)
    state = store.load()

    assert state.current_listener == ("Live" if fallback else "デフォルト")
    assert store.read_only and "保存を停止" in store.notice
    if fallback:
        assert path.with_suffix(fallback).name in store.notice
    store.assign_slot(0, "cue.wav")
    store.save()
    assert path.read_bytes() == original


def test_old_profile_opens_read_only_if_its_backup_cannot_be_created(tmp_path):
    path = tmp_path / "config.json"
    original = b'{"listeners":["Live"], "volume":0.4}'
    path.write_bytes(original)
    path.with_suffix(".bak").mkdir()

    store = ConfigStore(path)
    state = store.load()

    assert state.current_listener == "Live" and state.se_volume == 0.4
    assert store.read_only and "バックアップ" in store.notice
    store.save()
    assert path.read_bytes() == original


def test_failed_migration_write_preserves_backup_and_loaded_profile(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    original = b'{"listeners":["Live"]}'
    path.write_bytes(original)

    def locked(*args):
        raise PermissionError("locked")

    monkeypatch.setattr("stream_soundboard.config_store.write_json", locked)
    store = ConfigStore(path)
    state = store.load()

    assert state.current_listener == "Live"
    assert store.read_only and "保存を停止" in store.notice
    store.save()
    assert path.read_bytes() == path.with_suffix(".bak").read_bytes() == original


def test_safe_startup_keeps_save_warning_visible(widget):
    store = widget.store
    store.read_only = True
    store.notice = "旧設定を更新できません。保存を停止しました"
    widget._safe_startup = True
    widget._deferred_startup()
    assert "セーフ起動" in widget._status_var.get()
    assert store.notice in widget._status_var.get()
