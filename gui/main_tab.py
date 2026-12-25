import tkinter as tk
import tkinter.ttk as ttk
from tkinter import messagebox
from typing import Callable
from PIL import Image, ImageTk
import numpy as np

class MainTab(ttk.Frame):
    def __init__(self, parent, engine, config, on_toggle: Callable):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.on_toggle = on_toggle
        self._preview_win = None
        self._windows = []
        self._filtered_windows = []
        self._build()
        self._poll()

    def _build(self):
        data = self.config.data

        # ---- Status ----
        status_frame = tk.LabelFrame(self, text="Status")
        status_frame.pack(fill="x", padx=5, pady=5)

        self._lbl_status = tk.Label(status_frame, text="Status: Stopped", font=("Segoe UI", 10, "bold"), anchor="w")
        self._lbl_status.pack(anchor="w", padx=5, pady=(5, 0))
        self._lbl_state = tk.Label(status_frame, text="Idle", anchor="w")
        self._lbl_state.pack(anchor="w", padx=5)
        self._lbl_charpos = tk.Label(status_frame, text="Char Pos: N/A", anchor="w")
        self._lbl_charpos.pack(anchor="w", padx=5)
        self._lbl_idle = tk.Label(status_frame, text="", anchor="w", fg="gray")
        self._lbl_idle.pack(anchor="w", padx=5)
        self._lbl_gm = tk.Label(status_frame, text="", anchor="w", fg="red", font=("Segoe UI", 9, "bold"))
        self._lbl_gm.pack(anchor="w", padx=5, pady=(0, 5))

        # ---- Controls ----
        controls_frame = tk.LabelFrame(self, text="Controls")
        controls_frame.pack(fill="x", padx=5, pady=5)

        self._btn_start = tk.Button(controls_frame, text="Start (F9)", width=20, command=self.on_toggle)
        self._btn_start.pack(padx=5, pady=(5, 2))
        tk.Button(controls_frame, text="Recalibrate Position (F6)", width=20, command=self._calibrate).pack(padx=5, pady=2)
        tk.Button(controls_frame, text="Screenshot Char Region", width=20, command=self._show_preview).pack(padx=5, pady=(2, 5))

        self._mode_var = tk.StringVar(value=data.get("capture_mode", "normal"))
        mode_frame = tk.Frame(controls_frame)
        mode_frame.pack(pady=(0, 5))
        tk.Radiobutton(mode_frame, text="Normal", variable=self._mode_var, value="normal",
                        command=self._on_mode_change).pack(side="left")
        tk.Radiobutton(mode_frame, text="Background", variable=self._mode_var, value="background",
                        command=self._on_mode_change).pack(side="left")
        tk.Radiobutton(mode_frame, text="Browser", variable=self._mode_var, value="browser",
                        command=self._on_mode_change).pack(side="left")

        cdp_row = tk.Frame(controls_frame)
        cdp_row.pack(pady=(0, 5))
        tk.Label(cdp_row, text="Browser mode CDP port:").pack(side="left", padx=(0, 3))
        self._cdp_port = tk.Entry(cdp_row, width=6)
        self._cdp_port.insert(0, str(data.get("cdp_port", 9222)))
        self._cdp_port.pack(side="left")
        self._cdp_port.bind("<FocusOut>", lambda e: self._save_int("cdp_port", self._cdp_port.get()))
        tk.Label(cdp_row, text="(Chrome must be launched with --remote-debugging-port=<port>)",
                 fg="gray").pack(side="left", padx=(5, 0))

        self._gm_alarm_var = tk.BooleanVar(value=data.get("gm_alarm_enabled", True))
        tk.Checkbutton(controls_frame, text="GM / Anti-Bot Alarm (BOT CHECK)", variable=self._gm_alarm_var,
                        command=lambda: self._save_bool("gm_alarm_enabled", self._gm_alarm_var.get())
                        ).pack(pady=(0, 5))

        # ---- Target ----
        target_frame = tk.LabelFrame(self, text="Target")
        target_frame.pack(fill="x", padx=5, pady=5)

        tk.Label(target_frame, text="Filter:").pack(side="left", padx=(5, 2))
        self._filter_var = tk.StringVar(value=data.get("window_title_filter", ""))
        self._filter_var.trace_add("write", lambda *a: self._apply_filter())
        tk.Entry(target_frame, textvariable=self._filter_var, width=15).pack(side="left", padx=2)

        self._window_var = tk.StringVar()
        self._window_cb = ttk.Combobox(target_frame, textvariable=self._window_var, state="readonly", width=35)
        self._window_cb.pack(side="left", expand=True, fill="x", padx=2)
        self._window_cb.bind("<<ComboboxSelected>>", self._on_window_select)

        tk.Button(target_frame, text="Refresh", command=self._refresh_windows).pack(side="left", padx=(2, 5))

        # ---- Main Attack ----
        attack_frame = tk.LabelFrame(self, text="Main Attack")
        attack_frame.pack(fill="x", padx=5, pady=5)
        tk.Label(attack_frame, text="Key:").pack(side="left", padx=(5, 2), pady=5)
        self._atk_key = tk.Entry(attack_frame, width=8)
        self._atk_key.insert(0, str(data.get("attack_key", "")))
        self._atk_key.pack(side="left", padx=2, pady=5)
        self._atk_key.bind("<FocusOut>", lambda e: self._save_field("attack_key", self._atk_key.get()))

        self._atk_mode_var = tk.StringVar(value=data.get("attack_mode", "hold"))
        tk.Radiobutton(attack_frame, text="Hold", variable=self._atk_mode_var, value="hold",
                        command=self._on_attack_mode_change).pack(side="left", padx=(15, 2), pady=5)
        tk.Radiobutton(attack_frame, text="Tap", variable=self._atk_mode_var, value="tap",
                        command=self._on_attack_mode_change).pack(side="left", padx=2, pady=5)

        # ---- Keyboard Macro ----
        macro_frame = tk.LabelFrame(self, text="Keyboard Macro")
        macro_frame.pack(fill="x", padx=5, pady=5)
        if data.get("patrol_enabled"):
            mode = "patrol"
        elif data.get("macro_enabled"):
            mode = "record"
        else:
            mode = "off"
        self._macro_mode_var = tk.StringVar(value=mode)
        mode_row = tk.Frame(macro_frame)
        mode_row.pack(anchor="w", padx=5, pady=(5, 0))
        for text, value in (("Off", "off"), ("Recorded loop", "record"), ("Patrol", "patrol")):
            tk.Radiobutton(mode_row, text=text, variable=self._macro_mode_var, value=value,
                           command=self._on_macro_mode_change).pack(side="left")
        tk.Label(macro_frame, text="Recorded loop / Patrol replace the main attack and repositioning.",
                 fg="gray").pack(anchor="w", padx=5)
        macro_row = tk.Frame(macro_frame)
        macro_row.pack(fill="x", padx=5, pady=(0, 5))
        self._btn_record = tk.Button(macro_row, text="Record (F7)", width=18, command=self.toggle_record)
        self._btn_record.pack(side="left")
        self._lbl_macro = tk.Label(macro_row, text="", fg="gray", anchor="w")
        self._lbl_macro.pack(side="left", padx=(10, 0))
        self._update_macro_label()

        patrol_row = tk.Frame(macro_frame)
        patrol_row.pack(fill="x", padx=5, pady=(0, 2))
        self._patrol_left = self._patrol_x_entry(patrol_row, "Patrol Left X:", "patrol_left_x")
        self._patrol_right = self._patrol_x_entry(patrol_row, "Right X:", "patrol_right_x")

        patrol_keys_row = tk.Frame(macro_frame)
        patrol_keys_row.pack(fill="x", padx=5)
        tk.Label(patrol_keys_row, text="Keys:").pack(side="left", padx=(0, 3))
        self._patrol_keys = tk.Entry(patrol_keys_row, width=18)
        self._patrol_keys.insert(0, str(data.get("patrol_keys", "space,a,c")))
        self._patrol_keys.pack(side="left", padx=(0, 10))
        self._patrol_keys.bind("<FocusOut>", lambda e: self._save_field("patrol_keys", self._patrol_keys.get()))
        tk.Label(patrol_keys_row, text="Delay:").pack(side="left", padx=(0, 3))
        self._patrol_delay = tk.Entry(patrol_keys_row, width=5)
        self._patrol_delay.insert(0, str(data.get("patrol_key_delay", 0.2)))
        self._patrol_delay.pack(side="left")
        self._patrol_delay.bind("<FocusOut>", lambda e: self._save_float("patrol_key_delay", self._patrol_delay.get()))
        tk.Label(patrol_keys_row, text="s between keys", fg="gray").pack(side="left", padx=(2, 0))
        tk.Label(macro_frame, text="Longer wait after one key: add :seconds, e.g. space,a,c:0.8",
                 fg="gray").pack(anchor="w", padx=5, pady=(0, 2))

        # Background-mode arrow form: games differ in which one they accept.
        arrow_row = tk.Frame(macro_frame)
        arrow_row.pack(fill="x", padx=5, pady=(0, 5))
        tk.Label(arrow_row, text="Background arrows:").pack(side="left", padx=(0, 3))
        self._arrow_style_names = {label: key for key, label in self.BG_ARROW_LABELS}
        current = dict(self.BG_ARROW_LABELS).get(data.get("bg_arrow_style", "post_ext"), self.BG_ARROW_LABELS[0][1])
        self._arrow_style_var = tk.StringVar(value=current)
        cb = ttk.Combobox(arrow_row, textvariable=self._arrow_style_var, state="readonly", width=17,
                          values=[label for _, label in self.BG_ARROW_LABELS])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._save_arrow_settings())
        self._fake_active_var = tk.BooleanVar(value=data.get("bg_fake_active", False))
        tk.Checkbutton(arrow_row, text="Fake active", variable=self._fake_active_var,
                       command=self._save_arrow_settings).pack(side="left", padx=(6, 0))
        self._btn_test_arrows = tk.Button(arrow_row, text="Test", command=self._test_arrows)
        self._btn_test_arrows.pack(side="left", padx=(6, 0))

        # ---- Repositioning ----
        repo_frame = tk.LabelFrame(self, text="Repositioning")
        repo_frame.pack(fill="x", padx=5, pady=5)
        self._repose_var = tk.BooleanVar(value=data.get("reposition_enabled", True))
        tk.Checkbutton(repo_frame, text="Enable Reposition", variable=self._repose_var,
                        command=self._on_repose_toggle).pack(side="left", padx=5, pady=5)
        self._lbl_calib = tk.Label(repo_frame, text=f"Calib X: {data.get('calib_x')}")
        self._lbl_calib.pack(side="left", padx=(15, 5), pady=5)

        # ---- Repo Control ----
        repo_ctrl = tk.LabelFrame(self, text="Repo Control")
        repo_ctrl.pack(fill="x", padx=5, pady=5)

        offsets_row = tk.Frame(repo_ctrl)
        offsets_row.pack(fill="x", padx=5, pady=(5, 2))

        def _int_entry(label, key, default):
            tk.Label(offsets_row, text=label).pack(side="left", padx=(0, 3))
            e = tk.Entry(offsets_row, width=5)
            e.insert(0, str(data.get(key, default)))
            e.pack(side="left", padx=(0, 10))
            e.bind("<FocusOut>", lambda ev: self._save_int(key, e.get()))
            return e

        _int_entry("L Off:", "l_offset", 5)
        _int_entry("R Off:", "r_offset", 5)
        _int_entry("Tol:", "tolerance", 2)

        facing_row = tk.Frame(repo_ctrl)
        facing_row.pack(fill="x", padx=5, pady=(2, 5))
        tk.Label(facing_row, text="Facing:").pack(side="left", padx=(0, 5))
        preferred = data.get("preferred_facing", "right")
        self._facing_l_btn = tk.Button(facing_row, text="L", width=3, command=lambda: self._set_facing("left"),
                                        relief="sunken" if preferred == "left" else "raised")
        self._facing_l_btn.pack(side="left")
        self._facing_r_btn = tk.Button(facing_row, text="R", width=3, command=lambda: self._set_facing("right"),
                                        relief="sunken" if preferred == "right" else "raised")
        self._facing_r_btn.pack(side="left", padx=(3, 10))
        self._lbl_facing = tk.Label(facing_row, text=f"  Cur: {self.engine.repositioner.current_facing}")
        self._lbl_facing.pack(side="left")

        self._simple_var = tk.BooleanVar(value=data.get("simple_reposition", True))
        tk.Checkbutton(repo_ctrl, text="Simple Reposition (Hold Arrow to Target)", variable=self._simple_var,
                        command=lambda: self._save_bool("simple_reposition", self._simple_var.get())
                        ).pack(anchor="w", padx=5, pady=(0, 2))

        aux_row = tk.Frame(repo_ctrl)
        aux_row.pack(fill="x", padx=5, pady=(0, 5))
        tk.Label(aux_row, text="Aux Move Key:").pack(side="left", padx=(0, 3))
        self._aux_key = tk.Entry(aux_row, width=6)
        self._aux_key.insert(0, str(data.get("aux_move_key", "")))
        self._aux_key.pack(side="left", padx=(0, 10))
        self._aux_key.bind("<FocusOut>", lambda e: self._save_field("aux_move_key", self._aux_key.get()))
        self._hold_aux_var = tk.BooleanVar(value=data.get("hold_aux_key", False))
        tk.Checkbutton(aux_row, text="Hold Move + Aux Key", variable=self._hold_aux_var,
                        command=lambda: self._save_bool("hold_aux_key", self._hold_aux_var.get())
                        ).pack(side="left")

        self._idle_var = tk.BooleanVar(value=data.get("idle_move_enabled", True))
        tk.Checkbutton(repo_ctrl, text="Idle Move (hold facing if no movement for 30s)", variable=self._idle_var,
                        command=lambda: self._save_bool("idle_move_enabled", self._idle_var.get())
                        ).pack(anchor="w", padx=5, pady=(0, 5))

        dj_row = tk.Frame(repo_ctrl)
        dj_row.pack(fill="x", padx=5, pady=(0, 5))
        self._double_jump_var = tk.BooleanVar(value=data.get("double_jump_enabled", False))
        tk.Checkbutton(dj_row, text="Double Jump on Idle", variable=self._double_jump_var,
                        command=lambda: self._save_bool("double_jump_enabled", self._double_jump_var.get())
                        ).pack(side="left")
        tk.Label(dj_row, text="Every:").pack(side="left", padx=(10, 3))
        self._dj_interval = tk.Entry(dj_row, width=5)
        self._dj_interval.insert(0, str(data.get("double_jump_interval", 40.0)))
        self._dj_interval.pack(side="left")
        self._dj_interval.bind("<FocusOut>", lambda e: self._save_float("double_jump_interval", self._dj_interval.get()))
        tk.Label(dj_row, text="s").pack(side="left", padx=(2, 0))

        self._refresh_windows()

    # ---- Window targeting ----

    def _refresh_windows(self):
        self._windows = self.engine.window.list_windows()
        self._apply_filter()

    def _apply_filter(self):
        q = self._filter_var.get().lower()
        if q:
            self._filtered_windows = [(h, t) for h, t in self._windows if q in t.lower()]
        else:
            self._filtered_windows = list(self._windows)
        self._window_cb["values"] = [t for _, t in self._filtered_windows]

    def _on_window_select(self, _event):
        idx = self._window_cb.current()
        if not (0 <= idx < len(self._filtered_windows)):
            return
        hwnd, title = self._filtered_windows[idx]
        self.engine.window.set_target(hwnd)
        self.engine.inp.hwnd = hwnd
        self._window_var.set(title)

    # ---- Controls ----

    def _calibrate(self):
        x = self.engine.calibrate()
        if x is None:
            messagebox.showwarning("Calibration", "No yellow pixel found in minimap region.\nCheck the region settings and try again.")
            return
        self._lbl_calib.config(text=f"Calib X: {str(x)}")

    def _show_preview(self):
        if not self.engine.window.is_valid():
            messagebox.showwarning("Preview", "No target window selected or capture failed.")
            return

        if self._preview_win and self._preview_win.winfo_exists():
            self._preview_win.destroy()

        win = tk.Toplevel(self)
        win.title("Char Region Preview  (auto-refreshes)")
        win.resizable(False, False)
        self._preview_win = win

        self._preview_img_lbl = tk.Label(win)
        self._preview_img_lbl.pack()
        self._preview_info_lbl = tk.Label(win, text="", font=("Courier", 9))
        self._preview_info_lbl.pack(pady=2)
        tk.Label(
            win,
            text="Red = yellow pixels detected  |  Green line = measured X position\n"
                 "Adjust minimap region in Settings until the green line tracks the character dot.",
            fg="gray"
        ).pack(pady=4)

        self._preview_refresh(win)

    def _preview_refresh(self, win):
        if not win.winfo_exists():
            return

        img_arr, detected_x = self.engine.detector.capture_annotated_preview()

        if img_arr is not None:
            rgb = img_arr[:, :, :3][:, :, ::-1]
            pil_img = Image.fromarray(rgb.astype(np.uint8))
            scale = max(2, 400 // pil_img.width)
            pil_img = pil_img.resize((pil_img.width * scale, pil_img.height * scale), Image.NEAREST)
            tk_img = ImageTk.PhotoImage(pil_img)
            self._preview_img_lbl.config(image=tk_img)
            self._preview_img_lbl.image = tk_img

            calib = self.engine.repositioner.calib_x
            info = f"Detected X: {detected_x}   Calib X: {calib}"
            if detected_x is not None and calib is not None:
                diff = detected_x - calib
                info += f"   Diff: {diff:+d}"
            self._preview_info_lbl.config(text=info)
        else:
            self._preview_info_lbl.config(text="Capture failed — is the game window selected?")

        win.after(300, lambda: self._preview_refresh(win))

    def toggle_record(self, from_hotkey: bool = False):
        rec = self.engine.recorder
        if rec.recording:
            rec.stop()
            self._btn_record.config(text="Record (F7)")
            if rec.events:
                self.config.set("macro_events", rec.events)
                self.config.set("macro_duration", round(rec.duration, 3))
                self.config.save()
                self.engine.macro.load(rec.events, rec.duration)
            self._update_macro_label()
            return

        if self.engine.status.running:
            # F7 may also be a game key (or a Timed Action's key) - never pop
            # a dialog over the game for that, only for a button click.
            if from_hotkey:
                return
            messagebox.showwarning("Record", "Stop the bot before recording - its own key presses would be recorded too.")
            return
        if not rec.available():
            if from_hotkey:
                return
            messagebox.showwarning("Record", "Recording needs the 'keyboard' package (try running as Administrator).")
            return
        rec.start()
        self._btn_record.config(text="Stop Recording (F7)")
        self._lbl_macro.config(text="Recording... press F7 to stop", fg="red")

    BG_ARROW_LABELS = [
        ("post_ext", "1: Post + extended"),
        ("post_noext", "2: Post, no extended"),
        ("post_numpad", "3: Post, numpad code"),
        ("send_ext", "4: Send + extended"),
        ("send_noext", "5: Send, no extended"),
        ("thread_ext", "6: Thread message"),
        ("post_noscan", "7: Key code only"),
        ("keystate", "8: Held key state"),
        ("sendinput", "9: Real key press"),
    ]

    def _save_arrow_settings(self):
        self.config.set("bg_arrow_style", self._arrow_style_names.get(self._arrow_style_var.get(), "post_ext"))
        self.config.set("bg_fake_active", bool(self._fake_active_var.get()))
        self.config.save()
        self.engine.inp.bg_arrow_style = self.config.data["bg_arrow_style"]
        self.engine.inp.bg_fake_active = self.config.data["bg_fake_active"]

    def _test_arrows(self):
        """Hold Left 1.5 s then Right 1.5 s with the chosen background arrow
        form, without focusing the game - to find the form the game accepts."""
        if self.engine.status.running:
            messagebox.showinfo("Test arrows", "Stop the bot first.")
            return
        hwnd = self.engine.window.get_target()
        if not hwnd:
            messagebox.showwarning("Test arrows", "Select the game window first.")
            return
        import threading
        from bot.input_handler import InputHandler
        self._save_arrow_settings()
        inp = InputHandler()
        inp.method = "postmessage"
        inp.hwnd = hwnd
        inp.bg_arrow_style = self.config.data["bg_arrow_style"]
        inp.bg_fake_active = self.config.data["bg_fake_active"]
        left = self.config.data.get("facing_l_key", "left")
        right = self.config.data.get("facing_r_key", "right")
        self._btn_test_arrows.config(state="disabled", text="Testing...")

        def run():
            import time
            try:
                for key in (left, right):
                    inp.key_down(key)
                    time.sleep(1.5)
                    inp.key_up(key)
                    time.sleep(0.3)
            finally:
                self.after(0, lambda: self._btn_test_arrows.config(state="normal", text="Test"))

        threading.Thread(target=run, daemon=True).start()

    def _patrol_x_entry(self, parent, label: str, key: str) -> tk.Entry:
        tk.Label(parent, text=label).pack(side="left", padx=(0, 3))
        e = tk.Entry(parent, width=5)
        value = self.config.data.get(key)
        e.insert(0, "" if value is None else str(value))
        e.pack(side="left")
        e.bind("<FocusOut>", lambda ev: self._save_optional_int(key, e.get()))
        tk.Button(parent, text="Set", command=lambda: self._set_patrol_x(key, e)).pack(side="left", padx=(2, 12))
        return e

    def _set_patrol_x(self, key: str, entry: tk.Entry):
        """Use the character's current minimap X for this bound."""
        x = self.engine.detector.detect_char_x()
        if x is None:
            messagebox.showwarning("Patrol", "Character not found on the minimap - is the game window selected?")
            return
        entry.delete(0, "end")
        entry.insert(0, str(x))
        self._save_optional_int(key, str(x))

    def _save_optional_int(self, key: str, value: str):
        value = value.strip()
        if not value:
            self.config.set(key, None)
            self.config.save()
            return
        self._save_int(key, value)

    def _on_macro_mode_change(self):
        mode = self._macro_mode_var.get()
        self.config.set("macro_enabled", mode == "record")
        self.config.set("patrol_enabled", mode == "patrol")
        self.config.save()
        if mode == "patrol":
            left, right = self.config.data.get("patrol_left_x"), self.config.data.get("patrol_right_x")
            if left is None or right is None or left >= right:
                messagebox.showinfo("Patrol", "Set Patrol Left X and Right X (Left must be smaller than Right).")

    def _update_macro_label(self):
        events = self.config.data.get("macro_events", [])
        if not events:
            self._lbl_macro.config(text="Nothing recorded", fg="gray")
            return
        keys = [k for _, k, down in events if down]
        seq = ",".join(keys)
        if len(seq) > 45:
            seq = seq[:45] + "..."
        duration = self.config.data.get("macro_duration", 0.0)
        self._lbl_macro.config(text=f"{len(keys)} keys, {duration:.1f}s loop: {seq}", fg="gray")

    def _on_mode_change(self):
        self.config.set("capture_mode", self._mode_var.get())
        self.config.save()

    def _on_attack_mode_change(self):
        self._save_field("attack_mode", self._atk_mode_var.get())

    def _on_repose_toggle(self):
        self._save_bool("reposition_enabled", self._repose_var.get())
        self.engine.repositioner.enabled = self._repose_var.get()

    def _set_facing(self, direction: str):
        self.engine.repositioner.preferred_facing = direction
        self.engine.repositioner.current_facing = direction
        self._lbl_facing.config(text=f"  Cur: {direction}")
        if direction == "left":
            self._facing_l_btn.config(relief="sunken")
            self._facing_r_btn.config(relief="raised")
        else:
            self._facing_l_btn.config(relief="raised")
            self._facing_r_btn.config(relief="sunken")
        self._save_field("preferred_facing", direction)

    def _save_field(self, key: str, value: str):
        self.config.set(key, value.strip())
        self.config.save()

    def _save_int(self, key: str, value: str):
        try:
            self.config.set(key, int(value))
            self.config.save()
        except ValueError:
            return

    def _save_float(self, key: str, value: str):
        try:
            self.config.set(key, float(value))
            self.config.save()
        except ValueError:
            return

    def _save_bool(self, key: str, value: bool):
        self.config.set(key, value)
        self.config.save()

    def _poll(self):
        s = self.engine.status

        if s.running:
            self._lbl_status.config(text="Status: Running")
            self._btn_start.config(text="Stop (F9)")
        else:
            self._lbl_status.config(text="Status: Stopped")
            self._btn_start.config(text="Start (F9)")

        self._lbl_state.config(text=s.state)

        pos_text = str(s.char_x) if s.char_x is not None else "N/A"
        if s.calib_x is not None:
            pos_text += f"  (home: {s.calib_x})"
        self._lbl_charpos.config(text=pos_text)
        self._lbl_facing.config(text=f"  Cur: {s.facing}")

        if s.calib_x is not None:
            self._lbl_calib.config(text=f"Calib X: {str(s.calib_x)}")

        countdown = self.engine.idle_countdown()
        if countdown is None:
            self._lbl_idle.config(text="")
        else:
            self._lbl_idle.config(text=f"Idle move in: {countdown:.0f}s")

        self._lbl_gm.config(text="⚠ GM / ANTI-BOT CHECK DETECTED" if s.gm_detected else "")

        self.after(200, self._poll)

    def update_start_button(self, running: bool):
        self._btn_start.config(text="Stop (F9)" if running else "Start (F9)")
