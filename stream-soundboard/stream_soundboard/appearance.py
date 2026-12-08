"""Readable palettes, Tk point sizes, visible keyboard focus and dense layouts."""

from __future__ import annotations

import tkinter as tk
from tkinter import font, ttk


def luminance(color):
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return sum(v * w for v, w in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


def readable(preferred, bg):
    if contrast(preferred, bg) >= 4.5:
        return preferred
    return "#ffffff" if luminance(bg) < 0.179 else "#000000"


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self.after = self.tip = None
        for event in ("<Enter>", "<FocusIn>"):
            widget.bind(event, self.schedule, add="+")
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress>"):
            widget.bind(event, self.hide, add="+")

    def schedule(self, _):
        self.hide()
        self.after = self.widget.after(450, self.show)

    def show(self):
        self.after = None
        w = self.widget
        self.tip = tk.Toplevel(w)
        self.tip.wm_overrideredirect(True)
        self.tip.geometry(f"+{w.winfo_rootx()}+{w.winfo_rooty() + w.winfo_height()}")
        ttk.Label(self.tip, text=self.text, padding=5).pack()

    def hide(self, _=None):
        if self.after is not None:
            self.widget.after_cancel(self.after)
            self.after = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Appearance:
    def __init__(self, board):
        self.board = board
        self.original = {}
        self.fonts = {}
        self.style = ttk.Style(board.root)
        self.style.theme_use("clam")
        self.base_size = font.nametofont("TkDefaultFont").cget("size")
        menu = tk.Menu(board._menubar, tearoff=False)
        state = board.store.state
        self.high = tk.BooleanVar(value=state.contrast)
        self.compact = tk.BooleanVar(value=state.compact)
        self.scale = tk.DoubleVar(value=state.font_scale)
        menu.add_checkbutton(label="高コントラスト", variable=self.high, command=self.update)
        menu.add_checkbutton(label="コンパクト表示", variable=self.compact, command=self.update)
        for label, value in (
            ("文字 85%", 0.85),
            ("文字 100%", 1.0),
            ("文字 125%", 1.25),
            ("文字 150%", 1.5),
        ):
            menu.add_radiobutton(label=label, variable=self.scale, value=value, command=self.update)
        menu.add_separator()
        for name in ("一覧", "パッド", "キュー"):
            menu.add_radiobutton(label=f"本番表示：{name}", variable=board.live_list.view,
                                 value=name, command=board.live_list.change_view)
        menu.add_separator()
        menu.add_command(label="独立ミキサーを開く", command=board.mixer_view.open)
        board._menubar.add_cascade(label="表示", menu=menu)
        for meter in board.performance.meter_labels.values():
            Tooltip(meter, "現在のRMS / 直近のピーク（dBFS）。CLIPは上限超過入力")
        for w in board._kind_buttons:
            Tooltip(w, "BGM / SE の種別を変更")
        for w in board._loop_buttons + list(board._repeat_buttons.values()):
            Tooltip(w, "この音源の繰り返しを切替")
        Tooltip(board.performance.panic, "Esc　音源・予約・フェードをすべて停止。マイクは継続")
        self.apply()

    def update(self):
        s = self.board.store.state
        s.contrast, s.compact, s.font_scale = self.high.get(), self.compact.get(), self.scale.get()
        self.apply()
        self.board.store.save()

    def apply(self):
        board = self.board
        state = board.store.state
        bg = "#080808" if state.contrast else "#1a1d24"
        panel = "#181818" if state.contrast else "#2d3340"
        fg = "#ffffff" if state.contrast else "#edf2f7"
        accent = "#ffe05c" if state.contrast else "#91dbed"
        st = self.style
        st.configure(
            ".",
            background=bg,
            foreground=fg,
            fieldbackground=panel,
            font="TkDefaultFont",
            troughcolor=panel,
            bordercolor="#677282",
            focuscolor=accent,
        )
        for name in (
            "TButton",
            "TCheckbutton",
            "TRadiobutton",
            "TEntry",
            "TCombobox",
            "TSpinbox",
            "Treeview",
        ):
            st.configure(
                name,
                background=panel,
                foreground=fg,
                fieldbackground=panel,
                insertcolor=fg,
                arrowcolor=fg,
                focuscolor=accent,
            )
            st.map(
                name,
                background=[("active", "#39546a")],
                foreground=[("disabled", "#bdc5ce")],
                fieldbackground=[("readonly", panel), ("disabled", panel)],
                bordercolor=[("focus", accent)],
            )
        st.configure("Horizontal.TProgressbar", background=accent, troughcolor=panel)
        st.map(
            "Treeview", background=[("selected", "#39546a")], foreground=[("selected", "#ffffff")]
        )
        font.nametofont("TkDefaultFont").configure(
            size=max(8, round(self.base_size * state.font_scale))
        )
        st.configure(
            "Treeview", rowheight=font.nametofont("TkDefaultFont").metrics("linespace") + 12
        )
        board.root.configure(background=bg)
        self.apply_classic(board.root, bg, panel, fg, accent)
        for index, row in enumerate(board._volume_rows):
            if state.compact:
                row.grid(row=0, column=index, columnspan=1, sticky="ew", padx=2, pady=0)
            else:
                row.grid(row=index, column=0, columnspan=3, sticky="ew", padx=0, pady=1)
        for child, packing in board._preset_rows:
            if state.compact:
                child.pack_forget()
            else:
                child.pack(before=board._transport_frame, **packing)
        self.style_slots()

    def apply_classic(self, parent, bg, panel, fg, accent):
        for w in parent.winfo_children():
            if isinstance(w, (tk.Toplevel, tk.Menu)):
                continue
            if isinstance(w, ttk.Widget):
                self.apply_classic(w, bg, panel, fg, accent)
                continue
            keys = w.keys()
            if w not in self.original:
                self.original[w] = {
                    k: str(w.cget(k)) for k in ("background", "foreground", "font") if k in keys
                }
            original = self.original[w]
            opts = {}
            if "background" in original:
                old = original["background"]
                color = bg if old == "#1a1d24" else old
                if self.board.store.state.contrast and old.startswith("#") and old != "#8c2840":
                    color = (
                        bg
                        if isinstance(w, (tk.Frame, tk.Label, tk.LabelFrame, tk.Canvas))
                        else panel
                    )
                opts["background"] = color
                if "foreground" in original and color.startswith("#"):
                    opts["foreground"] = readable(
                        fg
                        if self.board.store.state.contrast
                        else original["foreground"]
                        if original["foreground"].startswith("#")
                        else fg,
                        color,
                    )
            if "font" in original and original["font"] not in ("TkDefaultFont", "TkMenuFont"):
                desc = original["font"]
                scale = self.board.store.state.font_scale
                if (desc, scale) not in self.fonts:
                    base = font.Font(font=desc)
                    base.configure(size=max(7, round(abs(base.cget("size")) * scale)))
                    self.fonts[desc, scale] = base
                opts["font"] = self.fonts[desc, scale]
            if isinstance(w, (tk.Button, tk.Checkbutton, tk.Scale, tk.Entry, tk.Spinbox)):
                opts.update(
                    highlightthickness=2,
                    highlightcolor=accent,
                    highlightbackground=opts.get("background", bg),
                    takefocus=1,
                )
                if "disabledforeground" in keys:
                    opts["disabledforeground"] = "#c5ccd4"
            if opts:
                w.configure(**opts)
            self.apply_classic(w, bg, panel, fg, accent)

    def style_slots(self):
        board = self.board
        for i, slot in enumerate(board.store.get_slots()):
            button = board._slot_buttons[i]
            text = button.cget("text")
            button.configure(fg=readable("#edf2f7", str(button.cget("bg"))))
            # Keep both type and repeat state readable even in monochrome.
            suffix = f"{slot.kind.upper()} · {'ループ' if slot.loop else '単発'}"
            if slot.shortcut:
                suffix += f" · {slot.shortcut.upper()}"
            if not text.endswith(suffix):
                button.configure(text=f"{text}   {suffix}")
            loop = board._loop_buttons[i]
            loop.configure(fg=readable("#e7edf4", str(loop.cget("bg"))))
