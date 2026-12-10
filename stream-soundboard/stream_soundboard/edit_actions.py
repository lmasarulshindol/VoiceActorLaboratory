"""Editing and local-controller actions exposed through the application menus."""

import tkinter as tk
from tkinter import filedialog

from .control_api import ControlServer
from .profile_io import export_profile, import_profile


class EditActions:
    def __init__(self, board):
        self.board = board
        self.controller = None
        self.enabled = tk.BooleanVar(value=False)
        menu = tk.Menu(board._menubar, tearoff=0)
        menu.add_command(label="元に戻す", accelerator="Ctrl+Z", command=lambda: self.restore(-1))
        menu.add_command(label="やり直す", accelerator="Ctrl+Y", command=lambda: self.restore(1))
        menu.add_command(label="編集履歴…", command=self.history)
        menu.add_separator()
        menu.add_command(label="プロファイルを書き出す…", command=self.export)
        menu.add_command(label="プロファイルを読み込む…", command=self.load)
        menu.add_checkbutton(
            label="外部コントローラーを有効にする", variable=self.enabled, command=self.toggle
        )
        board._menubar.add_cascade(label="編集・共有", menu=menu)

    def restore(self, delta):
        b = self.board
        if b.performance.mode != "準備":
            return
        # history.move records pending note and spinbox edits from memory.
        # Do not require a successful disk write before undo or redo.
        history = b.store.history
        if not history.move(b.store.state, delta):
            b._set_status("戻せる編集がありません" if delta < 0 else "やり直せる編集がありません")
            return
        b._cancel_scheduled_saves()
        b._stop_playback()
        b._armed_slot.clear()
        b.performance.runner.reset()
        b.wave.select(None, None)
        b.root.focus_set()
        b._refresh_listener_combo()
        b._refresh_buttons()
        b._refresh_preset_buttons()
        b._save_ui_settings(
            "Undo/Redo時", ("元に戻しました" if delta < 0 else "やり直しました")
            + f"　{history.items[history.index][0]}"
        )

    def history(self):
        b = self.board
        b.store.history.record(b.store.state)
        history = b.store.history
        text = "\n".join(
            ("▶ " if i == history.index else "　 ") + row[0] for i, row in enumerate(history.items)
        )
        b._show_help_window("編集履歴", text)

    def export(self):
        b = self.board
        if b.performance.mode != "準備":
            return
        path = filedialog.asksaveasfilename(
            parent=b.root,
            title="プロファイルを書き出す",
            defaultextension=".json",
            filetypes=[("プロファイル", "*.json")],
        )
        if path:
            try:
                export_profile(b.store, path)
                b._set_status("プロファイルを書き出しました。音源も一緒に共有してください")
            except (OSError, ValueError) as exc:
                b._set_status(f"書き出し失敗: {exc}")

    def load(self):
        b = self.board
        if b.performance.mode != "準備":
            return
        path = filedialog.askopenfilename(
            parent=b.root, title="プロファイルを読み込む", filetypes=[("プロファイル", "*.json")]
        )
        if path:
            try:
                name, missing = import_profile(b.store, path)
            except (OSError, ValueError) as exc:
                b._set_status(f"読込失敗: {exc}")
                return
            b._stop_playback()
            b._armed_slot.clear()
            b.performance.runner.reset()
            b._refresh_listener_combo()
            b._refresh_buttons()
            b.library.preload()
            b._save_ui_settings("プロファイル読込時", f"{name} を読み込みました。不足音源 {len(missing)}件")
            if missing:
                b._show_help_window("不足音源を右クリックで再割当", "\n".join(missing))

    def toggle(self):
        b = self.board
        if self.controller:
            self.close()
            b._set_status("外部操作を終了しました")
        elif self.enabled.get() and b.performance.mode == "準備":
            try:
                self.controller = ControlServer(b.store.path.with_name("control.json"))
                b._set_status("外部操作を受付中。終了またはチェック解除で無効になります")
            except OSError as exc:
                b._set_status(f"外部操作の開始失敗: {exc}")
        self.enabled.set(self.controller is not None)

    def close(self):
        if self.controller:
            self.controller.close()
            self.controller = None
