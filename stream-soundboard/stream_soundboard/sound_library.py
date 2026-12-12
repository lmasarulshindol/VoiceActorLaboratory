"""Search, slot metadata, Explorer drops and asynchronous readiness for the current profile."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path, PureWindowsPath
from tkinter import simpledialog, ttk

from .audio_player import AudioPlayer


def matches(slot, query, category, favorites):
    words = " ".join(
        (
            slot.label,
            slot.description,
            slot.end_description,
            PureWindowsPath(slot.audio_path).name,
            slot.category,
        )
    ).casefold()
    return (
        (not favorites or slot.favorite)
        and (not category or slot.category == category)
        and all(term in words for term in query.casefold().split())
    )


def drop_assignments(slots, files, start):
    paths = [Path(p) for p in files]
    if not paths or any(
        not p.is_file() or p.suffix.lower() not in AudioPlayer.SUPPORTED_SUFFIXES for p in paths
    ):
        raise ValueError("対応する音声ファイルだけを選択してください")
    available = [i for i in range(start, len(slots)) if not slots[i].is_assigned()]
    if len(available) < len(paths):
        raise ValueError("空き枠が不足しています。登録開始枠を変更してください")
    return list(zip(available, paths))


class SoundLibrary:
    def __init__(self, board, parent, cache):
        self.board = board
        self.cache = cache
        self.jobs = {}
        self.serial = 0
        self.loading = {}
        self.visible = None
        self.query = tk.StringVar()
        self.category = tk.StringVar()
        self.favorites = tk.BooleanVar()
        row = self.frame = ttk.Frame(parent)
        row.pack(fill="x")
        search_group = ttk.Frame(row)
        ttk.Label(search_group, text="検索").pack(side="left")
        self.search = ttk.Entry(search_group, textvariable=self.query, width=12)
        self.search.pack(side="left", fill="x", expand=True, padx=3)
        filter_group = ttk.Frame(row)
        ttk.Label(filter_group, text="カテゴリ").pack(side="left")
        self.categories = ttk.Combobox(filter_group, width=9, state="readonly", textvariable=self.category)
        self.categories.pack(side="left")
        ttk.Checkbutton(filter_group, text="お気に入り", variable=self.favorites, command=self.filter).pack(
            side="left"
        )
        ttk.Button(filter_group, text="事前読込", command=self.preload).pack(side="right")
        row.columnconfigure(0, weight=1)
        search_group.grid(row=0, column=0, sticky="ew")
        filter_group.grid(row=0, column=1, sticky="ew")

        def reflow(event):
            narrow = event.width < search_group.winfo_reqwidth() + filter_group.winfo_reqwidth()
            target_row, target_column = (1, 0) if narrow else (0, 1)
            info = filter_group.grid_info()
            if (int(info["row"]), int(info["column"])) != (target_row, target_column):
                filter_group.grid(row=target_row, column=target_column, sticky="ew")

        row.bind("<Configure>", reflow, add="+")
        self.query.trace_add("write", lambda *_: self.filter())
        self.category.trace_add("write", lambda *_: self.filter())
        m = board._context_menu
        m.insert_command(1, label="カテゴリ・キー割当…", command=self.edit_tags)
        m.insert_command(2, label="お気に入りを切替", command=self.favorite)

    def filter(self):
        b = self.board
        slots = b.store.get_slots()
        self.categories["values"] = ["", *sorted({s.category for s in slots if s.category})]
        rows = [btn.master for btn in b._slot_buttons]
        # Preserve source indices even when the list is filtered.
        selected = [
            i
            for i, slot in enumerate(slots)
            if matches(slot, self.query.get(), self.category.get(), self.favorites.get())
        ]
        if len(selected) < len(rows):
            b._section_frame.configure(text=f"音声  検索結果 {len(selected)} / {len(rows)}枠")
        else:
            b._section_frame.configure(
                text=f"音声  {sum(s.is_assigned() for s in slots)}/{len(slots)}"
            )
        if hasattr(b, "live_list"):
            b.live_list.refresh(selected)
        if selected != self.visible:
            self.visible = selected
            for row in rows:
                row.pack_forget()
            for i in selected:
                rows[i].pack(fill="x", pady=2)
            b._slot_canvas.yview_moveto(0)

    def _changed(self):
        self.board._refresh_buttons()
        self.board._save_ui_settings("音源の分類・キー・お気に入り編集時")

    def edit_tags(self):
        b = self.board
        if b.performance.mode != "準備":
            return
        slot = b.store.get_slots()[b._context_index]
        category = simpledialog.askstring(
            "カテゴリ", "カテゴリ名", initialvalue=slot.category, parent=b.root
        )
        if category is None:
            return
        key = simpledialog.askstring(
            "音源キー",
            "アプリ内の英字1文字（M以外）または数字。空欄で解除",
            initialvalue=slot.shortcut,
            parent=b.root,
        )
        if key is None:
            return
        key = key.strip().lower()
        if key and (
            len(key) != 1
            or not key.isascii()
            or not key.isalnum()
            or key == "m"
            or any(s is not slot and s.shortcut == key for s in b.store.get_slots())
        ):
            b._set_status("キーが重複、予約済み、または対象外です")
            return
        slot.category, slot.shortcut = category.strip(), key
        self._changed()

    def favorite(self):
        b = self.board
        if b.performance.mode == "準備":
            slot = b.store.get_slots()[b._context_index]
            slot.favorite = not slot.favorite
            self._changed()

    def bind_drop(self):
        target = self.board._section_frame
        if not target.tk.call("info", "commands", "::tkdnd::drop_target"):
            return
        target.drop_target_register("DND_Files")
        target.dnd_bind("<<Drop>>", self.drop)

    def drop(self, event):
        b = self.board
        if b.performance.mode != "準備":
            return "refuse_drop"
        start = b._slot_at_pointer(event.x_root, event.y_root) or 0
        try:
            items = drop_assignments(b.store.get_slots(), b.root.tk.splitlist(event.data), start)
        except ValueError as exc:
            b._set_status(str(exc))
            return "refuse_drop"
        for index, path in items:
            b.store.assign_slot(index, str(path))
        b._finish_slot_media_edit(f"{len(items)}音源を登録")
        return "copy"

    def key(self, path):
        b = self.board
        target = b.store.state.loudness_target
        if target is not None:
            return self.cache.key(path, b.player.sample_rate, b.player.channels, target)
        return self.cache.key(path, b.player.sample_rate, b.player.channels)

    def preload(self):
        for slot in self.board.store.get_slots():
            if slot.is_assigned():
                try:
                    key = self.key(slot.audio_path)
                    self.loading[key] = self.cache.request(key)
                except OSError as exc:
                    self.board._set_status(str(exc))
        self.poll()

    def preflight(self):
        count = 0
        for i, slot in enumerate(self.board.store.get_slots()):
            if not slot.is_assigned():
                continue
            try:
                state = self.cache.state(self.key(slot.audio_path))
            except OSError as exc:
                return str(exc)
            if state not in ("準備済", "確認済・再読込"):
                return f"{slot.display_label(i)}: {state}。事前読込または再割当してください"
            count += state == "準備済"
        self.board.performance.preflight_detail = f"メモリ準備済 {count}件"
        return ""

    def request(self, kind, path, on_ready, on_error, *, ticket=None, layered=False):
        try:
            key = self.key(path)
            future = self.cache.request(key)
        except (OSError, ValueError) as exc:
            on_error(str(exc))
            return
        if not layered:
            self.cancel_kind(kind)
        self.serial += 1

        def accept(samples):
            try:
                if self.key(path) != key:
                    on_error("読込中に音源が変更されました")
                    return
            except OSError as exc:
                on_error(str(exc))
                return
            on_ready(samples)

        self.jobs[(kind, self.serial)] = (future, accept, on_error, ticket)
        if not future.done():
            self.board._set_status(f"準備中: {Path(path).name}")
        self.poll()

    def cancel_kind(self, kind):
        for key, job in list(self.jobs.items()):
            if key[0] == kind:
                del self.jobs[key]
                self.board.performance.runner.finish(job[3], False)

    def cancel_ticket(self, ticket):
        for key, job in list(self.jobs.items()):
            if job[3] == ticket:
                del self.jobs[key]

    def poll(self):
        changed = False
        for key, future in list(self.loading.items()):
            if future.done():
                del self.loading[key]
                changed = True
        for kind, (future, ready, error, ticket) in list(self.jobs.items()):
            if kind in self.jobs and future.done():
                del self.jobs[kind]
                try:
                    samples = future.result()
                except Exception as exc:
                    error(str(exc))
                else:
                    ready(samples)
        if changed:
            self.board._refresh_buttons()

    def close(self):
        self.jobs.clear()
        self.loading.clear()
        self.cache.close()
