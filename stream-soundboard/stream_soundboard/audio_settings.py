"""Preparation-time channel format and mic dynamics editor."""
from __future__ import annotations

import tkinter as tk
from dataclasses import asdict
from tkinter import ttk

from .audio_dsp import DYNAMICS_RANGES, DynamicsSettings


def show_audio_settings(board):
    if board.performance.mode != "準備":
        return
    win = tk.Toplevel(board.root)
    win.title("音声処理")
    win.transient(board.root)
    win.grab_set()
    form = ttk.Frame(win, padding=12)
    form.pack(fill="both", expand=True)
    channels = tk.IntVar(value=board.store.state.channels)
    ttk.Label(form, text="出力形式").grid(row=0, column=0, sticky="w")
    ttk.Radiobutton(form, text="モノラル", variable=channels, value=1).grid(row=0, column=1)
    ttk.Radiobutton(form, text="ステレオ", variable=channels, value=2).grid(row=0, column=2)
    values = {}
    settings = asdict(board.store.state.dynamics)
    for i, (name, label) in enumerate((("gate","マイクゲート"), ("compressor","コンプレッサー"),
                                        ("duck","BGMダッキング")), 1):
        values[name] = tk.BooleanVar(value=settings[name])
        ttk.Checkbutton(form, text=label, variable=values[name]).grid(row=i, column=0, columnspan=3, sticky="w")
    labels = ("ゲート閾値 dBFS", "アタック ms", "リリース ms", "圧縮閾値 dBFS", "圧縮比",
              "発話閾値 dBFS", "BGM減衰 dB", "BGM復帰 ms")
    for row, ((name, low, high), label) in enumerate(zip(DYNAMICS_RANGES, labels), 4):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w")
        values[name] = tk.StringVar(value=str(settings[name]))
        ttk.Spinbox(form, from_=low, to=high, textvariable=values[name], width=9).grid(row=row, column=1)
    error = ttk.Label(form)
    error.grid(row=12, column=0, columnspan=3)
    def apply():
        try:
            for name, low, high in DYNAMICS_RANGES:
                if not low <= float(values[name].get()) <= high:
                    raise ValueError(name)
        except (ValueError, tk.TclError):
            error.configure(text="表示範囲内の数値を入力してください")
            return
        if board.performance.mode == "準備":
            state = board.store.state
            changed = state.channels != channels.get()
            state.dynamics = DynamicsSettings.from_dict({k: v.get() for k, v in values.items()})
            board.mixer.dynamics.settings = state.dynamics
            state.channels = channels.get()
            board.store.save()
            if changed and board.mixer.is_running():
                board.performance.reconnect()
        win.destroy()
    ttk.Button(form, text="適用", command=apply).grid(row=13, column=2)
    ttk.Button(form, text="閉じる", command=win.destroy).grid(row=13, column=1)

