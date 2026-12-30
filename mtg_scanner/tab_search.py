"""Search tab: find any Magic card by colour, type, cost, text, price … and add it somewhere."""
from __future__ import annotations

import threading
import tkinter as tk

import customtkinter as ctk
import requests

from . import card_search as S
from . import theme as T
from .cardview import CardView
from .collection_windows import new_alert
from .scryfall import RateLimited

NEW_LIST = "+ New list…"
NO_CARDS = "Fill in what you're looking for on the left, then press Search."


class SearchTab(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.found: dict[str, dict] = {}
        self.asked: tuple | None = None          # the search showing: (query, unique, order, direction)
        self.page, self.total, self.more = 0, 0, False
        self._search_no = 0
        self.places: dict[str, tuple[str, int]] = {}    # menu text -> (deck / list / binder, id)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_filters()
        self._build_results()
        self._build_side()

    # ------------------------------------------------------------- layout
    def _build_filters(self) -> None:
        p = self.filter_panel = T.panel(self, width=270)
        p.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        p.pack_propagate(False)
        go = ctk.CTkFrame(p, fg_color="transparent")
        go.pack(side="bottom", fill="x", padx=16, pady=(8, 16))
        go.grid_columnconfigure(0, weight=1)
        self.go_btn = T.button(go, "Search", self.start, primary=True, width=60)
        self.go_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        T.button(go, "Clear", self.clear, width=64).grid(row=0, column=1)
        body = ctk.CTkScrollableFrame(p, fg_color="transparent", scrollbar_button_color=T.BORDER)
        body.pack(fill="both", expand=True, padx=(12, 4), pady=(16, 0))
        T.title(body, "Search cards").pack(anchor="w")

        def label(text):
            T.section(body, text).pack(anchor="w", pady=(8, 2))

        def box(hint, parent=body):
            e = T.entry(parent, hint, width=60)
            e.bind("<Return>", lambda _: self.start())
            return e
        label("Name")
        self.search = box("e.g. dragon")                  # (.search: Ctrl+F goes here)
        self.search.pack(fill="x")
        label("Type")
        self.type = box("e.g. legendary elf")
        self.type.pack(fill="x")
        label("Rules text")
        self.text = box("e.g. draw a card")
        self.text.pack(fill="x")

        label("Colours")
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        self.colours: set[str] = set()
        self.colour_btns = {}
        row.grid_columnconfigure(tuple(range(6)), weight=1, uniform="colours")
        for i, c in enumerate("WUBRGC"):
            b = ctk.CTkButton(row, text=c, width=20, height=30, corner_radius=6, font=T.F(12, "bold"),
                              command=lambda c=c: self._colour(c))
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))
            self.colour_btns[c] = b
        self.colour_mode = tk.StringVar(value=S.AT_MOST)
        T.option_menu(body, S.COLOUR_MODES, self.colour_mode).pack(fill="x", pady=(6, 0))
        self._show_colours()

        def pair(text):
            label(text)
            r = ctk.CTkFrame(body, fg_color="transparent")
            r.pack(fill="x")
            r.grid_columnconfigure((0, 1), weight=1, uniform="pair")
            a, b = box("from", r), box("to", r)
            a.grid(row=0, column=0, sticky="ew", padx=(0, 3))
            b.grid(row=0, column=1, sticky="ew", padx=(3, 0))
            return a, b
        self.cost = pair("Cost (mana value)")
        self.price = pair("Price")
        self.price_label = body.winfo_children()[-2]
        label("Set")
        self.set = box("name or code, e.g. DOM")
        self.set.pack(fill="x")
        self.menus = {}
        for key, text, options in (("rarity", "Rarity", S.RARITIES), ("format", "Allowed in", S.FORMATS),
                                   ("role", "What it does", S.ROLES)):
            label(text)
            self.menus[key] = tk.StringVar(value=S.ANY)
            T.option_menu(body, options, self.menus[key]).pack(fill="x")
        self.prices_changed()

    def _build_results(self) -> None:
        p = T.panel(self)
        p.grid(row=0, column=1, sticky="nsew")
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)
        head = T.WrapRow(body)
        head.pack(fill="x")
        self.head = T.title(head.left, "Results")
        self.head.pack(side="left")
        self.sort = tk.StringVar(value="Name")
        T.option_menu(head.right, list(S.SORTS), self.sort, command=lambda _: self._again(), width=150).pack(side="right")
        self.prints = tk.BooleanVar(value=False)
        T.switch(head.right, "Every printing", self.prints, command=self._again).pack(side="right", padx=12)
        self.note = ctk.CTkLabel(body, text=NO_CARDS, font=T.F(12), text_color=T.MUTED, anchor="w", justify="left",
                                 wraplength=480)
        self.note.pack(fill="x", pady=(4, 8))
        self.more_btn = T.button(body, "Show more", self._next_page)
        self.table = T.Table(body, [
            ("name", "Name", 200, "w", True), ("cost", "Cost", 84, "w", False), ("type", "Type", 170, "w", True),
            ("set", "Set", 52, "center", False), ("rarity", "Rarity", 92, "w", False),
            ("own", "Own", 44, "center", False), ("price", self.app.prices.code, 66, "e", False)], multi=True,
            optional=("type",))
        self.table.pack(fill="both", expand=True)
        self.table.on_select(self._picked)
        self.table.on_double(self.add)

    def _build_side(self) -> None:
        p = self.side = T.panel(self, width=300)
        p.grid(row=0, column=2, sticky="ns", padx=(10, 0))
        p.pack_propagate(False)
        body = ctk.CTkFrame(p, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)
        foot = ctk.CTkFrame(body, fg_color="transparent")
        foot.pack(side="bottom", fill="x", pady=(8, 0))
        T.section(foot, "Add to").pack(anchor="w")
        self.place = tk.StringVar(value="")
        self.place_menu = T.option_menu(foot, [""], self.place, command=self._place_picked)
        self.place_menu.pack(fill="x", pady=(2, 8))
        row = ctk.CTkFrame(foot, fg_color="transparent")
        row.pack(fill="x")
        row.grid_columnconfigure(0, weight=1)
        self.add_btn = T.button(row, "Add", self.add, primary=True, width=60)
        self.add_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        T.button(row, "Price alert…", self._alert, width=100).grid(row=0, column=1)
        self.preview = CardView(body, self.app.scryfall, prices=self.app.prices, image_size=(250, 348),
                                tags_for=self.app.tags_for)
        self.preview.pack(fill="both", expand=True)

    def set_narrow(self, narrow: bool) -> None:
        for panel, wide, thin in ((self.filter_panel, 270, 230), (self.side, 300, 260)):
            want = thin if narrow else wide
            if int(panel.cget("width")) != want:
                panel.configure(width=want)

    # ------------------------------------------------------------ filters
    def _colour(self, c: str) -> None:
        if c in self.colours:
            self.colours.discard(c)
        else:
            # (colourless is a choice of its own)
            self.colours = {"C"} if c == "C" else (self.colours - {"C"}) | {c}
        self._show_colours()

    def _show_colours(self) -> None:
        for c, b in self.colour_btns.items():
            on = c in self.colours
            bg, fg = T.MANA[c]
            b.configure(fg_color=bg if on else T.SURFACE, text_color=fg if on else T.MUTED,
                        hover_color=bg if on else T.SELECTED_HOVER, border_width=2 if on else 0, border_color=T.TEXT)

    def filters(self) -> S.Filters:
        return S.Filters(
            name=self.search.get(), type=self.type.get(), text=self.text.get(), colours="".join(self.colours),
            colour_mode=self.colour_mode.get(), cost_from=self.cost[0].get(), cost_to=self.cost[1].get(),
            price_from=self.price[0].get(), price_to=self.price[1].get(), set=self.set.get(),
            **{k: v.get() for k, v in self.menus.items()})

    def clear(self) -> None:
        for e in (self.search, self.type, self.text, self.set, *self.cost, *self.price):
            if e.get():                                 # (deleting nothing would take the hint away)
                e.delete(0, "end")
        self.colours = set()
        self._show_colours()
        self.colour_mode.set(S.AT_MOST)
        for v in self.menus.values():
            v.set(S.ANY)
        self.search.focus_set()

    # ---------------------------------------------------------- searching
    def _say(self, text: str, color=T.MUTED) -> None:
        self.note.configure(text=text, text_color=color)

    def start(self) -> None:
        f, prices = self.filters(), self.app.prices
        try:
            if not S.query(f, prices):
                self._say("Fill in at least one box first.", T.BUSY)
                return
        except S.NotANumber as e:
            self._say(f"{e} has to be a number, like 3 or 0.50.", T.ERROR)
            return
        self.asked = (f, self.prints.get(), self.sort.get())
        self.page, self.found = 0, {}
        self.table.clear()
        self.more_btn.pack_forget()
        self._fetch()

    def _again(self) -> None:
        """Another order, or every printing: the same search once more."""
        if self.asked:
            self.start()

    def _next_page(self) -> None:
        self._fetch()

    def _fetch(self) -> None:
        self._search_no += 1
        no, page = self._search_no, self.page + 1
        f, prints, sort = self.asked
        prices, scryfall = self.app.prices, self.app.scryfall
        self._say("Searching…", T.BUSY)
        self.more_btn.configure(state="disabled", text="Loading…")

        def work():
            try:
                try:
                    sets = scryfall.sets() if f.set.strip() else {}
                except Exception:
                    sets = {}                           # (then it's taken as a set's code)
                order, direction = S.order(sort, prices)
                cards, total, more = scryfall.search_page(
                    S.query(f, prices, sets), "prints" if prints else "cards", order, direction, page)
                owned = self.app.decks.owned_counts([c["name"] for c in cards])
            except RateLimited as e:
                T.from_thread(lambda msg=str(e): self._failed(no, msg))
            except requests.RequestException:
                T.from_thread(lambda: self._failed(no, "Couldn't reach Scryfall. Check your internet connection and "
                                                       "try again."))
            except Exception:
                T.from_thread(lambda: self._failed(no, "Scryfall couldn't do this search. Try it with fewer words."))
            else:
                T.from_thread(lambda: self._got(no, page, cards, total, more, owned))
        threading.Thread(target=work, daemon=True).start()

    def _failed(self, no: int, msg: str) -> None:
        if no == self._search_no:
            self._say(msg, T.ERROR)
            self.more_btn.configure(state="normal", text="Show more")

    def _got(self, no: int, page: int, cards, total: int, more: bool, owned: dict) -> None:
        if no != self._search_no:
            return                                      # (another search was started meanwhile)
        self.page, self.total, self.more = page, total, more
        for c in cards:
            if c["id"] in self.found:
                continue
            self.found[c["id"]] = c
            self.table.add(c["id"], self._row(c, owned.get(c["name"].lower(), 0)))
        shown = len(self.found)
        self.head.configure(text=f"{total:,} card{'' if total == 1 else 's'}")
        self._say("Nothing found. Leave some boxes empty, or check the spelling." if not total else
                  f"Showing the first {shown}." if more else "Double-click a card to add it.")
        self.more_btn.configure(state="normal", text="Show more")
        if more:
            self.more_btn.pack(side="bottom", fill="x", pady=(10, 0), before=self.table)
        else:
            self.more_btn.pack_forget()

    def _row(self, c: dict, owned: int) -> tuple:
        cost = c.get("mana_cost") or (c.get("card_faces") or [{}])[0].get("mana_cost") or ""
        normal, foil = self.app.prices.card_prices(c)
        return (c["name"], cost.replace("{", "").replace("}", " ").strip(), c.get("type_line") or "",
                (c.get("set") or "").upper(), (c.get("rarity") or "").capitalize(), owned or "",
                self.app.prices.number(normal if normal is not None else foil))

    def _selected(self) -> list[dict]:
        return [self.found[i] for i in self.table.selected_all() if i in self.found]

    def _picked(self) -> None:
        cards = self._selected()
        if cards:
            self.preview.show(cards[0], f"{len(cards)} cards selected." if len(cards) > 1 else "")

    # ------------------------------------------------------------- adding
    def prices_changed(self) -> None:
        self.price_label.configure(text=f"Price ({self.app.prices.code})")
        if hasattr(self, "table"):
            self.table.tree.heading("price", text=self.app.prices.code)

    def refresh(self) -> None:
        """Decks, lists or the collection changed: the menu, and how many you own."""
        places: dict[str, tuple[str, int]] = {}

        def put(kind, name, i):
            text, n = f"{kind}: {name}", 2
            while text in places:                       # (two decks can have the same name)
                text, n = f"{kind}: {name} ({n})", n + 1
            places[text] = (kind, i)
        for r in self.app.lists.all():
            put("List", r["name"], r["id"])
        for d in self.app.decks.list():
            put("Deck", d["name"], d["id"])
        for b in self.app.collection.binders():
            put("Binder", b["name"], b["id"])
        was = self.places.get(self.place.get())
        self.places = places
        self.place_menu.configure(values=[*places, NEW_LIST])
        self.place.set(next((t for t, p in places.items() if p == was), next(iter(places))))
        self._place = self.place.get()
        if self.found:
            owned = self.app.decks.owned_counts([c["name"] for c in self.found.values()])
            for i, c in self.found.items():
                self.table.tree.item(i, values=self._row(c, owned.get(c["name"].lower(), 0)))
            self.preview.refresh_prices()

    def _place_picked(self, text: str) -> None:
        if text != NEW_LIST:
            self._place = text
            return
        self.place.set(self._place)
        i = self.app.ask_new_list()
        if i is not None:
            self.refresh()
            self.place.set(next(t for t, p in self.places.items() if p == ("List", i)))
            self._place = self.place.get()

    def add(self) -> None:
        """Put the selected cards where the menu says."""
        cards = self._selected()
        if not cards:
            self._say("Pick a card first.", T.BUSY)
            return
        kind, i = self.places[self.place.get()]
        if kind == "Deck":
            self.app.decks.add_cards(i, [(c, 1, "main") for c in cards])
        elif kind == "List":
            self.app.lists.add(i, [(c, 1, _only_foil(c)) for c in cards])
        else:
            self.app.collection.add_many([(c, _only_foil(c), 1, "NM", i) for c in cards])
        what = cards[0]["name"].split(" // ")[0] if len(cards) == 1 else f"{len(cards)} cards"
        self.app.data_changed()
        self._say(f"Added {what} to {self.place.get().split(': ', 1)[1]}.", T.OK)

    def _alert(self) -> None:
        cards = self._selected()
        if not cards:
            self._say("Pick a card first.", T.BUSY)
        elif new_alert(self.app, cards[0], _only_foil(cards[0])):
            self._say("Watching its price. All alerts: Collection → Alerts.", T.OK)


def _only_foil(card: dict) -> bool:
    return bool(card.get("finishes")) and "nonfoil" not in card["finishes"]
