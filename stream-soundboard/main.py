"""配信向けサウンドボード（マイク + BGM/SE ミックス）の起動エントリ。"""

from __future__ import annotations

import argparse
import faulthandler
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path

from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.audio_player import AudioPlayer
from stream_soundboard.config_location import config_location, copy_legacy_config, user_data_dir
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.widget_gui import StreamSoundboardWidget


def default_config_path() -> Path:
    """インストール版・ポータブル版・ソース版で保存先を分ける。"""
    executable = Path(sys.executable) if getattr(sys, "frozen", False) else None
    return config_location(executable)


def load_config(config_path: Path) -> ConfigStore:
    store = ConfigStore(config_path)
    adoption_notice = ""
    if getattr(sys, "frozen", False):
        legacy = Path(sys.executable).resolve().with_name("config.json")
        if config_path != legacy:
            try:
                adoption_notice = copy_legacy_config(legacy, config_path)
            except OSError as exc:
                store.read_only = True
                store.notice = f"旧設定を引き継げません。保存を停止しました: {exc}"
                return store
    store.load()
    if not store.notice:
        store.notice = adoption_notice
    return store


def is_store_python(executable: str) -> bool:
    """Store 版 Python はマイクの同意が Deny で、入力ストリームを開けない。"""
    return "WindowsApps" in executable and "PythonSoftwareFoundation" in executable


def local_python310() -> Path | None:
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python310"
    for name in ("pythonw.exe", "python.exe"):
        path = root / name
        if path.is_file():
            return path
    return None


def relaunch_if_store_python() -> None:
    """py -3 が Store 版でも、マイクを使える Python 3.10 で同じ引数のまま開き直す。"""
    if getattr(sys, "frozen", False):
        return
    if not is_store_python(str(Path(sys.executable).resolve())):
        return
    target = local_python310()
    if target is None:
        from tkinter import messagebox

        messagebox.showerror(
            "マイクを開けません",
            "Microsoft Store 版の Python はマイクが許可されていません。\n"
            "Python 3.10 が見つからないため、切り替えできませんでした。",
        )
        return
    subprocess.Popen(
        [str(target), str(Path(__file__).resolve()), *sys.argv[1:]],
        cwd=os.getcwd(),
        close_fds=True,
    )
    raise SystemExit(0)


def main() -> None:
    relaunch_if_store_python()
    config_path = default_config_path()
    parser = argparse.ArgumentParser(description="Stream Soundboard")
    parser.add_argument("--control", metavar="ACTION", help="起動中のボードに操作を送る")
    parser.add_argument("--safe-startup", action="store_true", help="音声機器を初期化せず起動する")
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
    store = load_config(config_path)

    mixer = AudioMixer()
    mixer.set_mic_volume(store.state.mic_volume)
    mixer.set_mic_gain_db(store.current_mic_gain_db())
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
    # A writable diagnostic location even when installed in Program Files.
    diagnostic = None
    try:
        folder = user_data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        diagnostic = (folder / "startup.log").open("w", encoding="utf-8")
        faulthandler.enable(diagnostic)
        faulthandler.dump_traceback_later(10, repeat=True, file=diagnostic)
    except (OSError, RuntimeError):
        if diagnostic is not None:
            diagnostic.close()
            diagnostic = None

    def record_diagnostic(message):
        if diagnostic is not None:
            try:
                diagnostic.write(message + "\n")
                diagnostic.flush()
            except OSError:
                # The settings and diagnostic may share the same unavailable disk.
                pass

    def ready():
        faulthandler.cancel_dump_traceback_later()
        record_diagnostic("Startup completed.")

    try:
        StreamSoundboardWidget(root, store, player=player, mixer=mixer,
                               background_startup=True, safe_startup=args.safe_startup,
                               startup_done=ready, record_diagnostic=record_diagnostic)
        root.mainloop()
    finally:
        faulthandler.cancel_dump_traceback_later()
        if diagnostic:
            faulthandler.disable()
            try:
                diagnostic.close()
            except OSError:
                pass


if __name__ == "__main__":
    main()
