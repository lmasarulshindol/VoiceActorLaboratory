"""Read-only, one-click performance list. Tree item IDs retain the source row index."""

import tkinter as tk
from tkinter import ttk


class LiveSlots:
    def __init__(self, board, parent):
        self.board = board
        self.frame = ttk.Frame(parent)
        self.view = tk.StringVar(master=self.frame, value=board.store.state.live_view)
        self.indices = []
        self.page = 0
        self.page_size = 8
        self.list_frame = ttk.Frame(self.frame)
        self.list_frame.pack(fill="both", expand=True)
        self.list = ttk.Treeview(
            self.list_frame,
            show="headings",
            selectmode="browse",
            columns=("slot", "sound", "cue", "status"),
        )
        for key, title, width, stretch in (
            ("slot", "枠", 42, False),
            ("sound", "音源", 160, True),
            ("cue", "開始・終了", 190, True),
            ("status", "状態", 110, False),
        ):
            self.list.heading(key, text=title)
            self.list.column(key, width=width, minwidth=32, stretch=stretch)
        scroll = ttk.Scrollbar(self.list_frame, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.list.bind("<ButtonRelease-1>", self.click)
        self.list.bind("<Return>", self.enter)
        self.pad_frame = ttk.Frame(self.frame)
        self.pad_buttons = []
        for n in range(self.page_size):
            button = ttk.Button(self.pad_frame, command=lambda n=n: self.play_pad(n))
            button.grid(row=n // 2, column=n % 2, sticky="nsew", padx=3, pady=3)
            self.pad_buttons.append(button)
        for c in range(2):
            self.pad_frame.columnconfigure(c, weight=1, uniform="pad")
        for row in range(4):
            self.pad_frame.rowconfigure(row, weight=1)
        nav = ttk.Frame(self.pad_frame)
        nav.grid(row=4, column=0, columnspan=2, sticky="ew")
        self.prev_page = ttk.Button(nav, text="前ページ", command=lambda: self.turn_page(-1))
        self.prev_page.pack(side="left")
        self.page_label = ttk.Label(nav)
        self.page_label.pack(side="left", expand=True)
        self.next_page = ttk.Button(nav, text="次ページ", command=lambda: self.turn_page(1))
        self.next_page.pack(side="right")
        self.cue_frame = ttk.Frame(self.frame)
        self.cue_actions = ttk.Frame(self.cue_frame)
        self.cue_start = ttk.Button(self.cue_actions, text="このキューから", command=self.choose_cue)
        self.cue_start.pack(side="left", padx=(0, 5))
        ttk.Label(self.cue_actions, text="次の位置だけ変更（再生しません）").pack(side="left")
        self.cue_list = ttk.Treeview(self.cue_frame, show="headings", selectmode="none",
                                     columns=("number", "scene", "sound", "state"))
        for key, label, width in (("number", "順", 42), ("scene", "シーン・合図", 160),
                                  ("sound", "音源", 120), ("state", "状態", 80)):
            self.cue_list.heading(key, text=label)
            self.cue_list.column(key, width=width, minwidth=35, stretch=key in ("scene", "sound"))
        scroll = ttk.Scrollbar(self.cue_frame, command=self.cue_list.yview)
        self.cue_list.configure(yscrollcommand=scroll.set)
        self.cue_list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.pad_indices = []
        self.last_cue = None
        self._show_panel()

    def _show_panel(self):
        for panel in (self.list_frame, self.pad_frame, self.cue_frame):
            panel.pack_forget()
        panel = {"一覧": self.list_frame, "パッド": self.pad_frame,
                 "キュー": self.cue_frame}[self.view.get()]
        panel.pack(fill="both", expand=True)

    def change_view(self):
        self._show_panel()
        state = self.board.store.state
        changed = state.live_view != self.view.get()
        if changed:
            state.live_view = self.view.get()
        self.refresh(self.indices)
        if changed:
            self.board._save_ui_settings("本番表示切替時")

    def turn_page(self, step):
        self.page += step
        self.refresh(self.indices)

    def play_pad(self, position):
        if self.board.performance.mode != "準備" and 0 <= position < len(self.pad_indices):
            self.board._play_slot(self.pad_indices[position])

    def choose_cue(self):
        selected = self.cue_list.selection()
        return self.board.performance.choose_rehearsal_cue(selected[0] if selected else None)

    def _sync_cue_selection(self):
        if self.board.performance.mode == "リハーサル":
            self.cue_list.configure(selectmode="browse")
            if not self.cue_actions.winfo_manager():
                self.cue_actions.pack(side="bottom", fill="x", before=self.cue_list)
        else:
            self.cue_list.configure(selectmode="none")
            selected = self.cue_list.selection()
            if selected:
                self.cue_list.selection_remove(*selected)
            self.cue_actions.pack_forget()

    def refresh_cues(self):
        self._sync_cue_selection()
        b = self.board
        runner = b.performance.runner
        by_id = {slot.slot_id: (i, slot) for i, slot in enumerate(b.store.get_slots())}
        sheet = b.store.sequence()
        wanted = {c.cue_id for c in sheet}
        for row in self.cue_list.get_children():
            if row not in wanted:
                self.cue_list.delete(row)
        for order, cue in enumerate(sheet):
            pair = by_id.get(cue.slot_id)
            title = pair[1].display_label(pair[0]) if pair and pair[1].is_assigned() else "音源なし"
            state = runner.states.get(cue.cue_id, "待機")
            if cue.cue_id == runner.current:
                state = "次 · " + state
            values = (f"{order + 1:02}", " / ".join(x for x in (cue.scene, cue.line) if x), title, state)
            if self.cue_list.exists(cue.cue_id):
                self.cue_list.item(cue.cue_id, values=values)
                self.cue_list.move(cue.cue_id, "", order)
            else:
                self.cue_list.insert("", "end", iid=cue.cue_id, values=values)
        if runner.current != self.last_cue and runner.current in wanted:
            self.cue_list.see(runner.current)
        self.last_cue = runner.current

    def click(self, event):
        if self.list.identify_region(event.x, event.y) in ("tree", "cell"):
            row = self.list.identify_row(event.y)
            if row:
                self.board._play_slot(int(row))

    def enter(self, _):
        selected = self.list.selection()
        if selected:
            self.board._play_slot(int(selected[0]))
        return "break"

    def refresh(self, indices):
        b = self.board
        self.indices = list(indices)
        editing = b.performance.mode == "準備"
        if editing:
            if self.frame.winfo_manager():
                self.frame.pack_forget()
                b._section_frame.pack(fill="both", expand=True, pady=(6, 0))
            return
        if not self.frame.winfo_manager():
            b._section_frame.pack_forget()
            self.frame.pack(fill="both", expand=True, pady=(6, 0))
        slots = b.store.get_slots()
        assigned = [i for i in indices if slots[i].is_assigned()]
        pages = max(1, (len(assigned) + self.page_size - 1) // self.page_size)
        self.page = max(0, min(self.page, pages - 1))
        self.pad_indices = assigned[self.page * self.page_size:(self.page + 1) * self.page_size]
        self.page_label.configure(text=f"{self.page + 1} / {pages} ページ")
        self.prev_page.configure(state="normal" if self.page else "disabled")
        self.next_page.configure(state="normal" if self.page + 1 < pages else "disabled")
        for button in self.pad_buttons:
            button.configure(text="空き", state="disabled")
        entries = {str(i) for i in assigned}
        for row in self.list.get_children():
            if row not in entries:
                self.list.delete(row)
        active = {s.slot_id for s in b.show.active.values()}
        cue = next(
            (c for c in b.store.sequence() if c.cue_id == b.performance.runner.current), None
        )
        for order, i in enumerate(assigned):
            slot = slots[i]
            try:
                readiness = b.cache.state(b.library.key(slot.audio_path)).split(":")[0]
            except OSError:
                readiness = "欠落"
            playing = slot.slot_id in active or b._playing_slots.get(slot.kind) == i
            status = "再生中" if playing else readiness
            if cue and slot.slot_id == cue.slot_id:
                status = "次 · " + status
            title = f"{slot.kind.upper()}　{slot.display_label(i)}"
            if slot.shortcut:
                title += f" [{slot.shortcut.upper()}]"
            values = (
                f"{i + 1:02}",
                title,
                " → ".join(t for t in (slot.description, slot.end_description) if t),
                status,
            )
            if i in self.pad_indices:
                pad = self.pad_buttons[self.pad_indices.index(i)]
                pad.configure(text=f"{i + 1:02} {title}\n{status}", state="normal")
            iid = str(i)
            if self.list.exists(iid):
                self.list.item(iid, values=values)
                self.list.move(iid, "", order)
            else:
                self.list.insert("", "end", iid=iid, values=values)

        self.refresh_cues()
