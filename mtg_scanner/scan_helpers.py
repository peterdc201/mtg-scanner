"""Extras of the Scan tab: batch settings, the sorting helper and the trade helper (part of App)."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk
import requests

from . import piles
from . import theme as T
from .scan_list import ScanList
from .scryfall import ScryfallError
from .trade import MAX_TRADES, MINE, SIDES, THEIRS, Trade

NEW_TRADE, RENAME_TRADE, DELETE_TRADE = "+ New trade…", "Rename this trade…", "Delete this trade…"


class ScanHelpers:
    # ----------------------------------------------------------- batch, sorting
    def _build_helpers(self, master) -> ctk.CTkFrame:
        """The row with the Batch and Sort buttons; what's on is written on them."""
        self.batch_foil = False
        self.batch_set = ""                 # a set code: every card is taken from this set
        self.pile = ""
        rule = self.settings.get("sort_rule")
        self.sort_rule = rule if rule in piles.RULES else piles.OFF
        self.sort_limit = self.settings.get("sort_limit", 2.0)
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.grid_columnconfigure((0, 1), weight=1, uniform="helpers")
        self.batch_btn = T.button(row, "", self.choose_batch, width=60)
        self.batch_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.sort_btn = T.button(row, "", self.choose_sorting, width=60)
        self.sort_btn.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        # in big letters over the camera picture, to read from a distance
        self.pile_label = ctk.CTkLabel(self.cam_label, text="", font=T.F(30, "bold"), text_color=T.BG,
                                       fg_color=T.TEXT, corner_radius=0, height=52)
        self._show_helpers()
        return row

    def _show_helpers(self) -> None:
        batch = ", ".join(t for t in ("foil" if self.batch_foil else "", self.batch_set.upper()) if t)
        rule = self.sort_rule
        if rule == piles.PRICE:
            rule = f"price {self._limit_text()}"
        for btn, text, on in ((self.batch_btn, f"Batch: {batch or 'off'}", bool(batch)),
                              (self.sort_btn, f"Sort: {rule[0].lower() + rule[1:]}", rule != piles.OFF)):
            btn.configure(text=text, fg_color=T.SELECTED if on else T.SURFACE, text_color=T.TEXT)

    def _limit_text(self) -> str:
        return self.prices.format(self.sort_limit, self.prices.shown_currency)

    def choose_batch(self) -> None:
        res = T.form_dialog(self.root, "This batch of cards", [
            {"key": "foil", "label": "Foil", "kind": "choice", "options": ["Not all foil", "All foil"],
             "default": "All foil" if self.batch_foil else "Not all foil"},
            {"key": "set", "label": "All from one set: its code (empty: any set)", "placeholder": "e.g. DOM",
             "default": self.batch_set.upper() or None, "required": False}], ok_text="Use")
        if res:
            self.set_batch(res["foil"] == "All foil", res["set"])

    def set_batch(self, foil: bool, code: str = "") -> None:
        """Every card scanned from now on is foil and/or from this set, until it's switched off."""
        code, name = code.strip().lower(), ""
        if code:
            try:
                info = self.scryfall.sets().get(code)
                if info is None:
                    messagebox.showinfo("Batch", f"There's no set with the code “{code.upper()}”. It's the 3 to 5 "
                                        "letters at the bottom left of the card.", parent=self.root)
                    return
                name = info["name"]
            except (requests.RequestException, ScryfallError, ValueError):
                name = code.upper()                    # (offline: taken as typed)
        self.batch_foil, self.batch_set = foil, code
        self.recognizer.only_set = code
        self.foil.set(foil)
        self._foil_by_scan = False
        self._show_helpers()
        what = " and ".join(t for t in ("foil" if foil else "", f"from {name}" if name else "") if t)
        self.set_status(f"Every card you scan now counts as {what}. Press Batch when the pile is done."
                        if what else "Batch settings are off.", "info")

    def choose_sorting(self) -> None:
        code = self.prices.code
        res = T.form_dialog(self.root, "Sort cards into piles", [
            {"key": "rule", "label": "Which pile does a card go on? By its…", "kind": "choice", "options": piles.RULES,
             "default": self.sort_rule},
            {"key": "limit", "label": f"For price: the split, in {code}", "default": f"{self.sort_limit:g}"}],
            ok_text="Use")
        if not res:
            return
        try:
            limit = float(res["limit"].replace(",", "."))
        except ValueError:
            limit = -1
        if not 0 <= limit < 1e6:
            messagebox.showinfo("Sorting", "The price has to be a number, like 2 or 0.50.", parent=self.root)
            return
        self.set_sorting(res["rule"], limit)

    def set_sorting(self, rule: str, limit: float | None = None) -> None:
        self.sort_rule = rule
        if limit is not None:
            self.sort_limit = limit
        self.settings["sort_rule"], self.settings["sort_limit"] = self.sort_rule, self.sort_limit
        self._save_settings()
        self._show_helpers()
        self._show_pile(None)

    def _show_pile(self, card: dict | None, foil: bool = False, final: bool = True) -> None:
        """The pile for the card just scanned, in big letters. final=False: its set (and so its
        price) isn't known yet."""
        self.pile = ""
        if card and self.sort_rule != piles.OFF and (final or self.sort_rule not in piles.NEEDS_PRINTING):
            normal, foil_price = self.prices.card_prices(card)
            price = self.prices.convert((foil_price or normal) if foil else normal)
            self.pile = piles.pile_for(card, self.sort_rule, price, self.sort_limit, lambda _: self._limit_text())
        if self.pile:
            self.pile_label.configure(text=f"  {self.pile}  ")
            self.pile_label.place(relx=0.5, rely=1.0, y=-14, anchor="s")
            self.pile_label.lift()
        else:
            self.pile_label.place_forget()

    # ------------------------------------------------------------------- trade
    @property
    def trade(self) -> Trade:
        """The trade showing."""
        return self.trades.current

    @property
    def scan_list(self) -> ScanList:
        """The list cards are scanned into: the scan list, or one side of the trade."""
        return self.trade.sides[self.trade_side.get()] if self.trading else self._list

    def _build_trade_bar(self, master) -> None:
        self.trade_bar = ctk.CTkFrame(master, fg_color="transparent")
        self.trade_name = tk.StringVar(value=self.trades.name)
        self.trade_menu = T.option_menu(self.trade_bar, [self.trades.name], self.trade_name, command=self._trade_picked)
        self.trade_menu.pack(fill="x", pady=(0, 6))
        self.trade_pick = T.segmented(self.trade_bar, list(SIDES), self.trade_side,
                                      command=lambda _: self._trade_side_changed(), height=34)
        self.trade_pick.pack(fill="x")
        row = ctk.CTkFrame(self.trade_bar, fg_color="transparent")
        row.pack(fill="x", pady=(4, 0))
        row.grid_columnconfigure((0, 1), weight=1, uniform="sides")
        self.trade_values = {}
        for i, side in enumerate(SIDES):
            lbl = self.trade_values[side] = ctk.CTkLabel(row, text="", font=T.F(17, "bold"), text_color=T.TEXT)
            lbl.grid(row=0, column=i)
        self.trade_diff = ctk.CTkLabel(self.trade_bar, text="", font=T.F(13), text_color=T.MUTED, wraplength=290)
        self.trade_diff.pack(pady=(0, 6))

    def _trade_picked(self, choice: str) -> None:
        """The menu with the open trades (and what you can do with them)."""
        self.trade_name.set(self.trades.name)
        if choice == NEW_TRADE:
            res = T.form_dialog(self.root, "New trade", [
                {"key": "name", "label": "With whom? (optional)", "placeholder": "e.g. Sam", "required": False}],
                ok_text="Start")
            if res is None:
                return
            if not self.trades.new(res["name"]):
                messagebox.showinfo("Trades", f"You have {MAX_TRADES} trades open. Finish or delete one first.",
                                    parent=self.root)
                return
        elif choice == RENAME_TRADE:
            res = T.form_dialog(self.root, "Rename trade", [
                {"key": "name", "label": "Name", "default": self.trades.name}], ok_text="Rename")
            if res:
                self.trades.rename(res["name"])
            self._show_trade()
            return
        elif choice == DELETE_TRADE:
            if len(self.trade) and not messagebox.askyesno(
                    "Delete trade", f"Delete “{self.trades.name}” and the cards scanned for it?\n\nYour collection "
                    "doesn't change.", parent=self.root):
                return
            self.trades.close()
        else:
            self.trades.switch(choice)
        self.trade_side.set(MINE)
        self._trade_side_changed()

    def _trade_side_changed(self) -> None:
        self._forget_list_card()
        self.refresh_list([])

    def _forget_list_card(self) -> None:
        """Another list is showing: the card shown isn't in it."""
        self._last_listed = None
        if self.current_entry is not None:
            self.current_entry = self.current_card = None
            self.card_view.clear()
            self._show_owned(None)
            self._show_sets(None)

    def _entry_price(self, e) -> float | None:
        normal, foil = self.prices.card_prices(e.card)
        return (foil or normal) if e.foil else normal

    def _show_trade(self) -> None:
        """Both totals, and who gives more."""
        self.trade_name.set(self.trades.name)
        self.trade_menu.configure(values=[*self.trades.names.values(), NEW_TRADE, RENAME_TRADE, DELETE_TRADE])
        mine, no_price1 = self.trade.value(MINE, self._entry_price)
        theirs, no_price2 = self.trade.value(THEIRS, self._entry_price)
        money = self.prices.money
        self.trade_values[MINE].configure(text=money(mine))
        self.trade_values[THEIRS].configure(text=money(theirs))
        diff = theirs - mine
        if not len(self.trade):
            text, color = "Scan your cards, then switch to theirs and scan those.", T.MUTED
        elif abs(diff) < 0.005:
            text, color = "Even trade.", T.OK
        elif diff > 0:
            text, color = f"You get {money(diff)} more.", T.OK
        else:
            text, color = f"You give {money(-diff)} more.", T.BUSY
        unknown = no_price1 + no_price2
        if unknown:
            text += f" {unknown} card{'s have' if unknown > 1 else ' has'} no price."
        self.trade_diff.configure(text=text, text_color=color)
        self.add_all_btn.configure(text="Finish trade…", state="normal" if len(self.trade) else "disabled")

    def finish_trade(self) -> None:
        mine, theirs = (self.trade.sides[s].copies for s in SIDES)
        if not mine and not theirs:
            return
        binder = self.target_binder.get()
        unsure = sum(e.quantity for s in SIDES for e in self.trade.sides[s].entries if e.unsure)
        parts = [f"{mine} of your cards leave{'s' if mine == 1 else ''} your collection." if mine else "",
                 f"{theirs} of their cards go{'es' if theirs == 1 else ''} into {binder}." if theirs else "",
                 f"\n{unsure} marked ⚠: the scanner wasn't sure of those." if unsure else ""]
        if not messagebox.askyesno("Finish trade", "Did the trade go through?\n\n" +
                                   "\n".join(p for p in parts if p) + "\n\nYou can take it back with Undo.",
                                   parent=self.root):
            return
        not_found = self.trade.finish(self.collection, self._binder_id())
        self.trades.close()
        self._forget_list_card()
        self.trade_side.set(MINE)
        self.set_status("Trade done: your collection is up to date.", "ok")
        self.data_changed()
        if not_found:
            messagebox.showinfo("Finish trade", "These cards you gave away weren't in your collection as scanned, "
                                "so nothing was taken out for them:\n\n" + "\n".join(not_found[:20]) +
                                (f"\n… and {len(not_found) - 20} more" if len(not_found) > 20 else ""),
                                parent=self.root)
