"""Lists tab: the wishlist and other lists of cards, apart from the collection."""
from __future__ import annotations

import threading
from tkinter import messagebox

import customtkinter as ctk

from . import theme as T
from .cardview import CardView
from .collection import CONDITIONS, row_to_card
from .collection_windows import new_alert
from .decks import look_up_decklist
from .lists import Lists


class ListsTab(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.lists: Lists = app.lists
        self.list_id: int | None = None
        self._buttons: dict[int, ctk.CTkFrame] = {}
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        p = self.list_panel = T.panel(self, width=230)
        p.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        p.pack_propagate(False)
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=14, pady=18)
        T.title(body, "Lists").pack(anchor="w", padx=4)
        T.button(body, "+ New list", self.new_list, primary=True).pack(fill="x", pady=(12, 10))
        ctk.CTkLabel(body, text="Cards here don't count as yours until you press I got it.", font=T.F(11),
                     text_color=T.MUTED, justify="left", anchor="w", wraplength=156).pack(side="bottom", fill="x", padx=4)
        self.names = ctk.CTkScrollableFrame(body, fg_color="transparent", scrollbar_button_color=T.BORDER)
        self.names.pack(fill="both", expand=True)

        p = T.panel(self)
        p.grid(row=0, column=1, sticky="nsew")
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)
        head = ctk.CTkFrame(body, fg_color="transparent")
        head.pack(fill="x")
        T.button(head, "Delete", self.delete_list, danger=True, width=70).pack(side="right")
        T.button(head, "Rename", self.rename_list, width=76).pack(side="right", padx=6)
        self.head = T.title(head, "", 20)
        self.head.pack(side="left")
        stats = ctk.CTkFrame(body, fg_color="transparent")
        stats.pack(fill="x", pady=(14, 0))
        self.tiles = T.stat_row(stats, [("cards", "Cards", T.TEXT), ("owned", "Already own one", T.TEXT),
                                        ("cost", "All together", T.BUSY)])
        self.note = ctk.CTkLabel(body, text="", font=T.F(12), text_color=T.MUTED, anchor="w", height=18)
        self.note.pack(fill="x", pady=(8, 0))
        self._note_job = None
        self.table = T.Table(body, [
            ("qty", "Qty", 44, "center", False), ("name", "Name", 200, "w", True), ("type", "Type", 160, "w", True),
            ("set", "Set", 52, "center", False), ("foil", "Foil", 44, "center", False),
            ("own", "Own", 50, "center", False), ("price", app.prices.code, 66, "e", False)], multi=True,
            optional=("type",))
        self.table.pack(fill="both", expand=True, pady=(4, 0))
        self.table.on_select(self._picked)
        self.table.tree.bind("<Delete>", lambda e: self.remove())
        self.empty = ctk.CTkLabel(self.table, text="", font=T.F(13), text_color=T.MUTED, justify="center", wraplength=360)
        actions = T.WrapRow(body)
        actions.pack(side="bottom", fill="x", pady=(12, 0), before=self.table)
        left, right = actions.left, actions.right
        T.button(left, "−", lambda: self.bump(-1), width=40).pack(side="left")
        T.button(left, "+", lambda: self.bump(1), width=40).pack(side="left", padx=6)
        T.button(left, "✦ Foil", self.toggle_foil, width=64).pack(side="left")
        T.button(left, "Remove", self.remove, danger=True, width=76).pack(side="left", padx=6)
        T.button(left, "I got it…", self.got_it, primary=True, width=84).pack(side="left")
        T.button(right, "Copy list", self.copy, width=82).pack(side="right")
        T.button(right, "Paste a list", self.paste, width=96).pack(side="right", padx=6)
        T.button(right, "Price alert…", self.alert, width=100).pack(side="right")

        side = self.side = T.panel(self, width=300)
        side.grid(row=0, column=2, sticky="ns", padx=(10, 0))
        side.pack_propagate(False)
        sbody = ctk.CTkFrame(side, fg_color="transparent")
        sbody.pack(fill="both", expand=True, padx=18, pady=18)
        self.name = T.entry(sbody, "Add a card by name…")
        self.name.pack(fill="x", pady=(0, 6))
        self.name.bind("<Return>", lambda e: self.add_by_name())
        self.add_btn = T.button(sbody, "Add to this list", self.add_by_name)
        self.add_btn.pack(fill="x", pady=(0, 14))
        self.preview = CardView(sbody, app.scryfall, prices=app.prices, image_size=(250, 348), tags_for=app.tags_for,
                                remember_back=app.collection.set_back_image)
        self.preview.pack(fill="both", expand=True)

    def set_narrow(self, narrow: bool) -> None:
        for panel, wide, thin in ((self.list_panel, 230, 200), (self.side, 300, 260)):
            want = thin if narrow else wide
            if int(panel.cget("width")) != want:
                panel.configure(width=want)

    def say(self, text: str) -> None:
        """A line above the table, for a few seconds."""
        self.note.configure(text=text)
        if self._note_job:
            self.after_cancel(self._note_job)
        self._note_job = self.after(6000, lambda: self.note.configure(text=""))

    # ------------------------------------------------------------ showing
    def prices_changed(self) -> None:
        self.table.tree.heading("price", text=self.app.prices.code)

    def refresh(self) -> None:
        lists = self.lists.all()
        if self.list_id not in [r["id"] for r in lists]:
            self.list_id = lists[0]["id"]
        for w in self.names.winfo_children():
            w.destroy()
        for r in lists:
            on = r["id"] == self.list_id
            item = ctk.CTkFrame(self.names, corner_radius=10, border_width=1, cursor="hand2",
                                fg_color=T.ACCENT_SOFT if on else T.SURFACE, border_color=T.ACCENT if on else T.BORDER)
            item.pack(fill="x", pady=3)
            count = ctk.CTkLabel(item, text=str(r["cards"]), font=T.F(12), text_color=T.MUTED)
            count.pack(side="right", padx=12, pady=9)
            name = ctk.CTkLabel(item, text=r["name"], font=T.F(13, "bold"), text_color=T.TEXT, anchor="w",
                                justify="left", wraplength=120)
            name.pack(side="left", padx=12, pady=9)
            for w in (item, name, count):
                w.bind("<Button-1>", lambda e, i=r["id"]: self.select_list(i))
        self.head.configure(text=next(r["name"] for r in lists if r["id"] == self.list_id))

        keep = self.table.selected_all()
        self.table.clear()
        rows = self.lists.cards(self.list_id)
        total = owned = unknown = 0
        for r in rows:
            price = self.app.prices.row_price(r)
            total += (price or 0) * r["quantity"]
            unknown += price is None
            owned += bool(r["owned"])
            self.table.add(r["id"], (r["quantity"], r["name"], r["type_line"] or "", r["set_code"],
                                     "✦" if r["foil"] else "", r["owned"] or "", self.app.prices.number(price)))
        if keep:
            self.table.reselect(keep)
        self.tiles["cards"].set(str(sum(r["quantity"] for r in rows)))
        self.tiles["owned"].set(str(owned))
        self.tiles["cost"].set(self.app.prices.money(total) + (f"  ({unknown} without a price)" if unknown else ""))
        if rows:
            self.empty.place_forget()
        else:
            self.empty.configure(text="Nothing here yet. Add cards by name on the right, paste a list, or find them on "
                                      "the Search tab.")
            self.empty.place(relx=0.5, rely=0.4, anchor="center")

    def select_list(self, list_id: int) -> None:
        self.list_id = list_id
        self.preview.clear()
        self.refresh()

    def _ids(self) -> list[int]:
        return [int(i) for i in self.table.selected_all()]

    def _picked(self) -> None:
        r = self.lists.get(self._ids()[0]) if self._ids() else None
        if r:
            self.preview.show(row_to_card(r), "Foil" if r["foil"] else "")

    # -------------------------------------------------------------- lists
    def new_list(self) -> None:
        i = self.app.ask_new_list()
        if i is not None:
            self.select_list(i)

    def rename_list(self) -> None:
        res = T.form_dialog(self.app.root, "Rename list", [
            {"key": "name", "label": "Name", "default": self.head.cget("text")}], ok_text="Rename")
        if res:
            if self.lists.rename(self.list_id, res["name"]):
                self.app.data_changed()
            else:
                messagebox.showinfo("Rename list", f"There's already a list called “{res['name']}”.", parent=self.app.root)

    def delete_list(self) -> None:
        name = self.head.cget("text")
        if messagebox.askyesno("Delete list", f"Delete the list “{name}” and the cards on it?\n\nYour collection doesn't "
                               "change, and Undo brings the list back.", parent=self.app.root):
            self.lists.delete(self.list_id)
            self.preview.clear()
            self.app.data_changed()

    # -------------------------------------------------------------- cards
    def bump(self, delta: int) -> None:
        if self._ids():
            self.lists.change_quantity(self._ids(), delta)
            self.app.data_changed()

    def toggle_foil(self) -> None:
        if self._ids():
            self.lists.toggle_foil(self._ids())
            self.app.data_changed()

    def remove(self) -> None:
        if self._ids():
            self.lists.remove(self._ids())
            self.preview.clear()
            self.app.data_changed()

    def got_it(self) -> None:
        """The selected cards are yours now: into the collection, off the list."""
        ids = self._ids()
        if not ids:
            self.say("Pick the cards you got first.")
            return
        binders = {b["name"]: b["id"] for b in self.app.collection.binders()}
        rows = [r for r in map(self.lists.get, ids) if r]
        n = sum(r["quantity"] for r in rows)
        what = rows[0]["name"].split(" // ")[0] if len(rows) == 1 else f"{n} cards"
        res = T.form_dialog(self.app.root, f"Got {what}", [
            {"key": "binder", "label": "Goes into binder", "kind": "choice", "options": list(binders)},
            {"key": "cond", "label": "Condition", "kind": "choice", "options": CONDITIONS}], ok_text="Add to collection")
        if res:
            self.lists.got([(r["id"], row_to_card(r)) for r in rows], res["cond"], binders[res["binder"]])
            self.preview.clear()
            self.app.data_changed()

    def add_by_name(self) -> None:
        text = self.name.get().strip()
        if not text:
            return
        list_id = self.list_id
        self.add_btn.configure(state="disabled", text="Looking it up…")

        def work():
            try:
                card, msg = self.app.scryfall.named(text), "No card with that name"
            except Exception:
                card, msg = None, "Couldn't reach Scryfall"
            T.from_thread(lambda: done(card, msg))

        def done(card, msg):
            self.add_btn.configure(state="normal", text="Add to this list" if card else msg)
            if card:
                self.lists.add(list_id, [(card, 1, False)])
                self.name.delete(0, "end")
                self.preview.show(card)
                self.app.data_changed()
        threading.Thread(target=work, daemon=True).start()

    def alert(self) -> None:
        r = self.lists.get(self._ids()[0]) if self._ids() else None
        if r:
            new_alert(self.app, row_to_card(r), bool(r["foil"]))
        else:
            self.say("Pick a card first.")

    def copy(self) -> None:
        text = self.lists.text(self.list_id)
        if text:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)
            self.say("List copied: paste it into a shop or another app.")

    def paste(self) -> None:
        list_id = self.list_id

        def add(box, win):
            text = box.get("1.0", "end")
            win.destroy()
            self.say("Looking up the cards…")

            def work():
                try:
                    cards, missing = look_up_decklist(self.app.scryfall, text)
                except Exception:
                    T.from_thread(lambda: messagebox.showerror("Paste a list", "Couldn't reach Scryfall. Check your "
                                                               "internet connection and try again."))
                    return

                def done():
                    n = self.lists.add(list_id, [(c, q, False) for c, q, _ in cards]) if cards else 0
                    self.app.data_changed()
                    self.say(f"Added {n} card{'' if n == 1 else 's'}.")
                    if missing:
                        messagebox.showinfo("Paste a list", "Not found on Scryfall:\n\n" + "\n".join(missing[:30]))
                T.from_thread(done)
            threading.Thread(target=work, daemon=True).start()
        T.text_dialog(self.app.root, f"Add to {self.head.cget('text')}", hint="One card per line, like “2 Lightning Bolt” "
                      "or “1 Sol Ring (C21) 263”.", buttons=[("Add", add, True)])
