"""Source-only debug UI; not imported by the production launcher."""
import tkinter as tk
from tkinter import ttk
from collections import Counter

from .config_store import ConfigStore, _normalize_kind
from .debug_license import DebugLicense, MODES, NETWORKS, check_assignment, parse_time, unlocked_indices
from .sound_library import drop_assignments
from .widget_gui import StreamSoundboardWidget


class DebugStore(ConfigStore):
    def __init__(self, path, license):
        super().__init__(path)
        self.license = license

    def assign_slot(self, index, audio_path, label=None, listener=None, *, kind=None, description=None):
        self._validate_index(index)
        slots = self.get_slots(listener)
        check_assignment(slots, index, _normalize_kind(kind) if kind is not None else slots[index].kind,
                         self.license.limit)
        return super().assign_slot(index, audio_path, label, listener, kind=kind, description=description)

    def set_slot_kind(self, index, kind, listener=None, *, source=None):
        self._validate_index(index)
        slots = self.get_slots(listener)
        if slots[index].is_assigned():
            check_assignment(slots, index, _normalize_kind(kind), self.license.limit)
        return super().set_slot_kind(index, kind, listener, source=source)

    def can_play(self, index):
        return index in unlocked_indices(self.get_slots(), self.license.limit)


class DebugBoard(StreamSoundboardWidget):
    def __init__(self, *args, **kwargs):
        self._debug_clicks = 0
        self._debug_window = None
        super().__init__(*args, **kwargs)
        self._help_menu.add_command(label="バージョン情報", command=self._version)
        self.root.bind_all("<Control-Shift-F12>", self._unlock, add="+")
        target = self._section_frame
        if target.tk.call("info", "commands", "::tkdnd::drop_target"):
            target.dnd_bind("<<Drop>>", self._debug_drop)
        self._debug_title()

    def _debug_title(self):
        lic = self.store.license
        self.root.title(f"Stream Soundboard [DEBUG / {lic.mode} / {'PRO' if lic.is_pro else 'FREE'}]")

    def _version(self):
        win = tk.Toplevel(self.root)
        win.title("バージョン情報")
        from . import __version__
        def clicked():
            self._debug_clicks = min(7, self._debug_clicks + 1)
            if self._debug_clicks == 7:
                status.configure(text="Ctrl+Shift+F12 で開発者コンソール")
        ttk.Button(win, text=f"Stream Soundboard {__version__}", command=clicked).pack(padx=20, pady=12)
        status = ttk.Label(win, text="開発ビルド")
        status.pack(padx=12, pady=8)

    def _unlock(self, event=None):
        if self._debug_clicks < 7:
            return
        self._debug_clicks = 0
        self._console()
        return "break"

    def _console(self):
        if self._debug_window is not None and self._debug_window.winfo_exists():
            self._debug_window.lift()
            return
        win = self._debug_window = tk.Toplevel(self.root)
        win.title("Developer Console (simulation only)")
        lic = self.store.license
        mode = tk.StringVar(win, lic.mode)
        network = tk.StringVar(win, lic.network)
        now = tk.StringVar(win, lic.now.isoformat())
        expires = tk.StringVar(win, lic.expires.isoformat())
        last = tk.StringVar(win, lic.last_verified.isoformat())
        message = tk.StringVar(win)
        for row, (label, var, options) in enumerate((
            ("License mode", mode, MODES), ("Network", network, NETWORKS),
            ("Mock UTC time", now, None), ("Expires (UTC)", expires, None),
            ("Last verified (UTC)", last, None),
        )):
            ttk.Label(win, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=4)
            widget = (ttk.Combobox(win, textvariable=var, values=options, state="readonly", width=33)
                      if options else ttk.Entry(win, textvariable=var, width=36))
            widget.grid(row=row, column=1, sticky="ew", padx=8, pady=4)

        def apply():
            try:
                candidate = DebugLicense(mode.get(), network.get(), parse_time(now.get()),
                                         parse_time(expires.get()), parse_time(last.get()))
            except ValueError as exc:
                message.set(str(exc))
                return
            self.store.license = candidate
            self._debug_title()
            self._refresh_buttons()
            message.set(f"Applied: {'PRO' if candidate.is_pro else 'FREE'} / {candidate.limit} per kind")

        def reset():
            default = DebugLicense()
            mode.set(default.mode)
            network.set(default.network)
            now.set(default.now.isoformat())
            expires.set(default.expires.isoformat())
            last.set(default.last_verified.isoformat())
            apply()

        ttk.Button(win, text="適用", command=apply).grid(row=5, column=0, pady=8)
        ttk.Button(win, text="リセット", command=reset).grid(row=5, column=1, pady=8)
        ttk.Label(win, textvariable=message, wraplength=450).grid(row=6, columnspan=2, padx=8, pady=8)
        ttk.Label(win, text="本番契約とは未接続 / 開発用設定を使用").grid(row=7, columnspan=2, pady=8)

    def _refresh_buttons(self):
        super()._refresh_buttons()
        slots = self.store.get_slots()
        allowed = unlocked_indices(slots, self.store.license.limit)
        for i, slot in enumerate(slots):
            if slot.is_assigned() and i not in allowed:
                self._slot_buttons[i].configure(text=f"🔒 {slot.display_label(i)} [LOCKED]")
        counts = Counter(s.kind for s in slots if s.is_assigned())
        n = self.store.license.limit
        self._section_frame.configure(text=f"DEBUG  BGM {counts['bgm']}/{n} | SE {counts['se']}/{n}")

    def _play_slot(self, index, kind=None, *, ticket=None):
        slots = self.store.get_slots()
        if 0 <= index < len(slots) and slots[index].is_assigned() and not self.store.can_play(index):
            self.performance.runner.finish(ticket, False)
            self._set_status("ライセンス上限を超過した音源です")
            return False
        return super()._play_slot(index, kind, ticket=ticket)

    def _start_playback_now(self, index, kind, path, loop, label, samples=None, ticket=None):
        # Re-check delayed decode/fade completion. Do not stop already playing audio.
        if not self.store.can_play(index):
            self.performance.runner.finish(ticket, False)
            self._set_status("ライセンス上限を超過した音源です")
            return
        return super()._start_playback_now(index, kind, path, loop, label, samples, ticket)

    def _menu_assign(self):
        try:
            return super()._menu_assign()
        except ValueError as exc:
            self._set_status(str(exc))

    def _toggle_slot_kind(self, index):
        try:
            return super()._toggle_slot_kind(index)
        except ValueError as exc:
            self._set_status(str(exc))

    def _set_context_kind(self, kind):
        try:
            return super()._set_context_kind(kind)
        except ValueError as exc:
            self._set_status(str(exc))

    def _debug_drop(self, event):
        if self.performance.mode != "準備":
            return "refuse_drop"
        slots = self.store.get_slots()
        try:
            items = drop_assignments(slots, self.root.tk.splitlist(event.data),
                                     self._slot_at_pointer(event.x_root, event.y_root) or 0)
            counts = Counter(s.kind for s in slots if s.is_assigned())
            for i, _ in items:
                kind = slots[i].kind
                counts[kind] += 1
                if counts[kind] > self.store.license.limit:
                    raise ValueError(f"{kind.upper()} の登録上限を超過します")
        except ValueError as exc:
            self._set_status(str(exc))
            return "refuse_drop"
        return self.library.drop(event)
