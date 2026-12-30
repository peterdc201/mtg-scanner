"""Windows of the Collection tab: how complete your sets are, and price alerts."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from . import alerts as A
from . import set_progress as S
from . import theme as T
from .prices import TIX, Prices


def _in_background(win, work, done, failed) -> None:
    def job():
        try:
            out = work()
        except Exception:
            T.from_thread(lambda: win.winfo_exists() and failed())
        else:
            T.from_thread(lambda: win.winfo_exists() and done(out))
    threading.Thread(target=job, daemon=True).start()


class SetsWindow:
    """How much of each set you own, and which cards are missing."""

    def __init__(self, app):
        self.app, self.col = app, app.collection
        self.sets: dict[str, dict] = {}
        self.missing: list[dict] = []
        self.code = ""
        self.win = T.window(app.root, "Set completion", "1080x680")
        body = ctk.CTkFrame(self.win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=22, pady=20)
        body.grid_columnconfigure((0, 1), weight=1, uniform="half")
        body.grid_rowconfigure(1, weight=1)
        T.title(body, "Your sets").grid(row=0, column=0, sticky="w")
        self.table = T.Table(body, [("name", "Set", 200, "w", True), ("code", "Code", 54, "center", False),
                                    ("own", "Own", 84, "e", False), ("pct", "%", 48, "e", False),
                                    ("extra", "Extras", 56, "e", False)])
        self.table.grid(row=1, column=0, sticky="nsew", pady=(10, 0), padx=(0, 12))
        self.table.on_select(self._picked)
        self.note = ctk.CTkLabel(body, text="Looking up the sets…", font=T.F(12), text_color=T.BUSY, anchor="w",
                                 justify="left", wraplength=480)
        self.note.grid(row=2, column=0, sticky="ew", pady=(10, 0), padx=(0, 12))
        self.head = T.title(body, "Pick a set to see what's missing", 18)
        self.head.grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.cards = T.Table(body, [("num", "#", 50, "e", False), ("name", "Missing card", 200, "w", True),
                                    ("rarity", "Rarity", 96, "w", False), ("price", app.prices.code, 66, "e", False)])
        self.cards.grid(row=1, column=1, sticky="nsew", pady=(10, 0), padx=(12, 0))
        foot = ctk.CTkFrame(body, fg_color="transparent")
        foot.grid(row=2, column=1, sticky="ew", pady=(10, 0), padx=(12, 0))
        self.copy_btn = T.button(foot, "Copy list", self._copy, primary=True, width=90)
        self.copy_btn.configure(state="disabled")
        self.copy_btn.pack(side="right")
        self.list_btn = T.button(foot, "To a list…", self._to_list, width=90)
        self.list_btn.configure(state="disabled")
        self.list_btn.pack(side="right", padx=8)
        self.everything = tk.BooleanVar(value=False)
        T.switch(foot, "Special versions too", self.everything, command=self._picked).pack(side="left")
        _in_background(self.win, app.scryfall.sets, self._show, lambda: self._show({}))

    def _show(self, sets: dict) -> None:
        self.sets = sets
        keep = self.table.selected()
        self.table.clear()
        found = S.progress(self.col, sets)
        for s in found:
            self.table.add(s.code, (s.name, s.code.upper(), f"{s.owned} / {s.total or '?'}",
                                    f"{int(s.percent)}" if s.total else "", s.extras or ""),
                           tags=("ok",) if s.total and s.owned >= s.total else ())
        if keep:
            self.table.reselect([keep])
        self.note.configure(
            text="Couldn't reach Scryfall for the size of the sets. Check your internet connection." if not sets else
            "Extras are showcase, extended-art and other special versions; they don't count towards the set."
            if found else "Your collection is empty.", text_color=T.MUTED if sets else T.ERROR)

    def _picked(self) -> None:
        code = self.table.selected()
        info = self.sets.get(code or "")
        if not info:
            return
        self.code = code
        everything = self.everything.get()
        self.cards.clear()
        self.missing = []
        self.copy_btn.configure(state="disabled")
        self.list_btn.configure(state="disabled")
        self.head.configure(text=f"{info['name']}: looking…")

        def done(cards):
            if self.code == code and self.everything.get() == everything:
                self._show_missing(info, cards)

        def failed():
            if self.code == code:
                self.head.configure(text="Couldn't reach Scryfall. Try again.")
        _in_background(self.win, lambda: S.missing(self.col, self.app.scryfall, info, everything), done, failed)

    def price(self, card: dict) -> float | None:
        """The cheaper of foil and not foil (some cards only exist in foil)."""
        return min((p for p in self.app.prices.card_prices(card) if p is not None), default=None)

    def _show_missing(self, info: dict, cards: list[dict]) -> None:
        self.missing = cards
        total, unknown = 0.0, 0
        for c in cards:
            p = self.price(c)
            total, unknown = total + (p or 0), unknown + (p is None)
            self.cards.add(c["id"], (c.get("collector_number"), c["name"].split(" // ")[0],
                                     (c.get("rarity") or "").capitalize(), self.app.prices.number(p)))
        if cards:
            self.head.configure(text=f"{info['name']}: {len(cards)} missing, about {self.app.prices.money(total)}"
                                + (f" ({unknown} without a price)" if unknown else ""))
            self.copy_btn.configure(state="normal")
            self.list_btn.configure(state="normal")
        else:
            self.head.configure(text=f"{info['name']} is complete!")

    def _to_list(self) -> None:
        i = self.app.pick_list(self.win)
        if i is not None:
            self.app.lists.add(i, [(c, 1, "nonfoil" not in (c.get("finishes") or ["nonfoil"])) for c in self.missing])
            self.app.data_changed()
            self.list_btn.configure(text="Added ✓")
            self.win.after(1500, lambda: self.list_btn.configure(text="To a list…"))

    def _copy(self) -> None:
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(S.shopping_list(self.missing))
        self.app.set_status(f"{len(self.missing)} missing cards copied to the clipboard.", "ok")
        self.copy_btn.configure(text="Copied ✓")
        self.win.after(1500, lambda: self.copy_btn.configure(text="Copy list"))


class AlertsWindow:
    """The price alerts: which cards are watched, and which went off."""

    def __init__(self, app):
        self.app, self.col = app, app.collection
        self.win = T.window(app.root, "Price alerts", "720x500")
        body = ctk.CTkFrame(self.win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=22, pady=20)
        T.title(body, "Price alerts").pack(anchor="w")
        ctk.CTkLabel(body, text="Prices are checked once a day, when the app is open. To watch a card from your "
                                "collection, right-click it there.", font=T.F(12), text_color=T.MUTED, anchor="w",
                     justify="left", wraplength=660).pack(fill="x", pady=(2, 10))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(12, 0))
        T.button(row, "+ Add by name…", self._add, primary=True, width=130).pack(side="left")
        T.button(row, "Remove", self._remove, danger=True, width=80).pack(side="left", padx=8)
        self.check_btn = T.button(row, "Check now", self._check, width=100)
        self.check_btn.pack(side="right")
        self.table = T.Table(body, [("name", "Card", 220, "w", True), ("set", "Set", 54, "center", False),
                                    ("when", "Tell me when", 150, "w", False), ("now", "Now", 80, "e", False),
                                    ("state", "", 90, "w", False)])
        self.table.pack(fill="both", expand=True)
        self.table.tree.bind("<Delete>", lambda e: self._remove())
        self.refresh()
        self.col.alerts_seen()
        app.show_alert_button()

    def refresh(self) -> None:
        self.table.clear()
        for a in self.col.alerts():
            self.table.add(a.id, (a.name + ("  ✦" if a.foil else ""), a.set_code,
                                  f"{a.direction} {Prices.format(a.amount, a.currency)}",
                                  Prices.format(a.price, a.currency) if a.price is not None else "—",
                                  "✓ Reached" if a.hit else ""), tags=("ok",) if a.hit else ())

    def _add(self) -> None:
        res = T.form_dialog(self.app.root, "Watch a card", [
            {"key": "name", "label": "Card name"},
            {"key": "set", "label": "Set code (optional)", "placeholder": "e.g. C21", "required": False},
            {"key": "foil", "label": "Version", "kind": "choice", "options": ["Normal", "Foil"]}], ok_text="Next")
        card = self.app._find_by_name(res) if res else None
        if card:
            new_alert(self.app, card, res["foil"] == "Foil")
            self.refresh()

    def _remove(self) -> None:
        iid = self.table.selected()
        if iid:
            self.col.delete_alert(int(iid))
            self.refresh()

    def _check(self) -> None:
        self.check_btn.configure(state="disabled", text="Checking…")

        def done(fired):
            self.check_btn.configure(state="normal", text="Check now")
            self.col.alerts_seen()
            self.refresh()

        def failed():
            self.check_btn.configure(state="normal", text="Check now")
            messagebox.showerror("Price alerts", "Couldn't reach Scryfall. Check your internet connection and "
                                 "try again.", parent=self.win)
        _in_background(self.win, lambda: A.check(self.col, self.app.scryfall), done, failed)


def new_alert(app, card: dict, foil: bool) -> bool:
    """Ask for the price, and watch this card. Returns whether an alert was made."""
    prices = app.prices
    currency, market = prices.shown_currency, prices.market.label
    now = prices.price_in(card, foil, market, currency)
    code = "tix" if currency == TIX else currency
    res = T.form_dialog(app.root, "Price alert", [
        {"key": "direction", "label": f"Tell me when {card['name'].split(' // ')[0]}{' (foil)' if foil else ''} goes",
         "kind": "choice", "options": [A.ABOVE, A.BELOW]},
        {"key": "amount", "label": f"This price, in {code}" + (
            f" (now {Prices.format(now, currency)})" if now is not None else " (no price known now)")}], ok_text="Watch")
    if not res:
        return False
    try:
        amount = float(res["amount"].replace(",", "."))
    except ValueError:
        amount = 0
    if not 0 < amount < 1e7:
        messagebox.showinfo("Price alert", "The price has to be a number, like 5 or 0.50.", parent=app.root)
        return False
    i = app.collection.add_alert(card, foil, res["direction"], amount, currency, market)
    text = f"Watching {card['name'].split(' // ')[0]}: you'll hear when it goes {res['direction']} " \
           f"{Prices.format(amount, currency)}."
    if now is not None:
        past = now >= amount if res["direction"] == A.ABOVE else now <= amount
        app.collection.alert_checked(i, now, past, seen=True)
        if past:
            text = f"{card['name'].split(' // ')[0]} is already {res['direction']} {Prices.format(amount, currency)}. " \
                   "You'll hear the next time it gets there."
    app.set_status(text, "ok")
    return True
