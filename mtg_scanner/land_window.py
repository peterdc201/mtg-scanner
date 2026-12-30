"""The land helper's window (Decks tab)."""
from __future__ import annotations

import threading
from tkinter import messagebox

import customtkinter as ctk

from . import deck_rules as R
from . import lands as L
from . import theme as T
from .deck_windows import _wrapped


class LandHelper:
    def __init__(self, tab, deck: dict, lines):
        self.tab, self.app, self.deck, self.lines = tab, tab.app, deck, lines
        self.base: L.ManaBase | None = None
        self.win = T.window(self.app.root, f"Lands of {deck['name']}", "720x720")
        self.body = ctk.CTkScrollableFrame(self.win, fg_color="transparent", scrollbar_button_color=T.BORDER)
        self.body.pack(fill="both", expand=True, padx=(22, 8), pady=20)
        self.note = _wrapped(self.body, "", T.BUSY)
        self._look_up()

    def _say(self, text: str, color=T.MUTED) -> None:
        if self.win.winfo_exists():
            self.note.configure(text=text, text_color=color)

    def _look_up(self) -> None:
        self._say("Looking up the cards on Scryfall…", T.BUSY)
        app, deck, lines = self.app, self.deck, self.lines

        def work():
            rows = [r for r in app.decks.collection_names("Land", deck["id"], limit=2000)
                    if "Land" in R.front(r["type_line"] or "") and "Basic" not in r["type_line"]]
            try:
                facts = R.facts_for(app.collection, app.scryfall, [l.name for l in lines])
                try:
                    facts.update(R.facts_for(app.collection, app.scryfall, [r["name"] for r in rows]))
                except R.CheckFailed:
                    rows = []                      # (no suggestions then; the rest still works)
            except R.CheckFailed as e:
                T.from_thread(lambda msg=str(e): self._say(msg, T.ERROR))
            except Exception as e:
                T.from_thread(lambda msg=f"That didn't work ({type(e).__name__}). Try again.": self._say(msg, T.ERROR))
            else:
                T.from_thread(lambda: self.win.winfo_exists() and self._show(facts, rows))
        threading.Thread(target=work, daemon=True).start()

    def _show(self, facts: dict, rows: list[dict]) -> None:
        for w in self.body.winfo_children():
            w.destroy()
        fmt = self.deck["format"]
        commander = fmt == "Commander"
        b = self.base = L.analyse(self.lines, facts, commander)
        self.note = _wrapped(self.body, "", T.MUTED)
        head = "No coloured spells yet" if not b.colours else "The colours work out" if not b.short else \
            "Short of " + ", ".join(L.COLOURS[c.code] for c in b.short)
        T.title(self.body, head, 20).pack(anchor="w")
        text = f"{b.lands} lands in {b.deck} cards. You'll have a fourth land on turn four in {100 * b.on_time:.0f}% of games."
        if commander:
            text += " Most Commander decks play 36 to 38 lands."
        _wrapped(self.body, text, T.MUTED, 13, 640, pady=(4, 0))
        if commander and b.deck < 90 or not commander and b.deck < 50:
            _wrapped(self.body, "The deck isn't finished: these figures are for the cards in it now.", T.BUSY, 12, 640)
        for c in b.colours:
            self._colour(c)
        if b.basics != b.better:
            self._basics(b)
        if b.unknown:
            _wrapped(self.body, "Not found on Scryfall, so not counted: " + ", ".join(b.unknown[:8]) + ".", T.BUSY, 12,
                     640, pady=(14, 0))
        identity = None
        if commander:
            leaders = [facts.get(l.name.lower()) for l in self.lines if l.board == "commander"]
            identity = set("".join(f["identity"] for f in leaders if f)) if any(leaders) else None
        self._ideas(L.owned_lands(rows, self.lines, facts, b, identity, fmt))
        _wrapped(self.body, "How often = the chance of having the colours a spell needs on the turn you could first cast "
                 "it, once you have enough lands for it. Mana rocks and creatures that cost 2 or less count for half a "
                 "land. Mulligans aren't counted, so real games go a little better.", T.MUTED, 12, 640, pady=(22, 0))

    def _colour(self, c: L.Colour) -> None:
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", pady=(18, 0))
        bg, fg = T.MANA[c.code]
        ctk.CTkLabel(row, text=c.code, width=26, height=26, corner_radius=13, fg_color=bg, text_color=fg,
                     font=T.F(12, "bold")).pack(side="left", anchor="n", padx=(0, 12))
        col = ctk.CTkFrame(row, fg_color="transparent")
        col.pack(side="left", fill="x", expand=True)
        verdict = f"{c.short} more would do" if c.short else "enough"
        head = ctk.CTkFrame(col, fg_color="transparent")
        head.pack(fill="x")
        others = f" and {c.others} other card{'' if c.others == 1 else 's'}" if c.others else ""
        T.title(head, f"{c.lands} land{'' if c.lands == 1 else 's'}{others}: {verdict}", 14).pack(side="left")
        ctk.CTkLabel(head, text=f"on time {100 * c.average():.0f}%", font=T.F(13, "bold"),
                     text_color=T.BUSY if c.short else T.OK).pack(side="right", padx=8)
        hard = c.hardest()
        if hard:
            _wrapped(col, "Hardest: " + ", ".join(f"{name} {100 * p:.0f}%" for name, p in hard), T.MUTED, 12, 580)

    def _basics(self, b: L.ManaBase) -> None:
        T.section(self.body, "Your basic lands, shared out better").pack(anchor="w", pady=(24, 4))
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x")
        text = ", ".join(f"{n} {L.BASICS[c]}" + (f" (now {b.basics[c]})" if n != b.basics[c] else "")
                         for c, n in b.better.items() if n or b.basics[c])
        T.button(row, "Use these", self._use_basics, primary=True, width=90).pack(side="right", padx=8)
        lbl = _wrapped(row, text, width=520)
        lbl.pack(side="left")

    def _use_basics(self) -> None:
        b = self.base
        if not messagebox.askyesno("Basic lands", "Change this deck's basic lands to " + ", ".join(
                f"{n} {L.BASICS[c]}" for c, n in b.better.items() if n) + "?", parent=self.win):
            return
        self._say("Changing the lands…", T.BUSY)
        deck_id, lines, app = self.deck["id"], self.lines, self.app
        now = {}                                            # colour -> the deck's lines of that basic
        for l in lines:
            kind = l.row.get("type_line") or ""
            if l.board == "main" and L.is_plain_basic(kind):
                now.setdefault(next(iter(L.basic_types(kind))), []).append(l)
        snow = any("Snow" in (l.row.get("type_line") or "") for ls in now.values() for l in ls)

        def work():
            try:
                new = {c: app.scryfall.named(("Snow-Covered " if snow else "") + L.BASICS[c])
                       for c, n in b.better.items() if n and c not in now}
                if not all(new.values()):
                    raise ValueError("not found")
            except Exception:
                T.from_thread(lambda: self._say("Couldn't reach Scryfall. Nothing was changed.", T.ERROR))
                return
            T.from_thread(lambda: done(new))

        def done(new):
            for c, want in b.better.items():
                change = want - b.basics[c]
                if c in new:
                    app.decks.add_card(deck_id, new[c], want)
                for l in now.get(c, []):
                    d = max(change, -l.quantity)
                    if d:
                        app.decks.change_quantity(l.id, d)
                        change -= d
            self._changed()
        threading.Thread(target=work, daemon=True).start()

    def _changed(self) -> None:
        """The deck changed here: show it, and work it out again."""
        self.app.data_changed()
        self.lines = self.app.decks.lines(self.deck["id"])
        if self.win.winfo_exists():
            self._look_up()

    def _ideas(self, ideas: list[L.Idea]) -> None:
        if not ideas:
            return
        T.section(self.body, "Lands you own that would fit").pack(anchor="w", pady=(24, 4))
        for idea in ideas[:12]:
            row = ctk.CTkFrame(self.body, fg_color="transparent")
            row.pack(fill="x", pady=3)
            T.small_button(row, "Add", lambda i=idea: self._add(i)).pack(side="right", padx=8)
            for c in reversed(idea.colours):
                bg, fg = T.MANA[c]
                ctk.CTkLabel(row, text=c, width=20, height=20, corner_radius=10, fg_color=bg, text_color=fg,
                             font=T.F(10, "bold")).pack(side="right", padx=(0, 5))
            ctk.CTkLabel(row, text=R.front(idea.name), font=T.F(13), text_color=T.TEXT, anchor="w").pack(side="left")
        if len(ideas) > 12:
            _wrapped(self.body, f"… and {len(ideas) - 12} more.", T.MUTED, 12)

    def _add(self, idea: L.Idea) -> None:
        self.app.decks.add_from_collection(self.deck["id"], idea.name)
        self._changed()
