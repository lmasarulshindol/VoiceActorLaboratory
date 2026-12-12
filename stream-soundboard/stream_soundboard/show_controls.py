"""Cue sheet, profile and active sound controls for a show."""

from __future__ import annotations

import tkinter as tk
from tkinter import simpledialog, ttk

from .cues import Cue


class ShowControls:
    def __init__(self, board):
        self.board = board
        self.active = {}  # playback ID -> slot object, independent of row order
        self.sheet_window = None
        self.tree = None
        self.selection = tk.StringVar()
        row = self.frame = ttk.Frame(board.performance.frame)
        row.pack(fill="x")
        self.now = tk.StringVar(value="BGM 停止　SE 停止")
        ttk.Label(row, textvariable=self.now).pack(side="left", fill="x", expand=True)
        self.sounds = ttk.Combobox(row, textvariable=self.selection, width=15, state="readonly")
        self.sounds.pack(side="left")
        ttk.Button(row, text="個別停止", command=self.stop_one).pack(side="left")
        self.gain = tk.StringVar(value="100")
        self.gain_spin = ttk.Spinbox(
            row,
            from_=0,
            to=100,
            increment=5,
            width=4,
            textvariable=self.gain,
            command=self.volume_one,
        )
        self.gain_spin.pack(side="left", padx=(3, 0))
        self.gain_spin.bind("<Return>", lambda _: self.volume_one())
        ttk.Label(row, text="%").pack(side="left")
        self.gains = {}
        self.sounds.bind("<<ComboboxSelected>>", lambda _: self.show_gain())
        p = board.performance
        for title, fn in (("戻る", p.previous), ("スキップ", p.skip), ("再実行", p.replay)):
            ttk.Button(p.cue_row, text=title, width=7, command=fn).pack(side="right")
        menu = tk.Menu(board._menubar, tearoff=0)
        menu.add_command(label="キューシート…", command=self.open_sheet)
        menu.add_command(label="プロファイルの用途…", command=self.profile_type)
        menu.add_command(label="フェード秒数…", command=self.fade_time)
        for label, key in (("BGMクロスフェード", "crossfade"), ("複数SEを重ねる", "multi_se")):
            var = tk.BooleanVar(value=getattr(board.store.state, key))
            setattr(self, key, var)
            menu.add_checkbutton(
                label=label, variable=var, command=lambda k=key, v=var: self.toggle(k, v)
            )
        board._menubar.add_cascade(label="公演", menu=menu)
        board._context_menu.insert_command(0, label="キューシートに追加", command=self.append_cue)

    def toggle(self, key, var):
        b = self.board
        state = b.store.state
        if b.performance.mode != "準備":
            var.set(getattr(state, key))
            return
        b._stop_playback()
        setattr(state, key, bool(var.get()))
        var.set(getattr(state, key))
        b._save_ui_settings("公演設定切替時")

    def fade_time(self):
        b = self.board
        if b.performance.mode != "準備":
            return
        seconds = simpledialog.askfloat(
            "フェード",
            "秒数（0〜15）",
            minvalue=0,
            maxvalue=15,
            initialvalue=b.store.state.fade_seconds,
            parent=b.root,
        )
        if seconds is not None:
            b.store.state.fade_seconds = seconds
            b._save_ui_settings("フェード設定変更時")

    def profile_type(self):
        b = self.board
        if b.performance.mode != "準備":
            return
        name = b.store.state.current_listener
        purpose = simpledialog.askstring(
            "プロファイルの用途",
            "作品・企画・配信などの分類",
            initialvalue=b.store.state.profile_types.get(name, "リスナー"),
            parent=b.root,
        )
        if purpose and purpose.strip():
            b.store.state.profile_types[name] = purpose.strip()
            b.performance.refresh()
            b._save_ui_settings("プロファイル用途変更時")

    def append_cue(self):
        b = self.board
        if b.performance.mode == "準備" and b._context_index is not None:
            slot = b.store.get_slots()[b._context_index]
            if slot.is_assigned():
                b.store.cues().append(Cue(slot.slot_id))
                self.changed(f"キュー {len(b.store.cues())} に追加")

    def changed(self, status="キューシートを更新しました"):
        b = self.board
        runner = b.performance.runner
        if runner.pending and runner.order != tuple(cue.cue_id for cue in b.store.sequence()):
            b.cancel_cue_request()
        b.performance.refresh()
        if hasattr(b, "live_list"):
            b.live_list.refresh_cues()
        self.render()
        b._save_ui_settings("キューシート編集時", status)

    def open_sheet(self):
        if self.sheet_window and self.sheet_window.winfo_exists():
            self.sheet_window.lift()
            self.render()
            return
        b = self.board
        win = self.sheet_window = tk.Toplevel(b.root)
        win.title("キューシート")
        self.tree = ttk.Treeview(
            win, columns=("scene", "sound", "line", "state", "number"),
            displaycolumns=("number", "scene", "sound", "line", "state"),
            show="headings", selectmode="browse",
        )
        for key, title, width in (
            ("scene", "シーン", 110),
            ("sound", "音源", 160),
            ("line", "台本の合図", 220),
            ("state", "進行", 85),
            ("number", "順", 40),
        ):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key != "number")
        self.tree.pack(fill="both", expand=True)
        row = ttk.Frame(win)
        row.pack(fill="x")
        for title, fn in (
            ("上へ", lambda: self.move(-1)),
            ("下へ", lambda: self.move(1)),
            ("削除", lambda: self.move(0)),
        ):
            ttk.Button(row, text=title, command=fn).pack(side="left")
        ttk.Button(row, text="シーン・台本の合図", command=self.edit_script).pack(side="left")
        self.cue_start = ttk.Button(row, text="このキューから（再生しない）", command=self.choose_cue)
        self.cue_start.pack(side="right")
        self.sheet_toolbar = row
        self.render()

    def choose_cue(self):
        selected = self.tree.selection() if self.tree is not None else ()
        return self.board.performance.choose_rehearsal_cue(selected[0] if selected else None)

    def edit_script(self):
        b = self.board
        if b.performance.mode != "準備" or not self.tree.selection():
            return
        selected = self.tree.selection()[0]
        cues = b.store.sequence()
        cue = next((c for c in cues if c.cue_id == selected), None)
        if cue is None:
            return
        scene = simpledialog.askstring(
            "シーン", "シーン名", initialvalue=cue.scene, parent=self.sheet_window
        )
        if scene is None:
            return
        line = simpledialog.askstring(
            "台本の合図",
            "実行する台詞・ト書き・ページ番号",
            initialvalue=cue.line,
            parent=self.sheet_window,
        )
        if line is not None:
            if not b.store.cues():
                b.store.cues().extend(cues)
            cue.scene, cue.line = scene.strip(), line.strip()
            self.changed()

    def move(self, delta):
        b = self.board
        ids = self.tree.selection()
        if b.performance.mode != "準備" or not ids:
            return
        current = b.store.sequence()
        index = next((i for i, cue in enumerate(current) if cue.cue_id == ids[0]), None)
        if index is None or (delta and not 0 <= index + delta < len(current)):
            return
        sheet = b.store.cues()
        if not sheet:
            sheet.extend(current)
        cue = sheet.pop(index)
        if delta:
            sheet.insert(index + delta, cue)
        self.changed()

    def render(self):
        if not self.tree or not self.tree.winfo_exists():
            return
        b = self.board
        if hasattr(self, "cue_start"):
            self.cue_start.configure(state="normal" if b.performance.mode == "リハーサル" else "disabled")
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        slots = {s.slot_id: s.display_label(i) for i, s in enumerate(b.store.get_slots())}
        runner = b.performance.runner
        for position, cue in enumerate(b.store.sequence(), start=1):
            state = runner.states.get(cue.cue_id, "待機")
            if cue.cue_id == runner.current:
                state = f"次・{state}"
            if any(s.slot_id == cue.slot_id for s in self.active.values()):
                state += " / 音源再生中"
            self.tree.insert(
                "",
                "end",
                iid=cue.cue_id,
                values=(cue.scene, slots.get(cue.slot_id, "枠なし"), cue.line, state, f"{position:02}"),
            )
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])

    def tick(self):
        b = self.board
        for pid, slot in list(self.active.items()):
            if not b.mixer.is_play_active(pid):
                del self.active[pid]
                self.gains.pop(pid, None)
                if slot.kind in b._playing_slots and not b._fading[slot.kind]:
                    remaining = [other for other in self.active.values() if other.kind == slot.kind]
                    if remaining:
                        b._playing_slots[slot.kind] = b._index_of_slot(remaining[-1])
                    else:
                        b._playing_slots.pop(slot.kind, None)
                b._refresh_buttons()
        effects = [f"{pid} {s.label or 'SE'}" for pid, s in self.active.items() if s.kind == "se"]
        if tuple(self.sounds["values"]) != tuple(effects):
            self.sounds["values"] = effects
            if self.selection.get() not in effects:
                self.selection.set(effects[-1] if effects else "")
                self.show_gain()
        slots = b.store.get_slots()
        bgm = b._playing_slots.get("bgm")
        self.now.set(
            f"BGM {slots[bgm].display_label(bgm) if bgm is not None else '停止'}　SE {len(effects)}音"
        )

    def stop_one(self):
        selected = self.selection.get().partition(" ")[0]
        if selected.isdigit():
            self.board.mixer.stop_play(int(selected))
            self.tick()

    def show_gain(self):
        selected = self.selection.get().partition(" ")[0]
        if selected.isdigit() and int(selected) in self.active:
            pid = int(selected)
            default = self.active[pid].volume if self.board.store.state.multi_se else 1.0
            self.gain.set(str(round(100 * self.gains.get(pid, default))))

    def volume_one(self):
        selected = self.selection.get().partition(" ")[0]
        try:
            gain = int(self.gain.get()) / 100
        except ValueError:
            self.show_gain()
            return
        if selected.isdigit() and 0 <= gain <= 1:
            pid = int(selected)
            self.board.mixer.set_play_gain(pid, gain)
            self.gains[pid] = gain
        else:
            self.show_gain()
