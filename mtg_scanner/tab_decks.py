"""Decks tab: deck list, deck contents with availability, and an 'add cards' panel."""
from __future__ import annotations

import re
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox

import customtkinter as ctk

from . import theme as T
from .cardview import CardView
from .collection import row_to_card
from .decks import BOARD_LABEL, FORMATS, Decks, import_decklist, looks_like_decklist, moxfield_deck_url, parse_decklist
from .deck_windows import DeckCheck, curve_window
from .land_window import LandHelper
from .playtest_window import PlayTest
from .tags import ALL_TAGS, TAGS

STATUS = {  # status -> (label, table tag)
    "have": ("✓ Have", "plain"),     # (owned: plain text; only what needs doing stands out)
    "basic": ("Basic land", "muted"),
    "in_use": ("⇄ In another deck", "warn"),
    "partial": ("◐ Some", "warn"),
    "missing": ("✗ Missing", "bad"),
}
COLLECTION, ALL_CARDS = "My collection", "All cards"
ANY_TAG = "Any tag"


CARDMARKET_WANTS = "https://www.cardmarket.com/en/Magic/Wants"
TCGPLAYER_MASS_ENTRY = "https://www.tcgplayer.com/massentry"


class DecksTab(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.decks: Decks = app.decks
        self.deck_id: int | None = None
        self._deck_buttons: dict[int, ctk.CTkFrame] = {}
        self._lines = {}
        self._results: dict[str, dict] = {}
        self._search_job = None

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_list()
        self._build_deck()
        self._build_add()

    # ------------------------------------------------------------- layout
    def _build_list(self) -> None:
        p = self.list_panel = T.panel(self, width=230)
        p.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        p.pack_propagate(False)
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=14, pady=18)
        T.title(body, "Decks").pack(anchor="w", padx=4)
        T.button(body, "+ New deck", self.new_deck, primary=True).pack(fill="x", pady=(12, 10))
        self.deck_list = ctk.CTkScrollableFrame(body, fg_color="transparent", scrollbar_button_color=T.BORDER)
        self.deck_list.pack(fill="both", expand=True)
        self.empty_list = ctk.CTkLabel(self.deck_list, text="No decks yet.\nCreate one, or import\na decklist.",
                                       text_color=T.MUTED, font=T.F(12), justify="center")

    def _build_deck(self) -> None:
        p = T.panel(self)
        p.grid(row=0, column=1, sticky="nsew")
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)
        self.deck_body = body

        head = ctk.CTkFrame(body, fg_color="transparent")
        head.pack(fill="x")
        self.deck_name = T.title(head, "Pick or create a deck", 20)
        self.deck_name.pack(side="left")
        T.button(head, "Delete", self.delete_deck, danger=True, width=70).pack(side="right")
        T.button(head, "Rename", self.rename_deck, width=76).pack(side="right", padx=6)

        wide = T.WrapRow(body)
        wide.pack(fill="x", pady=(10, 0))
        opts = wide.left
        T.button(wide.right, "Playtest", lambda: self.open_window(PlayTest), width=78).pack(side="right")
        T.button(wide.right, "Lands", lambda: self.open_window(LandHelper), width=62).pack(side="right", padx=6)
        T.button(wide.right, "Mana curve", lambda: self.open_window(curve_window), width=96).pack(side="right")
        T.button(wide.right, "Check deck", lambda: self.open_window(DeckCheck), width=96).pack(side="right", padx=(0, 6))
        self.fmt = tk.StringVar(value="Commander")
        T.option_menu(opts, FORMATS, self.fmt, command=self.set_format, width=130).pack(side="left")
        self.built = tk.BooleanVar(value=True)
        T.switch(opts, "Built: reserve its cards", self.built,
                 command=self.set_built).pack(side="left", padx=16)

        stats = ctk.CTkFrame(body, fg_color="transparent")
        stats.pack(fill="x", pady=(14, 0))
        self.tiles = T.stat_row(stats, [("size", "Cards", T.TEXT), ("owned", "Owned", T.OK),
                                        ("missing", "Missing", T.ERROR), ("cost", "To buy", T.BUSY)])
        self.tag_row = ctk.CTkFrame(body, fg_color="transparent", height=30)
        self.tag_row.pack(fill="x", pady=(10, 0))

        self.table = T.Table(body, [
            ("qty", "Qty", 44, "center", False), ("name", "Name", 190, "w", True),
            ("type", "Type", 160, "w", True), ("have", "Have", 60, "center", False),
            ("status", "Status", 120, "w", False), ("price", self.app.prices.code, 62, "e", False)],
            optional=("type",))
        self.table.pack(fill="both", expand=True, pady=(12, 0))
        self.table.on_select(self.on_select_line)
        self.table.tree.bind("<Delete>", lambda e: self.remove_line())

        actions = T.WrapRow(body)
        actions.pack(side="bottom", fill="x", pady=(12, 0), before=self.table)   # (always in view)
        left, right = actions.left, actions.right
        T.button(left, "−", lambda: self.bump(-1), width=40).pack(side="left")
        T.button(left, "+", lambda: self.bump(1), width=40).pack(side="left", padx=6)
        T.button(left, "Main ⇄ Side", self.toggle_board, width=104).pack(side="left")
        T.button(left, "Commander", lambda: self.move_board("commander"), width=96).pack(side="left", padx=6)
        T.button(left, "Remove", self.remove_line, danger=True, width=76).pack(side="left")
        T.button(right, "Missing cards", self.show_missing, width=112).pack(side="right")
        T.button(right, "Export", self.export_deck, width=70).pack(side="right", padx=6)
        T.button(right, "Import list", self.import_deck, width=92).pack(side="right")

    def _build_add(self) -> None:
        p = self.add_panel = T.panel(self, width=310)
        p.grid(row=0, column=2, sticky="ns", padx=(10, 0))
        p.pack_propagate(False)
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=18)
        T.title(body, "Add cards").pack(anchor="w")
        self.source = tk.StringVar(value=COLLECTION)
        T.segmented(body, [COLLECTION, ALL_CARDS], self.source,
                    command=lambda _: self.search_cards()).pack(fill="x", pady=(10, 8))
        self.search = T.entry(body, "Search name, type or keyword…")
        self.search.pack(fill="x")
        self.tag = tk.StringVar(value=ANY_TAG)
        self.tag_menu = T.option_menu(body, [ANY_TAG, *ALL_TAGS], self.tag,
                                      command=lambda _: self.search_cards(), width=278)
        self.tag_menu.pack(fill="x", pady=(6, 0))
        self.search.bind("<KeyRelease>", lambda e: self._debounced_search())
        self.search.bind("<Return>", lambda e: self.search_cards())

        self.results = T.Table(body, [("name", "Name", 140, "w", True), ("own", "Own", 50, "center", False),
                                      ("free", "Free", 46, "center", False)])
        self.results.pack(fill="both", expand=True, pady=(8, 0))
        self.results.on_select(self.on_select_result)
        self.results.on_double(lambda: self.add_result("main"))
        self.hint = ctk.CTkLabel(body, text="Free = copies not used by other built decks.\nDouble-click to add.",
                                 text_color=T.MUTED, font=T.F(11), justify="left", anchor="w")
        self.preview = CardView(body, self.app.scryfall, prices=self.app.prices, image_size=(150, 209), compact=True,
                                tags_for=self.app.tags_for, remember_back=self.app.collection.set_back_image)
        self.preview.pack(side="bottom", fill="x", before=self.results)   # (bottom up: picture, buttons,
        self.hint.pack(side="bottom", fill="x", pady=(4, 0), before=self.results)   # hint: always in view)

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(8, 10), before=self.hint)
        self._add_row = row
        row.grid_columnconfigure((0, 1), weight=1)
        T.button(row, "+ Main", lambda: self.add_result("main"), primary=True).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        T.button(row, "+ Side", lambda: self.add_result("side")).grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def set_narrow(self, narrow: bool) -> None:
        """A narrow window: the deck list and the add-cards panel give room to the deck itself."""
        for panel, wide, thin in ((self.list_panel, 230, 210), (self.add_panel, 310, 270)):
            want = thin if narrow else wide
            if int(panel.cget("width")) != want:
                panel.configure(width=want)

    def show_preview(self, show: bool) -> None:
        if show == bool(self.preview.winfo_manager()):
            return
        if show:
            self.preview.pack(side="bottom", fill="x", before=self._add_row)
        else:
            self.preview.pack_forget()

    # ---------------------------------------------------------- deck list
    def prices_changed(self) -> None:
        self.table.tree.heading("price", text=self.app.prices.code)

    def refresh(self) -> None:
        decks = self.decks.list()
        for w in self.deck_list.winfo_children():
            if w is not self.empty_list:
                w.destroy()
        self._deck_buttons.clear()
        if not decks:
            self.empty_list.pack(pady=30)
            self.deck_id = None
        else:
            self.empty_list.pack_forget()
        if self.deck_id not in [d["id"] for d in decks]:
            self.deck_id = decks[0]["id"] if decks else None
        for d in decks:
            s = self.decks.summary(d["id"])
            item = ctk.CTkFrame(self.deck_list, corner_radius=10, border_width=1, cursor="hand2")
            item.pack(fill="x", pady=3)
            top = ctk.CTkFrame(item, fg_color="transparent")
            top.pack(fill="x", padx=12, pady=(9, 0))
            name = ctk.CTkLabel(top, text=d["name"], font=T.F(13, "bold"), text_color=T.TEXT,
                                anchor="w", justify="left", wraplength=120)
            name.pack(side="left")
            pct_color = T.OK if s.owned_pct == 100 else (T.BUSY if s.owned_pct >= 50 else T.ERROR)
            pct = ctk.CTkLabel(top, text=f" {s.owned_pct}% ", font=T.F(11, "bold"), text_color=T.BG,
                               fg_color=pct_color, corner_radius=6, height=18)
            pct.pack(side="right")
            sub = f"{d['format']} · {s.main}/{s.target}" + ("" if d["built"] else " · idea")
            sublbl = ctk.CTkLabel(item, text=sub, font=T.F(11), text_color=T.MUTED, anchor="w")
            sublbl.pack(fill="x", padx=12, pady=(0, 8))
            for w in (item, top, name, pct, sublbl):
                w.bind("<Button-1>", lambda e, i=d["id"]: self.select_deck(i))
            self._deck_buttons[d["id"]] = item
        self._style_deck_buttons()
        self.refresh_deck()
        if self.source.get() == COLLECTION:   # free counts may have changed
            keep = self.results.selected()
            self.search_cards()
            if keep:
                self.results.select(keep)

    def _style_deck_buttons(self) -> None:
        for i, b in self._deck_buttons.items():
            sel = i == self.deck_id
            b.configure(fg_color=T.ACCENT_SOFT if sel else T.SURFACE, border_color=T.ACCENT if sel else T.BORDER)

    def select_deck(self, deck_id: int) -> None:
        self.deck_id = deck_id
        self._style_deck_buttons()
        self.refresh_deck()
        self.search_cards()

    # ------------------------------------------------------- deck contents
    def refresh_deck(self) -> None:
        keep = self.table.selected()
        self.table.clear()
        self._lines = {}
        deck = self.decks.get(self.deck_id) if self.deck_id else None
        if not deck:
            self.deck_name.configure(text="Pick or create a deck")
            for t in self.tiles.values():
                t.set("–")
            return
        self.deck_name.configure(text=deck["name"])
        self.fmt.set(deck["format"])
        self.built.set(bool(deck["built"]))

        lines = self.decks.lines(self.deck_id)
        board = None
        for l in lines:
            if l.board != board:
                board = l.board
                n = sum(x.quantity for x in lines if x.board == board)
                self.table.add_header(f"h-{board}", ("", f"{BOARD_LABEL[board]}  ·  {n}", "", "", "", ""))
            label, tag = STATUS[l.status]
            if l.status == "in_use":
                label = f"⇄ In other deck ({l.used_elsewhere})"
            price = self.app.prices.row_price(l.row, foil=False)
            self.table.add(l.id, (l.quantity, l.name, l.row.get("type_line") or "",
                                  "—" if l.status == "basic" else f"{l.have}/{l.quantity}", label,
                                  self.app.prices.number(price)), tags=(tag,))
            self._lines[str(l.id)] = l
        if keep:
            self.table.select(keep)

        for w in self.tag_row.winfo_children():
            w.destroy()
        counts = self.decks.tag_counts(self.deck_id)
        if counts:
            T.section(self.tag_row, "Roles").pack(side="left", padx=(0, 8))
        for tag, n in counts[:9]:
            chip = ctk.CTkFrame(self.tag_row, fg_color=T.ACCENT_SOFT, corner_radius=8, cursor="hand2")
            chip.pack(side="left", padx=(0, 6))
            a = ctk.CTkLabel(chip, text=tag, font=T.F(11, "bold"), text_color="#c9bcff")
            a.pack(side="left", padx=(9, 4), pady=2)
            b = ctk.CTkLabel(chip, text=str(n), font=T.F(12, "bold"), text_color=T.TEXT)
            b.pack(side="left", padx=(0, 9))
            for w in (chip, a, b):   # click a role to find more cards with it
                w.bind("<Button-1>", lambda e, t=tag: self._filter_tag(t))

        s = self.decks.summary(self.deck_id, lines)
        self.tiles["size"].set(f"{s.main} / {s.target}" + (f"  +{s.side}" if s.side else ""),
                               T.OK if s.main == s.target else T.TEXT)
        self.tiles["owned"].set(f"{s.owned_pct}%")
        self.tiles["missing"].set(str(s.missing), T.ERROR if s.missing else T.OK)
        self.tiles["cost"].set(self.app.prices.money(s.missing_cost))

    def _line(self):
        iid = self.table.selected()
        return self._lines.get(iid) if iid else None

    def on_select_line(self) -> None:
        l = self._line()
        if l:
            note = f"Own {l.owned} · {l.used_elsewhere} used by other built decks"
            self.preview.show(row_to_card(l.row), note)

    def _changed(self) -> None:
        self.app.data_changed()

    def bump(self, delta: int) -> None:
        l = self._line()
        if l:
            self.decks.change_quantity(l.id, delta)
            self._changed()

    def toggle_board(self) -> None:
        l = self._line()
        if l:
            self.decks.set_board(l.id, "main" if l.board == "side" else "side")
            self._changed()

    def move_board(self, board: str) -> None:
        l = self._line()
        if l:
            self.decks.set_board(l.id, "main" if l.board == board else board)
            self._changed()

    def remove_line(self) -> None:
        l = self._line()
        if l:
            self.decks.remove(l.id)
            self._changed()

    # -------------------------------------------------------- deck actions
    def new_deck(self) -> None:
        res = T.form_dialog(self.app.root, "New deck", [
            {"key": "name", "label": "Name", "placeholder": "e.g. Atraxa Superfriends"},
            {"key": "format", "label": "Format", "kind": "choice", "options": FORMATS}], ok_text="Create")
        if res:
            self.deck_id = self.decks.create(res["name"], res["format"])
            self._changed()

    def rename_deck(self) -> None:
        deck = self.decks.get(self.deck_id) if self.deck_id else None
        if deck:
            res = T.form_dialog(self.app.root, "Rename deck",
                                [{"key": "name", "label": "Name", "default": deck["name"]}], ok_text="Rename")
            if res:
                self.decks.update(self.deck_id, name=res["name"])
                self._changed()

    def delete_deck(self) -> None:
        deck = self.decks.get(self.deck_id) if self.deck_id else None
        if deck and messagebox.askyesno("Delete deck", f"Delete “{deck['name']}”?\n"
                                        "Its cards stay in your collection."):
            self.decks.delete(self.deck_id)
            self.deck_id = None
            self._changed()

    def set_format(self, fmt: str) -> None:
        if self.deck_id:
            self.decks.update(self.deck_id, format=fmt)
            self._changed()

    def set_built(self) -> None:
        if self.deck_id:
            self.decks.update(self.deck_id, built=int(self.built.get()))
            self._changed()

    def import_deck(self) -> None:
        if not self.deck_id:
            self.new_deck()
            if not self.deck_id:
                return

        def do_import(box, win):
            text = box.get("1.0", "end")
            deck_id = self.deck_id
            win.destroy()
            self.app.set_status("Importing decklist…", "busy")

            def work():
                try:
                    added, missing = import_decklist(self.decks, self.app.scryfall, deck_id, text)
                except Exception as e:
                    T.from_thread(lambda msg=str(e): messagebox.showerror("Import", msg))
                    return

                def done():
                    self._changed()
                    msg = f"Added {added} cards."
                    if missing:
                        msg += "\n\nNot found on Scryfall:\n" + "\n".join(missing[:30])
                    self.app.set_status(f"Imported {added} cards.", "ok")
                    messagebox.showinfo("Import", msg)
                T.from_thread(done)
            threading.Thread(target=work, daemon=True).start()

        ui: dict = {}

        def moxfield_row(body):
            T.section(body, "From a Moxfield link").pack(anchor="w")
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", pady=(4, 2))
            ui["link"] = T.entry(row, "https://moxfield.com/decks/…")
            ui["link"].pack(side="left", fill="x", expand=True)
            ui["link"].bind("<Return>", lambda e: open_moxfield())
            T.button(row, "Open in Moxfield", open_moxfield, primary=True, width=150).pack(side="left", padx=(8, 0))
            ui["note"] = ctk.CTkLabel(body, text="Paste the deck's link and press Open in Moxfield.", font=T.F(12),
                                      text_color=T.MUTED, anchor="w", justify="left", wraplength=500)
            ui["note"].pack(fill="x", pady=(0, 12))
            T.section(body, "Or paste the list").pack(anchor="w", pady=(0, 4))
            clip = _clipboard(self.app.root)
            if moxfield_deck_url(clip):                      # a link already copied: fill it in
                ui["link"].insert(0, moxfield_deck_url(clip))

        def note(text, color=T.MUTED):
            ui["note"].configure(text=text, text_color=color)

        def open_moxfield():
            url = moxfield_deck_url(ui["link"].get()) or moxfield_deck_url(win.box.get("1.0", "end"))
            if not url:
                note("That isn't a Moxfield deck link. It looks like https://moxfield.com/decks/…", T.ERROR)
                return
            webbrowser.open(url)                             # only ever moxfield.com/decks/<id>
            ui["seen"], ui["until"] = _clipboard(self.app.root), time.time() + 600
            note("On Moxfield, open Export (in the ⋯ More menu), then click Copy for MTGA or Copy plain "
                 "text. The list comes in here and imports by itself.", T.BUSY)
            if not ui.get("watching"):
                ui["watching"] = True
                watch()

        def watch():
            """Wait for a decklist to be copied, then import it."""
            try:
                if not win.winfo_exists():
                    return
            except tk.TclError:
                return
            if time.time() > ui["until"]:
                ui["watching"] = False
                note("Stopped waiting. Press Open in Moxfield to try again, or paste the list below.")
                return
            clip = _clipboard(self.app.root)
            if clip != ui["seen"] and looks_like_decklist(clip):
                cards = sum(e["qty"] for e in parse_decklist(clip))
                if cards:
                    win.box.delete("1.0", "end")
                    win.box.insert("1.0", clip)
                    note(f"Got {cards} cards from Moxfield. Importing…", T.OK)
                    win.after(600, lambda: do_import(win.box, win))
                    return
            ui["seen"] = clip
            win.after(700, watch)

        win = T.text_dialog(self.app.root, "Import decklist",
                            hint="Import a deck straight from its Moxfield link, or paste a list from Moxfield, "
                                 "Archidekt, MTGO or Arena: one card per line, e.g. “4 Lightning Bolt” or "
                                 "“1 Sol Ring (C21) 263”. Headings like Commander, Deck and Sideboard are understood.",
                            buttons=[("Import", do_import, True)], top=moxfield_row)
        win.geometry("580x680")

    def export_deck(self) -> None:
        deck = self.decks.get(self.deck_id) if self.deck_id else None
        if not deck:
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text", "*.txt")],
                                            initialfile=f"{_file_name(deck['name'])}.txt")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.decks.export_text(self.deck_id))
            self.app.set_status(f"Saved {path}", "ok")

    def open_window(self, kind):
        """The deck check, the mana curve, the land helper or a playtest of this deck."""
        deck = self.decks.get(self.deck_id) if self.deck_id else None
        if not deck:
            return None
        lines = self.decks.lines(self.deck_id)
        if not any(l.board != "side" for l in lines):
            messagebox.showinfo(deck["name"], "This deck has no cards yet.")
            return None
        return kind(self, deck, lines)

    def show_missing(self) -> None:
        deck = self.decks.get(self.deck_id) if self.deck_id else None
        if not deck:
            return
        text, total = self.decks.missing_text(self.deck_id)
        if not text:
            messagebox.showinfo("Missing cards", "You have every card for this deck. 🎉")
            return

        def copy(box, win):
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(box.get("1.0", "end").strip())
            self.app.set_status("Missing cards copied to the clipboard.", "ok")

        def save(box, win):
            path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text", "*.txt")],
                                                initialfile=f"{_file_name(deck['name'])} - missing.txt", parent=win)
            if path:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(box.get("1.0", "end"))

        def to_list(box, win):
            i = self.app.pick_list(win)
            if i is not None:
                cards = [(row_to_card(l.row), l.missing, False) for l in self._lines.values()
                         if l.missing and l.row.get("scryfall_id")]
                self.app.lists.add(i, cards)
                self.app.data_changed()
                win.destroy()
                messagebox.showinfo("Missing cards", "They're on the list now: see the Lists tab.")

        def shop(url, where):
            def go(box, win):
                copy(box, win)
                webbrowser.open(url)
                self.app.set_status(f"Missing cards copied: {where}", "ok")
            return go

        T.text_dialog(self.app.root, f"Missing for {deck['name']}", text,
                      hint=f"About {self.app.prices.money(total)} at {self.app.prices.market.label.split(' (')[0]} "
                           "prices. Cardmarket: make a Wants list, press Add decklist and paste. "
                           "TCGplayer: paste into Mass Entry.",
                      buttons=[("Save…", save, False), ("To a list…", to_list, False),
                               ("Cardmarket wants", shop(CARDMARKET_WANTS, "on Cardmarket, open or make a Wants "
                                                         "list, press Add decklist and paste."), False),
                               ("TCGplayer", shop(TCGPLAYER_MASS_ENTRY, "paste them into TCGplayer's Mass Entry "
                                                  "box."), False),
                               ("Copy", copy, True)])

    # ----------------------------------------------------------- add panel
    def _filter_tag(self, tag: str) -> None:
        self.source.set(COLLECTION)
        self.tag.set(tag)
        self.search_cards()

    def _debounced_search(self) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(300, self.search_cards)

    def search_cards(self) -> None:
        self._search_job = None
        text = self.search.get().strip()
        self.results.clear()
        self._results = {}
        if self.source.get() == COLLECTION:
            self.hint.configure(text="Free = copies not used by other built decks.\nDouble-click to add.")
            tag = None if self.tag.get() == ANY_TAG else self.tag.get()
            for r in self.decks.collection_names(text, self.deck_id, tag=tag):
                iid = f"c:{r['name']}"
                self._results[iid] = r
                self.results.add(iid, (r["name"], r["owned"], r["free"]),
                                 tags=() if r["free"] else ("muted",))
            return
        tag = self.tag.get() if self.tag.get() in TAGS else None
        self.hint.configure(text=(f"Most-played {tag} cards on Scryfall" if tag else
                                  "Searches every Magic card on Scryfall.") + "\nDouble-click to add.")
        if len(text) < 2 and not tag:
            return

        def work():
            try:
                if tag:   # cards with this role, most popular first
                    cards = self.app.scryfall.search(f"otag:{TAGS[tag]} {text}", unique="cards", order="edhrec")
                    names = [c["name"] for c in cards][:100]
                else:
                    names = self.app.scryfall.autocomplete(text)
            except Exception:
                names = []
            owned = self.decks.owned_counts(names)
            T.from_thread(lambda: self._show_all_results(text, names, owned))
        threading.Thread(target=work, daemon=True).start()

    def _show_all_results(self, text, names, owned) -> None:
        if text != self.search.get().strip() or self.source.get() != ALL_CARDS:
            return  # the search changed while we were waiting
        self.results.clear()
        self._results = {}
        for n in names:
            iid = f"a:{n}"
            self._results[iid] = {"name": n}
            self.results.add(iid, (n, owned.get(n.lower(), 0) or "", ""))

    def on_select_result(self) -> None:
        iid = self.results.selected()
        r = self._results.get(iid) if iid else None
        if not r:
            return
        if iid.startswith("c:"):
            self.preview.show(row_to_card(self.decks.owned_row(r["name"]) or r), f"Own {r['owned']} · {r['free']} free")
            return

        def work():
            try:
                card = self.app.scryfall.named(r["name"])
            except Exception:
                card = None
            if card:
                T.from_thread(lambda: self.results.selected() == iid and self.preview.show(card))
        threading.Thread(target=work, daemon=True).start()

    def add_result(self, board: str) -> None:
        if not self.deck_id:
            messagebox.showinfo("Add card", "Create or pick a deck first.")
            return
        iid = self.results.selected()
        r = self._results.get(iid) if iid else None
        if not r:
            return
        deck_id = self.deck_id
        if iid.startswith("c:"):
            self.decks.add_from_collection(deck_id, r["name"], 1, board)
            self._changed()
            self.results.select(iid)
            return

        def work():
            try:
                card = self.app.scryfall.named(r["name"])
            except Exception as e:
                T.from_thread(lambda msg=str(e): self.app.set_status(f"Couldn't add card: {msg}", "error"))
                return
            if card:
                self.decks.add_card(deck_id, card, 1, board)
                T.from_thread(self._changed)
        threading.Thread(target=work, daemon=True).start()


def _file_name(name: str) -> str:
    """A deck's name as a file name (Windows won't open the Save window for "Esper / Control")."""
    return re.sub(r'[\\/:*?"<>|]+', "-", name).strip(" .") or "deck"


def _clipboard(root) -> str:
    try:
        return str(root.clipboard_get())[:200_000]
    except tk.TclError:          # empty, or not text
        return ""
