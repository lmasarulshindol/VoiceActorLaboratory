"""Read-only, one-click performance list. Tree item IDs retain the source row index."""

from tkinter import ttk


class LiveSlots:
    def __init__(self, board, parent):
        self.board = board
        self.frame = ttk.Frame(parent)
        self.list = ttk.Treeview(
            self.frame,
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
        scroll = ttk.Scrollbar(self.frame, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.list.bind("<ButtonRelease-1>", self.click)
        self.list.bind("<Return>", self.enter)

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
            iid = str(i)
            if self.list.exists(iid):
                self.list.item(iid, values=values)
                self.list.move(iid, "", order)
            else:
                self.list.insert("", "end", iid=iid, values=values)
