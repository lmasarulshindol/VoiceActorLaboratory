"""Mode policy, keyboard dispatch and the always-visible performance controls."""

from __future__ import annotations

import math
import tkinter as tk
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from tkinter import messagebox, ttk

from .cues import CueRunner

MODES = ("準備", "リハーサル", "本番")
INPUT_CLASSES = {"Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox", "Listbox"}


@dataclass(frozen=True)
class ConnectedRoute:
    """Names of the devices passed to the last successful mixer start."""

    input: str
    output: str
    monitor: str
    fallback: str = ""


def _device_label(name: str) -> str:
    # Full device names remain available in the settings selectors.
    return name if len(name) <= 24 else name[:23] + "…"


def preparation_only(fn):
    @wraps(fn)
    def guarded(board, *args, **kwargs):
        if board.performance.mode == "準備":
            return fn(board, *args, **kwargs)

    return guarded


def action_for_key(key, widget_class, alt=False):
    key = key.lower()
    if key == "escape":
        return "stop_all"
    if widget_class in INPUT_CLASSES:
        return None
    if alt and key in "123456789" and len(key) == 1:
        return f"slot:{key}"
    return {"space": "next", "f1": "stop_bgm", "f2": "stop_se", "m": "mute"}.get(key)


def db(value):
    return f"{20 * math.log10(value):.0f}" if value > 0.00001 else "−∞"


