"""Compact peak envelopes and the loop/position display."""

from __future__ import annotations

import tkinter as tk
from tkinter import simpledialog, ttk

import numpy as np


def waveform_peaks(samples, bins=144):
    if not len(samples):
        return ()
    edges = np.linspace(0, len(samples), min(bins, len(samples)) + 1, dtype=int)
    # Peaks across all channels retain short transients. Bound temporary allocations for long files.
    result = []
    for start, end in zip(edges, edges[1:]):
        block = samples[start:end]
        result.append(max(abs(float(np.min(block))), abs(float(np.max(block)))))
    return tuple(result)


class WaveformView:
    def __init__(self, board, parent):
        self.board = board
        self.slot = None
        self.key = None
        self.position = 0
        self.peaks = ()
        self.length = 0
        self.label = tk.StringVar(value="波形　音源を選択")
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill="x")
        ttk.Label(self.frame, textvariable=self.label).pack(fill="x")
        self.canvas = tk.Canvas(self.frame, height=28, bg="#17212c", highlightthickness=0)
        self.canvas.pack(fill="x", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        board._context_menu.insert_command(1, label="波形・ループ範囲…", command=self.edit)

    def select(self, slot, key):
        self.slot, self.key = slot, key
        self.position = 0
        self.peaks = ()
        self.length = 0
        self.draw()

    def tick(self):
        if self.slot is None or self.key is None:
            return
        info = self.board.cache.wave(self.key)
        if isinstance(info, tuple):
            peaks, length = info
            if self.peaks is not peaks:
                self.peaks, self.length = peaks, length
                self.draw()
        slot = self.slot
        current = self.board._playing_slots.get(slot.kind)
        if current is not None and self.board.store.get_slots()[current] is slot:
            span = self.board._span_for(slot.kind)
            if span and self.position != span[0]:
                self.position = span[0]
                self.draw()

    def draw(self):
        c = self.canvas
        c.delete("all")
        if self.slot is None:
            self.label.set("波形　音源を選択")
            return
        w, h = max(1, c.winfo_width()), max(1, c.winfo_height())
        s = self.slot
        if s.loop:
            c.create_rectangle(s.loop_start * w, 0, s.loop_end * w, h, fill="#324a5b", outline="")
        for i, value in enumerate(self.peaks):
            x = (i + 0.5) * w / len(self.peaks)
            half = min(1.0, value) * (h / 2 - 2)
            c.create_line(
                x,
                h / 2 - half,
                x,
                h / 2 + half,
                fill="#a7d9e8",
                width=max(1, w / len(self.peaks) * 0.7),
            )
        if self.length:
            x = min(w - 1, self.position * w / self.length)
            c.create_line(x, 0, x, h, fill="#ffdb84", width=2)
        rate = self.board._sample_rate()
        clock = self.board._format_clock
        loop = f"ループ {s.loop_start:.0%}–{s.loop_end:.0%}" if s.loop else "ループなし"
        self.label.set(
            f"{s.label or '音源'}　{clock(self.position / rate)} / {clock(self.length / rate)}　{loop}"
        )

    def edit(self):
        b = self.board
        if b.performance.mode != "準備":
            return
        index = b._context_index
        if index is None:
            return
        slot = b.store.get_slots()[index]
        if not slot.audio_path:
            return
        try:
            key = b.library.key(slot.audio_path)
            b.library.loading[key] = b.cache.request(key)
        except OSError as exc:
            b._set_status(str(exc))
            return
        self.select(slot, key)
        start = simpledialog.askfloat(
            "ループ開始",
            "開始位置（%）",
            initialvalue=slot.loop_start * 100,
            minvalue=0,
            maxvalue=99.99,
            parent=b.root,
        )
        if start is None:
            return
        end = simpledialog.askfloat(
            "ループ終了",
            "終了位置（開始より後の%）",
            initialvalue=slot.loop_end * 100,
            minvalue=start + 0.001,
            maxvalue=100,
            parent=b.root,
        )
        if end is not None:
            slot.loop_start, slot.loop_end = start / 100, end / 100
            b.store.set_slot_loop(index, True)
            b._refresh_buttons()
            self.draw()
            b._save_ui_settings("波形ループ範囲変更時")
