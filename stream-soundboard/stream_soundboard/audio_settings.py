"""Preparation-time channel format and mic dynamics editor."""
from __future__ import annotations

import tkinter as tk
from dataclasses import asdict
from tkinter import ttk

from .audio_dsp import DYNAMICS_RANGES, DynamicsSettings
from .mic_effects_ui import show_mic_effects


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
    sizes = (128, 256, 512, 1024, 2048)
    labels = {f"{n} samples（約 {1000*n/48000:.1f} ms）": n for n in sizes}
    buffer = tk.StringVar(master=win, value=next(
        text for text, n in labels.items() if n == board.store.state.blocksize))
    ttk.Label(form, text="音声バッファ").grid(row=12, column=0, sticky="w")
    ttk.Combobox(form, textvariable=buffer, values=list(labels), state="readonly",
                 width=26).grid(row=12, column=1, columnspan=2, sticky="ew")
    ttk.Label(form, text="48 kHzでの処理単位。実際の遅延は機器に依存。\n変更時は再接続し、再生を停止します。既定1024。").grid(
        row=13, column=0, columnspan=3, sticky="w")
    loudness_choices = {"OFF（元の音量）": None, **{f"{n} LUFS": n for n in (-24, -21, -18, -16, -14)}}
    loudness = tk.StringVar(master=win, value=next((k for k, v in loudness_choices.items()
        if v == board.store.state.loudness_target), "OFF（元の音量）"))
    ttk.Label(form, text="音源ラウドネス").grid(row=14, column=0, sticky="w")
    ttk.Combobox(form, textvariable=loudness, values=list(loudness_choices),
                 state="readonly").grid(row=14, column=1, columnspan=2, sticky="ew")
    ttk.Label(form, text="BGM・SEに適用（ミキサー経由のみ）。変更後は事前読込。").grid(
        row=15, column=0, columnspan=3, sticky="w")
    error = ttk.Label(form)
    error.grid(row=16, column=0, columnspan=3)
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
            blocksize = labels[buffer.get()]
            target = loudness_choices[loudness.get()]
            loudness_changed = state.loudness_target != target
            changed = state.channels != channels.get() or state.blocksize != blocksize
            if loudness_changed:
                board.performance.panic_stop()
            state.loudness_target = target
            state.dynamics = DynamicsSettings.from_dict({k: v.get() for k, v in values.items()})
            board.mixer.dynamics.settings = state.dynamics
            state.channels = channels.get()
            state.blocksize = blocksize
            save_warning = board.performance.reconnect() if changed and board.mixer.is_running() else None
            if loudness_changed:
                board._refresh_buttons()
                board._set_status("音源ラウドネス変更。事前読込を実行してください")
            # A successful reconnect has already attempted this write.
            if save_warning is None:
                board._save_ui_settings("音声処理設定変更時")
        win.destroy()
    ttk.Button(form, text="マイク音質…", command=lambda: show_mic_effects(board, win)).grid(row=17, column=0)
    ttk.Button(form, text="適用", command=apply).grid(row=17, column=2)
    ttk.Button(form, text="閉じる", command=win.destroy).grid(row=17, column=1)

