"""配信向けサウンドボードGUI。

- マイク入力 + BGM/SE を仮想出力へミックス
- リスナー別に BGM と SE を分け、各20スロット
- 各スロットに説明欄がある
- BGM と SE は再生・停止・シーク・繰り返しが別
- 左クリック: 再生（確認ダイアログは設定次第）
- ドラッグ: BGM / SE の枠を並べ替え。区画をまたいでも移せる
- 右クリック: 音声割当 / ラベル変更 / 説明 / 削除
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import TYPE_CHECKING, Optional

from stream_soundboard.audio_devices import (
    DeviceInfo,
    find_device_by_name,
    get_default_input_device,
    get_default_output_device,
    list_input_devices,
    list_output_devices,
    reset_portaudio,
)
from stream_soundboard.appearance import Appearance
from stream_soundboard.mixer_view import MixerView
from stream_soundboard.live_list import LiveSlots
from stream_soundboard.edit_actions import EditActions
from stream_soundboard.waveform import WaveformView
from stream_soundboard.audio_cache import AudioCache
from stream_soundboard.audio_settings import show_audio_settings
from stream_soundboard.show_controls import ShowControls
from stream_soundboard.sound_library import SoundLibrary
from stream_soundboard.performance import ConnectedRoute, PerformancePanel, preparation_only
from stream_soundboard.audio_mixer import AudioMixer, AudioMixerError
from stream_soundboard.audio_player import AudioPlayer, AudioPlayerError
from stream_soundboard.config_store import PRESET_COUNT, SLOT_COUNT, ConfigStore
from stream_soundboard.voice_changer import VOICE_PRESETS
from stream_soundboard.help_content import (
    HELP_TOPICS,
    VB_CABLE_URL,
)

if TYPE_CHECKING:
    pass


WINDOW_WIDTH = 760
WINDOW_HEIGHT = 1040
FADE_OUT_SECONDS = 2.0
PRESET_FADE_SECONDS = 1.0
PRESET_FADE_INTERVAL_MS = 50
SEEK_MAX = 1000
LOOP_ON_BG = "#2f6b4f"
LOOP_OFF_BG = "#2a3140"
DRAG_THRESHOLD = 8
MONITOR_OFF = "（なし）"
READ_ONLY_WARNING = "設定は読み取り専用です。今回の変更は保存されません。"
AUDIO_FILETYPES = [
    ("音声ファイル", "*.wav *.mp3 *.m4a *.aac *.ogg *.flac *.wma"),
    ("WAV", "*.wav"),
    ("MP3", "*.mp3"),
    ("すべて", "*.*"),
]
BG = "#1a1d24"
FG = "#c8cdd6"
FG_DIM = "#7a8494"
BTN_BG = "#2d3340"


class StreamSoundboardWidget:
    """縦長サウンドボードウィジェット。"""

    def __init__(
        self,
        root: tk.Tk,
        store: ConfigStore,
        player: Optional[AudioPlayer] = None,
        mixer: Optional[AudioMixer] = None,
        cache=None,
        *,
        background_startup=False,
        safe_startup=False,
        startup_done=None,
        record_diagnostic=None,
    ):
        self.root = root
        self.store = store
        self._background_startup = background_startup
        self._safe_startup = safe_startup
        self._startup_done = startup_done
        self._record_diagnostic = record_diagnostic
        self._startup_pending = None
        self._startup_results = queue.SimpleQueue()
        self._startup_closed = threading.Event()
        self._startup_after = None
        self._connected_audio_route: ConnectedRoute | None = None
        self._output_fallback: tuple[str, str] | None = None
        self.mixer = mixer or AudioMixer()
        self.player = player or AudioPlayer(
            mixer=self.mixer,
            volume=store.state.playback_volume,
        )
        self.player.set_mixer(self.mixer)
        self.mixer.set_bgm_volume(store.state.bgm_volume)
        self.mixer.set_se_volume(store.state.se_volume)

        self._listener_var = tk.StringVar(value=store.state.current_listener)
        self._status_text = "準備完了"
        self._settings_warning = ""
        self._pending_setting_saves: dict[str, str] = {}
        self._status_var = tk.StringVar(value=self._status_text)
        self._always_on_top_var = tk.BooleanVar(value=store.state.always_on_top)
        self._mix_enabled_var = tk.BooleanVar(value=store.state.mix_enabled)
        self._confirm_var = tk.BooleanVar(value=store.state.confirm_before_play)
        self._bgm_repeat_var = tk.BooleanVar(value=store.state.bgm_repeat)
        self._se_repeat_var = tk.BooleanVar(value=store.state.se_repeat)
        self._mic_mute_var = tk.BooleanVar(value=False)
        self._vol_guard = False
        self._volume_fades: dict[str, dict] = {}
        self._volume_fade_after: str | None = None
        self._mic_vol_var = tk.IntVar(value=self._percent(store.state.mic_volume))
        self._mic_gain_var = tk.IntVar(value=int(round(store.current_mic_gain_db())))
        self._bgm_vol_var = tk.IntVar(value=self._percent(store.state.bgm_volume))
        self._se_vol_var = tk.IntVar(value=self._percent(store.state.se_volume))
        self._voice_var = tk.BooleanVar(value=store.state.voice_enabled)
        self._voice_semi_var = tk.IntVar(value=int(round(store.state.voice_semitones)))
        self._voice_formant_var = tk.IntVar(value=int(round(store.state.voice_formant)))
        self._input_var = tk.StringVar(value="")
        self._output_var = tk.StringVar(value="")
        self._monitor_var = tk.StringVar(value="")
        self._remember_device_choices()
        self._slot_buttons: list[tk.Button] = []
        self._kind_buttons: list[tk.Button] = []
        self._loop_buttons: list[tk.Button] = []
        self._volume_vars: list[tk.IntVar] = []
        self._volume_spins: list[tk.Spinbox] = []
        self._description_vars: list[tk.StringVar] = []
        self._description_entries: list[tk.Entry] = []
        self._end_description_vars: list[tk.StringVar] = []
        self._end_description_entries: list[tk.Entry] = []
        self._section_frame: tk.LabelFrame | None = None
        self._slot_canvas: tk.Canvas | None = None
        self._slot_window: int | None = None
        self._slot_hit_targets: dict[tk.Widget, int] = {}
        self._press: tuple[int, int, int] | None = None
        self._drag_active = False
        self._drag_index: int | None = None
        self._drop_target: int | None = None
        self._preset_buttons: dict[str, list[tk.Button]] = {"bgm": [], "se": []}
        self._voice_buttons: list[tk.Button] = []
        self._context_index: Optional[int] = None
        self._desc_guard = False
        self._slot_vol_guard = False
        self._preset_context_kind: Optional[str] = None
        self._preset_context_index: Optional[int] = None
        self._armed_slot: dict[str, int] = {}
        self._playing_slots: dict[str, int] = {}
        self._fading: dict[str, bool] = {"bgm": False, "se": False}
        self._queued_play: dict[str, dict] = {}
        self._switch_after: dict[str, str | None] = {"bgm": None, "se": None}
        self._seek_drag: dict[str, bool] = {"bgm": False, "se": False}
        self._seek_guard: dict[str, bool] = {"bgm": False, "se": False}
        self._seek_vars: dict[str, tk.DoubleVar] = {
            "bgm": tk.DoubleVar(value=0),
            "se": tk.DoubleVar(value=0),
        }
        self._seek_scales: dict[str, tk.Scale] = {}
        self._seek_labels: dict[str, tk.Label] = {}
        self._repeat_buttons: dict[str, tk.Button] = {}
        self._poll_after: str | None = None
        self._input_devices: list[DeviceInfo] = []
        self._output_devices: list[DeviceInfo] = []

        self._finished_events = queue.SimpleQueue()
        self._preview_token = 0
        self._preview_ticket = None
        self._edit_widgets = []
        self._help_windows: list[tk.Toplevel] = []

        self.cache = cache if cache is not None else AudioCache()
        self._setup_window()
        self._build_menu()
        self._build_ui()
        self.performance = PerformancePanel(self)
        self.show = ShowControls(self)
        self.wave = WaveformView(self, self.performance.frame)
        self.editing = EditActions(self)
        self.mixer_view = MixerView(self)
        self.appearance = Appearance(self)
        self.performance.install_keys()
        self.root.bind("<Configure>", self._schedule_layout, add="+")
        self.root.bind("<FocusIn>", self._reveal_control, add="+")
        self._schedule_layout()
        self.library.bind_drop()
        self._menubar.add_command(label="音声処理", command=lambda: show_audio_settings(self))
        self.mixer.dynamics.settings = self.store.state.dynamics
        self.mixer.mic_effects.settings = self.store.state.mic_effects
        self._refresh_listener_combo()
        self._refresh_buttons()
        self._apply_always_on_top()
        self._apply_voice_to_mixer()
        # デバイス列挙（~1s）は初回描画後に回し、ウィンドウ表示を優先する
        self._input_var.set("読込中…")
        self._output_var.set("読込中…")
        self._monitor_var.set("読込中…")
        self._set_status("起動中…")
        # Allow the first paint before touching audio devices. Production runs
        # use a worker; synchronous mode is retained for deterministic GUI tests.
        if self._background_startup:
            self.root.after(100, self._deferred_startup)
        else:
            self.root.after_idle(self._deferred_startup)
        self.root.after_idle(self._fit_slot_areas)
        self._poll_after = self.root.after(100, self._poll_transport)

    def _setup_window(self) -> None:
        self.root.title("Stream Soundboard")
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "StreamSoundboard.ico"
        if icon_path.is_file():
            try:
                self.root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass  # Windows ICO is not supported by every Tk platform.
        self.root.minsize(min(520,self.root.winfo_screenwidth()), min(480,self.root.winfo_screenheight()))
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.update_idletasks()
        screen_w = int(self.root.winfo_screenwidth())
        screen_h = int(self.root.winfo_screenheight())
        desired = self.store.state.window_size or [WINDOW_WIDTH, WINDOW_HEIGHT]
        width = max(320, min(desired[0], screen_w-16))
        height = max(360, min(desired[1], screen_h-64))
        x = max(0, screen_w - width - 16)
        self.root.geometry(f"{width}x{height}+{x}+16")

    def _build_menu(self) -> None:
        """メニューバー（ヘルプ）を構築。"""
        menubar = tk.Menu(self.root)
        help_menu = tk.Menu(menubar, tearoff=0)
        for label, title, body in HELP_TOPICS:
            help_menu.add_command(
                label=label,
                command=lambda t=title, b=body: self._show_help_window(t, b),
            )
        help_menu.add_separator()
        help_menu.add_command(
            label="VB-CABLEのサイトを開く",
            command=self._open_vb_cable_site,
        )
        menubar.add_cascade(label="ヘルプ", menu=help_menu)
        self.root.config(menu=menubar)
        self._menubar = menubar
        self._help_menu = help_menu

    def _open_vb_cable_site(self) -> None:
        """VB-CABLE 公式ページをブラウザで開く。"""
        try:
            webbrowser.open(VB_CABLE_URL)
            self._set_status("VB-CABLEサイトを開きました")
        except Exception as exc:
            messagebox.showerror(
                "開けませんでした",
                f"ブラウザを開けませんでした。\n{VB_CABLE_URL}\n\n{exc}",
                parent=self.root,
            )

    def _show_help_window(self, title: str, body: str) -> None:
        """スクロール可能なヘルプウィンドウを表示。"""
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("420x520")
        win.minsize(320, 360)
        win.configure(bg=BG)
        win.transient(self.root)

        header = tk.Frame(win, bg=BG)
        header.pack(fill="x", padx=10, pady=(10, 4))
        tk.Label(
            header,
            text=title,
            fg="#e8ecf2",
            bg=BG,
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        ).pack(fill="x")

        frame = tk.Frame(win, bg=BG)
        frame.pack(fill="both", expand=True, padx=10, pady=4)

        text = tk.Text(
            frame,
            wrap="word",
            bg="#12151c",
            fg=FG,
            insertbackground=FG,
            relief="flat",
            font=("Segoe UI", 9),
            padx=8,
            pady=8,
            highlightthickness=0,
        )
        scroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", body)
        text.configure(state="disabled")

        footer = tk.Frame(win, bg=BG)
        footer.pack(fill="x", padx=10, pady=(4, 10))
        if "VB-CABLE" in title or "初期設定" in title:
            tk.Button(
                footer,
                text="VB-CABLEのサイトを開く",
                command=self._open_vb_cable_site,
                bg="#2a4050",
                fg="#e8ecf2",
                relief="flat",
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(side="left")
        tk.Button(
            footer,
            text="閉じる",
            command=win.destroy,
            bg=BTN_BG,
            fg="#e8ecf2",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side="right")

        self._help_windows.append(win)
        win.protocol(
            "WM_DELETE_WINDOW",
            lambda w=win: self._on_help_close(w),
        )

    def _on_help_close(self, win: tk.Toplevel) -> None:
        if win in self._help_windows:
            self._help_windows.remove(win)
        win.destroy()

    def _label(self, parent, text: str, **kw) -> tk.Label:
        opts = {"fg": FG, "bg": BG, "font": ("Segoe UI", 9), "anchor": "w"}
        opts.update(kw)
        return tk.Label(parent, text=text, **opts)

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 3}
        # Reserve a separate viewport for controls so they cannot consume the list.
        self._layout_pending = False
        self._controls_view = tk.Frame(self.root, bg=BG)
        self._controls_view.pack(fill="both", expand=True)
        self._controls_view.columnconfigure(0, weight=1)
        self._controls_view.rowconfigure(0, weight=1)
        self._controls_canvas = tk.Canvas(self._controls_view, bg=BG, bd=0,
                                          highlightthickness=0, height=120, width=1)
        self._controls_canvas.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(self._controls_view, orient="vertical",
                                 command=self._controls_canvas.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        self._controls_horizontal = ttk.Scrollbar(self._controls_view, orient="horizontal",
                                                  command=self._controls_canvas.xview)
        self._controls_horizontal.grid(row=1, column=0, sticky="ew")
        self._controls_canvas.configure(yscrollcommand=vertical.set,
                                        xscrollcommand=self._controls_horizontal.set)
        self._controls_inner = tk.Frame(self._controls_canvas, bg=BG)
        self._controls_window = self._controls_canvas.create_window(
            (0, 0), window=self._controls_inner, anchor="nw")
        for w in (self._controls_inner, self._controls_canvas):
            w.bind("<Configure>", self._schedule_layout, add="+")
        self.root.bind("<MouseWheel>", self._scroll_controls, add="+")
        self.root.bind("<Button-4>", self._scroll_controls, add="+")
        self.root.bind("<Button-5>", self._scroll_controls, add="+")

        # --- リスナー（常に表示） ---
        header = self._profile_header = tk.Frame(self._controls_inner, bg=BG)
        header.pack(fill="x", **pad)
        self._label(header, "プロファイル（作品・企画・リスナー）").pack(fill="x")
        row = tk.Frame(header, bg=BG)
        row.pack(fill="x", pady=(2, 0))
        self.listener_combo = ttk.Combobox(
            row, textvariable=self._listener_var, state="readonly", width=14
        )
        self.listener_combo.pack(side="left", fill="x", expand=True)
        self.listener_combo.bind("<<ComboboxSelected>>", self._on_listener_selected)
        for text, cmd in (("+", self._add_listener), ("−", self._remove_listener)):
            button = tk.Button(
                row,
                text=text,
                width=3,
                command=cmd,
                bg=BTN_BG,
                fg="#e8ecf2",
                relief="flat",
                cursor="hand2",
            )
            self._edit_widgets.append(button)
            button.pack(side="left", padx=(4 if text == "+" else 2, 0))

        self._settings_toggle = tk.Button(
            self._controls_inner,
            text="設定を表示",
            command=self._toggle_settings,
            bg=BTN_BG,
            fg="#c8cdd6",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI", 8),
            anchor="w",
            padx=8,
        )
        self._settings_toggle.pack(fill="x", padx=10, pady=(0, 2))

        # 機器とボイスチェンジはたたんでおき、音声の選択欄を広くする
        self._settings_frame = tk.Frame(self._controls_inner, bg=BG)

        # --- ミックスデバイス ---
        devices = tk.Frame(self._settings_frame, bg=BG)
        devices.pack(fill="x", pady=(0, 4))

        self._label(devices, "マイク入力").pack(fill="x")
        self.input_combo = ttk.Combobox(
            devices, textvariable=self._input_var, state="readonly", width=28
        )
        self.input_combo.pack(fill="x", pady=(1, 4))
        self.input_combo.bind("<<ComboboxSelected>>", self._on_devices_changed)

        mic_row = tk.Frame(devices, bg=BG)
        mic_row.pack(fill="x", pady=(0, 4))
        self._mic_type_buttons: dict[str, tk.Button] = {}
        for key, label in (("condenser", "コンデンサー"), ("dynamic", "ダイナミック")):
            btn = tk.Button(
                mic_row,
                text=label,
                font=("Segoe UI", 8),
                relief="flat",
                bd=0,
                padx=6,
                pady=2,
                cursor="hand2",
                command=lambda k=key: self._on_mic_type(k),
            )
            btn.pack(side="left", padx=(0, 4))
            self._mic_type_buttons[key] = btn
        tk.Label(
            mic_row, text="入力ゲイン", fg=FG_DIM, bg=BG, font=("Segoe UI", 8)
        ).pack(side="left", padx=(6, 0))
        gain_spin = tk.Spinbox(
            mic_row,
            from_=0,
            to=36,
            increment=1,
            textvariable=self._mic_gain_var,
            width=3,
            command=self._on_mic_gain,
            bg=BTN_BG,
            fg="#e8ecf2",
            buttonbackground=BTN_BG,
            insertbackground="#e8ecf2",
            relief="flat",
            justify="right",
            font=("Segoe UI", 9),
        )
        gain_spin.pack(side="left", padx=(4, 0))
        gain_spin.bind("<Return>", lambda e: self._on_mic_gain())
        gain_spin.bind("<FocusOut>", lambda e: self._on_mic_gain())
        tk.Label(mic_row, text="dB", fg=FG_DIM, bg=BG, font=("Segoe UI", 8)).pack(
            side="left", padx=(2, 0)
        )
        self._refresh_mic_type_buttons()

        self._label(devices, "ミックス出力（仮想ケーブル推奨）").pack(fill="x")
        self.output_combo = ttk.Combobox(
            devices, textvariable=self._output_var, state="readonly", width=28
        )
        self.output_combo.pack(fill="x", pady=(1, 2))
        self.output_combo.bind("<<ComboboxSelected>>", self._on_devices_changed)

        self._label(devices, "自分へのモニター（アプリ音だけ）").pack(fill="x")
        self.monitor_combo = ttk.Combobox(
            devices, textvariable=self._monitor_var, state="readonly", width=28
        )
        self.monitor_combo.pack(fill="x", pady=(1, 2))
        self.monitor_combo.bind("<<ComboboxSelected>>", self._on_devices_changed)

        dev_btns = tk.Frame(devices, bg=BG)
        dev_btns.pack(fill="x", pady=(4, 0))
        tk.Button(
            dev_btns,
            text="再読込",
            command=self._refresh_device_lists,
            bg=BTN_BG,
            fg="#e8ecf2",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI", 8),
        ).pack(side="left")
        tk.Button(
            dev_btns,
            text="ミックス開始",
            command=self._start_mix,
            bg="#2a4050",
            fg="#e8ecf2",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(4, 0))
        tk.Button(
            dev_btns,
            text="停止",
            command=self._stop_mix,
            bg="#4a3038",
            fg="#f0d0d8",
            relief="flat",
            cursor="hand2",
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(4, 0))

        # --- 再生中に使う操作 ---
        self._live_controls = tk.Frame(self._controls_inner, bg=BG)
        self._live_controls.pack(fill="x", **pad)
        opts = self._live_controls

        check_row = self._options_row = tk.Frame(opts, bg=BG)
        check_row.pack(fill="x")
        for text, var, cmd in (
            ("最前面", self._always_on_top_var, self._toggle_always_on_top),
            ("ミックス", self._mix_enabled_var, self._toggle_mix_enabled),
            ("再生確認", self._confirm_var, self._toggle_confirm),
            ("ミュート", self._mic_mute_var, self._toggle_mic_mute),
        ):
            button = tk.Checkbutton(
                check_row,
                text=text,
                variable=var,
                command=cmd,
                fg=FG,
                bg=BG,
                selectcolor=BTN_BG,
                activebackground=BG,
                activeforeground="#e8ecf2",
                font=("Segoe UI", 8),
            )
            button.pack(side="left", padx=(0, 6))
            if text in ("ミックス", "再生確認"):
                self._edit_widgets.append(button)

        volume_bank = self._volume_bank = tk.Frame(opts, bg=BG)
        volume_bank.pack(fill="x", pady=(2, 0))
        volume_bank.columnconfigure((0, 1, 2), weight=1, uniform="level")
        self._volume_rows = []
        for label, var, handler in (
            ("マイク", self._mic_vol_var, self._on_mic_volume),
            ("BGM", self._bgm_vol_var, self._on_bgm_volume),
            ("SE", self._se_vol_var, self._on_se_volume),
        ):
            vol_row = tk.Frame(volume_bank, bg=BG)
            self._volume_rows.append(vol_row)
            tk.Label(
                vol_row, text=label, fg=FG_DIM, bg=BG, font=("Segoe UI", 8), width=4
            ).pack(side="left")
            slider = tk.Scale(
                vol_row,
                length=48,
                from_=0,
                to=100,
                resolution=1,
                orient="horizontal",
                variable=var,
                command=handler,
                bg=BG,
                fg=FG,
                highlightthickness=0,
                troughcolor=BTN_BG,
                showvalue=False,
            )
            spin = tk.Spinbox(
                vol_row,
                from_=0,
                to=100,
                increment=1,
                textvariable=var,
                width=3,
                command=handler,
                bg=BTN_BG,
                fg="#e8ecf2",
                buttonbackground=BTN_BG,
                insertbackground="#e8ecf2",
                relief="flat",
                justify="right",
                font=("Segoe UI", 9),
            )
            spin.pack(side="right", padx=(2, 0))
            slider.pack(side="left", fill="x", expand=True, padx=(2, 0))
            spin.bind("<Return>", lambda e, fn=handler: self._on_volume_entry(e, fn))
            spin.bind("<FocusOut>", lambda e, fn=handler: self._on_volume_entry(e, fn))

        voice = self._voice_frame = tk.Frame(self._live_controls, bg=BG)
        voice.pack(fill="x", pady=(4, 0))
        voice_top = tk.Frame(voice, bg=BG)
        voice_top.pack(fill="x")
        tk.Checkbutton(
            voice_top,
            text="ボイスチェンジ",
            variable=self._voice_var,
            command=self._toggle_voice,
            fg=FG,
            bg=BG,
            selectcolor=BTN_BG,
            activebackground=BG,
            activeforeground="#e8ecf2",
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 4))
        for key, label, _semi, _formant, _mode, _enabled in VOICE_PRESETS:
            btn = tk.Button(
                voice_top,
                text=label,
                font=("Segoe UI", 8),
                bg="#2a3140",
                fg="#8a93a3",
                activebackground="#3d4660",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                padx=4,
                pady=2,
                cursor="hand2",
                command=lambda k=key: self._apply_voice_preset(k),
            )
            btn.pack(side="left", fill="x", expand=True, padx=(0 if key == "off" else 3, 0))
            self._voice_buttons.append(btn)
        voice_sliders = tk.Frame(voice, bg=BG)
        voice_sliders.pack(fill="x", pady=(2, 0))
        voice_sliders.columnconfigure((0, 1), weight=1, uniform="voice")
        for column, (label, var, handler, unit) in enumerate(
            (
                ("音程", self._voice_semi_var, self._on_voice_semitones, "半音"),
                ("声質", self._voice_formant_var, self._on_voice_formant, "太↔細"),
            )
        ):
            cell = tk.Frame(voice_sliders, bg=BG)
            cell.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 8, 0))
            tk.Label(cell, text=label, fg=FG_DIM, bg=BG, font=("Segoe UI", 8)).pack(side="left")
            tk.Scale(
                cell,
                from_=-12,
                to=12,
                resolution=1,
                orient="horizontal",
                variable=var,
                command=handler,
                bg=BG,
                fg=FG,
                highlightthickness=0,
                troughcolor=BTN_BG,
                showvalue=False,
            ).pack(side="left", fill="x", expand=True, padx=(4, 0))
            spin = tk.Spinbox(
                cell,
                from_=-12,
                to=12,
                increment=1,
                textvariable=var,
                width=3,
                command=handler,
                bg=BTN_BG,
                fg="#e8ecf2",
                buttonbackground=BTN_BG,
                insertbackground="#e8ecf2",
                relief="flat",
                justify="right",
                font=("Segoe UI", 9),
            )
            spin.pack(side="left", padx=(4, 0))
            spin.bind("<Return>", lambda e, fn=handler: fn())
            spin.bind("<FocusOut>", lambda e, fn=handler: fn())
            tk.Label(cell, text=unit, fg=FG_DIM, bg=BG, font=("Segoe UI", 8)).pack(
                side="left", padx=(2, 0)
            )
        self._refresh_voice_buttons()

        preset_start = len(self._live_controls.pack_slaves())
        self._label(
            self._live_controls, "音量パターン（クリックで適用 / 右クリックで記録）"
        ).pack(fill="x", pady=(8, 0))
        self._preset_menu = tk.Menu(self.root, tearoff=0)
        self._preset_menu.add_command(
            label="現在の音量を記録", command=self._menu_record_preset
        )
        self._preset_menu.add_command(
            label="名前を変更…", command=self._menu_rename_preset
        )
        self._preset_menu.add_separator()
        self._preset_menu.add_command(label="記録を消す", command=self._menu_clear_preset)
        for kind, title in (("bgm", "BGM"), ("se", "SE")):
            preset_row = tk.Frame(self._live_controls, bg=BG)
            preset_row.pack(fill="x", pady=(2, 0))
            tk.Label(
                preset_row,
                text=title,
                fg=FG,
                bg=BG,
                font=("Segoe UI", 9),
                width=4,
                anchor="w",
            ).pack(side="left")
            for i in range(PRESET_COUNT):
                btn = tk.Button(
                    preset_row,
                    text=str(i + 1),
                    font=("Segoe UI", 8),
                    bg="#2a3140",
                    fg="#8a93a3",
                    activebackground="#3d4660",
                    activeforeground="#ffffff",
                    relief="flat",
                    bd=0,
                    padx=4,
                    pady=4,
                    cursor="hand2",
                    command=lambda idx=i, k=kind: self._apply_volume_preset(k, idx),
                )
                btn.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 3, 0))
                btn.bind(
                    "<Button-3>",
                    lambda e, idx=i, k=kind: self._on_preset_right_click(e, k, idx),
                )
                btn.bind(
                    "<Button-2>",
                    lambda e, idx=i, k=kind: self._on_preset_right_click(e, k, idx),
                )
                self._preset_buttons[kind].append(btn)
        self._refresh_preset_buttons()

        self._preset_rows = [(w, {k:v for k,v in w.pack_info().items() if k != "in"})
                             for w in self._live_controls.pack_slaves()[preset_start:]]
        transport = self._transport_frame = tk.Frame(self._live_controls, bg=BG)
        transport.pack(fill="x", pady=(4, 0))
        for kind, title, repeat_cmd in (
            ("bgm", "BGM", self._toggle_bgm_repeat),
            ("se", "SE", self._toggle_se_repeat),
        ):
            row = tk.Frame(transport, bg=BG)
            row.pack(fill="x", pady=(4, 0))
            tk.Label(
                row, text=title, fg=FG, bg=BG, font=("Segoe UI", 9), width=4, anchor="w"
            ).pack(side="left")
            tk.Button(
                row,
                text="再生",
                command=lambda k=kind: self._play_kind(k),
                bg="#2a4050",
                fg="#e8ecf2",
                relief="flat",
                cursor="hand2",
                font=("Segoe UI", 9),
                width=6,
            ).pack(side="left", padx=(4, 0))
            tk.Button(
                row,
                text="停止",
                command=lambda k=kind: self._stop_kind(k),
                bg="#4a3038",
                fg="#f0d0d8",
                relief="flat",
                cursor="hand2",
                font=("Segoe UI", 9),
                width=6,
            ).pack(side="left", padx=(4, 0))
            repeat_btn = tk.Button(
                row,
                text="↻",
                command=repeat_cmd,
                font=("Segoe UI Symbol", 13),
                relief="flat",
                bd=0,
                width=2,
                cursor="hand2",
            )
            repeat_btn.pack(side="left", padx=(4, 0))
            self._repeat_buttons[kind] = repeat_btn
            time_label = tk.Label(
                row,
                text="0:00 / 0:00",
                fg=FG_DIM,
                bg=BG,
                font=("Segoe UI", 8),
                width=12,
                anchor="e",
            )
            time_label.pack(side="right")
            self._seek_labels[kind] = time_label
            scale = tk.Scale(
                row,
                from_=0,
                to=SEEK_MAX,
                orient="horizontal",
                showvalue=False,
                variable=self._seek_vars[kind],
                command=lambda value, k=kind: self._on_seek_moved(k, value),
                bg=BG,
                fg=FG_DIM,
                troughcolor="#2a3140",
                activebackground="#8eb4d4",
                highlightthickness=0,
                bd=0,
                sliderlength=12,
                width=10,
                cursor="hand2",
            )
            scale.pack(side="left", fill="x", expand=True, padx=(8, 4))
            scale.bind("<ButtonPress-1>", lambda _e, k=kind: self._begin_seek(k))
            scale.bind("<ButtonRelease-1>", lambda _e, k=kind: self._end_seek(k))
            self._seek_scales[kind] = scale
            self._paint_repeat(kind)

        # --- スロット（40枠。先頭アイコンで BGM / SE を区別） ---
        body = self._layout_body = tk.Frame(self._controls_inner, bg=BG, height=320)
        body.pack(fill="both", expand=True, padx=10, pady=4)
        body.pack_propagate(False)

        self._context_menu = tk.Menu(self.root, tearoff=0)
        self._context_menu.add_command(
            label="音声ファイルを割り当て…", command=self._menu_assign
        )
        self._context_menu.add_command(
            label="ラベルを変更…", command=self._menu_rename
        )
        self._context_menu.add_command(
            label="説明を編集…", command=self._menu_edit_description
        )
        self._context_menu.add_command(label="BGMにする", command=self._menu_set_bgm)
        self._context_menu.add_command(label="SEにする", command=self._menu_set_se)
        self._context_menu.add_command(label="ループを切り替える", command=self._menu_toggle_loop)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="割当を削除", command=self._menu_clear)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="再生を停止", command=self._stop_playback)

        self.library = SoundLibrary(self, body, self.cache)
        self._build_slot_list(body)
        self.live_list = LiveSlots(self, body)

        footer = self._layout_footer = tk.Frame(self.root, bg=BG)
        footer.pack(side="bottom", before=self._controls_view, fill="x", padx=10, pady=(0, 4))
        tk.Label(
            footer,
            textvariable=self._status_var,
            fg=FG_DIM,
            bg=BG,
            font=("Segoe UI", 8),
            anchor="w",
            wraplength=WINDOW_WIDTH - 24,
        ).pack(fill="x")


    def _schedule_layout(self, _event=None) -> None:
        if not self._layout_pending:
            self._layout_pending = True
            self.root.after_idle(self._resize_controls)

    def _resize_controls(self) -> None:
        self._layout_pending = False
        canvas = self._controls_canvas
        if not canvas.winfo_exists():
            return
        width = max(1, canvas.winfo_width())
        # Keep a usable width for the densely packed transport and mixer controls.
        # Derive width from viewport and font scale, not wrapped children's
        # requested widths, which can feed back into the geometry calculation.
        content_width = max(width, round(640 * self.store.state.font_scale))
        if int(float(canvas.itemcget(self._controls_window, "width"))) != content_width:
            canvas.itemconfigure(self._controls_window, width=content_width)
        if content_width > width:
            if not self._controls_horizontal.winfo_manager():
                self._controls_horizontal.grid()
        elif self._controls_horizontal.winfo_manager():
            self._controls_horizontal.grid_remove()

        # The page retains its natural height, including the sound library.
        # Grow the list on tall displays; on short displays scroll the whole page.
        body = self._layout_body
        minimum_body = max(320, round(280 * self.store.state.font_scale))
        other_height = max(0, self._controls_inner.winfo_reqheight() - body.winfo_reqheight())
        body_height = max(minimum_body, canvas.winfo_height() - other_height)
        if int(body.cget("height")) != body_height:
            body.configure(height=body_height)
        content_height = max(canvas.winfo_height(), other_height + body_height)
        region = (0, 0, content_width, content_height)
        if tuple(map(int, canvas.tk.splitlist(canvas.cget("scrollregion")))) != region:
            canvas.configure(scrollregion=region)
        if int(float(canvas.itemcget(self._controls_window, "height"))) != content_height:
            canvas.itemconfigure(self._controls_window, height=content_height)

    def _scroll_controls(self, event):
        # Scroll the list first when hovered, then the whole page at its edges.
        delta = getattr(event, "delta", 0)
        steps = -1 if getattr(event, "num", 0) == 4 else 1 if getattr(event, "num", 0) == 5 else int(-delta / 120)
        if not steps:
            return
        target = event.widget
        while target is not None and target is not self._controls_inner:
            if target is self._slot_canvas:
                first, last = target.yview()
                if (steps < 0 and first > 0) or (steps > 0 and last < 1):
                    target.yview_scroll(steps, "units")
                    return "break"
            target = getattr(target, "master", None)
        if target is self._controls_inner or event.widget is self._controls_canvas:
            self._controls_canvas.yview_scroll(steps, "units")
            return "break"

    def _reveal_control(self, event) -> None:
        # Keyboard traversal must not land on an invisible control.
        w = event.widget
        parent = w
        while parent is not None and parent is not self._controls_inner:
            parent = getattr(parent, "master", None)
        if parent is None or w is self._controls_inner:
            return
        canvas = self._controls_canvas
        for axis, position, size, extent, view in (
            ("x", w.winfo_rootx() - self._controls_inner.winfo_rootx(),
             w.winfo_width(), self._controls_inner.winfo_width(), canvas.winfo_width()),
            ("y", w.winfo_rooty() - self._controls_inner.winfo_rooty(),
             w.winfo_height(), self._controls_inner.winfo_height(), canvas.winfo_height()),
        ):
            if extent <= view:
                continue
            current = getattr(canvas, axis + "view")()[0] * extent
            if position < current or position + size > current + view:
                offset = position if position < current else position + size - view
                getattr(canvas, axis + "view_moveto")(max(0, offset) / extent)

    def _build_slot_list(self, parent: tk.Frame) -> None:
        """スロットを1つの一覧にする。先頭のアイコンで BGM と SE を切り替える。"""
        section = tk.LabelFrame(
            parent,
            text=f"音声  0/{SLOT_COUNT}",
            bg=BG,
            fg="#c5d0e0",
            font=("Segoe UI", 9, "bold"),
            labelanchor="nw",
            bd=1,
            relief="solid",
            highlightthickness=0,
        )
        section.pack(fill="both", expand=True, pady=(6, 0))
        self._section_frame = section

        canvas = tk.Canvas(section, bg=BG, highlightthickness=0, bd=0, height=160)
        scroll = ttk.Scrollbar(section, orient="vertical", command=canvas.yview)
        self._slot_horizontal = ttk.Scrollbar(section, orient="horizontal", command=canvas.xview)
        inner = tk.Frame(canvas, bg=BG)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner(_event: object = None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_canvas(event: tk.Event) -> None:
            self._fit_slot_areas()

        inner.bind("<Configure>", _on_inner)
        canvas.bind("<Configure>", _on_canvas)
        canvas.configure(yscrollcommand=scroll.set, xscrollcommand=self._slot_horizontal.set)
        self._slot_horizontal.pack(side="bottom", fill="x")
        scroll.pack(side="right", fill="y", pady=4)
        canvas.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=4)
        self._slot_canvas = canvas
        self._slot_window = window_id

        header = self._slot_header = tk.Frame(inner, bg=BG)
        header.pack(fill="x", pady=(0, 2))
        self._slot_rows = []
        header.columnconfigure(3, weight=3)
        header.columnconfigure(5, weight=2)
        tk.Label(
            header, text="種別", fg=FG_DIM, bg=BG, font=("Segoe UI", 8), anchor="w"
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            header, text="↻", fg=FG_DIM, bg=BG, font=("Segoe UI", 8), anchor="w"
        ).grid(row=0, column=1, sticky="w", padx=(4, 0))
        tk.Label(
            header, text="音量", fg=FG_DIM, bg=BG, font=("Segoe UI", 8), anchor="w"
        ).grid(row=0, column=2, sticky="w", padx=(4, 0))
        title_cell = tk.Frame(header, bg=BG)
        title_cell.grid(row=0, column=3, sticky="ew", padx=(0, 6))
        self._slot_grip = tk.Label(title_cell, text="↔", bg=BTN_BG, fg=FG, cursor="sb_h_double_arrow", padx=6)
        self._slot_grip.pack(side="right")
        self._slot_grip.bind("<ButtonPress-1>", self._begin_slot_resize)
        self._slot_grip.bind("<B1-Motion>", self._drag_slot_resize)
        self._slot_grip.bind("<ButtonRelease-1>", self._end_slot_resize)
        tk.Label(title_cell, text="音声", fg=FG_DIM, bg=BG, font=("Segoe UI", 8), anchor="w").pack(side="left")
        tk.Label(
            header,
            text="開始 / 終了",
            fg=FG_DIM,
            bg=BG,
            font=("Segoe UI", 8),
            anchor="w",
        ).grid(row=0, column=5, sticky="ew", padx=(4, 2))

        for i in range(SLOT_COUNT):
            row = tk.Frame(inner, bg=BG)
            self._slot_rows.append(row)
            row.pack(fill="x", pady=2)
            row.columnconfigure(3, weight=3)
            row.columnconfigure(5, weight=2)
            kind_btn = tk.Button(
                row,
                text="◆",
                font=("Segoe UI Symbol", 14),
                bg="#3d4f78",
                fg="#f4f7fb",
                activebackground="#4d628f",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                width=3,
                padx=2,
                pady=8,
                cursor="hand2",
                command=lambda idx=i: self._toggle_slot_kind(idx),
            )
            kind_btn.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, 4))
            loop_btn = tk.Button(
                row,
                text="↻",
                font=("Segoe UI Symbol", 13),
                bg=LOOP_OFF_BG,
                fg="#6a7384",
                activebackground="#3a4254",
                activeforeground="#c8cdd6",
                relief="flat",
                bd=0,
                width=2,
                padx=2,
                pady=8,
                cursor="hand2",
                command=lambda idx=i: self._toggle_slot_loop(idx),
            )
            loop_btn.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(0, 4))
            vol_var = tk.IntVar(value=100)
            vol_spin = tk.Spinbox(
                row,
                from_=0,
                to=100,
                increment=5,
                textvariable=vol_var,
                width=4,
                bg="#242833",
                fg="#e8ecf2",
                buttonbackground="#2a3140",
                insertbackground="#e8ecf2",
                relief="flat",
                font=("Segoe UI", 10),
                justify="right",
            )
            vol_spin.grid(row=0, column=2, rowspan=2, sticky="nsew", padx=(0, 4))
            vol_var.trace_add(
                "write",
                lambda *_args, idx=i: self._on_slot_volume(idx),
            )
            vol_spin.bind("<FocusOut>", lambda _e, idx=i: self._commit_slot_volume(idx))
            vol_spin.bind("<Return>", lambda _e, idx=i: self._commit_slot_volume(idx))
            vol_spin.bind("<Button-3>", lambda e, idx=i: self._on_right_click(e, idx))
            btn = tk.Button(
                row,
                text=f"枠 {i + 1}",
                anchor="w",
                justify="left",
                font=("Segoe UI", 11),
                bg="#2a3140",
                fg="#e8ecf2",
                activebackground="#3d4660",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                padx=10,
                pady=8,
                cursor="hand2",
                width=1,
                wraplength=420,
            )
            btn.grid(row=0, column=3, rowspan=2, sticky="nsew", padx=(0, 6))
            btn.configure(command=lambda: None)
            start_label = tk.Label(
                row, text="開始", fg=FG_DIM, bg=BG, font=("Segoe UI", 8), width=4, anchor="e"
            )
            end_label = tk.Label(
                row, text="終了", fg=FG_DIM, bg=BG, font=("Segoe UI", 8), width=4, anchor="e"
            )
            start_label.grid(row=0, column=4, sticky="e", padx=(0, 4))
            end_label.grid(row=1, column=4, sticky="e", padx=(0, 4), pady=(2, 0))
            var = tk.StringVar()
            end_var = tk.StringVar()
            entry = self._make_note_entry(row, var)
            end_entry = self._make_note_entry(row, end_var)
            entry.grid(row=0, column=5, sticky="nsew", padx=(0, 2))
            end_entry.grid(row=1, column=5, sticky="nsew", padx=(0, 2), pady=(2, 0))
            var.trace_add(
                "write",
                lambda *_args, idx=i: self._on_description_edited(idx),
            )
            end_var.trace_add(
                "write",
                lambda *_args, idx=i: self._on_end_description_edited(idx),
            )
            btn.bind(
                "<ButtonPress-1>",
                lambda e, idx=i: self._on_slot_press(e, idx),
            )
            btn.bind("<B1-Motion>", self._on_slot_motion)
            btn.bind("<ButtonRelease-1>", self._on_slot_release)
            btn.bind("<Button-3>", lambda e, idx=i: self._on_right_click(e, idx))
            btn.bind("<Button-2>", lambda e, idx=i: self._on_right_click(e, idx))
            kind_btn.bind("<Button-3>", lambda e, idx=i: self._on_right_click(e, idx))
            loop_btn.bind("<Button-3>", lambda e, idx=i: self._on_right_click(e, idx))
            for target in (entry, end_entry, start_label, end_label):
                target.bind(
                    "<Button-3>",
                    lambda e, idx=i: self._on_right_click(e, idx),
                )
            for target in (kind_btn, loop_btn, vol_spin, btn, entry, end_entry, start_label, end_label, row):
                self._slot_hit_targets[target] = i
            self._kind_buttons.append(kind_btn)
            self._loop_buttons.append(loop_btn)
            self._volume_vars.append(vol_var)
            self._volume_spins.append(vol_spin)
            self._slot_buttons.append(btn)
            self._description_vars.append(var)
            self._description_entries.append(entry)
            self._end_description_vars.append(end_var)
            self._end_description_entries.append(end_entry)

    @preparation_only
    def _toggle_settings(self) -> None:
        """機器とボイスチェンジの表示を切り替える。音量パターンは隠さない。"""
        if self._settings_frame.winfo_ismapped():
            self._settings_frame.pack_forget()
            self._settings_toggle.configure(text="設定を表示")
        else:
            self._settings_frame.pack(
                fill="x", padx=10, pady=(0, 2), before=self._live_controls
            )
            self._settings_toggle.configure(text="設定を隠す")
        self.root.after_idle(self._fit_slot_areas)

    def _fit_slot_areas(self) -> None:
        """選択欄をキャンバス幅いっぱいに広げる。"""
        canvas = self._slot_canvas
        if canvas is None:
            return
        try:
            width = int(canvas.winfo_width())
        except tk.TclError:
            return
        if width <= 1:
            return
        content_width = max(width, round(640 * self.store.state.font_scale))
        if self._slot_window is not None:
            canvas.itemconfigure(self._slot_window, width=content_width)
        if content_width > width:
            if not self._slot_horizontal.winfo_manager():
                self._slot_horizontal.pack(side="bottom", fill="x", before=canvas.master.pack_slaves()[0])
        elif self._slot_horizontal.winfo_manager():
            self._slot_horizontal.pack_forget()
        self._fit_slot_buttons(content_width)

    def _fit_slot_buttons(self, width: int) -> None:
        if not self._slot_rows:
            return
        ratio = self.store.state.slot_width_ratio
        weight = round(ratio * 100)
        # Match fixed columns across rows and the resize header.
        first = self._slot_rows[0]
        fixed = {}
        for col in (0, 1, 2, 4):
            fixed[col] = max((w.winfo_reqwidth() + 4 for w in first.grid_slaves(column=col)), default=0)
        available = max(100, width - sum(fixed.values()) - 12)
        wrap = max(24, round(available * ratio) - 24)
        for row in (self._slot_header, *self._slot_rows):
            for col, size in fixed.items():
                row.columnconfigure(col, minsize=size)
            row.columnconfigure(3, weight=weight, uniform="slot-flex", minsize=36)
            row.columnconfigure(5, weight=100-weight, uniform="slot-flex", minsize=36)
        for btn in self._slot_buttons:
            if int(btn.cget("wraplength")) != wrap:
                btn.configure(wraplength=wrap)

    def _begin_slot_resize(self, event):
        self._slot_resize_origin = (event.x_root, self.store.state.slot_width_ratio)
        return "break"

    def _drag_slot_resize(self, event):
        start, ratio = self._slot_resize_origin
        width = max(100, self._slot_header.winfo_width() - sum(
            self._slot_header.grid_bbox(col, 0)[2] for col in (0, 1, 2, 4)))
        self.store.state.slot_width_ratio = max(.20, min(.85, ratio + (event.x_root-start)/width))
        self._fit_slot_buttons(self._slot_header.winfo_width())
        return "break"

    def _end_slot_resize(self, event):
        self._drag_slot_resize(event)
        self._save_ui_settings("音源枠の幅変更時")
        return "break"

    def _slot_title(self, index: int, kind: str | None = None) -> str:
        del kind
        return f"枠 {index + 1}"

    def _make_note_entry(self, parent: tk.Widget, variable: tk.StringVar) -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=variable,
            bg="#242833",
            fg="#e8ecf2",
            insertbackground="#e8ecf2",
            disabledbackground="#242833",
            disabledforeground="#8a93a3",
            relief="flat",
            font=("Segoe UI", 10),
            width=1,
        )

    @preparation_only
    def _on_description_edited(self, index: int) -> None:
        if self._desc_guard:
            return
        if index >= len(self._description_vars):
            return
        text = self._description_vars[index].get()
        self.store.set_slot_description(index, text)
        self._schedule_save("_desc_save_after")

    @preparation_only
    def _on_end_description_edited(self, index: int) -> None:
        if self._desc_guard:
            return
        if index >= len(self._end_description_vars):
            return
        text = self._end_description_vars[index].get()
        self.store.set_slot_end_description(index, text)
        self._schedule_save("_desc_save_after")

    # ------------------------------------------------------------------
    # デバイス / ミックス
    # ------------------------------------------------------------------

    def _deferred_startup(self) -> None:
        """ウィンドウ表示後にデバイス取得とミックス開始を行う。"""
        if self._safe_startup:
            self._input_var.set("")
            self._output_var.set("")
            self._monitor_var.set(MONITOR_OFF)
            self._remember_device_choices()
            self._mix_enabled_var.set(False)
            self.store.state.mix_enabled = False
            self._finish_startup()
            message = "セーフ起動: 音声機器を再読込して手動接続してください"
            if self.store.notice:
                message = f"{message}　{self.store.notice}"
            self._set_status(message)
        elif self._background_startup:
            self._begin_startup_task("devices", self._query_devices)
        else:
            self._refresh_device_lists()
            if self.store.state.mix_enabled and not self.performance.fault:
                self._start_mix()
            self._finish_startup()

    def _finish_startup(self):
        self.performance.refresh()
        self.library.preload()
        if self.store.notice:
            self._set_status(self.store.notice)
        if self._startup_done is not None:
            self._startup_done()

    def _begin_startup_task(self, kind, operation):
        """Only the worker touches blocking audio APIs, never Tk variables."""
        self._startup_pending = kind
        self.performance.refresh_route()
        self._settings_toggle.configure(state="disabled")
        self._set_status("音声機器を確認中…" if kind == "devices" else "ミックス接続中…")

        def run():
            try:
                result = operation()
                error = None
            except Exception as exc:
                result, error = None, exc
            if self._startup_closed.is_set():
                if kind == "mix":
                    self.mixer.stop()
                return
            self._startup_results.put((kind, result, error))

        threading.Thread(target=run, name="soundboard-startup", daemon=True).start()
        self._startup_after = self.root.after(50, self._poll_startup)

    def _poll_startup(self):
        self._startup_after = None
        if self._startup_closed.is_set():
            return
        try:
            kind, result, error = self._startup_results.get_nowait()
        except queue.Empty:
            self._startup_after = self.root.after(50, self._poll_startup)
            return
        self._startup_pending = None
        self._settings_toggle.configure(state="normal" if self.performance.mode == "準備" else "disabled")
        if kind == "devices":
            if error is not None:
                self._device_failure(error)
            else:
                self._apply_device_snapshot(result)
                if self.store.state.mix_enabled and not self.performance.fault:
                    self._start_mix(background=True)
                    if self._startup_pending:
                        return
        elif error is not None:
            self.performance.fault = f"ミックス開始失敗: {error}。再接続してください"
            self._set_status(self.performance.fault)
        else:
            self._mix_started(*result)
        self._finish_startup()

    @staticmethod
    def _query_devices():
        inputs = list_input_devices()
        outputs = list_output_devices()
        default_in = get_default_input_device()
        default_out = get_default_output_device()
        cable = next((d for d in outputs if "cable" in d.name.casefold()), None)
        return inputs, outputs, default_in, default_out, cable

    def _device_failure(self, exc):
        self._input_var.set("")
        self._output_var.set("")
        self._monitor_var.set(MONITOR_OFF)
        self._remember_device_choices()
        self._input_devices = []
        self._output_devices = []
        self._output_fallback = None
        self.performance.fault = f"機器一覧の取得失敗: {exc}。再接続してください"
        self.performance.refresh()
        self._set_status(self.performance.fault)

    def _refresh_device_lists(self) -> None:
        if self._startup_pending:
            return
        try:
            snapshot = self._query_devices()
        except Exception as exc:
            self._device_failure(exc)
            return
        self._apply_device_snapshot(snapshot)

    def _apply_device_snapshot(self, snapshot):
        self._input_devices, self._output_devices, default_in, default_out, cable = snapshot
        in_names = [d.name for d in self._input_devices]
        out_names = [d.name for d in self._output_devices]
        self.input_combo["values"] = in_names
        self.output_combo["values"] = out_names
        self.monitor_combo["values"] = [MONITOR_OFF, *out_names]
        saved_in = self.store.state.input_device_name
        saved_out = self.store.state.output_device_name
        self._input_var.set(saved_in if saved_in in in_names else
            default_in.name if default_in and default_in.name in in_names else
            in_names[0] if in_names else "")
        self._output_fallback = None
        if saved_out in out_names:
            selection = saved_out
        elif cable:
            selection = cable.name
        elif default_out and default_out.name in out_names:
            selection = default_out.name
            self._output_fallback = (selection, "CABLE系なし・既定出力を自動選択")
        elif out_names:
            selection = out_names[0]
            self._output_fallback = (selection, "CABLE系なし・候補を自動選択")
        else:
            selection = ""
        self._output_var.set(selection)
        self._apply_monitor_selection(out_names, default_out=default_out)
        self._remember_device_choices()
        self.performance.refresh_route()
        self._set_status("デバイス一覧を更新")


    def _apply_monitor_selection(self, out_names: list[str], *, default_out=None) -> None:
        """保存済み、なければケーブル以外の普段の出力を選ぶ。"""
        mix_out = self._output_var.get()
        saved = self.store.state.monitor_device_name
        if saved == MONITOR_OFF:
            self._monitor_var.set(MONITOR_OFF)
            return
        if saved and saved in out_names and saved != mix_out and not self._is_cable_name(saved):
            self._monitor_var.set(saved)
            return
        self._monitor_var.set(self._default_monitor_name(out_names, mix_out, default_out=default_out))

    @staticmethod
    def _is_cable_name(name: str) -> bool:
        return "cable" in name.casefold()

    def _default_monitor_name(self, out_names: list[str], mix_out: str, *, default_out=None) -> str:
        """普段聞こえている出力。仮想ケーブルとミックス出力は避ける。"""

        def usable(name: str) -> bool:
            return bool(name) and name != mix_out and not self._is_cable_name(name)

        if default_out and usable(default_out.name) and default_out.name in out_names:
            return default_out.name
        for name in out_names:
            if usable(name):
                return name
        return MONITOR_OFF

    def _resolve_device_index(
        self, name: str, devices: list[DeviceInfo]
    ) -> Optional[int]:
        for d in devices:
            if d.name == name:
                return d.index
        return None

    def _device_vars(self):
        return self._input_var, self._output_var, self._monitor_var

    def _remember_device_choices(self) -> None:
        self._last_device_choices = tuple(var.get() for var in self._device_vars())

    @preparation_only
    def _on_devices_changed(self, _event=None) -> None:
        if self._startup_pending:
            return
        if self.mixer.is_running() and not messagebox.askokcancel(
                "機器切替", f"音源を停止して出力を {self._output_var.get()} に切り替えますか？", parent=self.root):
            for var, name in zip(self._device_vars(), self._last_device_choices):
                var.set(name)
            self.performance.refresh_route()
            return
        self._stop_playback()
        self.store.set_input_device_name(self._input_var.get())
        self.store.set_output_device_name(self._output_var.get())
        self.store.set_monitor_device_name(self._monitor_var.get())
        self._remember_device_choices()
        if getattr(_event, "widget", None) is self.output_combo:
            self._output_fallback = None
        save_warning = None
        if self.mixer.is_running() and self.store.state.mix_enabled:
            save_warning = self._start_mix()
        else:
            self._set_status("機器の選択を更新しました")
        self.performance.refresh_route()
        self._finish_audio_settings_change("機器切替時", save_warning)

    def _keep_device_choice(self, input_name: str, output_name: str, monitor_name: str) -> None:
        """読み直し後も、まだ存在する機器の選択は残す。消えた名前は一覧の初期値に任せる。"""
        if input_name and any(d.name == input_name for d in self._input_devices):
            self._input_var.set(input_name)
        if output_name and any(d.name == output_name for d in self._output_devices):
            self._output_var.set(output_name)
        if monitor_name == MONITOR_OFF or any(d.name == monitor_name for d in self._output_devices):
            self._monitor_var.set(monitor_name)

    def _start_mix(self, *, reset_host: bool = False, background: bool = False) -> str | None:
        if self._startup_pending:
            return
        chosen_in = self._input_var.get()
        chosen_out = self._output_var.get()
        chosen_mon = self._monitor_var.get()
        if reset_host:
            self.mixer.stop()
            try:
                reset_portaudio()
            except Exception as exc:
                self.performance.fault = f"音声装置の再初期化に失敗しました: {exc}。再接続してください"
                self.performance.refresh()
                self._set_status(self.performance.fault)
                return
            self._refresh_device_lists()
            self._keep_device_choice(chosen_in, chosen_out, chosen_mon)
        in_idx = self._resolve_device_index(self._input_var.get(), self._input_devices)
        out_idx = self._resolve_device_index(self._output_var.get(), self._output_devices)
        if in_idx is None or out_idx is None:
            self.performance.fault = "マイク入力またはミックス出力が見つかりません。準備で選択して再接続してください"
            self.performance.refresh()
            self._set_status(self.performance.fault)
            return
        mon_name = self._monitor_var.get()
        mon_idx = self._resolve_device_index(mon_name, self._output_devices)
        if mon_name and mon_name != MONITOR_OFF and mon_idx is None:
            mon_idx = None
            mon_name = MONITOR_OFF
            self._monitor_var.set(MONITOR_OFF)
        if mon_idx == out_idx or self._is_cable_name(mon_name):
            mon_idx = None
        self._remember_device_choices()
        output_name = self._output_var.get()
        fallback = self._output_fallback
        route = ConnectedRoute(
            self._input_var.get(), output_name, mon_name if mon_idx is not None else "",
            fallback[1] if fallback and fallback[0] == output_name else "",
        )
        try:
            self.mixer.set_mic_volume(self.store.state.mic_volume)
            self.mixer.set_mic_gain_db(self.store.current_mic_gain_db())
            self.mixer.set_bgm_volume(self.store.state.bgm_volume)
            self.mixer.set_se_volume(self.store.state.se_volume)
            self.mixer.set_mic_muted(bool(self._mic_mute_var.get()))
            self._apply_voice_to_mixer()
            capacity = next(d.max_output_channels for d in self._output_devices if d.index == out_idx)
            actual = self.mixer.configure_channels(self.store.state.channels, capacity)
            self.mixer.configure_blocksize(self.store.state.blocksize)
            if background:
                self.performance.apply_send_route()
                def connect():
                    self.mixer.start(in_idx, out_idx, monitor_device=mon_idx)
                    return actual, mon_idx, mon_name, route
                self._begin_startup_task("mix", connect)
                return
            self.mixer.start(in_idx, out_idx, monitor_device=mon_idx)
            return self._mix_started(actual, mon_idx, mon_name, route)
        except AudioMixerError as exc:
            self.performance.fault = f"ミックス開始失敗: {exc}。再接続してください"
            self.performance.refresh()
            self._set_status(self.performance.fault)

    def _mix_started(self, actual, mon_idx, mon_name, route):
        self._connected_audio_route = route
        self.performance.apply_send_route()
        self.player.channels = self.mixer.channels
        self.performance.fault = ""
        self.performance.channel_note = self.mixer.channel_notice or (
            "ステレオ非対応・モノラル使用" if actual != self.store.state.channels else "")
        self.performance.refresh()
        self.store.set_monitor_device_name(mon_name)
        self.store.state.mix_enabled = True
        self._mix_enabled_var.set(True)
        save_warning = self._save_ui_settings("ミックス接続時")
        if mon_idx is None:
            status = "ミックス稼働中"
        elif self.mixer.monitor_error:
            status = "ミックス稼働中（モニターなし）: " + str(self.mixer.monitor_error)
        else:
            status = f"ミックス稼働中 / 耳は再生中だけ: {mon_name}"
        self._set_status(status)
        return save_warning

    def _stop_mix(self) -> None:
        if self._startup_pending:
            return
        self._stop_playback()
        self.mixer.stop()
        self.performance.refresh_route()
        self._set_status("ミックス停止")

    @preparation_only
    def _toggle_mix_enabled(self) -> None:
        if self._startup_pending:
            self._mix_enabled_var.set(self.store.state.mix_enabled)
            return
        enabled = bool(self._mix_enabled_var.get())
        self.store.set_mix_enabled(enabled)
        if enabled:
            save_warning = self._start_mix()
        else:
            self._stop_mix()
            save_warning = None
        self._finish_audio_settings_change("ミックス切替時", save_warning)

    def _finish_audio_settings_change(self, phase: str, save_warning: str | None) -> None:
        # A connected mixer has already tried to save. Save once even if the
        # desired selection was not applied to hardware (e.g. a failed connection).
        if save_warning is None:
            self._save_ui_settings(phase)

    def _toggle_mic_mute(self) -> None:
        self.mixer.set_mic_muted(bool(self._mic_mute_var.get()))
        self.performance.refresh_route()
        self._set_status("マイクミュート" if self._mic_mute_var.get() else "マイクON")

    def _toggle_bgm_repeat(self) -> None:
        self._toggle_armed_loop("bgm")

    def _toggle_se_repeat(self) -> None:
        self._toggle_armed_loop("se")

    def _toggle_armed_loop(self, kind: str) -> None:
        """上の ↻ は、次に再生するその種類の枠だけ切り替える。"""
        index = self._slot_for_kind(kind)
        if index is None:
            label = "BGM" if kind == "bgm" else "SE"
            self._set_status(f"{label}のスロットがありません")
            return
        self._toggle_slot_loop(index)

    @preparation_only
    def _toggle_slot_loop(self, index: int) -> None:
        slots = self.store.get_slots()
        if index < 0 or index >= len(slots):
            return
        enabled = self.store.set_slot_loop(index, not slots[index].loop)
        self._save_ui_settings("ループ変更時")
        self._refresh_buttons()
        state = "ON" if enabled else "OFF"
        self._set_status(f"枠 {index + 1} のループ: {state}")

    @preparation_only
    def _on_slot_volume(self, index: int) -> None:
        if self._slot_vol_guard:
            return
        if index < 0 or index >= len(self._volume_vars):
            return
        try:
            percent = int(self._volume_vars[index].get())
        except (tk.TclError, ValueError):
            return
        percent = max(0, min(100, percent))
        self.store.set_slot_volume(index, percent / 100.0)
        self._apply_live_slot_gain(index)
        self._schedule_save("_slot_vol_save_after")

    @preparation_only
    def _commit_slot_volume(self, index: int) -> None:
        self._on_slot_volume(index)
        if index < 0 or index >= len(self._volume_vars):
            return
        percent = self._percent(self.store.get_slots()[index].volume)
        self._slot_vol_guard = True
        try:
            if self._volume_vars[index].get() != percent:
                self._volume_vars[index].set(percent)
        except tk.TclError:
            pass
        finally:
            self._slot_vol_guard = False

    def _apply_live_slot_gain(self, index: int) -> None:
        """再生中の枠なら、上の BGM / SE バーをその初期音量に合わせる。"""
        slot = self.store.get_slots()[index]
        if self.store.state.multi_se and slot.kind == "se":
            for play_id, active_slot in self.show.active.items():
                if active_slot is slot:
                    self.mixer.set_play_gain(play_id, slot.volume)
        else:
            self._apply_slot_volume_to_bar(index, only_if_playing=True)

    def _apply_slot_volume_to_bar(self, index: int, *, only_if_playing: bool) -> None:
        slots = self.store.get_slots()
        if index < 0 or index >= len(slots):
            return
        slot = slots[index]
        if only_if_playing and self._playing_slots.get(slot.kind) != index:
            return
        volume = float(slot.volume)
        self._cancel_volume_fade(slot.kind)
        self._vol_guard = True
        try:
            if slot.kind == "bgm":
                self._bgm_vol_var.set(self._percent(volume))
            else:
                self._se_vol_var.set(self._percent(volume))
        finally:
            self._vol_guard = False
        if slot.kind == "bgm":
            self.store.set_bgm_volume(volume)
            self.mixer.set_bgm_volume(volume)
        else:
            self.store.set_se_volume(volume)
            self.mixer.set_se_volume(volume)
            self.player.volume = volume
        self._schedule_save("_channel_vol_save_after")

    def _paint_repeat(self, kind: str) -> None:
        btn = self._repeat_buttons.get(kind)
        if btn is None:
            return
        self._paint_loop_button(btn, self._loop_of_kind(kind))

    def _paint_loop_button(self, btn: tk.Button, on: bool) -> None:
        if on:
            btn.configure(
                bg=LOOP_ON_BG,
                fg="#e7ffef",
                activebackground="#3d8060",
                activeforeground="#ffffff",
            )
        else:
            btn.configure(
                bg=LOOP_OFF_BG,
                fg="#6a7384",
                activebackground="#3a4254",
                activeforeground="#c8cdd6",
            )

    def _loop_of_kind(self, kind: str) -> bool:
        index = self._slot_for_kind(kind)
        if index is None:
            return False
        return bool(self.store.get_slots()[index].loop)

    def _apply_voice_to_mixer(self) -> None:
        self.mixer.set_voice(
            enabled=bool(self._voice_var.get()),
            semitones=float(self._voice_semi_var.get()),
            formant=float(self._voice_formant_var.get()),
            mode=self.store.state.voice_mode,
        )

    def _refresh_voice_buttons(self) -> None:
        enabled = bool(self._voice_var.get())
        mode = self.store.state.voice_mode
        semi = int(self._voice_semi_var.get())
        formant = int(self._voice_formant_var.get())
        for btn, (key, _label, preset_semi, preset_formant, preset_mode, preset_on) in zip(
            self._voice_buttons, VOICE_PRESETS
        ):
            active = False
            if key == "off":
                active = not enabled
            elif enabled and preset_mode == "robot":
                active = mode == "robot"
            elif enabled and mode == "pitch":
                active = (
                    preset_on
                    and abs(semi - int(preset_semi)) < 1
                    and abs(formant - int(preset_formant)) < 1
                )
            if active:
                btn.configure(bg="#2a4050", fg="#e8ecf2")
            else:
                btn.configure(bg="#2a3140", fg="#8a93a3")

    @preparation_only
    def _toggle_voice(self) -> None:
        enabled = self.store.set_voice_enabled(bool(self._voice_var.get()))
        if not enabled:
            self.store.set_voice_mode("pitch")
        self._apply_voice_to_mixer()
        self._save_ui_settings("ボイスチェンジ切替時")
        self._refresh_voice_buttons()
        self._set_status("ボイスチェンジ: ON" if enabled else "ボイスチェンジ: OFF")

    @preparation_only
    def _on_voice_semitones(self, _value=None) -> None:
        if self._vol_guard:
            return
        try:
            current = int(round(float(self._voice_semi_var.get())))
        except (tk.TclError, TypeError, ValueError):
            current = None
        semi = current if current is not None else int(round(self.store.state.voice_semitones))
        semi = max(-12, min(12, semi))
        if current != semi:
            self._vol_guard = True
            try:
                self._voice_semi_var.set(semi)
            finally:
                self._vol_guard = False
        self.store.set_voice_semitones(semi)
        if self.store.state.voice_mode == "robot":
            self.store.set_voice_mode("pitch")
        self._apply_voice_to_mixer()
        self._schedule_save("_voice_save_after")
        self._refresh_voice_buttons()

    @preparation_only
    def _on_voice_formant(self, _value=None) -> None:
        if self._vol_guard:
            return
        try:
            current = int(round(float(self._voice_formant_var.get())))
        except (tk.TclError, TypeError, ValueError):
            current = None
        formant = (
            current if current is not None else int(round(self.store.state.voice_formant))
        )
        formant = max(-12, min(12, formant))
        if current != formant:
            self._vol_guard = True
            try:
                self._voice_formant_var.set(formant)
            finally:
                self._vol_guard = False
        self.store.set_voice_formant(formant)
        if self.store.state.voice_mode == "robot":
            self.store.set_voice_mode("pitch")
        self._apply_voice_to_mixer()
        self._schedule_save("_voice_formant_save_after")
        self._refresh_voice_buttons()

    @preparation_only
    def _apply_voice_preset(self, key: str) -> None:
        chosen = next(item for item in VOICE_PRESETS if item[0] == key)
        _key, label, semi, formant, mode, enabled = chosen
        self._vol_guard = True
        try:
            self._voice_var.set(enabled)
            self._voice_semi_var.set(int(semi))
            self._voice_formant_var.set(int(formant))
        finally:
            self._vol_guard = False
        self.store.set_voice_enabled(enabled)
        self.store.set_voice_semitones(semi)
        self.store.set_voice_formant(formant)
        self.store.set_voice_mode(mode)
        self._apply_voice_to_mixer()
        self._save_ui_settings("ボイスプリセット適用時")
        self._refresh_voice_buttons()
        self._set_status(f"ボイス: {label}")

    @staticmethod
    def _percent(volume: float) -> int:
        return max(0, min(100, int(round(float(volume) * 100))))

    def _commit_percent(self, var: tk.IntVar, fallback_volume: float) -> float:
        fallback = self._percent(fallback_volume)
        try:
            percent = int(round(float(var.get())))
        except (tk.TclError, TypeError, ValueError):
            percent = fallback
        percent = max(0, min(100, percent))
        try:
            current = int(var.get())
        except (tk.TclError, TypeError, ValueError):
            current = None
        if current != percent:
            self._vol_guard = True
            try:
                var.set(percent)
            finally:
                self._vol_guard = False
        return percent / 100.0

    def _on_volume_entry(self, event, handler) -> None:
        text = event.widget.get().strip()
        if text == "":
            return
        handler()

    def _on_mic_volume(self, _value=None) -> None:
        if self._vol_guard:
            return
        vol = self._commit_percent(self._mic_vol_var, self.store.state.mic_volume)
        self.store.set_mic_volume(vol)
        self.mixer.set_mic_volume(vol)
        self._schedule_save("_mic_save_after")

    def _refresh_mic_type_buttons(self) -> None:
        for key, btn in self._mic_type_buttons.items():
            if key == self.store.state.mic_type:
                btn.configure(bg="#2f6b4f", fg="#ffffff", activebackground="#2f6b4f")
            else:
                btn.configure(bg="#2a3140", fg="#8a93a3", activebackground="#3d4660")

    def _on_mic_type(self, mic_type: str) -> None:
        self.store.set_mic_type(mic_type)
        gain = int(round(self.store.current_mic_gain_db()))
        self._mic_gain_var.set(gain)
        self.mixer.set_mic_gain_db(gain)
        self._refresh_mic_type_buttons()
        self._save_ui_settings("マイク種類変更時")

    def _on_mic_gain(self, _value=None) -> None:
        try:
            requested = float(self._mic_gain_var.get())
        except (tk.TclError, TypeError, ValueError):
            requested = self.store.current_mic_gain_db()
        gain = self.store.set_mic_gain_db(requested)
        shown = int(round(gain))
        if shown != requested:
            self._mic_gain_var.set(shown)
        self.mixer.set_mic_gain_db(gain)
        self._schedule_save("_mic_gain_save_after")

    def _on_bgm_volume(self, _value=None) -> None:
        if self._vol_guard:
            return
        self._cancel_volume_fade("bgm")
        vol = self._commit_percent(self._bgm_vol_var, self.store.state.bgm_volume)
        self.store.set_bgm_volume(vol)
        self.mixer.set_bgm_volume(vol)
        self._schedule_save("_bgm_save_after")

    def _on_se_volume(self, _value=None) -> None:
        if self._vol_guard:
            return
        self._cancel_volume_fade("se")
        vol = self._commit_percent(self._se_vol_var, self.store.state.se_volume)
        self.store.set_se_volume(vol)
        self.mixer.set_se_volume(vol)
        self.player.volume = vol
        self._schedule_save("_se_save_after")

    def _refresh_preset_buttons(self) -> None:
        for kind, buttons in self._preset_buttons.items():
            presets = self.store.presets(kind)
            for i, btn in enumerate(buttons):
                preset = presets[i]
                if preset.saved:
                    btn.configure(
                        text=preset.display_name(i),
                        bg="#2a4050",
                        fg="#e8ecf2",
                    )
                else:
                    btn.configure(text=str(i + 1), bg="#2a3140", fg="#8a93a3")

    def _apply_volume_preset(self, kind: str, index: int) -> None:
        channel = kind if kind in ("bgm", "se") else "se"
        preset = self.store.presets(channel)[index]
        if not preset.saved:
            self._set_status("未記録です。右クリックで今の音量を記録できます")
            return
        shown = self._shown_volumes()
        start = shown[1] if channel == "bgm" else shown[2]
        target = float(preset.volume)
        if channel == "bgm":
            self.store.set_bgm_volume(target)
        else:
            self.store.set_se_volume(target)
        label = "BGM" if channel == "bgm" else "SE"
        self._start_channel_fade(channel, start, target)
        self._save_ui_settings(
            "音量プリセット適用時", f"{label}音量 {preset.display_name(index)}: {self._percent(target)}"
        )

    def _shown_volumes(self) -> tuple[float, float, float]:
        return (
            self._commit_percent(self._mic_vol_var, self.store.state.mic_volume),
            self._commit_percent(self._bgm_vol_var, self.store.state.bgm_volume),
            self._commit_percent(self._se_vol_var, self.store.state.se_volume),
        )

    def _push_channel_volume(self, kind: str, volume: float) -> None:
        self._vol_guard = True
        try:
            if kind == "bgm":
                self._bgm_vol_var.set(self._percent(volume))
            else:
                self._se_vol_var.set(self._percent(volume))
        finally:
            self._vol_guard = False
        if kind == "bgm":
            self.mixer.set_bgm_volume(volume)
        else:
            self.mixer.set_se_volume(volume)
            self.player.volume = volume

    def _start_channel_fade(self, kind: str, start: float, target: float) -> None:
        if abs(start - target) < 0.001:
            self._cancel_volume_fade(kind)
            self._push_channel_volume(kind, target)
            return
        steps = max(1, round(PRESET_FADE_SECONDS * 1000 / PRESET_FADE_INTERVAL_MS))
        self._volume_fades[kind] = {
            "start": start,
            "target": target,
            "step": 0,
            "steps": steps,
        }
        if self._volume_fade_after is None:
            self._advance_volume_fade()

    def _advance_volume_fade(self) -> None:
        pending = self._volume_fade_after
        self._volume_fade_after = None
        if pending is not None:
            try:
                self.root.after_cancel(pending)
            except tk.TclError:
                pass
        if not self._volume_fades:
            return
        finished: list[str] = []
        for kind, fade in self._volume_fades.items():
            fade["step"] += 1
            t = min(1.0, fade["step"] / fade["steps"])
            value = fade["start"] + (fade["target"] - fade["start"]) * t
            self._push_channel_volume(kind, fade["target"] if t >= 1.0 else value)
            if t >= 1.0:
                finished.append(kind)
        for kind in finished:
            self._volume_fades.pop(kind, None)
        if self._volume_fades:
            self._volume_fade_after = self.root.after(
                PRESET_FADE_INTERVAL_MS, self._advance_volume_fade
            )

    def _cancel_volume_fade(self, kind: str | None = None) -> None:
        if kind is None:
            self._volume_fades.clear()
        else:
            self._volume_fades.pop(kind, None)
        if self._volume_fades:
            return
        after_id = self._volume_fade_after
        self._volume_fade_after = None
        if after_id is None:
            return
        try:
            self.root.after_cancel(after_id)
        except tk.TclError:
            pass

    @preparation_only
    def _on_preset_right_click(self, event, kind: str, index: int) -> str:
        self._preset_context_kind = kind if kind in ("bgm", "se") else "se"
        self._preset_context_index = index
        try:
            self._preset_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._preset_menu.grab_release()
        return "break"

    @preparation_only
    def _menu_record_preset(self) -> None:
        index = self._preset_context_index
        kind = self._preset_context_kind
        if index is None or kind is None:
            return
        preset = self.store.presets(kind)[index]
        name = preset.name
        label = "BGM" if kind == "bgm" else "SE"
        if not name.strip():
            entered = simpledialog.askstring(
                f"{label}の音量パターン",
                "名前（空なら番号のまま）:",
                initialvalue=f"パターン{index + 1}",
                parent=self.root,
            )
            if entered is None:
                return
            name = entered.strip()
        self.store.record_volume_preset(index, name=name, kind=kind)
        self._save_ui_settings("音量プリセット記録時")
        self._refresh_preset_buttons()
        saved = self.store.presets(kind)[index]
        self._set_status(f"{label}を記録: {saved.display_name(index)}")

    @preparation_only
    def _menu_rename_preset(self) -> None:
        index = self._preset_context_index
        kind = self._preset_context_kind
        if index is None or kind is None:
            return
        preset = self.store.presets(kind)[index]
        label = "BGM" if kind == "bgm" else "SE"
        entered = simpledialog.askstring(
            "名前を変更",
            f"{label}の音量パターンの名前:",
            initialvalue=preset.display_name(index),
            parent=self.root,
        )
        if entered is None:
            return
        self.store.rename_volume_preset(index, entered, kind=kind)
        self._save_ui_settings("音量プリセット改名時")
        self._refresh_preset_buttons()
        self._set_status(f"名前: {self.store.presets(kind)[index].display_name(index)}")

    @preparation_only
    def _menu_clear_preset(self) -> None:
        index = self._preset_context_index
        kind = self._preset_context_kind
        if index is None or kind is None:
            return
        label = "BGM" if kind == "bgm" else "SE"
        self.store.clear_volume_preset(index, kind=kind)
        self._save_ui_settings("音量プリセット解除時")
        self._refresh_preset_buttons()
        self._set_status(f"{label}のパターン {index + 1} を消しました")

    def _schedule_save(self, attr: str) -> None:
        pending = self._pending_setting_saves
        if attr in pending:
            self.root.after_cancel(pending[attr])

        def save_pending():
            pending.pop(attr, None)
            self._save_ui_settings("設定の自動保存時")

        pending[attr] = self.root.after(400, save_pending)

    def _cancel_scheduled_saves(self) -> None:
        pending = getattr(self, "_pending_setting_saves", {})
        for after_id in pending.values():
            self.root.after_cancel(after_id)
        pending.clear()

    @preparation_only
    def _toggle_confirm(self) -> None:
        self.store.set_confirm_before_play(bool(self._confirm_var.get()))
        self._save_ui_settings("再生確認変更時")

    # ------------------------------------------------------------------
    # リスナー
    # ------------------------------------------------------------------

    def _refresh_listener_combo(self) -> None:
        names = list(self.store.state.listeners)
        self.listener_combo["values"] = names
        current = self.store.state.current_listener
        if current in names:
            self._listener_var.set(current)

    @preparation_only
    def _on_listener_selected(self, _event=None) -> None:
        name = self._listener_var.get()
        if self.player.is_playing() and not messagebox.askokcancel("切替", "再生を停止して切り替えますか？", parent=self.root):
            self._refresh_listener_combo()
            return
        self._stop_playback()
        self.performance.runner.reset()
        self.store.set_current_listener(name)
        self.library.category.set("")
        self._save_ui_settings("プロファイル切替時")
        self._refresh_buttons()
        self.library.preload()
        self._set_status(f"プロファイル: {name}")

    @preparation_only
    def _add_listener(self) -> None:
        name = simpledialog.askstring("プロファイル追加", "作品・企画・リスナー名", parent=self.root)
        if name is None:
            return
        name = name.strip()
        if not name:
            messagebox.showwarning("入力エラー", "名前が空です。", parent=self.root)
            return
        try:
            self._stop_playback()
            self.performance.runner.reset()
            self.store.add_listener(name)
            self.store.set_current_listener(name)
            self._save_ui_settings("プロファイル追加時")
        except ValueError as exc:
            messagebox.showwarning("追加できません", str(exc), parent=self.root)
            return
        self._refresh_listener_combo()
        self._refresh_buttons()
        self._set_status(f"追加: {name}")

    @preparation_only
    def _remove_listener(self) -> None:
        name = self.store.state.current_listener
        if not messagebox.askokcancel(
            "リスナー削除",
            f"「{name}」を削除しますか？\nスロット設定も消えます。",
            parent=self.root,
        ):
            return
        try:
            self._stop_playback()
            self.performance.runner.reset()
            self.store.remove_listener(name)
            self._save_ui_settings("プロファイル削除時")
        except (ValueError, KeyError) as exc:
            messagebox.showwarning("削除できません", str(exc), parent=self.root)
            return
        self._refresh_listener_combo()
        self._listener_var.set(self.store.state.current_listener)
        self._refresh_buttons()
        self._set_status(f"削除: {name}")

    # ------------------------------------------------------------------
    # ボタン / 再生
    # ------------------------------------------------------------------

    def _refresh_buttons(self) -> None:
        self.performance.refresh()
        self._desc_guard = True
        self._slot_vol_guard = True
        try:
            slots = self.store.get_slots()
            assigned = sum(1 for slot in slots if slot.is_assigned())
            if self._section_frame is not None:
                self._section_frame.configure(text=f"音声  {assigned}/{SLOT_COUNT}")
            for i, slot in enumerate(slots):
                kind = slot.kind if slot.kind in ("bgm", "se") else "se"
                playing = self._playing_slots.get(kind) == i
                icon = "♪" if kind == "bgm" else "◆"
                icon_bg = "#2f6b4f" if kind == "bgm" else "#3d4f78"
                self._kind_buttons[i].configure(text=icon, bg=icon_bg, fg="#f4f7fb")
                self._paint_loop_button(self._loop_buttons[i], bool(slot.loop))
                btn = self._slot_buttons[i]
                label = slot.display_label(i)
                if slot.is_assigned():
                    path_ok = Path(slot.audio_path).exists()
                    if playing:
                        bg = "#3a6a4a"
                    else:
                        bg = "#2a4050" if path_ok else "#503030"
                    try:
                        state = self.cache.state(self.library.key(slot.audio_path)) if path_ok else "欠落・再割当"
                    except OSError:
                        state = "欠落・再割当"
                    title = f"{'★ ' if slot.favorite else ''}{label}"
                    detail = "再生中" if playing else state.split(":")[0]
                    btn.configure(text=f"{title}  [{detail}]", bg=bg, fg="#e8ecf2")
                else:
                    btn.configure(text=label, bg="#2a3140", fg="#8a93a3")
                self._sync_note(
                    self._description_entries[i],
                    self._description_vars[i],
                    slot.description,
                )
                self._sync_note(
                    self._end_description_entries[i],
                    self._end_description_vars[i],
                    slot.end_description,
                )
                self._sync_slot_volume(i, slot.volume)
            self._paint_repeat("bgm")
            self._paint_repeat("se")
            self.library.filter()
            if hasattr(self, "appearance"):
                self.appearance.style_slots()
        finally:
            self._desc_guard = False
            self._slot_vol_guard = False

    def _sync_note(self, entry: tk.Entry, variable: tk.StringVar, text: str) -> None:
        focused = False
        try:
            focused = entry.focus_get() == entry
        except tk.TclError:
            focused = False
        if not focused and variable.get() != text:
            variable.set(text)

    def _sync_slot_volume(self, index: int, volume: float) -> None:
        spin = self._volume_spins[index]
        variable = self._volume_vars[index]
        focused = False
        try:
            focused = spin.focus_get() == spin
        except tk.TclError:
            focused = False
        percent = self._percent(volume)
        try:
            current = variable.get()
        except tk.TclError:
            current = None
        if not focused and current != percent:
            variable.set(percent)

    def _repeat_for(self, kind: str) -> bool:
        """互換用。再生はスロット自身のループを使う。"""
        return self._loop_of_kind(kind)

    def _slot_for_kind(self, kind: str) -> Optional[int]:
        slots = self.store.get_slots()
        armed = self._armed_slot.get(kind)
        if (
            armed is not None
            and 0 <= armed < len(slots)
            and slots[armed].kind == kind
            and slots[armed].is_assigned()
        ):
            return armed
        for i, slot in enumerate(slots):
            if slot.kind == kind and slot.is_assigned():
                return i
        return None

    def _play_kind(self, kind: str) -> None:
        index = self._slot_for_kind(kind)
        if index is None:
            label = "BGM" if kind == "bgm" else "SE"
            self._set_status(f"{label}のスロットがありません")
            return
        self._play_slot(index, kind)

    def _stop_kind(self, kind: str) -> None:
        label = "BGM" if kind == "bgm" else "SE"
        self.library.cancel_kind(kind)
        job = self._queued_play.get(kind)
        if job and job.get("ticket") == self.performance.runner.pending:
            self.performance.runner.cancel()
        self._queued_play.pop(kind, None)
        self._cancel_switch_after(kind)
        if self._fading.get(kind):
            self.player.stop(kind=kind)
            self._finish_fade(kind)
            return
        fade = getattr(self.player, "fade_out", None)
        if callable(fade):
            fade(kind=kind, seconds=self.store.state.fade_seconds)
        else:
            self.player.stop(kind=kind)
        running = getattr(self.mixer, "is_running", None)
        live = callable(running) and bool(running()) and kind in self._playing_slots
        if not live:
            if kind in self._playing_slots:
                self._playing_slots.pop(kind, None)
                self._show_span(kind, 0, 0)
                self._refresh_buttons()
            self._set_status(f"{label}停止")
            return
        self._fading[kind] = True
        self._set_status(f"{label}をフェードアウト")

    def _on_slot_press(self, event: tk.Event, index: int, kind: str | None = None) -> None:
        del kind
        self._press = (int(event.x_root), int(event.y_root), index)
        self._drag_active = False
        self._drag_index = index
        self._drop_target = None

    def _on_slot_motion(self, event: tk.Event) -> None:
        if self.performance.mode != "準備" or self._press is None:
            return
        x0, y0, _index = self._press
        started = False
        if not self._drag_active:
            if (
                abs(int(event.x_root) - x0) < DRAG_THRESHOLD
                and abs(int(event.y_root) - y0) < DRAG_THRESHOLD
            ):
                return
            self._drag_active = True
            started = True
            self._set_slot_cursor("fleur")
        self._autoscroll_slots(int(event.x_root), int(event.y_root))
        target = self._slot_at_pointer(int(event.x_root), int(event.y_root))
        if not started and target == self._drop_target:
            return
        self._drop_target = target
        self._show_drag_feedback()

    def _on_slot_release(self, _event: tk.Event) -> None:
        press = self._press
        active = self._drag_active
        target = self._drop_target
        self._press = None
        self._drag_active = False
        self._drop_target = None
        self._set_slot_cursor("hand2")
        if press is None:
            self._refresh_buttons()
            return
        _x, _y, index = press
        if not active:
            self._drag_index = None
            self._on_left_click(index)
            return
        self._drag_index = None
        if self.performance.mode != "準備":
            self._refresh_buttons()
            return
        if target is None or target == index:
            self._refresh_buttons()
            if target is None:
                self._set_status("移動をキャンセル")
            return
        playing = self._slots_by_playback()
        armed = self._slots_by_arm()
        item = self.store.move_slot(index, target)
        # Rebind the live controls before trying to write the configuration.
        self._restore_playback(playing)
        self._restore_arm(armed)
        self._finish_slot_media_edit(
            f"移動: {item.display_label(target)} → 枠 {target + 1}", phase="音源並べ替え時"
        )

    def _slots_by_playback(self) -> dict[str, object]:
        found: dict[str, object] = {}
        slots = self.store.get_slots()
        for bank, slot_index in self._playing_slots.items():
            if 0 <= slot_index < len(slots):
                found[bank] = slots[slot_index]
        return found

    def _slots_by_arm(self) -> dict[str, object]:
        found: dict[str, object] = {}
        slots = self.store.get_slots()
        for bank, slot_index in self._armed_slot.items():
            if 0 <= slot_index < len(slots):
                found[bank] = slots[slot_index]
        return found

    def _restore_playback(self, playing: dict[str, object]) -> None:
        self._playing_slots.clear()
        slots = self.store.get_slots()
        for bank, slot in playing.items():
            current = self._index_of_slot(slot)
            if current is None:
                continue
            if slots[current].kind == bank:
                self._playing_slots[bank] = current

    def _restore_arm(self, armed: dict[str, object]) -> None:
        self._armed_slot.clear()
        slots = self.store.get_slots()
        for _bank, slot in armed.items():
            current = self._index_of_slot(slot)
            if current is None:
                continue
            self._armed_slot[slots[current].kind] = current

    def _index_of_slot(self, slot: object) -> int | None:
        for i, item in enumerate(self.store.get_slots()):
            if item is slot:
                return i
        return None

    def _index_of_slot_id(self, slot_id: str) -> int | None:
        return next((i for i, slot in enumerate(self.store.get_slots()) if slot.slot_id == slot_id), None)

    def _set_slot_cursor(self, cursor: str) -> None:
        for btn in self._slot_buttons:
            btn.configure(cursor=cursor)

    def _slot_at_pointer(self, x_root: int, y_root: int) -> int | None:
        try:
            widget = self.root.winfo_containing(x_root, y_root)
        except tk.TclError:
            return None
        while widget is not None:
            hit = self._slot_hit_targets.get(widget)
            if hit is not None:
                return hit
            widget = getattr(widget, "master", None)
        return None

    def _autoscroll_slots(self, x_root: int, y_root: int) -> None:
        canvas = self._slot_canvas
        if canvas is None:
            return
        margin = 28
        try:
            left = int(canvas.winfo_rootx())
            top = int(canvas.winfo_rooty())
            width = int(canvas.winfo_width())
            height = int(canvas.winfo_height())
        except tk.TclError:
            return
        if width <= 1 or height <= 1:
            return
        if not (left <= x_root <= left + width and top <= y_root <= top + height):
            return
        if y_root < top + margin:
            canvas.yview_scroll(-1, "units")
        elif y_root > top + height - margin:
            canvas.yview_scroll(1, "units")

    def _show_drag_feedback(self) -> None:
        self._refresh_buttons()
        if self._drag_index is not None:
            self._slot_buttons[self._drag_index].configure(bg="#6a5528")
        if self._drop_target is None or self._drop_target == self._drag_index:
            return
        self._slot_buttons[self._drop_target].configure(bg="#355070")

    @preparation_only
    def _toggle_slot_kind(self, index: int) -> None:
        slots = self.store.get_slots()
        if index < 0 or index >= len(slots):
            return
        new = "se" if slots[index].kind == "bgm" else "bgm"
        self.store.set_slot_kind(index, new)
        self._save_ui_settings("音源種別変更時")
        self._refresh_buttons()
        label = "BGM" if new == "bgm" else "SE"
        self._set_status(f"枠 {index + 1} を{label}に変更")

    def _on_left_click(self, index: int, kind: str | None = None) -> None:
        del kind
        self._play_slot(index)

    def _play_slot(self, index: int, kind: str | None = None, *, ticket=None):
        del kind
        slots = self.store.get_slots()
        if index < 0 or index >= len(slots):
            return
        slot = slots[index]
        kind = slot.kind if slot.kind in ("bgm", "se") else "se"
        if not slot.is_assigned():
            if self.performance.mode == "本番":
                self._set_status(f"枠 {index+1} は未割当です")
                return
            messagebox.showinfo(
                "未割当",
                "右クリックから音声ファイルを割り当ててください。",
                parent=self.root,
            )
            return

        path = Path(slot.audio_path)
        if not path.is_file():
            if self.performance.mode == "本番":
                self._set_status(f"{slot.display_label(index)} が見つかりません。スキップまたは準備で再割当してください")
                return
            messagebox.showerror(
                "ファイルなし",
                f"音声ファイルが見つかりません:\n{slot.audio_path}",
                parent=self.root,
            )
            return

        label = slot.display_label(index)
        if self.performance.mode != "本番" and self.store.state.confirm_before_play:
            listener = self.store.state.current_listener
            notes = []
            if slot.description.strip():
                notes.append(f"開始: {slot.description.strip()}")
            if slot.end_description.strip():
                notes.append(f"終了: {slot.end_description.strip()}")
            desc = ("\n" + "\n".join(notes)) if notes else ""
            ok = messagebox.askokcancel(
                "再生確認",
                f"リスナー: {listener}\n{self._slot_title(index)}: {label}{desc}\n\n再生しますか？",
                parent=self.root,
            )
            if not ok:
                self._set_status("キャンセル")
                return

        if ((self.performance.fault and self.store.state.mix_enabled)
                or (self.performance.mode == "本番" and not self.mixer.is_running())):
            self._set_status(self.performance.fault or "送出停止中。再接続してください")
            return
        if self.store.state.mix_enabled and not self.mixer.is_running():
            self._start_mix()
            if not self.mixer.is_running():
                return
        if self.mixer.is_running():
            self.performance.apply_send_route()

        if self.store.state.mix_enabled and self.performance.mode != "本番" and not self.performance.send_test.get():
            if self._resolve_device_index(self._monitor_var.get(), self._output_devices) is None:
                self._set_status("試聴先がありません。自己モニターを選択してください")
                return
        loop = bool(slot.loop)
        def ready(samples):
            if ticket and ticket != self.performance.runner.pending:
                return
            if self.store.get_slots()[index] is not slot or Path(slot.audio_path) != path:
                self.performance.runner.finish(ticket, False)
                return
            if self._replace_needs_fade(kind, index):
                self._queue_after_fade(kind, index, path, loop, label, samples, ticket)
            else:
                self._start_playback_now(index, kind, path, loop, label, samples, ticket)

        def failed(reason):
            self.performance.runner.finish(ticket, False)
            self._refresh_buttons()
            self._set_status(f"{label} の読込失敗: {reason}。再割当または再試行してください")

        if self.mixer.is_running() or ticket is not None:
            layered = kind == "se" and self.store.state.multi_se and self.mixer.is_running()
            self.library.request(kind, path, ready, failed, ticket=ticket, layered=layered)
        else:
            ready(None)
        return True

    def _replace_needs_fade(self, kind: str, index: int) -> bool:
        """別のBGMへ切り替えるときだけ、今の曲をフェードしてから始める。"""
        if kind != "bgm" or self.store.state.crossfade or not self.store.state.fade_seconds:
            return False
        playing = self._playing_slots.get(kind)
        fading = bool(self._fading.get(kind))
        if playing is None and not fading:
            return False
        if playing == index and not fading and kind not in self._queued_play:
            return False
        running = getattr(self.mixer, "is_running", None)
        return callable(running) and bool(running())

    def _queue_after_fade(
        self,
        kind: str,
        index: int,
        path: Path,
        loop: bool,
        label: str,
        samples=None,
        ticket=None,
    ) -> None:
        old = self._queued_play.get(kind)
        if old and old.get("ticket") and old["ticket"] != ticket:
            self.performance.runner.finish(old["ticket"], False)
        self._queued_play[kind] = {
            "ticket": ticket,
            "slot_id": self.store.get_slots()[index].slot_id,
            "path": path,
            "loop": loop,
            "label": label,
            "samples": samples,
        }
        if not self._fading.get(kind):
            fade = getattr(self.player, "fade_out", None)
            if callable(fade):
                fade(kind=kind, seconds=self.store.state.fade_seconds)
            else:
                self.player.stop(kind=kind)
            self._fading[kind] = True
        if self._switch_after.get(kind) is None:
            self._switch_after[kind] = self.root.after(
                int(self.store.state.fade_seconds * 1000),
                lambda k=kind: self._start_queued(k),
            )
        area = "BGM" if kind == "bgm" else "SE"
        self._set_status(f"{area}をフェードしてから {label}")
        self._refresh_buttons()

    def _start_queued(self, kind: str) -> None:
        self._switch_after[kind] = None
        if kind not in self._queued_play:
            return
        if self._fading.get(kind):
            self.player.stop(kind=kind)
        self._finish_fade(kind)

    def cancel_cue_request(self):
        ticket = self.performance.runner.pending
        if ticket:
            if self._preview_ticket == ticket:
                self._preview_token += 1
                self.player.stop()
                self._preview_ticket = None
            self.library.cancel_ticket(ticket)
            for kind, job in list(self._queued_play.items()):
                if job.get("ticket") == ticket:
                    self._queued_play.pop(kind)
                    self._cancel_switch_after(kind)

    def _cancel_switch_after(self, kind: str) -> None:
        after_id = self._switch_after.get(kind)
        if after_id is None:
            return
        self._switch_after[kind] = None
        try:
            self.root.after_cancel(after_id)
        except tk.TclError:
            pass

    def _start_playback_now(
        self,
        index: int,
        kind: str,
        path: Path,
        loop: bool,
        label: str,
        samples=None,
        ticket=None,
    ) -> None:
        layered = kind == "se" and self.store.state.multi_se and self.mixer.is_running()
        if not layered:
            self._apply_slot_volume_to_bar(index, only_if_playing=False)
        generation = self.performance.generation
        using_mixer = self.mixer.is_running()
        self._preview_token += 1
        token = self._preview_token
        self._preview_ticket = ticket if not using_mixer else None

        def event(callback):
            self._finished_events.put((generation, token, callback))

        slot_id = self.store.get_slots()[index].slot_id

        def preview_started():
            current = self._index_of_slot_id(slot_id)
            if current is None:
                self.performance.runner.finish(ticket, False)
                return
            self._playing_slots.clear()
            self._mark_started(current, kind, label, loop, ticket, preview=True)

        def preview_finished():
            current = self._index_of_slot_id(slot_id)
            if current is not None:
                self._on_play_finished(current, kind)

        def preview_failed(reason):
            self.performance.runner.finish(ticket, False)
            self._playing_slots.pop(kind, None)
            self._refresh_buttons()
            self._set_status(f"端末の試聴に失敗: {reason}")

        try:
            play_id = self.player.play(
                path,
                on_finished=None if using_mixer else lambda: event(preview_finished),
                on_started=None if using_mixer else lambda: event(preview_started),
                on_error=None if using_mixer else lambda reason: event(lambda: preview_failed(reason)),
                stop_previous=not layered,
                loop_range=(self.store.get_slots()[index].loop_start, self.store.get_slots()[index].loop_end),
                crossfade=self.store.state.fade_seconds if self.store.state.crossfade and kind == "bgm" else 0,
                kind=kind,
                loop=loop,
                gain=self._slot_gain(index) if layered else 1.0,
                samples=samples,
                require_mixer=self.performance.mode == "本番" or self.store.state.mix_enabled,
            )
        except (AudioPlayerError, AudioMixerError) as exc:
            self.performance.runner.finish(ticket, False)
            if self.performance.mode != "本番":
                messagebox.showerror("再生エラー", str(exc), parent=self.root)
            self._set_status(f"再生失敗: {exc}")
            return

        if not using_mixer:
            self._set_status(f"端末で試聴を開始中: {label}")
            self._drain_preview_events()
            return
        try:
            self.wave.select(self.store.get_slots()[index], self.library.key(path))
        except OSError:
            self.wave.select(None, None)
        if isinstance(play_id, int):
            self.show.active[play_id] = self.store.get_slots()[index]
        self._mark_started(index, kind, label, loop, ticket)

    def _mark_started(self, index, kind, label, loop, ticket, preview=False):
        self.performance.runner.finish(ticket, True)
        self._armed_slot[kind] = index
        self._playing_slots[kind] = index
        repeat = " / 繰り返し" if loop else ""
        kind_label = "BGM" if kind == "bgm" else "SE"
        route = "端末試聴・" if preview else ""
        self._set_status(f"{route}再生中({kind_label}{repeat}): {label}")
        self._refresh_buttons()

    def _slot_gain(self, index: int) -> float:
        slots = self.store.get_slots()
        if index < 0 or index >= len(slots):
            return 1.0
        return float(slots[index].volume)

    def _on_play_finished(self, index: int, kind: str | None = None) -> None:
        faded_kind: str | None = None
        kinds = (kind,) if kind in ("bgm", "se") else tuple(self._playing_slots.keys())
        for kind in kinds:
            playing = self._playing_slots.get(kind)
            if playing != index:
                continue
            if self._fading.get(kind):
                self._fading[kind] = False
                faded_kind = kind
                self._playing_slots.pop(kind, None)
                self._show_span(kind, 0, 0)
            else:
                self._playing_slots.pop(kind, None)
        self._refresh_buttons()
        if faded_kind is not None:
            self._set_status("BGM停止" if faded_kind == "bgm" else "SE停止")
            return
        self._set_status("再生終了")

    def _finish_fade(self, kind: str) -> None:
        job = self._queued_play.pop(kind, None)
        self._cancel_switch_after(kind)
        self._fading[kind] = False
        self._playing_slots.pop(kind, None)
        self._show_span(kind, 0, 0)
        if job is not None:
            ticket = job.get("ticket")
            # An implicit cue list changes order after a drag and cancels its
            # old ticket. A manual queued play has no ticket and can continue.
            if ticket is None or ticket == self.performance.runner.pending:
                index = self._index_of_slot_id(job["slot_id"])
                if index is not None:
                    slot = self.store.get_slots()[index]
                    if slot.is_assigned() and Path(slot.audio_path) == job["path"]:
                        self._start_playback_now(
                            index, kind, job["path"], job["loop"], job["label"], job.get("samples"), ticket
                        )
                        return
            # The old clip may finish its fade, but do not start a stale queued sound.
            self.performance.runner.finish(ticket, False)
            self._refresh_buttons()
            return
        self._refresh_buttons()
        self._set_status("BGM停止" if kind == "bgm" else "SE停止")

    def _sample_rate(self) -> float:
        rate = getattr(self.mixer, "sample_rate", 48000)
        if isinstance(rate, (int, float)) and rate > 0:
            return float(rate)
        return 48000.0

    def _span_for(self, kind: str) -> tuple[int, int] | None:
        running = getattr(self.mixer, "is_running", None)
        if not callable(running) or not bool(running()):
            return None
        getter = getattr(self.mixer, "playback_span", None)
        if not callable(getter):
            return None
        span = getter(kind)
        if (
            isinstance(span, tuple)
            and len(span) == 2
            and isinstance(span[0], (int, float))
            and isinstance(span[1], (int, float))
        ):
            return int(span[0]), int(span[1])
        return None

    def _show_span(self, kind: str, position: int, length: int) -> None:
        label = self._seek_labels.get(kind)
        var = self._seek_vars.get(kind)
        if label is None or var is None:
            return
        rate = self._sample_rate()
        self._seek_guard[kind] = True
        try:
            if length <= 0:
                var.set(0)
            else:
                var.set(max(0.0, min(float(SEEK_MAX), (position / length) * SEEK_MAX)))
            label.configure(
                text=f"{self._format_clock(position / rate)} / {self._format_clock(length / rate)}"
            )
        finally:
            self._seek_guard[kind] = False

    @staticmethod
    def _format_clock(seconds: float) -> str:
        total = max(0, int(seconds))
        return f"{total // 60}:{total % 60:02d}"

    def _begin_seek(self, kind: str) -> None:
        self._seek_drag[kind] = True

    def _end_seek(self, kind: str) -> None:
        if self._seek_drag.get(kind):
            self._on_seek_moved(kind, str(self._seek_vars[kind].get()))
        self._seek_drag[kind] = False

    def _on_seek_moved(self, kind: str, value: str) -> None:
        if self._seek_guard.get(kind) or not self._seek_drag.get(kind):
            return
        try:
            ratio = float(value) / SEEK_MAX
        except (TypeError, ValueError):
            return
        ratio = max(0.0, min(1.0, ratio))
        running = getattr(self.mixer, "is_running", None)
        seek = getattr(self.mixer, "seek_kind", None)
        if callable(seek) and callable(running) and bool(running()):
            seek(kind, ratio)
            if self._fading.get(kind):
                self._fading[kind] = False
                self._queued_play.pop(kind, None)
                self._cancel_switch_after(kind)
                label = "BGM" if kind == "bgm" else "SE"
                self._set_status(f"{label}のフェードを解除")

    def _drain_preview_events(self):
        while not self._finished_events.empty():
            generation, token, callback = self._finished_events.get_nowait()
            if generation == self.performance.generation and token == self._preview_token:
                callback()

    def _poll_transport(self) -> None:
        try:
            self._drain_preview_events()
            if not self._startup_pending:
                self.performance.tick()
                self.mixer_view.refresh()
            self.library.poll()
            self.show.tick()
            self.wave.tick()
            if self.editing.controller:
                self.editing.controller.poll(self.performance.dispatch)
            self._sync_transport()
        finally:
            try:
                self._poll_after = self.root.after(100, self._poll_transport)
            except tk.TclError:
                self._poll_after = None

    def _sync_transport(self) -> None:
        for kind in ("bgm", "se"):
            span = self._span_for(kind)
            if span is None:
                if self._fading.get(kind):
                    self._finish_fade(kind)
                elif kind not in self._playing_slots and not self._seek_drag.get(kind):
                    self._show_span(kind, 0, 0)
                continue
            if not self._seek_drag.get(kind):
                self._show_span(kind, span[0], span[1])

    def _stop_playback(self) -> None:
        self.performance.cancel()
        self.library.jobs.clear()
        self.show.active.clear()
        self.show.gains.clear()
        if self.editing.controller:
            self.editing.controller.discard()
        self._cancel_volume_fade()
        self._queued_play.clear()
        for kind in ("bgm", "se"):
            self._cancel_switch_after(kind)
            self._fading[kind] = False
        self.player.stop()
        self._playing_slots.clear()
        self._refresh_buttons()
        self._set_status("全音源を停止しました。マイクの状態は維持します")

    # ------------------------------------------------------------------
    # 右クリック
    # ------------------------------------------------------------------

    def _on_right_click(self, event, index: int, kind: str | None = None) -> str:
        del kind
        if self.performance.mode != "準備":
            return "break"
        self._context_index = index
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()
        return "break"

    @preparation_only
    def _menu_assign(self) -> None:
        index = self._context_index
        if index is None:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title=f"{self._slot_title(index)} に割り当てる音声",
            filetypes=AUDIO_FILETYPES,
        )
        if not path:
            return
        self.store.assign_slot(index, path)
        self._finish_slot_media_edit(f"割当: {self._slot_title(index)} / {Path(path).name}")

    @preparation_only
    def _menu_rename(self) -> None:
        index = self._context_index
        if index is None:
            return
        slot = self.store.get_slots()[index]
        new_label = simpledialog.askstring(
            "ラベル変更",
            f"{self._slot_title(index)} の表示名:",
            initialvalue=slot.display_label(index),
            parent=self.root,
        )
        if new_label is None:
            return
        self.store.set_slot_label(index, new_label)
        self._save_ui_settings("音源ラベル変更時")
        self._refresh_buttons()
        self._set_status(f"ラベル変更: {new_label}")

    @preparation_only
    def _menu_edit_description(self) -> None:
        index = self._context_index
        if index is None:
            return
        slot = self.store.get_slots()[index]
        new_start = simpledialog.askstring(
            "開始の説明",
            f"{self._slot_title(index)} の開始:",
            initialvalue=slot.description,
            parent=self.root,
        )
        if new_start is None:
            return
        new_end = simpledialog.askstring(
            "終了の説明",
            f"{self._slot_title(index)} の終了:",
            initialvalue=slot.end_description,
            parent=self.root,
        )
        if new_end is None:
            return
        self.store.set_slot_description(index, new_start)
        self.store.set_slot_end_description(index, new_end)
        self._save_ui_settings("音源説明変更時")
        self._refresh_buttons()
        wrote = bool(new_start.strip() or new_end.strip())
        self._set_status("説明を更新" if wrote else "説明を消しました")

    def _menu_set_bgm(self) -> None:
        self._set_context_kind("bgm")

    def _menu_set_se(self) -> None:
        self._set_context_kind("se")

    def _menu_toggle_loop(self) -> None:
        index = self._context_index
        if index is None:
            return
        self._toggle_slot_loop(index)

    @preparation_only
    def _set_context_kind(self, kind: str) -> None:
        index = self._context_index
        if index is None:
            return
        self.store.set_slot_kind(index, kind)
        self._save_ui_settings("音源種別変更時")
        self._refresh_buttons()
        label = "BGM" if kind == "bgm" else "SE"
        self._set_status(f"枠 {index + 1} を{label}に変更")

    @preparation_only
    def _menu_clear(self) -> None:
        index = self._context_index
        if index is None:
            return
        slot = self.store.get_slots()[index]
        if not slot.is_assigned():
            self._set_status("既に未割当")
            return
        label = slot.display_label(index)
        if not messagebox.askokcancel(
            "割当削除",
            f"{self._slot_title(index)}「{label}」の割当を削除しますか？",
            parent=self.root,
        ):
            return
        self.store.clear_slot(index)
        self._finish_slot_media_edit(f"割当解除: {self._slot_title(index)}")

    def _finish_slot_media_edit(self, status: str, *, phase: str = "音源割当変更時") -> None:
        # Keep the current session and its visible slots in sync even if the
        # config file cannot be written. Existing file-keyed cache entries may
        # still be shared by another slot and should not be evicted here.
        self._refresh_buttons()
        self._save_ui_settings(phase, status)

    # ------------------------------------------------------------------
    # 終了
    # ------------------------------------------------------------------

    def _toggle_always_on_top(self) -> None:
        enabled = bool(self._always_on_top_var.get())
        self.store.state.always_on_top = enabled
        self._apply_always_on_top()
        self._save_ui_settings("最前面設定変更時", "最前面: ON" if enabled else "最前面: OFF")

    def _apply_always_on_top(self) -> None:
        """常に最前面表示のON/OFFをウィンドウへ反映。"""
        enabled = bool(self.store.state.always_on_top)
        # Windows では一度 False にしてから True にすると反映が安定する
        self.root.attributes("-topmost", False)
        if enabled:
            self.root.attributes("-topmost", True)
            self.root.lift()
        self._always_on_top_var.set(enabled)

    def _set_status(self, text: str) -> None:
        self._status_text = text
        limit = 500
        warning = getattr(self, "_settings_warning", "")
        if warning:
            text = f"{text[:limit - 1 - len(warning)]}　{warning}"
        self._status_var.set(text[:limit])

    def _save_ui_settings(self, phase: str, status: str | None = None, *, publish: bool = True) -> str:
        """Keep applied edits and history even when writing the settings fails."""
        warning = READ_ONLY_WARNING if self.store.read_only else ""
        if not warning:
            try:
                self.store.save()
            except OSError as exc:
                warning = "設定を保存できませんでした。保存先の空き容量と書き込み権限を確認してください。"
                if self._record_diagnostic is not None:
                    self._record_diagnostic(f"{phase}: {warning} ({self.store.path}: {exc})")
        if warning:
            # Even without a disk save, each edit must be undoable in this session.
            self.store.history.record(self.store.state)
        previous = getattr(self, "_settings_warning", "")
        self._settings_warning = warning
        if publish and (status is not None or warning != previous):
            self._set_status(status if status is not None else getattr(self, "_status_text", "準備完了"))
        return warning

    def _on_close(self) -> None:
        self._startup_closed.set()
        self._cancel_scheduled_saves()
        if self._startup_after is not None:
            self.root.after_cancel(self._startup_after)
            self._startup_after = None
        self.mixer_view.close()
        self.performance.cancel()
        self._cancel_volume_fade()
        for kind in ("bgm", "se"):
            self._cancel_switch_after(kind)
        if self._poll_after is not None:
            try:
                self.root.after_cancel(self._poll_after)
            except tk.TclError:
                pass
            self._poll_after = None
        self.editing.close()
        if self.root.winfo_ismapped():
            self.store.state.window_size = [self.root.winfo_width(), self.root.winfo_height()]
        self.library.close()
        self.player.stop()
        if self._startup_pending != "mix":
            self.mixer.stop()
        self._save_ui_settings("終了時", publish=False)
        for win in list(self._help_windows):
            try:
                win.destroy()
            except tk.TclError:
                pass
        self._help_windows.clear()
        self.root.destroy()
