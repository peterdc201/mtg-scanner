"""The Settings window: button colour, scanning (sounds, AI, foil detection), prices, and (once "Show advanced settings" is
ticked) the webcam's own controls and picture options for cheaper webcams."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from . import theme as T
from .shortcuts import SHORTCUTS
from .camera import CONTROLS, MAX_ZOOM, control_range


FLAG_OFF = "off"
FLAG_CHOICES = [FLAG_OFF, "10%", "20%", "30%", "50%", "100%"]


class SettingsWindow:
    def __init__(self, app):
        self.app = app
        win = self.win = ctk.CTkToplevel(app.root)
        win.title("Settings")
        win.configure(fg_color=T.BG)
        win.resizable(False, False)
        win.transient(app.root)
        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)
        T.title(body, "Settings", 18).pack(anchor="w")

        T.section(body, "Button colour").pack(anchor="w", pady=(14, 6))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        self.swatches: dict[str, ctk.CTkButton] = {}
        for name in T.ACCENTS:
            b = ctk.CTkButton(row, text=name, width=76, height=32, corner_radius=T.RADIUS, font=T.F(12),
                              command=lambda n=name: self.pick(n))
            b.pack(side="left", padx=(0, 8))
            self.swatches[name] = b
        self._paint_swatches()

        T.section(body, "Scanning").pack(anchor="w", pady=(20, 6))
        self.sound_var = tk.BooleanVar(value=app.sounds.enabled)
        T.switch(body, "Play a sound when a card is scanned", self.sound_var,
                 lambda: app.set_sounds(self.sound_var.get())).pack(anchor="w")
        ctk.CTkLabel(body, text="Rising notes: added · one note: found · falling notes: check it · buzz: not "
                                "recognised", font=T.F(11), text_color=T.MUTED, anchor="w").pack(fill="x", pady=(4, 0))
        self.ai_var = tk.BooleanVar(value=app.settings.get("use_ai", True))
        T.switch(body, "Use the AI when the picture can't tell", self.ai_var,
                 lambda: app.set_use_ai(self.ai_var.get())).pack(anchor="w", pady=(12, 0))
        ctk.CTkLabel(body, text="Off: cards are recognised by picture matching only (needs the picture index). "
                                "Cards it can't match are left for you to add by name.",
                     font=T.F(11), text_color=T.MUTED, anchor="w", wraplength=520, justify="left").pack(fill="x", pady=(4, 0))
        self.foil_var = tk.BooleanVar(value=app.settings.get("detect_foil", True))
        T.switch(body, "Detect foils automatically", self.foil_var,
                 lambda: app.set_detect_foil(self.foil_var.get())).pack(anchor="w", pady=(12, 0))
        ctk.CTkLabel(body, text="Off: the scan never turns Foil on by itself; you set it with the Foil switch. "
                                "(Printings only ever made in foil are still marked foil.)",
                     font=T.F(11), text_color=T.MUTED, anchor="w", wraplength=520, justify="left").pack(fill="x", pady=(4, 0))

        T.section(body, "Local AI").pack(anchor="w", pady=(20, 6))
        T.switch(body, "Shut down the local AI (Ollama) when I close the scanner", app.close_ai,
                 app._close_ai_changed).pack(anchor="w")

        T.section(body, "Backups").pack(anchor="w", pady=(20, 6))
        brow = ctk.CTkFrame(body, fg_color="transparent")
        brow.pack(fill="x")
        self.backup_label = ctk.CTkLabel(brow, text="", font=T.F(13), text_color=T.TEXT, anchor="w",
                                         justify="left", wraplength=330)
        self.backup_label.pack(side="left", fill="x", expand=True)
        T.button(brow, "Back up now", self._back_up_now, width=104).pack(side="right")
        T.button(brow, "Choose folder…", self._choose_backup, width=120).pack(side="right", padx=6)
        self.backup_clear = T.button(brow, "Only this PC", self._backup_here, width=100)
        self._show_backup()

        T.section(body, "Prices").pack(anchor="w", pady=(20, 6))
        self.daily_var = tk.BooleanVar(value=app.settings.get("daily_prices", True))
        T.switch(body, "Update prices once a day (for the price history graph)", self.daily_var,
                 lambda: app.set_daily_prices(self.daily_var.get())).pack(anchor="w")
        flag = ctk.CTkFrame(body, fg_color="transparent")
        flag.pack(anchor="w", pady=(8, 0))
        ctk.CTkLabel(flag, text="Colour cards whose price moved more than", font=T.F(13),
                     text_color=T.TEXT).pack(side="left")
        self.flag_var = tk.StringVar(value=FLAG_OFF if not app.settings.get("price_flag")
                                     else f"{app.settings['price_flag']}%")
        T.option_menu(flag, FLAG_CHOICES, self.flag_var, command=self._flag_changed, width=80).pack(side="left", padx=8)
        ctk.CTkLabel(flag, text="in a week (green up, red down)", font=T.F(13),
                     text_color=T.MUTED).pack(side="left")

        self.adv_var = tk.BooleanVar(value=bool(app.settings.get("advanced")))
        ctk.CTkCheckBox(body, text="Show advanced settings (webcam controls, picture upscaling)",
                        variable=self.adv_var, command=self._toggle_advanced, font=T.F(13), text_color=T.TEXT,
                        fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, border_color=T.SELECTED_HOVER,
                        corner_radius=4, border_width=2, checkbox_width=20, checkbox_height=20,
                        checkmark_color=T.ACCENT_TEXT).pack(anchor="w", pady=(20, 0))
        self.adv: ctk.CTkScrollableFrame | None = None
        self._pending: dict[str, str] = {}

        bottom = self.bottom = ctk.CTkFrame(body, fg_color="transparent")
        bottom.pack(fill="x", pady=(20, 0))
        T.button(bottom, "Keyboard shortcuts…", self.show_shortcuts, width=150).pack(side="left")
        if self.adv_var.get():
            self._build_advanced()
        T.button(bottom, "Close", self.win.destroy, width=90).pack(side="right")
        win.bind("<Escape>", lambda e: self.win.destroy())
        win.after(50, self._place)

    def _place(self) -> None:
        root, win = self.app.root, self.win
        win.update_idletasks()
        x = root.winfo_rootx() + (root.winfo_width() - win.winfo_reqwidth()) // 2
        y = root.winfo_rooty() + (root.winfo_height() - win.winfo_reqheight()) // 4
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.lift()
        win.focus_force()
        T.keep_on_screen(win, 50)

    def _paint_swatches(self) -> None:
        """Each swatch always shows its own colour; the chosen one gets a white ring and a tick."""
        for name, b in self.swatches.items():
            p, chosen = T.ACCENTS[name], name == T.ACCENT_NAME
            b.configure(fg_color=p["accent"], hover_color=p["hover"], text_color=p["text"],
                        text=f"✓ {name}" if chosen else name, border_width=2 if chosen else 0,
                        border_color=T.TEXT if name != "White" else "#7c818f")

    def pick(self, name: str) -> None:
        self.app.set_accent(name)
        self._paint_swatches()

    # ------------------------------------------------------------- advanced
    def show_shortcuts(self) -> None:
        win = ctk.CTkToplevel(self.win)
        win.title("Keyboard shortcuts")
        win.configure(fg_color=T.BG)
        win.resizable(False, False)
        win.transient(self.win)
        T.keep_on_screen(win)
        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)
        T.title(body, "Keyboard shortcuts", 16).pack(anchor="w", pady=(0, 12))
        keys = ctk.CTkFrame(body, fg_color="transparent")
        keys.pack(fill="x")
        for i, (key, what) in enumerate(SHORTCUTS):
            ctk.CTkLabel(keys, text=key, font=T.F(12, "bold"), text_color=T.TEXT, anchor="w").grid(
                row=i, column=0, sticky="w", padx=(0, 16), pady=1)
            ctk.CTkLabel(keys, text=what, font=T.F(12), text_color=T.MUTED, anchor="w").grid(
                row=i, column=1, sticky="w", pady=1)
        T.button(body, "Close", win.destroy, width=90).pack(anchor="e", pady=(16, 0))
        win.bind("<Escape>", lambda e: win.destroy())
        self.shortcuts_win = win

    # ------------------------------------------------------------ backups
    def _show_backup(self) -> None:
        chosen = self.app.settings.get("backup_folder")
        if chosen:
            self.backup_label.configure(text=f"Every day on this PC, and in\n{chosen}", text_color=T.TEXT)
            if not self.backup_clear.winfo_manager():
                self.backup_clear.pack(side="right")
        else:
            self.backup_label.configure(text="Every day, only on this PC. Choose a folder to keep a copy on a "
                                             "USB stick, OneDrive or Google Drive too.", text_color=T.MUTED)
            self.backup_clear.pack_forget()

    def _choose_backup(self) -> None:
        path = filedialog.askdirectory(parent=self.win, title="Where should the backups go too?",
                                       mustexist=True, initialdir=self.app.settings.get("backup_folder") or None)
        if not path:
            return
        self.app.settings["backup_folder"] = path
        self.app._save_settings()
        self._show_backup()
        self._back_up_now()

    def _backup_here(self) -> None:
        self.app.settings.pop("backup_folder", None)
        self.app._save_settings()
        self._show_backup()

    def _back_up_now(self) -> None:
        self.backup_label.configure(text="Backing up…", text_color=T.BUSY)

        def done(ok, msg):
            try:
                if self.win.winfo_exists():
                    self._show_backup()
                    if not ok:
                        self.backup_label.configure(text=msg, text_color=T.ERROR)
            except tk.TclError:
                pass
        self.app.back_up_now(done)

    def _flag_changed(self, choice: str) -> None:
        self.app.settings["price_flag"] = 0 if choice == FLAG_OFF else int(choice.rstrip("%"))
        self.app._save_settings()
        self.app.pages["Collection"].refresh()

    def _toggle_advanced(self) -> None:
        on = bool(self.adv_var.get())
        self.app.set_advanced(on)
        if on:
            self._build_advanced()
        elif self.adv is not None:
            self.adv.destroy()
            self.adv = None
        self.win.after(10, self._place)

    def _build_advanced(self) -> None:
        if self.adv is not None:
            return
        app = self.app
        adv = self.adv = ctk.CTkScrollableFrame(self.bottom.master, fg_color=T.PANEL, corner_radius=12,
                                                width=580, height=380)
        adv.pack(fill="x", pady=(10, 0), before=self.bottom)
        note = dict(font=T.F(11), text_color=T.MUTED, anchor="w", justify="left", wraplength=540)

        T.section(adv, "Webcam").pack(anchor="w", padx=12, pady=(10, 2))
        cam = app.camera
        self.controls: dict[str, dict] = {}
        if not hasattr(cam, "set_control") or not cam.is_open():
            ctk.CTkLabel(adv, text="These are for a webcam. A phone camera's exposure and focus are set in its own "
                                   "app; the picture options below work for it too.", **note
                         ).pack(fill="x", padx=12, pady=(0, 6))
        else:
            ctk.CTkLabel(adv, text="Changes show straight away in the camera picture and are kept for this webcam. "
                                   "Not every webcam has every control: one it ignores stays where it is.", **note
                         ).pack(fill="x", padx=12, pady=(0, 6))
            for key, label, _, auto_prop in CONTROLS:
                self._control_row(adv, key, label, auto_prop is not None)
            row = ctk.CTkFrame(adv, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=(6, 4))
            T.button(row, "Reset webcam to automatic", self._reset_webcam, width=200).pack(side="left")
            if sys.platform == "win32":
                T.button(row, "Webcam's own settings…", self._driver_settings, width=180).pack(side="left", padx=8)

        T.section(adv, "Picture (any camera)").pack(anchor="w", padx=12, pady=(14, 2))
        ctk.CTkLabel(adv, text="Done by the app on each picture, so they help webcams without the controls above.",
                     **note).pack(fill="x", padx=12, pady=(0, 6))
        pic = app.settings.get("picture") or {}
        self.upscale_var = tk.BooleanVar(value=bool(pic.get("upscale")))
        T.switch(adv, "Upscale the card picture (sharper letters on low-resolution webcams)", self.upscale_var,
                 lambda: app.set_picture(upscale=bool(self.upscale_var.get()))).pack(anchor="w", padx=12, pady=2)
        self.picture_sliders = {}
        self.picture_sliders["zoom"] = self._slider_row(
            adv, "Zoom", 1, MAX_ZOOM, pic.get("zoom", 1.0), "{:.1f}x",
            lambda v: app._set_zoom(float(v), *app._zoom[1:]), name="pic-zoom")
        ctk.CTkLabel(adv, text="Zoom uses only what the webcam sees: it picks out the part with the card. You can "
                               "also scroll on the camera picture to zoom, drag it to move around, and double-click "
                               "it to go back to 1x.", **note).pack(fill="x", padx=12, pady=(0, 6))
        for key, label, lo, hi, default, fmt in (
                ("sharpen", "Sharpen", 0, 100, 0, "{:.0f}"),
                ("brightness", "Brightness", -100, 100, 0, "{:+.0f}"),
                ("contrast", "Contrast", 50, 200, 100, "{:.0f}%")):
            self.picture_sliders[key] = self._slider_row(
                adv, label, lo, hi, pic.get(key, default), fmt,
                lambda v, k=key: app.set_picture(**{k: round(float(v))}), name="pic-" + key)
        row = ctk.CTkFrame(adv, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(6, 10))
        T.button(row, "Reset picture", self._reset_picture, width=140).pack(side="left")

    def _slider_row(self, master, label, lo, hi, value, fmt, on_change, name):
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=2)
        ctk.CTkLabel(row, text=label, font=T.F(12), text_color=T.TEXT, width=170, anchor="w").pack(side="left")
        shown = ctk.CTkLabel(row, text="", font=T.F(12), text_color=T.MUTED, width=56, anchor="e")
        slider = ctk.CTkSlider(row, from_=lo, to=hi, width=200, progress_color=T.ACCENT, button_color=T.ACCENT,
                               button_hover_color=T.ACCENT_HOVER, fg_color=T.BORDER)
        slider.set(value if value is not None else (lo + hi) / 2)
        shown.configure(text=fmt.format(slider.get()) if value is not None else "?")

        def moved(v):
            shown.configure(text=fmt.format(v))
            self._later(name, lambda: on_change(v))      # a webcam is slow to change: only the last move
        slider.configure(command=moved)
        slider.pack(side="left", padx=(0, 6))
        shown.pack(side="left")
        return {"slider": slider, "shown": shown, "fmt": fmt}

    def _later(self, name: str, fn) -> None:
        if name in self._pending:
            self.win.after_cancel(self._pending.pop(name))
        def run():
            self._pending.pop(name, None)
            try:
                fn()
            except tk.TclError:
                pass  # nosec B110 - the window was closed in the meantime
        self._pending[name] = self.win.after(150, run)

    def _control_row(self, master, key: str, label: str, has_auto: bool) -> None:
        value, auto = self.app.camera.control(key)
        lo, hi = control_range(key, value)
        fmt = "{:.0f}" if hi - lo > 50 else "{:.1f}"
        parts = self._slider_row(master, label, lo, hi, value, fmt,
                                 lambda v: self._set_control(key, value=float(v)), name="cam-" + key)
        auto_var = None
        if has_auto:
            auto_var = tk.BooleanVar(value=bool(auto))
            ctk.CTkCheckBox(parts["slider"].master, text="Auto", variable=auto_var, width=70, font=T.F(12),
                            text_color=T.TEXT, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                            border_color=T.BORDER, checkmark_color=T.ACCENT_TEXT,
                            command=lambda: self._set_control(key, auto=bool(auto_var.get()))
                            ).pack(side="left", padx=(10, 0))
        self.controls[key] = dict(parts, auto=auto_var)

    def _set_control(self, key: str, value=None, auto=None) -> None:
        c = self.controls[key]
        got = self.app.set_manual_control(key, value, auto)
        if value is not None and c["auto"] is not None:
            c["auto"].set(False)                      # moving the slider means: set it by hand
        if got is not None:
            lo, hi = c["slider"].cget("from_"), c["slider"].cget("to")
            if lo <= got <= hi:
                c["slider"].set(got)                  # show what the webcam really took
            c["shown"].configure(text=c["fmt"].format(got))

    def _reset_webcam(self) -> None:
        self.app.reset_manual_controls()
        for key, c in self.controls.items():
            value, auto = self.app.camera.control(key)
            if value is not None:
                lo, hi = c["slider"].cget("from_"), c["slider"].cget("to")
                c["slider"].set(min(max(value, lo), hi))
                c["shown"].configure(text=c["fmt"].format(value))
            if c["auto"] is not None and auto is not None:
                c["auto"].set(auto)

    def _driver_settings(self) -> None:
        if not self.app.camera.open_driver_settings():
            self.app.set_status("This webcam has no settings window of its own.", "info")

    def show_zoom(self) -> None:
        """The zoom was changed on the camera picture: move the slider to match."""
        try:
            p = (getattr(self, "picture_sliders", None) or {}).get("zoom")
            if p and self.win.winfo_exists():
                value = self.app._zoom[0]
                p["slider"].set(value)
                p["shown"].configure(text=p["fmt"].format(value))
        except tk.TclError:
            pass  # nosec B110 - the window is closing

    def _reset_picture(self) -> None:
        self.app.set_picture(upscale=False, sharpen=0, brightness=0, contrast=100, zoom=1.0, zoom_x=0.5, zoom_y=0.5)
        self.upscale_var.set(False)
        for key, value in (("zoom", 1.0), ("sharpen", 0), ("brightness", 0), ("contrast", 100)):
            p = self.picture_sliders[key]
            p["slider"].set(value)
            p["shown"].configure(text=p["fmt"].format(value))
