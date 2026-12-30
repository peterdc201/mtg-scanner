"""Collection tab: binders, searchable card table, card preview."""
from __future__ import annotations

import re
import sys
import threading
from datetime import date
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import alerts, csv_export, csv_import
from . import theme as T
from .cardview import CardView
from .price_chart import PriceChart
from .collection import CONDITIONS, MAIN_BINDER, row_to_card
from .collection_windows import AlertsWindow, SetsWindow, new_alert
from .tags import ALL_TAGS

ALL = "All binders"
ANY_TAG = "Any tag"
ADD_COPIES, REMOVE_COPIES, SET_COPIES = "Add copies", "Remove copies", "Set number owned to"
NEW_BINDER = "+ New binder…"


RISING, FALLING = "rising", "falling"         # sorts by the price change over CHANGE_DAYS
CHANGE_DAYS = 7


def _pct(pct: float | None) -> str:
    if pct is None or abs(pct) < 0.5:
        return "" if pct is None else "0%"
    return f"{'+' if pct > 0 else '−'}{abs(pct):.0f}%"


def _cards(n: int) -> str:
    return f"{n} card" if n == 1 else f"{n} cards"


class CollectionTab(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.col = app.collection
        self.binder_ids: dict[str, int | None] = {ALL: None}
        self.binder = tk.StringVar(value=ALL)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        main = T.panel(self)
        main.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        side = self.side = T.panel(self, width=300)
        side.grid(row=0, column=1, sticky="ns")
        side.pack_propagate(False)

        body = ctk.CTkFrame(main, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)

        # Binder bar
        bar = ctk.CTkFrame(body, fg_color="transparent")
        bar.pack(fill="x")
        self.binder_title = T.title(bar, "Binder")
        self.binder_title.pack(side="left", padx=(0, 12))
        # a drop-down: you pick a binder on purpose, and it stays tidy however many binders there are
        self.binder_labels: dict[str, str] = {}          # menu text ("Trade · 42 cards") -> binder name
        self.binder_choice = tk.StringVar(value=ALL)
        self.binder_menu = T.option_menu(bar, [ALL], self.binder_choice, command=self._binder_picked, width=280)
        self.binder_menu.pack(side="left")
        self.rename_btn = T.button(bar, "Rename", self.rename_binder, width=76)
        self.rename_btn.pack(side="left", padx=(8, 0))
        self.delete_btn = T.button(bar, "Delete", self.delete_binder, danger=True, width=70)
        self.delete_btn.pack(side="left", padx=(6, 0))
        self.toast = ctk.CTkLabel(bar, text="", font=T.F(12, "bold"), text_color=T.OK)
        self.toast.pack(side="left", padx=14)
        T.button(bar, "+ New binder", self.new_binder, primary=True, width=110).pack(side="right")

        stats = ctk.CTkFrame(body, fg_color="transparent")
        stats.pack(fill="x", pady=(16, 0))
        self.tiles = T.stat_row(stats, [("total", "Cards", T.TEXT), ("uniq", "Unique cards", T.TEXT),
                                        ("value", "Est. value", T.OK), ("decks", "Reserved by decks", T.BUSY)])

        tools = ctk.CTkFrame(body, fg_color="transparent")
        tools.pack(fill="x", pady=(14, 8))
        self.search = T.entry(tools, "Search name, set or type…", width=120)
        self.search.pack(side="left", fill="x", expand=True)
        self._search_job = None
        self.search.bind("<KeyRelease>", lambda e: self._search_soon())
        T.section(tools, "Tag").pack(side="left", padx=(14, 6))
        self.tag = tk.StringVar(value=ANY_TAG)
        self.tag_menu = T.option_menu(tools, [ANY_TAG, *ALL_TAGS], self.tag,
                                      command=lambda _: self.refresh(), width=150)
        self.tag_menu.pack(side="left")
        T.section(tools, "Sort").pack(side="left", padx=(14, 6))
        self.sort = tk.StringVar(value="name")
        T.option_menu(tools, ["name", "added", "set", "value", "color", "type", RISING, FALLING], self.sort,
                      command=lambda _: self.refresh(), width=110).pack(side="left")

        self.table = T.Table(body, [
            ("qty", "Qty", 44, "center", False), ("name", "Name", 200, "w", True),
            ("type", "Type", 170, "w", True), ("set", "Set", 52, "center", False),
            ("num", "#", 48, "center", False), ("foil", "Foil", 44, "center", False),
            ("cond", "Cond.", 54, "center", False), ("binder", "Binder", 100, "w", False),
            ("decks", "In decks", 70, "center", False), ("price", app.prices.code, 66, "e", False),
            ("change", "7 days", 62, "e", False)], multi=True, optional=("type",))
        self.table.pack(fill="both", expand=True)
        self.table.on_select(self.on_select)
        tree = self.table.tree
        tree.bind("<Delete>", lambda e: self.remove())
        # right-click (on a Mac also two-finger click / Ctrl-click)
        for seq in ("<Button-3>", *(("<Button-2>", "<Control-Button-1>") if sys.platform == "darwin" else ())):
            tree.bind(seq, self._context_menu)
        # drag selected cards onto the binder drop-down to move them
        tree.bind("<ButtonPress-1>", self._drag_start, add=True)
        tree.bind("<B1-Motion>", self._drag_motion, add=True)
        tree.bind("<ButtonRelease-1>", self._drag_end, add=True)
        self._drag = None
        self._toast_job = None

        actions = T.WrapRow(body)
        actions.pack(side="bottom", fill="x", pady=(12, 0), before=self.table)   # (always in view)
        left, right = actions.left, actions.right
        T.button(left, "−", lambda: self.bump(-1), width=40).pack(side="left")
        T.button(left, "+", lambda: self.bump(1), width=40).pack(side="left", padx=(6, 0))
        T.button(left, "Quantity…", self.change_quantity, width=86).pack(side="left", padx=6)
        T.button(left, "Move to binder…", self.move, width=130).pack(side="left")
        self.cond = tk.StringVar(value="NM")
        T.segmented(left, CONDITIONS, self.cond, command=self.set_condition, height=34).pack(side="left", padx=6)
        T.button(left, "Remove", self.remove, danger=True, width=80).pack(side="left")
        T.button(right, "Export CSV", self.export_csv, width=100).pack(side="right")
        T.button(right, "Import CSV", self.import_csv, width=100).pack(side="right", padx=(0, 6))
        T.button(right, "Update prices", self.update_prices, width=120).pack(side="right", padx=6)
        T.button(right, "Re-check tags", self.retag, width=110).pack(side="right")
        T.button(right, "Alerts", lambda: AlertsWindow(self.app), width=62).pack(side="right", padx=6)
        T.button(right, "Sets", lambda: SetsWindow(self.app), width=52).pack(side="right")

        sbody = ctk.CTkFrame(side, fg_color="transparent")
        sbody.pack(fill="both", expand=True, padx=18, pady=18)
        self.chart_card: dict | None = None      # the card the chart shows; None = the binder's value
        self.chart = PriceChart(sbody, self._chart_points, app.prices.money, height=110)
        self.chart.pack(side="bottom", fill="x", pady=(12, 0))
        self.chart.on_close = self.chart_collection
        self.preview = CardView(sbody, app.scryfall, prices=app.prices, image_size=(250, 348), tags_for=app.tags_for,
                                remember_back=app.collection.set_back_image)
        self.preview.pack(fill="both", expand=True)

    # ---------------------------------------------------------------- data
    def current_binder(self) -> int | None:
        return self.binder_ids.get(self.binder.get())

    def _binder_picked(self, label: str) -> None:
        if label == NEW_BINDER:
            self.new_binder()      # picks the new binder, or goes back to the one shown before
            self.refresh()
            return
        self.binder.set(self.binder_labels.get(label, ALL))
        self.refresh()

    def prices_changed(self) -> None:
        self.table.tree.heading("price", text=self.app.prices.code)

    def _search_soon(self) -> None:
        """Search once you stop typing for a moment (not at every letter: slow with thousands of cards)."""
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(180, self.refresh)

    def refresh(self) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
            self._search_job = None
        binders = self.col.binders()
        self.binder_ids = {ALL: None, **{b["name"]: b["id"] for b in binders}}
        if self.binder.get() not in self.binder_ids:
            self.binder.set(ALL)
        total = sum(b["cards"] for b in binders)
        self.binder_labels = {f"{ALL} · {_cards(total)}": ALL,
                              **{f"{b['name']} · {_cards(b['cards'])}": b["name"] for b in binders}}
        self.binder_menu.configure(values=[*self.binder_labels, NEW_BINDER])
        self.binder_choice.set(next(k for k, v in self.binder_labels.items() if v == self.binder.get()))
        bid = self.binder_ids[self.binder.get()]
        self.rename_btn.configure(state="disabled" if bid is None else "normal")
        self.delete_btn.configure(state="disabled" if bid in (None, MAIN_BINDER) else "normal")

        bid = self.current_binder()
        keep = self.table.selected()
        self.table.clear()
        tag = None if self.tag.get() == ANY_TAG else self.tag.get().split("  (")[0]
        counts = dict(self.col.tag_counts(bid))
        self.tag_menu.configure(values=[ANY_TAG] + [f"{t}  ({counts[t]})" if t in counts else t for t in ALL_TAGS])
        sort = self.sort.get()
        rows = self.col.list(self.search.get().strip(), "value" if sort in (RISING, FALLING) else sort, bid, tag)
        changes = self.col.price_changes(CHANGE_DAYS)
        flag = self.app.settings.get("price_flag") or 0          # Settings → Prices: flag big moves (0: off)

        def change(r):
            c = changes.get((r["scryfall_id"], bool(r["foil"])))
            return c[2] if c else None
        if sort in (RISING, FALLING):     # the biggest moves first (cards without a change yet: last)
            rows = sorted(rows, key=lambda r: (change(r) is None, -(change(r) or 0) if sort == RISING
                                               else (change(r) or 0)))
        for r in rows:
            price = self.app.prices.number(r["unit_price"])
            in_decks = r["in_decks"] or 0
            pct = change(r)
            tags = ("ok" if pct > 0 else "bad",) if pct is not None and flag and abs(pct) >= flag else ()
            self.table.add(r["id"], (r["quantity"], r["name"], r["type_line"] or "", r["set_code"],
                                     r["collector_number"], "✦" if r["foil"] else "", r["condition"],
                                     r["binder"], in_decks or "", price, _pct(pct)), tags)
        if keep:
            self.table.select(keep)
        uniq, total, value = self.col.totals(bid)
        self.tiles["total"].set(f"{total:,}")
        self.tiles["uniq"].set(f"{uniq:,}")
        self.tiles["value"].set(self.app.prices.money(value))
        self.tiles["decks"].set(f"{self.col.reserved_total():,}")
        self.chart.refresh()

    def _selected_row(self):
        iid = self.table.selected()
        return self.col.get(int(iid)) if iid else None

    def _selected_rows(self) -> list:
        rows = [self.col.get(int(i)) for i in self.table.selected_all()]
        return [r for r in rows if r]

    def on_select(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        row = rows[0]
        self.cond.set(row["condition"])
        if len(rows) > 1:
            copies = sum(r["quantity"] for r in rows)
            note = f"{len(rows)} cards selected ({copies} copies). Drag them onto the binder menu, or right-click."
        else:
            binder = next((b["name"] for b in self.col.binders() if b["id"] == row["binder_id"]), "")
            note = f"In binder: {binder}"
        self.preview.show(row_to_card(row), note)
        if len(rows) == 1:
            self.chart_card = {"id": row["scryfall_id"], "name": row["name"], "foil": bool(row["foil"])}
        else:
            self.chart_card = None
        self.chart.refresh()

    def _chart_points(self, since: str):
        c = self.chart_card
        if c:
            self.chart.closable(True)
            return ("Foil price" if c["foil"] else "Card price"), self.col.card_history(c["id"], c["foil"], since)
        self.chart.closable(False)
        name = self.binder.get()
        return ("Value · all cards" if name == ALL else f"Value · {name}"), self.col.value_history(self.current_binder(), since)

    def chart_collection(self) -> None:
        """Show the binder's value again instead of one card's price."""
        self.chart_card = None
        self.chart.refresh()

    def _flash(self, text: str, error: bool = False) -> None:
        """Short confirmation under the table."""
        self.toast.configure(text=text, text_color=T.ERROR if error else T.OK)
        if self._toast_job:
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(4000, lambda: self.toast.configure(text=""))

    # ------------------------------------------------------------- actions
    def bump(self, delta: int) -> None:
        """− / +: one copy more or less of every selected card."""
        rows = self._selected_rows()
        if rows:
            self._apply_quantities(rows, [r["quantity"] + delta for r in rows])

    def change_quantity(self) -> None:
        """Add, remove or set the number of copies owned, for every selected card."""
        rows = self._selected_rows()
        if not rows:
            self._flash("Select one or more cards first")
            return
        if len(rows) == 1:
            r = rows[0]
            head = f"{r['name'].split(' // ')[0]}: you have {r['quantity']}"
        else:
            head = f"{len(rows)} cards selected ({sum(r['quantity'] for r in rows)} copies)"
        res = T.form_dialog(self.app.root, "Change quantity", [
            {"key": "how", "label": head, "kind": "choice",
             "options": [ADD_COPIES, REMOVE_COPIES, SET_COPIES]},
            {"key": "n", "label": "How many", "kind": "number", "default": 1}], ok_text="Apply")
        if not res:
            return
        n = max(0, res["n"])
        new = {ADD_COPIES: [r["quantity"] + n for r in rows], REMOVE_COPIES: [r["quantity"] - n for r in rows],
               SET_COPIES: [n for _ in rows]}[res["how"]]
        self._apply_quantities(rows, new)

    def _apply_quantities(self, rows, new: list[int]) -> None:
        gone = [r for r, q in zip(rows, new) if q <= 0]
        if gone:
            what = (f"{gone[0]['name'].split(' // ')[0]}" if len(gone) == 1 else f"{len(gone)} cards")
            if not messagebox.askyesno("Remove", f"That leaves 0 of {what}, which removes "
                                       f"{'it' if len(gone) == 1 else 'them'} from your collection. Continue?"):
                return
        with self.col.step(f"the quantity of {self._what(rows)}"):
            for r, q in zip(rows, new):
                if q != r["quantity"]:
                    self.col.set_quantity(r["id"], q)
        self.app.data_changed()
        still = [str(r["id"]) for r, q in zip(rows, new) if q > 0]
        if still:
            self.table.tree.selection_set(still)
            self.on_select()
        else:
            self.preview.clear()
            self.chart_card = None

    @staticmethod
    def _what(rows) -> str:
        return rows[0]["name"].split(" // ")[0] if len(rows) == 1 else f"{len(rows)} cards"

    def remove(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        what = (f"all {rows[0]['quantity']}× {rows[0]['name']}" if len(rows) == 1
                else f"these {len(rows)} cards ({sum(r['quantity'] for r in rows)} copies)")
        if messagebox.askyesno("Remove", f"Remove {what} from your collection?"):
            with self.col.step(f"removing {self._what(rows)}"):
                for r in rows:
                    self.col.delete(r["id"])
            self.preview.clear()
            self.chart_card = None
            self.app.data_changed()

    def set_condition(self, cond: str) -> None:
        changed = False
        rows = self._selected_rows()
        with self.col.step(f"the condition of {self._what(rows)}"):
            for row in rows:
                if row["condition"] != cond:
                    self.col.set_condition(row["id"], cond)
                    changed = True
        if changed:
            self.app.data_changed()

    # --------------------------------------------------------------- moving
    def _targets(self, rows) -> list[tuple[int, str]]:
        """Binders the selected cards can go to (all but the one they're all already in)."""
        here = {r["binder_id"] for r in rows}
        return [(b["id"], b["name"]) for b in self.col.binders() if not (len(here) == 1 and b["id"] in here)]

    def move(self) -> None:
        rows = self._selected_rows()
        if not rows:
            messagebox.showinfo("Move", "Select one or more cards first (Ctrl- or Shift-click to pick several).")
            return
        targets = self._targets(rows)
        options = [name for _, name in targets] + [NEW_BINDER]
        if len(rows) == 1:
            row = rows[0]
            res = T.form_dialog(self.app.root, f"Move {row['name']}", [
                {"key": "binder", "label": "To binder", "kind": "choice", "options": options},
                {"key": "qty", "label": f"How many (you have {row['quantity']})", "kind": "number",
                 "default": row["quantity"]}], ok_text="Move")
            if res:
                self.move_to(rows, res["binder"], max(1, min(res["qty"], row["quantity"])))
        else:
            copies = sum(r["quantity"] for r in rows)
            res = T.form_dialog(self.app.root, f"Move {len(rows)} cards", [
                {"key": "binder", "label": f"Move all {copies} copies to", "kind": "choice", "options": options}],
                ok_text="Move")
            if res:
                self.move_to(rows, res["binder"])

    def move_to(self, rows, binder_name: str, quantity: int | None = None) -> None:
        """Move the rows (all copies, or `quantity` of a single row) into a binder by name."""
        if binder_name == NEW_BINDER:
            binder_name = self._ask_new_binder()
            if not binder_name:
                return
        bid = {b["name"]: b["id"] for b in self.col.binders()}.get(binder_name)
        if bid is None:
            return
        moved = 0
        with self.col.step(f"moving {self._what(rows)} to {binder_name}"):
            for r in rows:
                if r["binder_id"] != bid:
                    n = quantity or r["quantity"]
                    self.col.move(r["id"], bid, n)
                    moved += n
        self.app.data_changed()
        if moved:
            self._flash(f"✓ Moved {moved} {'copy' if moved == 1 else 'copies'} to {binder_name}")
        else:
            self._flash(f"Already in {binder_name}", error=True)

    def _context_menu(self, event) -> str:
        tree = self.table.tree
        iid = tree.identify_row(event.y)
        if not iid:
            return "break"
        if iid not in tree.selection():
            tree.selection_set(iid)
        rows = self._selected_rows()
        m = T.menu(self)
        label = rows[0]["name"] if len(rows) == 1 else f"{len(rows)} cards"
        m.add_command(label=label, state="disabled")
        m.add_separator()
        sub = T.menu(m)
        for _, name in self._targets(rows):
            sub.add_command(label=name, command=lambda n=name: self.move_to(rows, n))
        sub.add_separator()
        sub.add_command(label="New binder…", command=lambda: self.move_to(rows, NEW_BINDER))
        m.add_cascade(label="Move to binder", menu=sub)
        if len(rows) == 1 and rows[0]["quantity"] > 1:
            m.add_command(label="Move some copies…", command=self.move)
        cond = T.menu(m)
        for c in CONDITIONS:
            cond.add_command(label=c, command=lambda c=c: self.set_condition(c))
        m.add_cascade(label="Condition", menu=cond)
        m.add_command(label="Change quantity…", command=self.change_quantity)
        if len(rows) == 1:
            m.add_command(label="Price alert…", command=lambda: new_alert(self.app, row_to_card(rows[0]),
                                                                          bool(rows[0]["foil"])))
        m.add_command(label="Add to a list…", command=lambda: self._to_list(rows))
        m.add_separator()
        m.add_command(label="Remove…", command=self.remove)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()
        return "break"

    def _to_list(self, rows) -> None:
        i = self.app.pick_list()
        if i is not None:
            self.app.lists.add(i, [(row_to_card(r), 1, bool(r["foil"])) for r in rows])
            self.app.data_changed()
            self._flash(f"{self._what(rows)} added to the list")

    # drag and drop onto the binder drop-down ------------------------------------
    def _drag_start(self, event):
        tree = self.table.tree
        iid = tree.identify_row(event.y)
        self._drag = {"x": event.x_root, "y": event.y_root, "iid": iid, "active": False, "ghost": None}
        # pressing on a card that's part of a multi-selection keeps the selection, so it can be dragged
        if iid and iid in tree.selection() and len(tree.selection()) > 1 and not event.state & 0x0005:
            self._drag["collapse"] = iid
            return "break"
        return None

    def _over_binder_bar(self, x: int, y: int) -> bool:
        """Is the mouse over the binder drop-down (or its label)?"""
        w = self.winfo_containing(x, y)
        while w is not None:
            if w is self.binder_menu or w is self.binder_title:
                return True
            w = getattr(w, "master", None)
        return False

    def _drop_menu(self, rows, x: int, y: int) -> None:
        """Cards dropped on the binder drop-down: ask which binder they go to."""
        m = tk.Menu(self, tearoff=0, bg=T.SURFACE, fg=T.TEXT, activebackground=T.ACCENT,
                    activeforeground=T.ACCENT_TEXT, font=(T.family(), 11))
        text = rows[0]["name"] if len(rows) == 1 else f"{len(rows)} cards"
        m.add_command(label=f"Move {text} to…", state="disabled")
        for _bid, name in self._targets(rows):
            m.add_command(label=name, command=lambda n=name: self.move_to(rows, n))
        m.add_separator()
        m.add_command(label="New binder…", command=lambda: self.move_to(rows, NEW_BINDER))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _drag_motion(self, event):
        d = self._drag
        if not d or not d["iid"]:
            return
        if not d["active"]:
            if abs(event.x_root - d["x"]) + abs(event.y_root - d["y"]) < 10:
                return
            rows = self._selected_rows()
            if not rows:
                return
            d["active"], d["rows"] = True, rows
            ghost = d["ghost"] = tk.Toplevel(self)
            ghost.overrideredirect(True)
            ghost.attributes("-topmost", True)
            text = rows[0]["name"] if len(rows) == 1 else f"{len(rows)} cards"
            tk.Label(ghost, text=f"  ⇢ {text}  ", bg=T.ACCENT, fg=T.ACCENT_TEXT, font=(T.family(), 11, "bold"),
                     padx=6, pady=4).pack()
            self._binder_hint(True)
        d["ghost"].geometry(f"+{event.x_root + 14}+{event.y_root + 10}")
        self._highlight(self._over_binder_bar(event.x_root, event.y_root))

    def _drag_end(self, event):
        d, self._drag = self._drag, None
        if not d:
            return
        if not d["active"]:
            if d.get("collapse"):        # a plain click inside a multi-selection: select just that card
                self.table.tree.selection_set(d["collapse"])
            return
        d["ghost"].destroy()
        self._highlight(False)
        self._binder_hint(False)
        if self._over_binder_bar(event.x_root, event.y_root):
            self._drop_menu(d["rows"], event.x_root, event.y_root)
        return "break"

    def _highlight(self, on: bool) -> None:
        if getattr(self, "_lit", False) == on:      # mouse moves fire often: only redraw on a change
            return
        self._lit = on
        self.binder_menu.configure(fg_color=T.ACCENT_SOFT if on else T.SURFACE,
                                   button_color=T.ACCENT_SOFT if on else T.SURFACE)

    def _binder_hint(self, on: bool) -> None:
        # only colours and the label to the right change, so the tabs don't shift under the mouse
        self.binder_title.configure(text_color=T.ACCENT if on else T.TEXT)
        if self._toast_job:
            self.after_cancel(self._toast_job)
            self._toast_job = None
        self.toast.configure(text="⇠ drop on the binder menu" if on else "", text_color=T.ACCENT)

    def _ask_new_binder(self) -> str | None:
        res = T.form_dialog(self.app.root, "New binder", [
            {"key": "name", "label": "Name", "placeholder": "e.g. Trade, Rares, Commander staples"}], ok_text="Create")
        if not res or not res["name"].strip():
            return None
        name = res["name"].strip()
        if name not in {b["name"] for b in self.col.binders()}:
            self.col.add_binder(name)
        return name

    def new_binder(self) -> None:
        res = T.form_dialog(self.app.root, "New binder", [
            {"key": "name", "label": "Name", "placeholder": "e.g. Trade, Rares, Commander staples"}], ok_text="Create")
        if res and res["name"].strip():
            res["name"] = res["name"].strip()
            try:
                self.col.add_binder(res["name"])
            except Exception:
                messagebox.showerror("Binder", f"A binder called “{res['name']}” already exists.")
                return
            self.binder.set(res["name"])
            self.app.data_changed()

    def rename_binder(self) -> None:
        bid = self.current_binder()
        if bid is None:
            messagebox.showinfo("Rename", "Pick a binder first.")
            return
        res = T.form_dialog(self.app.root, "Rename binder",
                            [{"key": "name", "label": "Name", "default": self.binder.get()}], ok_text="Rename")
        if res and res["name"].strip() and res["name"].strip() != self.binder.get():
            res["name"] = res["name"].strip()
            try:
                self.col.rename_binder(bid, res["name"])
            except Exception:
                messagebox.showerror("Binder", f"A binder called “{res['name']}” already exists.")
                return
            self.binder.set(res["name"])
            self.app.data_changed()

    def delete_binder(self) -> None:
        bid = self.current_binder()
        if bid is None:
            return
        if bid == MAIN_BINDER:
            messagebox.showinfo("Delete", "The Main binder can't be deleted.")
            return
        if messagebox.askyesno("Delete binder", f"Delete “{self.binder.get()}”?\nIts cards move to Main."):
            self.col.delete_binder(bid)
            self.binder.set(ALL)
            self.app.data_changed()

    def update_prices(self, quiet: bool = False) -> None:
        """Refresh every card's price from Scryfall. quiet: the daily background update (no pop-ups)."""
        if getattr(self, "_updating_prices", False):
            return
        self._updating_prices = True

        def finished(n, fired):
            self._updating_prices = False
            self.app.settings["prices_updated"] = date.today().isoformat()
            self.app._save_settings()
            self.app.data_changed(retag=False)
            self.app.set_status(f"Updated {n} prices." + self.moves_note(), "ok")
            self.app.alerts_fired(fired)

        def failed(msg):
            self._updating_prices = False
            if quiet:
                self.app.set_status("Couldn't update today's prices (no internet?). Trying again next start.", "error")
            else:
                messagebox.showerror("Prices", msg)

        def work():
            try:
                n = self.col.update_prices(self.app.scryfall, progress=lambda i, t: T.from_thread(
                    lambda: self.app.set_status(f"Updating prices {i}/{t}…", "busy")))
                try:
                    fired = alerts.check(self.col, self.app.scryfall)
                except Exception:                 # (the prices are in; the alerts wait for next time)
                    fired = []
                T.from_thread(lambda: finished(n, fired))
            except Exception as e:
                T.from_thread(lambda msg=str(e): failed(msg))
        threading.Thread(target=work, daemon=True).start()

    def moves_note(self) -> str:
        """" 3 cards moved more than 20% this week (sort by rising / falling)." when flagging is on."""
        flag = self.app.settings.get("price_flag") or 0
        if not flag:
            return ""
        up = down = 0
        for _, _, pct in self.col.price_changes(CHANGE_DAYS).values():
            if pct >= flag:
                up += 1
            elif pct <= -flag:
                down += 1
        if not up and not down:
            return ""
        parts = [f"{up} up" if up else "", f"{down} down" if down else ""]
        return (f" {up + down} {'card' if up + down == 1 else 'cards'} moved more than {flag}% this week "
                f"({', '.join(p for p in parts if p)}): sort the collection by rising or falling.")

    def retag(self) -> None:
        if messagebox.askyesno("Re-check tags", "Ask Scryfall again for every card's tags?\n"
                               "This runs in the background and can take a few minutes."):
            self.col.forget_tags()
            self.app.start_tagging()

    def export_csv(self) -> None:
        """Export for another app, in that app's own CSV layout. The app the collection was last
        imported from comes first."""
        names = [f.name for f in csv_export.FORMATS]
        last = self.app.settings.get("export_format")
        got = T.form_dialog(self.app.root, "Export the collection", [
            {"key": "fmt", "label": "For which app", "kind": "choice", "options": names,
             "default": last if last in names else names[0]}], ok_text="Export…")
        if not got:
            return
        fmt = csv_export.BY_NAME[got["fmt"]]
        binder = self.binder.get()
        name = "all" if self.current_binder() is None else re.sub(r'[\\/:*?"<>|\s]+', "_", binder).lower()
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                                            initialfile=f"mtg_{name}_{fmt.name.replace(' ', '_').lower()}.csv")
        if not path:
            return
        try:
            n = self.col.export_csv(Path(path), self.current_binder(), fmt.name)
        except OSError as e:
            messagebox.showerror("Export", f"Couldn't save {path}:\n{e.strerror or e}")
            return
        self.app.settings["export_format"] = fmt.name
        self.app._save_settings()
        messagebox.showinfo("Export", f"Saved {n:,} cards for {fmt.name}:\n{path}"
                            + (f"\n\n{fmt.note}" if fmt.note else ""))

    # ---------------------------------------------------------------- import
    def import_csv(self) -> None:
        path = filedialog.askopenfilename(title="Import a collection CSV",
                                          filetypes=[("CSV", "*.csv *.txt *.tsv"), ("All files", "*.*")])
        if not path:
            return
        try:
            parsed = csv_import.read_csv(Path(path))
        except csv_import.ImportError_ as e:
            messagebox.showerror("Import CSV", str(e))
            return
        except OSError as e:
            messagebox.showerror("Import CSV", f"Couldn't read the file:\n{e}")
            return
        if not parsed.rows:
            messagebox.showinfo("Import CSV", "No cards found in that file.")
            return
        ImportWindow(self, parsed, Path(path).name)


FILE_BINDERS = "Binders from the file"


class ImportWindow(ctk.CTkToplevel):
    """Shows what's in the file, lets you pick a binder, then looks the cards up and adds them."""

    def __init__(self, tab: CollectionTab, parsed, filename: str):
        super().__init__(tab)
        self.tab, self.parsed = tab, parsed
        self.title("Import CSV")
        self.geometry("520x420")
        self.configure(fg_color=T.BG)
        T.keep_on_screen(self)
        self.transient(tab.winfo_toplevel())
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=22, pady=20)
        T.title(body, "Import CSV", 16).pack(anchor="w")
        lines = [f"{filename}  ·  looks like a {parsed.kind} export",
                 f"{parsed.cards:,} cards on {len(parsed.rows):,} rows"]
        if parsed.skipped_lists:
            lines.append(f"{parsed.skipped_lists:,} wish-list rows left out")
        if parsed.skipped:
            lines.append(f"{parsed.skipped:,} rows without a card left out")
        ctk.CTkLabel(body, text="\n".join(lines), font=T.F(13), text_color=T.TEXT, justify="left",
                     anchor="w").pack(fill="x", pady=(8, 14))

        T.section(body, "Put the cards in").pack(anchor="w")
        names = [b["name"] for b in tab.col.binders()]
        choices = ([FILE_BINDERS] if parsed.binders else []) + names
        self.target = tk.StringVar(value=choices[0])
        T.option_menu(body, choices, self.target, width=260).pack(anchor="w", pady=(4, 0))
        if parsed.binders:
            shown = ", ".join(parsed.binders[:6]) + ("…" if len(parsed.binders) > 6 else "")
            ctk.CTkLabel(body, text=f"The file's binders: {shown}", font=T.F(12), text_color=T.MUTED,
                         justify="left", anchor="w", wraplength=470).pack(fill="x", pady=(4, 0))

        self.status = ctk.CTkLabel(body, text="Cards are matched on Scryfall, so this needs the internet.",
                                   font=T.F(12), text_color=T.MUTED, anchor="w", justify="left", wraplength=470)
        self.status.pack(fill="x", pady=(16, 6))
        self.bar = ctk.CTkProgressBar(body, progress_color=T.ACCENT, fg_color=T.SURFACE, height=8)
        self.bar.set(0)
        self.bar.pack(fill="x")

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(side="bottom", fill="x")
        self.go = T.button(row, "Import", self.start, primary=True, width=110)
        self.go.pack(side="right")
        self.close_btn = T.button(row, "Cancel", self._close, width=90)
        self.close_btn.pack(side="left")
        self._cancel = False
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _close(self) -> None:
        self._cancel = True
        self.destroy()

    def _ui(self, fn) -> None:
        """Run fn on the UI thread, if the window is still open."""
        def safe():
            if self.winfo_exists():
                fn()
        try:
            T.from_thread(safe)
        except (tk.TclError, RuntimeError):
            pass

    def start(self) -> None:
        choice = self.target.get()
        binder_id = None if choice == FILE_BINDERS else {b["name"]: b["id"] for b in self.tab.col.binders()}.get(
            choice, MAIN_BINDER)
        self.go.configure(state="disabled")
        self.status.configure(text="Looking up cards on Scryfall…", text_color=T.TEXT)
        app = self.tab.app

        def progress(i, total):
            self._ui(lambda: (self.bar.set(i / max(total, 1)),
                              self.status.configure(text=f"Looking up cards on Scryfall… {i:,}/{total:,}")))

        def work():
            try:
                found, missing = csv_import.resolve(self.parsed, app.scryfall, progress)
                if self._cancel:
                    return
                added = csv_import.import_into(app.collection, found, binder_id) if found else 0
            except Exception as e:
                self._ui(lambda msg=str(e): self._failed(msg))
                return
            T.from_thread(lambda: (app.data_changed(), app.set_status(f"Imported {added:,} cards.", "ok"),
                                       self._remember_format()))
            self._ui(lambda: self._done(added, missing))
        threading.Thread(target=work, daemon=True).start()

    def _remember_format(self) -> None:
        """Exporting later offers the app this came from first (to send it back there)."""
        fmt = csv_export.FROM_IMPORT.get(self.parsed.kind)
        if fmt:
            self.tab.app.settings["export_format"] = fmt
            self.tab.app._save_settings()

    def _failed(self, msg: str) -> None:
        self.go.configure(state="normal")
        self.status.configure(text=f"Import failed: {msg}", text_color=T.ERROR)

    def _done(self, added: int, missing) -> None:
        self.bar.set(1)
        self.go.pack_forget()
        self.close_btn.configure(text="Close")
        text = f"Added {added:,} cards."
        if missing:
            n = sum(r.qty for r in missing)
            text += f"  {n:,} couldn't be found on Scryfall:"
        self.status.configure(text=text, text_color=T.OK if not missing else T.TEXT)
        if missing:
            box = ctk.CTkTextbox(self.status.master, height=110, fg_color=T.SURFACE, text_color=T.TEXT,
                                 font=T.F(12), corner_radius=10, border_width=1, border_color=T.BORDER)
            box.pack(fill="both", expand=True, pady=(8, 8))
            box.insert("1.0", "\n".join(
                f"line {r.line}: {r.qty} × {r.name or r.scryfall_id}" + (f" ({r.set_code or r.set_name})"
                                                                        if r.set_code or r.set_name else "")
                for r in missing[:500]))
            box.configure(state="disabled")
