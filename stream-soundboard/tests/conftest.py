"""Shared Tk root and isolated GUI transport fixtures."""

from __future__ import annotations

import os
import sys
import tkinter as tk
from concurrent.futures import Future
from pathlib import Path
from tkinter import font
from unittest.mock import MagicMock, patch

import pytest

from stream_soundboard.audio_devices import DeviceInfo
from stream_soundboard.audio_player import AudioPlayer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.widget_gui import StreamSoundboardWidget


def _fake_devices():
    mic = DeviceInfo(0, "Test Mic", 1, 0, 48000.0)
    out = DeviceInfo(1, "CABLE Input", 0, 2, 48000.0)
    return [mic], [out], mic, out


@pytest.fixture(scope="session")
def tk_session():
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("Tkの画面テストにはDISPLAYが必要です")
    interpreter = tk.Tk()
    interpreter.withdraw()
    yield interpreter
    interpreter.destroy()


@pytest.fixture
def tk_root(tk_session):
    # Like the application, use one Tcl interpreter. Isolate windows and fonts per case.
    default_font = font.nametofont("TkDefaultFont", root=tk_session)
    original_size = default_font.cget("size")
    window = tk.Toplevel(tk_session)
    window.withdraw()
    yield window
    if window.winfo_exists():
        window.destroy()
    default_font.configure(size=original_size)


@pytest.fixture
def widget(tk_root, tmp_path: Path):
    store = ConfigStore(tmp_path / "config.json")
    store.load()
    store.state.mix_enabled = False
    player = MagicMock(spec=AudioPlayer)
    player.is_playing.return_value = False
    player.channels = 1
    player.sample_rate = 48000

    def accept_preview(*args, **kwargs):
        if kwargs.get("on_started"):
            kwargs["on_started"]()

    player.play.side_effect = accept_preview
    # Isolate GUI transport tests from codec timing; integration tests use a real cache.
    cache = MagicMock()
    cache.key.side_effect = lambda path, sr, channels: (path, sr, channels)
    cache.state.return_value = "準備済"
    prepared = Future()
    prepared.set_result(None)
    cache.request.return_value = prepared
    mixer = MagicMock()
    mixer.is_running.return_value = False
    inputs, outputs, default_in, default_out = _fake_devices()
    with (
        patch("stream_soundboard.widget_gui.list_input_devices", return_value=inputs),
        patch("stream_soundboard.widget_gui.list_output_devices", return_value=outputs),
        patch(
            "stream_soundboard.widget_gui.get_default_input_device",
            return_value=default_in,
        ),
        patch(
            "stream_soundboard.widget_gui.get_default_output_device",
            return_value=default_out,
        ),
        patch("stream_soundboard.widget_gui.find_device_by_name", return_value=default_out),
    ):
        w = StreamSoundboardWidget(tk_root, store, player=player, mixer=mixer, cache=cache)
        # after_idle(_deferred_startup) をパッチ有効中に消化する
        tk_root.update_idletasks()
        tk_root.update()
    yield w
    w._on_close()
