"""Preparation-only microphone effects dialog."""
import tkinter as tk
from dataclasses import asdict
from tkinter import ttk

from .mic_effects import MicEffectsSettings, RANGES


def show_mic_effects(board, parent):
    if board.performance.mode != "準備":
        return
    win = tk.Toplevel(parent)
    win.title("マイク音質")
    win.transient(parent)
    win.grab_set()
    form = ttk.Frame(win, padding=12)
    form.pack(fill="both", expand=True)
    old = asdict(board.store.state.mic_effects)
    fields = {}
    ranges = {key: (lo, hi) for key, lo, hi in RANGES}
    rows = (
        ("eq", "3バンドEQ"),
        ("low_db", "低域 120 Hz (dB)"),
        ("mid_db", "中域 1.5 kHz (dB)"),
        ("high_db", "高域 6 kHz (dB)"),
        ("noise", "定常ノイズ抑制（簡易・適応型）"),
        ("noise_threshold", "ノイズ学習上限 (dBFS)"),
        ("noise_reduction", "最大ノイズ抑制 (dB)"),
        ("deess", "ディエッサー"),
        ("deess_threshold", "高域検出閾値 (dBFS)"),
        ("deess_reduction", "最大歯擦音抑制 (dB)"),
    )
    for row, (key, label) in enumerate(rows):
        if key in ranges:
            lo, hi = ranges[key]
            fields[key] = tk.StringVar(master=win, value=str(old[key]))
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Spinbox(form, from_=lo, to=hi, increment=1, width=9,
                        textvariable=fields[key]).grid(row=row, column=1)
        else:
            fields[key] = tk.BooleanVar(master=win, value=old[key])
            ttk.Checkbutton(form, text=label, variable=fields[key]).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(6, 2))
    ttk.Label(form, text="ノイズ抑制は無発話時の低レベル音から学習します。\n発話や環境音の完全分離は行いません。すべて既定OFF。",
              wraplength=360).grid(row=10, column=0, columnspan=2, sticky="w")
    error = ttk.Label(form)
    error.grid(row=11, column=0, columnspan=2, sticky="w")

    def close():
        win.destroy()
        if parent.winfo_exists():
            parent.grab_set()

    def apply():
        if board.performance.mode != "準備":
            close()
            return
        try:
            for key, (lo, hi) in ranges.items():
                if not lo <= float(fields[key].get()) <= hi:
                    raise ValueError(key)
        except (ValueError, tk.TclError):
            error.configure(text="範囲内の数値を入力してください")
            return
        state = board.store.state
        state.mic_effects = MicEffectsSettings.from_dict({k: v.get() for k, v in fields.items()})
        board.mixer.mic_effects.settings = state.mic_effects
        board._save_ui_settings("マイク音質変更時")
        close()

    def reset():
        for k, v in asdict(MicEffectsSettings()).items():
            fields[k].set(v)

    buttons = ttk.Frame(form)
    buttons.grid(row=12, column=0, columnspan=2, sticky="ew", pady=8)
    ttk.Button(buttons, text="初期値", command=reset).pack(side="left")
    ttk.Button(buttons, text="閉じる", command=close).pack(side="right")
    ttk.Button(buttons, text="適用", command=apply).pack(side="right")
    win.protocol("WM_DELETE_WINDOW", close)
    return win