class PerformancePanel:
    def __init__(self, board):
        self.board = board
        self.mode = MODES[0]
        self.mode_var = tk.StringVar(value=self.mode)
        self.send_test = tk.BooleanVar(value=True)
        self.runner = CueRunner()
        self.fault = ""
        self.preflight_detail = ""
        self.channel_note = ""
        self.buffer_note = ""
        self.generation = 0
        # The emergency stop must remain visible even when controls scroll.
        self.panic_row = ttk.Frame(board.root, padding=(8, 2))
        self.panic_row.pack(fill="x", before=board._controls_view)
        self.frame = ttk.Frame(board._controls_inner, padding=(8, 4))
        self.frame.pack(fill="x", before=board._profile_header)
        row = ttk.Frame(self.frame)
        row.pack(fill="x")
        for name in MODES:
            ttk.Radiobutton(
                row,
                text=name,
                variable=self.mode_var,
                value=name,
                command=lambda n=name: self.change_mode(n),
            ).pack(side="left")
        self.check_send = ttk.Checkbutton(
            row, text="マイクに乗せる", variable=self.send_test, command=self.toggle_test
        )
        self.check_send.pack(side="left")
        self.panic = tk.Button(
            self.panic_row,
            text="全音源 即時停止  Esc",
            command=self.panic_stop,
            fg="white",
            bg="#8c2840",
            activebackground="#742036",
            activeforeground="white",
            font=("TkDefaultFont", 10, "bold"),
        )
        self.panic.pack(side="right")
        status = self.status_row = ttk.Frame(self.frame)
        status.pack(fill="x")
        self.route = tk.StringVar()
        ttk.Button(status, text="再接続", command=self.reconnect).pack(side="right")
        self.route_label = ttk.Label(status, textvariable=self.route, wraplength=440, justify="left")
        self.route_label.pack(side="left", fill="x", expand=True)
        self.route_label.bind(
            "<Configure>", lambda e: self.route_label.configure(wraplength=max(80, e.width - 4))
        )
        meters = self.meters_row = ttk.Frame(self.frame)
        meters.pack(fill="x")
        self.meter_labels = {}
        self.bars = {}
        for i, name in enumerate(("MIC", "BGM", "SE", "MIX")):
            meters.columnconfigure(i, weight=1, uniform="meter")
            label = ttk.Label(meters, text=f"{name}  無音")
            label.grid(row=0, column=i, sticky="w")
            bar = ttk.Progressbar(meters, maximum=60, length=50, takefocus=False)
            bar.grid(row=1, column=i, sticky="ew", padx=(0, 4))
            self.meter_labels[name], self.bars[name] = label, bar
        self.cue_text = tk.StringVar(value="次のキュー　未登録")
        cue_label = self.cue_label = ttk.Label(self.frame, textvariable=self.cue_text)
        cue_label.pack(fill="x", pady=(3, 0))
        cue_label.bind(
            "<Configure>", lambda e: cue_label.configure(wraplength=max(80, e.width - 4))
        )
        self.cue_row = ttk.Frame(self.frame)
        self.cue_row.pack(fill="x")
        ttk.Button(self.cue_row, text="再生・次へ　Space", command=self.next_cue).pack(side="right")
        limiter = tk.Menu(board._menubar, tearoff=False)
        self.limit = tk.StringVar(value=str(board.store.state.limiter_ceiling))
        for label, value in (
            ("上限 100%", 1.0),
            ("上限 90%", 0.9),
            ("上限 75%", 0.75),
            ("無効", None),
        ):
            limiter.add_radiobutton(
                label=label,
                variable=self.limit,
                value=str(value),
                command=lambda v=value: self.set_limit(v),
            )
        board._menubar.add_cascade(label="リミッター", menu=limiter)
        board.mixer.ceiling = board.store.state.limiter_ceiling
        self.apply_send_route()
        self.refresh()

    def set_limit(self, value):
        if self.mode == "準備":
            self.board.mixer.ceiling = self.board.store.state.limiter_ceiling = value
            self.board._save_ui_settings("リミッター設定変更時")
        self.limit.set(str(self.board.store.state.limiter_ceiling))

    def install_keys(self):
        root = self.board.root
        tag = "SoundboardActions"
        root.bind_class(tag, "<KeyPress>", self._key)

        def install(w):
            if tag not in w.bindtags():
                w.bindtags((tag, *w.bindtags()))
            for child in w.winfo_children():
                if not isinstance(child, tk.Toplevel):
                    install(child)

        install(root)

    def _key(self, event):
        if event.keysym.lower() == "space":
            live = getattr(self.board, "live_list", None)
            if live is not None and (
                event.widget is live.cue_start
                or (self.mode == "リハーサル" and event.widget is live.cue_list)
            ):
                # Let Tk handle focused rehearsal controls; Space elsewhere
                # should retain the existing Play/Next shortcut.
                return
        if event.state & 0x4:
            key = event.keysym.lower()
            if key in ("z", "y") and event.widget.winfo_class() not in INPUT_CLASSES:
                self.board.editing.restore(-1 if key == "z" else 1)
                return "break"
            return
        action = action_for_key(
            event.keysym, event.widget.winfo_class(), bool(event.state & (0x8 | 0x20000))
        )
        if (
            not action
            and event.widget.winfo_class() not in INPUT_CLASSES
            and not event.state & 0x0C
        ):
            key = event.keysym.lower()
            for i, slot in enumerate(self.board.store.get_slots()):
                if slot.shortcut and slot.shortcut == key:
                    action = f"slot:{i + 1}"
                    break
        if action:
            self.dispatch(action)
            return "break"

    def dispatch(self, action):
        board = self.board
        if action.startswith("slot:"):
            i = int(action.partition(":")[2]) - 1
            if 0 <= i < len(board.store.get_slots()):
                board._play_slot(i)
            return
        actions = {
            "next": self.next_cue,
            "back": self.previous,
            "skip": self.skip,
            "replay": self.replay,
            "stop_all": self.panic_stop,
            "stop_bgm": lambda: board._stop_kind("bgm"),
            "stop_se": lambda: board._stop_kind("se"),
            "mute": self.mute,
        }
        actions[action]()

    def mute(self):
        self.board._mic_mute_var.set(not self.board._mic_mute_var.get())
        self.board._toggle_mic_mute()

    def preflight(self):
        b = self.board
        if self.fault or not b.mixer.is_running() or not b._output_var.get():
            return self.fault or "ミックス出力を選び、再接続してください"
        missing = [
            s.display_label(i)
            for i, s in enumerate(b.store.get_slots())
            if s.is_assigned() and not Path(s.audio_path).is_file()
        ]
        if missing:
            return "欠落音源を再割当してください: " + "、".join(missing)
        return b.library.preflight()

    def change_mode(self, name):
        if name not in MODES or name == self.mode:
            return
        b = self.board
        if name == "本番":
            reason = self.preflight()
            if reason:
                self.mode_var.set(self.mode)
                b._set_status(reason)
                self.route.set(reason)
                return
            levels = " / ".join(label.cget("text") for label in self.meter_labels.values())
            assigned = sum(s.is_assigned() for s in b.store.get_slots())
            if not messagebox.askokcancel(
                "本番を開始",
                f"出力: {b._output_var.get()}\n登録音源: {assigned}件\n{levels}\n{self.preflight_detail}\n本番操作に切り替えますか？",
                parent=b.root,
            ):
                self.mode_var.set(self.mode)
                return
        self.panic_stop()
        self.runner.reset()
        self.mode = name
        self.mode_var.set(name)
        self.apply_send_route()
        self.apply_lock()
        b._refresh_buttons()

    def apply_lock(self):
        b = self.board
        editing = self.mode == "準備"
        if hasattr(b, "appearance"):
            if not editing:
                b._settings_frame.pack_forget()
                b._settings_toggle.configure(text="設定を表示")
            b.appearance.apply_visibility()
        elif editing:
            b._profile_header.pack(before=b._live_controls, fill="x", padx=10, pady=3)
            b._settings_toggle.pack(before=b._live_controls, fill="x", padx=10, pady=(0, 2))
            b._voice_frame.pack(after=b._volume_rows[0].master, fill="x", pady=(4, 0))
        else:
            b._profile_header.pack_forget()
            b._settings_toggle.pack_forget()
            b._settings_frame.pack_forget()
            b._voice_frame.pack_forget()
            b._settings_toggle.configure(text="設定を表示")
        state = "normal" if editing else "disabled"
        b._settings_toggle.configure(state=state)
        b.listener_combo.configure(state="readonly" if editing else "disabled")
        for w in (
            b._edit_widgets
            + b._kind_buttons
            + b._loop_buttons
            + b._volume_spins
            + b._description_entries
            + b._end_description_entries
            + list(b._repeat_buttons.values())
        ):
            w.configure(state=state)
        self.check_send.configure(state="disabled" if self.mode == "本番" else "normal")

    def sends_to_mic(self) -> bool:
        """本番、または準備・リハーサルで「マイクに乗せる」がオンのとき、BGM/SEをマイク出力へ混ぜる。"""
        return self.mode == "本番" or bool(self.send_test.get())

    def apply_send_route(self) -> None:
        self.board.mixer.set_send_app(self.sends_to_mic())

    def toggle_test(self):
        if self.board._startup_pending:
            self.send_test.set(False)
            return
        if self.mode == "本番":
            return
        if self.send_test.get() and not self.board.mixer.is_running():
            self.board._start_mix()
            if not self.board.mixer.is_running():
                self.send_test.set(False)
                self.board._set_status("マイクに乗せるにはミックス開始が必要です")
                self.apply_send_route()
                self.refresh()
                return
        self.panic_stop()
        self.apply_send_route()
        self.refresh()

    def panic_stop(self):
        self.board._stop_playback()

    def cancel(self):
        self.generation += 1
        self.runner.cancel()

    def next_cue(self):
        self.execute()

    def replay(self):
        self.execute(replay=True)

    def execute(self, replay=False):
        board = self.board
        sheet = board.store.sequence()
        self.runner.sync(sheet)
        ticket = self.runner.begin(replay)
        if ticket is None:
            return
        cue = next(c for c in sheet if c.cue_id == ticket[1])
        index = next(
            (i for i, s in enumerate(board.store.get_slots()) if s.slot_id == cue.slot_id), None
        )
        if index is None or not board.store.get_slots()[index].is_assigned():
            board._set_status("キューの音源がありません。再割当またはスキップしてください")
            self.runner.finish(ticket, False)
        elif not board._play_slot(index, ticket=ticket):
            self.runner.finish(ticket, False)
        self.refresh()

    def choose_rehearsal_cue(self, cue_id: str | None) -> bool:
        b = self.board
        if self.mode != "リハーサル":
            b._set_status("開始位置を選べるのはリハーサル中だけです")
            return False
        if self.runner.pending:
            b._set_status("キューの再生準備中です。完了後に選び直してください")
            return False
        sheet = b.store.sequence()
        if not sheet:
            b._set_status("キューがありません。準備で音源を割り当ててください")
            return False
        if not cue_id:
            b._set_status("開始したいキューの行を選んでください")
            return False
        cue = next((entry for entry in sheet if entry.cue_id == cue_id), None)
        if cue is None:
            b._set_status("このキューは見つかりません。選び直してください")
            return False
        slots = b.store.get_slots()
        index = next((i for i, slot in enumerate(slots) if slot.slot_id == cue.slot_id), None)
        if index is None or not slots[index].is_assigned():
            b._set_status("このキューに音源がありません。準備で割り当ててください")
            return False
        slot = slots[index]
        try:
            available = Path(slot.audio_path).is_file()
        except OSError:
            available = False
        if not available:
            b._set_status("このキューの音源が見つかりません。準備で再割当してください")
            return False

        self.runner.sync(sheet)
        if not self.runner.set_next(cue_id):
            return False
        b._refresh_buttons()
        b._set_status(f"次は {self.runner.cursor + 1}番「{slot.display_label(index)}」。再生は「再生・次へ」")
        return True

    def skip(self):
        self.board.cancel_cue_request()
        self.runner.skip()
        self.board._refresh_buttons()

    def previous(self):
        self.board.cancel_cue_request()
        self.runner.back()
        self.board._refresh_buttons()

    def refresh_route(self):
        b = self.board
        if self.mode == "準備":
            route = self._preparation_route()
            status = f"{self.fault}\n{route}" if self.fault else route
            if b.mixer.is_running():
                channel = f"　{self.channel_note}" if self.channel_note else ""
                status += f"{channel}{self.buffer_note}"
        else:
            target = b._output_var.get() or "未選択"
            route = "マイクに合成" if self.sends_to_mic() else "自己モニター試聴"
            if not b.store.state.mix_enabled:
                route = "端末の既定出力で試聴・送出停止"
            profile = b.store.state.current_listener
            profile_type = b.store.state.profile_types.get(profile, "リスナー")
            status = self.fault or (
                f"{self.mode}・編集ロック　{profile_type}「{profile}」　"
                f"{route}　出力: {target}　{self.channel_note}{self.buffer_note}"
            )
        if status != self.route.get():
            self.route.set(status)

    def _preparation_route(self) -> str:
        b = self.board
        selected_input = b._input_var.get()
        selected_output = b._output_var.get()
        selected_monitor = b._monitor_var.get()
        mic = f"マイク選択: {_device_label(selected_input or '未選択')}"
        if b._startup_pending or selected_input == "読込中…":
            return f"{mic}　音声機器を確認中…"
        running = b.mixer.is_running()
        active = b._connected_audio_route if running else None
        if active is None:
            if not b.store.state.mix_enabled and not running:
                return f"{mic}　ミックス出力: 停止\n端末の既定出力で試聴（BGM/SEのみ）"
            connection = "接続先不明" if running else "未接続"
            mix = f"ミックス出力: {connection}（選択: {_device_label(selected_output or 'なし')}）"
            if b._output_fallback and b._output_fallback[0] == selected_output:
                mix += f" [{b._output_fallback[1]}]"
            monitor = _device_label(selected_monitor or "なし")
            return f"{mic}　{mix}\n自己モニター: {connection}（選択: {monitor}）"

        if active.input != selected_input:
            mic += f"（使用中: {_device_label(active.input)}）"
        if b._mic_mute_var.get():
            mic += "・ミュート"
        app_audio = "BGM/SEをマイクに合成" if self.sends_to_mic() else "マイクのみ・BGM/SEなし"
        mix = f"ミックス出力: {_device_label(active.output)}（{app_audio}）"
        if active.fallback:
            mix += f" [{active.fallback}]"
        if active.output != selected_output:
            mix += f" / 次の選択: {_device_label(selected_output or 'なし')}"
        monitor_error = b.mixer.monitor_error
        if isinstance(monitor_error, str) and monitor_error:
            monitor = "接続できません"
        elif active.monitor:
            monitor = f"{_device_label(active.monitor)}（再生時のBGM/SEのみ）"
        else:
            monitor = "なし（別出力なし）"
        if not self.sends_to_mic():
            monitor += "・自己モニター試聴" if active.monitor and not monitor_error else "・BGM/SEの試聴先なし"
        return f"{mic}　{mix}\n自己モニター: {monitor}　配信先への到達は未確認"

    def refresh(self):
        b = self.board
        self.refresh_route()
        sheet = b.store.sequence()
        self.runner.sync(sheet)
        if self.runner.current:
            cue = sheet[self.runner.cursor]
            slots = b.store.get_slots()
            index = next((i for i, s in enumerate(slots) if s.slot_id == cue.slot_id), None)
            slot = slots[index] if index is not None else None
            title = slot.display_label(index) if slot and slot.is_assigned() else "音源なし"
            notes = cue.line or (
                " → ".join(n for n in (slot.description, slot.end_description) if n) if slot else ""
            )
            state = self.runner.states.get(cue.cue_id, "待機")
            self.cue_text.set(
                f"次 {self.runner.cursor + 1}/{len(sheet)}　{cue.scene} {title}　{state}\n{notes}".strip()
            )
        else:
            self.cue_text.set("キュー完了" if sheet else "次のキュー　なし")
        if hasattr(b, "show"):
            b.show.render()

    def tick(self):
        b = self.board
        fault = b.mixer.stream_fault()
        if isinstance(fault, str) and fault and not self.fault:
            self.fault = fault + "。機器を確認して「再接続」を押してください"
            self.panic_stop()
            b.mixer.stop()
            self.refresh()
        count = b.mixer.buffer_events
        if isinstance(count, int):
            note = f"　バッファ警告 {count}件: {b.mixer.last_stream_status}" if count else ""
            dropped = getattr(b.mixer, "monitor_dropped_frames", 0)
            if isinstance(dropped, int) and dropped:
                note += f"　自己モニター超過 {dropped} frames"
            if note != self.buffer_note:
                self.buffer_note = note
                self.refresh()
        for name, level in b.mixer.read_levels().items():
            value = max(0, 60 + 20 * math.log10(max(level.rms, 1e-6)))
            self.bars[name]["value"] = min(value, 60)
            state = " CLIP" if level.clipped else ""
            self.meter_labels[name].configure(
                text=f"{name}  {db(level.rms)} / {db(level.peak)} dB{state}"
            )

    def reconnect(self):
        b = self.board
        if b._startup_pending:
            b._set_status("起動時の音声接続が完了してから再接続してください")
            return
        self.panic_stop()
        b.mixer.stop()
        save_warning = b._start_mix(reset_host=True)
        if b.mixer.is_running():
            self.fault = ""
        elif not self.fault:
            self.fault = "再接続失敗。準備モードで出力機器を確認してください"
        self.refresh()
        return save_warning
