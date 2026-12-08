"""Optional mixer window; shares the board's transport, settings and meters."""
import tkinter as tk
from tkinter import ttk


class MixerView:
    def __init__(self, board):
        self.board = board
        self.window = None

    def open(self):
        if self.window is not None and self.window.winfo_exists():
            self.window.deiconify()
            self.window.lift()
            return
        b = self.board
        win = self.window = tk.Toplevel(b.root)
        win.title("Stream Soundboard — ミキサー")
        win.protocol("WM_DELETE_WINDOW", self.close)
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, textvariable=b.performance.route, wraplength=420).pack(fill="x")
        bank = ttk.Frame(body)
        bank.pack(fill="both", expand=True, pady=8)
        self.labels = {}
        self.bars = {}
        self.sliders = {}
        for i, (name, var, handler) in enumerate((
            ("MIC", b._mic_vol_var, b._on_mic_volume),
            ("BGM", b._bgm_vol_var, b._on_bgm_volume),
            ("SE", b._se_vol_var, b._on_se_volume),
            ("MIX", None, None),
        )):
            bank.columnconfigure(i, weight=1, uniform="channel")
            strip = ttk.LabelFrame(bank, text=name, padding=6)
            strip.grid(row=0, column=i, sticky="nsew", padx=3)
            bank.rowconfigure(0, weight=1)
            label = ttk.Label(strip, text="無音", anchor="center")
            label.pack(fill="x")
            self.labels[name] = label
            bar = ttk.Progressbar(strip, orient="vertical", maximum=60, length=135)
            bar.pack(side="left", expand=True, fill="y", padx=3)
            self.bars[name] = bar
            if var is not None:
                slider = tk.Scale(strip, from_=100, to=0, resolution=1,
                                  orient="vertical", variable=var, command=handler,
                                  showvalue=False, length=135)
                slider.pack(side="left", expand=True, fill="y")
                self.sliders[name] = slider
                ttk.Label(strip, textvariable=var, width=3).pack(side="bottom")
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        self.mute = ttk.Checkbutton(buttons, text="マイクミュート", variable=b._mic_mute_var,
                                    command=b._toggle_mic_mute)
        self.mute.pack(side="left")
        ttk.Button(buttons, text="BGM停止", command=lambda: b._stop_kind("bgm")).pack(side="left")
        ttk.Button(buttons, text="SE停止", command=lambda: b._stop_kind("se")).pack(side="left")
        self.panic = ttk.Button(body, text="全音源 即時停止 Esc", command=b.performance.panic_stop)
        self.panic.pack(fill="x", pady=(6, 0))
        win.bind("<Escape>", self.emergency)
        self.refresh()

    def emergency(self, _event=None):
        self.board.performance.panic_stop()
        return "break"

    def refresh(self):
        if self.window is None or not self.window.winfo_exists():
            return
        # Meters.read resets peak hold: mirror the existing UI, never read twice.
        performance = self.board.performance
        for name, label in self.labels.items():
            label.configure(text=performance.meter_labels[name].cget("text").removeprefix(name).strip())
            self.bars[name]["value"] = performance.bars[name]["value"]

    def close(self):
        win, self.window = self.window, None
        if win is not None and win.winfo_exists():
            win.destroy()
