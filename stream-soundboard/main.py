"""配信向けサウンドボード（マイク + BGM/SE ミックス）の起動エントリ。"""

from __future__ import annotations

import argparse
import sys
import tkinter as tk
from pathlib import Path

from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.audio_player import AudioPlayer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.widget_gui import StreamSoundboardWidget


def default_config_path() -> Path:
    """ユーザーホーム配下に設定を保存。"""
    return Path.home() / ".stream_soundboard" / "config.json"


def main() -> None:
    config_path = default_config_path()
    parser = argparse.ArgumentParser(description="Stream Soundboard")
    parser.add_argument("--control", metavar="ACTION", help="起動中のボードに操作を送る")
    args = parser.parse_args()
    if args.control:
        from stream_soundboard.control_api import send_action
        try:
            send_action(config_path.with_name("control.json"), args.control)
        except (ValueError, KeyError, OSError) as exc:
            if sys.stderr is None:
                from tkinter import messagebox
                messagebox.showerror("外部操作", f"外部操作を有効にしてください。{exc}")
            else:
                parser.exit(1, f"外部操作を受理できません: {exc}\n")
        return
    store = ConfigStore(config_path)
    store.load()

    mixer = AudioMixer()
    mixer.set_mic_volume(store.state.mic_volume)
    mixer.set_bgm_volume(store.state.bgm_volume)
    mixer.set_se_volume(store.state.se_volume)

    player = AudioPlayer(
        mixer=mixer,
        volume=store.state.se_volume,
    )
    mixer.set_bgm_volume(store.state.bgm_volume)
    mixer.set_se_volume(store.state.se_volume)

    root = tk.Tk()
    try:
        from tkinterdnd2 import TkinterDnD
        TkinterDnD.require(root)
    except (ImportError, RuntimeError, tk.TclError):
        store.notice = (store.notice + "　ファイルドロップを利用できません。右クリックで割り当ててください").strip()
    StreamSoundboardWidget(root, store, player=player, mixer=mixer)
    root.mainloop()


if __name__ == "__main__":
    main()
