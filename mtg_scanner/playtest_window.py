"""The playtest window: the table, your hand, and the piles beside them."""
from __future__ import annotations

import threading

import customtkinter as ctk
from PIL import Image

from . import playtest as P
from . import theme as T
from .deck_rules import front

CARD = (92, 128)
BIG = (240, 334)
PILES = {P.LIBRARY: "Library", P.GRAVEYARD: "Graveyard", P.EXILE: "Exile"}


class PlayTest:
    def __init__(self, tab, deck: dict, lines, rng=None):
        self.app = tab.app
        self.game = P.Game(lines, deck["format"] == "Commander", rng)
        self.pics: dict[tuple, ctk.CTkImage] = {}     # (url, tapped / big) -> picture
        self.images: dict[str, Image.Image] = {}
        self.wanted: set[str] = set()
        self.tiles: dict[int, ctk.CTkLabel] = {}       # card in the game -> its picture on screen
        self.widgets: list = []
        self.over: int | None = None                   # the card shown large
        self.win = T.window(self.app.root, f"Playtest: {deck['name']}", "1240x800")
        self.win.bind("<Control-z>", lambda e: self._undo())
        body = ctk.CTkFrame(self.win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)

        side = ctk.CTkFrame(body, fg_color="transparent", width=BIG[0])
        side.pack(side="right", fill="y", padx=(16, 0))
        side.pack_propagate(False)
        self.big = ctk.CTkLabel(side, text="Point at a card to read it.", width=BIG[0], height=BIG[1], fg_color=T.PANEL,
                                corner_radius=T.RADIUS, font=T.F(12), text_color=T.MUTED, wraplength=BIG[0] - 30)
        self.big.pack()
        self.pile_btns = {}
        for zone in PILES:
            b = self.pile_btns[zone] = T.button(side, "", lambda z=zone: PileWindow(self, z))
            b.pack(fill="x", pady=(8 if zone != P.LIBRARY else 14, 0))
        row = ctk.CTkFrame(side, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        row.grid_columnconfigure((0, 1), weight=1, uniform="side")
        T.button(row, "Shuffle", self._do(self.game.shuffle), width=60).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        T.button(row, "+ Token…", self._token, width=60).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ctk.CTkLabel(side, text="Click a card in your hand to play it, or on the table to tap it. Right-click for more.",
                     font=T.F(11), text_color=T.MUTED, wraplength=BIG[0] - 10, justify="left").pack(anchor="w", pady=10)

        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x")
        self.head = T.title(top, "")
        self.head.pack(side="left")
        T.button(top, "+", self._life(1), width=34).pack(side="right")
        self.life = ctk.CTkLabel(top, text="", font=T.F(18, "bold"), text_color=T.TEXT, width=46)
        self.life.pack(side="right")
        T.button(top, "−", self._life(-1), width=34).pack(side="right")
        T.section(top, "Life").pack(side="right", padx=8)
        self.sub = ctk.CTkLabel(body, text="", font=T.F(12), text_color=T.MUTED, anchor="w")
        self.sub.pack(fill="x", pady=(0, 6))

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(10, 0))
        self.turn_btn = T.button(row, "Next turn", self._do(self.game.next_turn), primary=True, width=110)
        self.turn_btn.pack(side="left")
        self.draw_btn = T.button(row, "Draw a card", self._do(self.game.draw), width=104)
        self.draw_btn.pack(side="left", padx=6)
        self.undo_btn = T.button(row, "Undo", self._undo, width=64)
        self.undo_btn.pack(side="left")
        T.button(row, "New game", self._do(self.game.new_hand), width=90).pack(side="right")
        self.mull_btn = T.button(row, "Mulligan", self._do(self.game.mulligan), width=84)
        self.mull_btn.pack(side="right", padx=6)

        self.hand_box = ctk.CTkScrollableFrame(body, fg_color=T.PANEL, height=CARD[1] + 14, orientation="horizontal",
                                               scrollbar_button_color=T.BORDER, corner_radius=T.RADIUS)
        self.hand_box.pack(side="bottom", fill="x", pady=(8, 0))
        self.table = ctk.CTkScrollableFrame(body, fg_color=T.PANEL, scrollbar_button_color=T.BORDER,
                                            corner_radius=T.RADIUS)
        self.table.pack(fill="both", expand=True)
        self._across = 9
        self.table.bind("<Configure>", self._resized, add="+")
        self.show()

    # ------------------------------------------------------------- actions
    def _do(self, fn, *args):
        def run(_event=None):
            fn(*args)
            self.show()
        return run

    def _life(self, delta: int):
        return self._do(lambda: self.game.change_life(delta))

    def _undo(self) -> None:
        if self.game.undo():
            self.show()

    def _token(self) -> None:
        res = T.form_dialog(self.win, "Token", [{"key": "name", "label": "What is it?", "placeholder": "e.g. Goblin 1/1"},
                                                {"key": "n", "label": "How many", "kind": "number", "default": 1}],
                            ok_text="Create")
        if res:
            self.game.add_token(res["name"], res["n"])
            self.show()

    def _clicked(self, zone: str, piece: P.Piece) -> None:
        g = self.game
        if g.to_bottom:
            if zone == P.HAND:
                g.bottom(g.hand.index(g.find(piece.id)[1]))
        elif zone == P.TABLE:
            g.tap(piece.id)
        else:
            g.play(piece.id)
        self.show()

    def menu(self, event, zone: str, piece: P.Piece, done=None) -> None:
        """Everything you can do with a card, wherever it is."""
        g, m = self.game, T.menu(self.win)

        def add(label, fn, *args):
            def run():
                fn(*args)
                self.show()
                if done:
                    done()
            m.add_command(label=label, command=run)
        if zone == P.TABLE:
            add("Untap" if piece.tapped else "Tap", g.tap, piece.id)
            add("Add a counter", g.count, piece.id, 1)
            if piece.counters:
                add("Remove a counter", g.count, piece.id, -1)
            m.add_separator()
        elif not g.to_bottom:
            add("Play", g.play, piece.id)
            add("Put on the table", g.move, piece.id, P.TABLE)
            m.add_separator()
        if piece.token:
            add("Remove", g.move, piece.id, P.EXILE)
        else:
            for to, label in ((P.HAND, "To your hand"), (P.GRAVEYARD, "To the graveyard"), (P.EXILE, "To exile")):
                if to != zone:
                    add(label, g.move, piece.id, to)
            add("On top of the library", g.move, piece.id, P.LIBRARY)
            add("On the bottom of the library", g.move, piece.id, P.LIBRARY, P.BOTTOM)
            if piece.commander and zone != P.COMMAND:
                add("To the command zone", g.move, piece.id, P.COMMAND)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    # ------------------------------------------------------------- drawing
    def _resized(self, _event=None) -> None:
        scale = ctk.ScalingTracker.get_window_scaling(self.win)
        across = max(3, int((self.table.winfo_width() / scale) // (CARD[0] + 6)))
        if across != self._across:
            self._across = across
            self.show()

    def show(self) -> None:
        if not self.win.winfo_exists():
            return
        g = self.game
        n = len(g.hand)
        ready, lands = g.lands
        self.head.configure(text=f"Turn {g.turn}" if g.turn else "Opening hand")
        left = g.to_bottom
        if left:
            self.sub.configure(text=f"Click {left} card{'' if left == 1 else 's'} to put on the bottom of the deck.",
                               text_color=T.BUSY)
        else:
            text = f"{n} card{'' if n == 1 else 's'} in hand · {ready} of {lands} lands untapped"
            if g.state.lands_played > 1:
                text += f" · {g.state.lands_played} lands played this turn"
            if not g.library:
                text += " · the library is empty"
            self.sub.configure(text=text, text_color=T.MUTED)
        self.life.configure(text=str(g.state.life), text_color=T.TEXT if g.state.life > 0 else T.ERROR)
        for zone, b in self.pile_btns.items():
            b.configure(text=f"{PILES[zone]} · {len(g.zones[zone])}")
        self.turn_btn.configure(state="disabled" if left else "normal", text="Next turn" if g.turn else "Start: turn 1")
        self.draw_btn.configure(state="disabled" if left or not g.library else "normal")
        self.mull_btn.configure(state="normal" if g.turn == 0 and g.mulligans < 6 else "disabled")
        self.undo_btn.configure(state="normal" if g.past else "disabled")

        for w in self.widgets:
            w.destroy()
        self.widgets, self.tiles = [], {}
        table = g.zones[P.TABLE]
        r = 0
        for heading, cards, zone in (
                ("Command zone", g.zones[P.COMMAND], P.COMMAND),
                ("", [p for p in table if not p.land], P.TABLE), ("Lands", [p for p in table if p.land], P.TABLE)):
            if not cards:
                continue
            if heading:
                lbl = T.section(self.table, heading)
                lbl.grid(row=r, column=0, columnspan=3, sticky="w", padx=4)
                self.widgets.append(lbl)
                r += 1
            for i, p in enumerate(cards):
                self._tile(self.table, zone, p).grid(row=r + i // self._across, column=i % self._across,
                                                     padx=3, pady=(0, 6))
            r += (len(cards) - 1) // self._across + 1
        for p in g.hand:
            self._tile(self.hand_box, P.HAND, p).pack(side="left", padx=3)
        self._fetch({p.row.get("image_url") for z in (P.TABLE, P.COMMAND, P.HAND) for p in g.zones[z]})

    def _tile(self, master, zone: str, p: P.Piece) -> ctk.CTkFrame:
        box = ctk.CTkFrame(master, width=CARD[0], height=CARD[1], fg_color="transparent", corner_radius=0)
        box.pack_propagate(False)
        lbl = ctk.CTkLabel(box, text="", width=CARD[0], height=CARD[1], corner_radius=6, font=T.F(11), text_color=T.TEXT,
                           wraplength=CARD[0] - 14, cursor="hand2")
        lbl.pack(fill="both", expand=True)
        self._paint(lbl, p)
        parts = [lbl]
        note = f"+{p.counters}" if p.counters else ""
        if zone == P.COMMAND and self.game.tax(p):
            note = f"tax {self.game.tax(p)}"
        if note:
            chip = ctk.CTkLabel(box, text=note, font=T.F(12, "bold"), fg_color=T.ACCENT, text_color=T.ACCENT_TEXT,
                                corner_radius=0, width=30 if p.counters else 48, height=20)
            chip.place(relx=0.5, rely=0.96, anchor="s")
            parts.append(chip)
        for w in parts:
            w.bind("<Button-1>", lambda e: self._clicked(zone, p))
            for seq in ("<Button-3>", "<Control-Button-1>"):
                w.bind(seq, lambda e: self.menu(e, zone, p))
            w.bind("<Enter>", lambda e: self.look(p))
        self.tiles[p.id] = lbl
        self.widgets.append(box)
        return box

    def _paint(self, lbl, p: P.Piece) -> None:
        pic = self._picture(p.row.get("image_url") or "", "tapped" if p.tapped else "")
        name = front(p.name) + ("\n(tapped)" if p.tapped and pic is None else "")
        lbl.configure(image=pic, text="" if pic else name, fg_color="transparent" if pic else T.SURFACE,
                      corner_radius=0 if pic else 6)        # (round corners would push the picture aside)

    def _picture(self, url: str, how: str) -> ctk.CTkImage | None:
        img = self.images.get(url)
        if img is None:
            return None
        if (url, how) not in self.pics:
            if how == "big":
                pic = ctk.CTkImage(T.rounded(img, 18, T.BG), size=BIG)
            else:
                small = T.rounded(img.resize((CARD[0] * 2, CARD[1] * 2), Image.LANCZOS), 9, T.PANEL)
                size = CARD
                if how == "tapped":                      # turned on its side, in the same room
                    small = small.rotate(-90, expand=True)
                    size = (CARD[0], round(CARD[0] * CARD[0] / CARD[1]))
                pic = ctk.CTkImage(small, size=size)
            self.pics[(url, how)] = pic
        return self.pics[(url, how)]

    def look(self, p: P.Piece) -> None:
        """Show a card large."""
        self.over = p.id
        pic = self._picture(p.row.get("image_url") or "", "big")
        self.big.configure(image=pic, text="" if pic else front(p.name), text_color=T.TEXT,
                           fg_color="transparent" if pic else T.PANEL, corner_radius=0 if pic else T.RADIUS)

    def _fetch(self, urls: set) -> None:
        urls = urls - {None, ""} - set(self.images) - self.wanted
        if not urls:
            return
        self.wanted |= urls

        def work():
            for url in urls:
                try:
                    path = self.app.scryfall.image_path_for_url(url)
                    img = Image.open(path).convert("RGB") if path else None
                    if img:
                        img = img.resize((BIG[0] * 2, BIG[1] * 2), Image.LANCZOS)
                except Exception:
                    img = None                          # (its name is shown instead)
                T.from_thread(lambda url=url, img=img: self._got(url, img))
        threading.Thread(target=work, daemon=True).start()

    def _got(self, url: str, img) -> None:
        self.wanted.discard(url)
        if img is None or not self.win.winfo_exists():
            return
        self.images[url] = img
        for i, lbl in self.tiles.items():
            at = self.game.find(i)
            if at and at[1].row.get("image_url") == url:
                self._paint(lbl, at[1])


class PileWindow:
    """The library, graveyard or exile as a list: look for a card and take it out."""

    def __init__(self, play: PlayTest, zone: str):
        self.play, self.zone = play, zone
        self.win = T.window(play.win, PILES[zone], "420x560")
        body = ctk.CTkFrame(self.win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=18)
        T.title(body, PILES[zone]).pack(anchor="w")
        ctk.CTkLabel(body, text=("By name, so you don't see what's next. Shuffle afterwards, as at the table."
                                 if zone == P.LIBRARY else "The latest card is at the top.") + " Right-click for more.",
                     font=T.F(12), text_color=T.MUTED, wraplength=370, justify="left").pack(anchor="w", pady=(2, 8))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(10, 0))
        T.button(row, "To your hand", lambda: self._move(P.HAND), primary=True, width=110).pack(side="left")
        T.button(row, "On the table", lambda: self._move(P.TABLE), width=104).pack(side="left", padx=6)
        self.table = T.Table(body, [("name", "Card", 200, "w", True), ("type", "Type", 130, "w", True)])
        self.table.pack(fill="both", expand=True)
        self.table.on_select(self._look)
        self.table.tree.bind("<Button-3>", self._menu)
        self.fill()

    def fill(self) -> None:
        if not self.win.winfo_exists():
            return
        self.table.clear()
        cards = self.play.game.zones[self.zone]
        cards = sorted(cards, key=lambda p: p.name) if self.zone == P.LIBRARY else reversed(cards)
        for p in cards:
            self.table.add(p.id, (front(p.name), p.row.get("type_line") or ""))

    def _piece(self) -> P.Piece | None:
        iid = self.table.selected()
        at = self.play.game.find(int(iid)) if iid else None
        return at[1] if at and at[0] == self.zone else None

    def _look(self) -> None:
        p = self._piece()
        if p:
            self.play._fetch({p.row.get("image_url")})
            self.play.look(p)

    def _move(self, to: str) -> None:
        p = self._piece()
        if p:
            self.play.game.move(p.id, to)
            self.play.show()
        self.fill()

    def _menu(self, event) -> None:
        iid = self.table.tree.identify_row(event.y)
        if iid:
            self.table.select(iid)
            p = self._piece()
            if p:
                self.play.menu(event, self.zone, p, self.fill)
