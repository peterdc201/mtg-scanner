"""The Settings window: the colour of the app's buttons (more settings can join it later)."""
from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from . import theme as T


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

        T.section(body, "Button colour").pack(anchor="w", pady=(14, 4))
        ctk.CTkLabel(body, text="The colour of buttons, switches, selections and progress bars.",
                     font=T.F(12), text_color=T.MUTED, anchor="w").pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        self.swatches: dict[str, ctk.CTkButton] = {}
        for name in T.ACCENTS:
            b = ctk.CTkButton(row, text=name, width=84, height=52, corner_radius=12, font=T.F(13, "bold"),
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

        T.section(body, "Prices").pack(anchor="w", pady=(20, 6))
        self.daily_var = tk.BooleanVar(value=app.settings.get("daily_prices", True))
        T.switch(body, "Update prices once a day (for the price history graph)", self.daily_var,
                 lambda: app.set_daily_prices(self.daily_var.get())).pack(anchor="w")

        bottom = ctk.CTkFrame(body, fg_color="transparent")
        bottom.pack(fill="x", pady=(20, 0))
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

    def _paint_swatches(self) -> None:
        """Each swatch always shows its own colour; the chosen one gets a white ring and a tick."""
        for name, b in self.swatches.items():
            p, chosen = T.ACCENTS[name], name == T.ACCENT_NAME
            b.configure(fg_color=p["accent"], hover_color=p["hover"], text_color=p["text"],
                        text=f"✓ {name}" if chosen else name, border_width=3 if chosen else 0,
                        border_color=T.TEXT if name != "White" else "#7c818f")

    def pick(self, name: str) -> None:
        self.app.set_accent(name)
        self._paint_swatches()
