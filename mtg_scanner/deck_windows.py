"""Windows of the Decks tab: the deck check (format and Commander bracket) and the mana curve."""
from __future__ import annotations

import threading
import tkinter as tk
import webbrowser

import customtkinter as ctk

from . import deck_rules as R
from . import theme as T


def _wrapped(master, text, color=T.TEXT, size=13, width=520, **pack) -> ctk.CTkLabel:
    lbl = ctk.CTkLabel(master, text=text, font=T.F(size), text_color=color, anchor="w", justify="left",
                       wraplength=width)
    lbl.pack(fill="x", **pack)
    return lbl


class DeckCheck:
    """Is the deck allowed in its format, and (Commander) which bracket is it?"""

    def __init__(self, tab, deck: dict, lines):
        self.app, self.deck, self.lines = tab.app, deck, lines
        self.facts: dict = {}
        self.win = T.window(self.app.root, f"Check {deck['name']}", "620x700")
        self.body = ctk.CTkScrollableFrame(self.win, fg_color="transparent", scrollbar_button_color=T.BORDER)
        self.body.pack(fill="both", expand=True, padx=(22, 8), pady=20)
        T.title(self.body, deck["name"]).pack(anchor="w")
        self.note = _wrapped(self.body, "Looking up the cards on Scryfall…", T.BUSY, pady=(6, 0))
        self._run(lambda: R.facts_for(self.app.collection, self.app.scryfall, [l.name for l in lines]), self._facts)

    def _run(self, work, done) -> None:
        def job():
            try:
                out = work()
            except R.CheckFailed as e:
                T.from_thread(lambda msg=str(e): self._failed(msg))
            except Exception as e:
                T.from_thread(lambda msg=f"That didn't work ({type(e).__name__}). Try again.": self._failed(msg))
            else:
                T.from_thread(lambda: self.win.winfo_exists() and done(out))
        threading.Thread(target=job, daemon=True).start()

    def _failed(self, msg: str) -> None:
        if self.win.winfo_exists():
            self.note.configure(text=msg, text_color=T.ERROR)
            if self.facts:
                self.combo_btn.configure(state="normal", text="Check combos")

    def _facts(self, facts: dict) -> None:
        self.facts = facts
        fmt = self.deck["format"]
        self.note.pack_forget()
        problems = R.check_format(fmt, self.lines, facts)
        wrong = [p for p in problems if p.serious]
        T.section(self.body, "Format").pack(anchor="w", pady=(16, 2))
        ok = f"✓  Ready for {fmt}" if fmt != "Casual" else "✓  Nothing to fix"
        T.title(self.body, ok if not wrong else f"✗  Not ready for {fmt}", 20).pack(anchor="w")
        for p in problems:
            self._point(self.body, "✗" if p.serious else "•", T.ERROR if p.serious else T.MUTED, p.text, p.cards)
        if fmt == "Commander":
            self.bracket_box = ctk.CTkFrame(self.body, fg_color="transparent")
            self.bracket_box.pack(fill="x", pady=(24, 0))
            self._show_bracket(R.bracket_by_cards(self.lines, facts))

    @staticmethod
    def _point(master, mark, color, text, cards) -> None:
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(row, text=mark, font=T.F(13, "bold"), text_color=color, width=20).pack(side="left", anchor="n")
        col = ctk.CTkFrame(row, fg_color="transparent")
        col.pack(side="left", fill="x", expand=True)
        _wrapped(col, text, width=500)
        if cards:
            _wrapped(col, ", ".join(cards), T.MUTED, 12, 500)

    def _show_bracket(self, b: R.Bracket) -> None:
        self.bracket = b
        box = self.bracket_box
        for w in box.winfo_children():
            w.destroy()
        T.section(box, "Commander bracket").pack(anchor="w")
        T.title(box, f"{b.number}  {R.BRACKETS[b.number]}" + ("" if b.number > 1 else " or 2  Battlecruiser"),
                24).pack(anchor="w")
        if b.combos is None and b.number < 5:
            _wrapped(box, "Counted from the cards alone. Combos can put it higher.", T.BUSY, 12)
        elif b.number == 1:
            _wrapped(box, "The rules are the same for these two; the difference is how seriously the deck is built.",
                     T.MUTED, 12)
        for r in sorted(b.reasons, key=lambda r: -r.at_least):
            level = r.maybe if r.at_least == 1 and r.maybe else r.at_least
            strict = r.at_least > 1
            self._point(box, str(level), T.TEXT if strict else T.BUSY, r.text, r.cards)
        if not b.reasons:
            self._point(box, "✓", T.OK, "No Game Changers, no mass land denial, no more than one extra-turn card.", [])
        if b.combos is None:
            self.combo_btn = T.button(box, "Check combos", self._combos, primary=True, width=140)
            self.combo_btn.pack(anchor="w", pady=(16, 4))
            self.note = _wrapped(box, "Sends the deck's card names to Commander Spellbook, a free combo "
                                      "database. Nothing else is sent.", T.MUTED, 12)
        else:
            self._show_combos(box, b.combos)
        _wrapped(box, f"Rules of {R.RULES_DATE}. A bracket also says what kind of game you want: tell your table "
                      "what the deck does.", T.MUTED, 12, pady=(18, 0))

    def _combos(self) -> None:
        self.combo_btn.configure(state="disabled", text="Checking…")
        by_cards = R.bracket_by_cards(self.lines, self.facts)
        self._run(lambda: R.with_combos(by_cards, *R.spellbook_combos(self.lines)), self._show_bracket)

    def _show_combos(self, box, combos) -> None:
        T.section(box, f"Combos in this deck: {len(combos) or 'none'}").pack(anchor="w", pady=(18, 0))
        for c in combos[:30]:
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", pady=(8, 0))
            T.small_button(row, "Open", lambda c=c: webbrowser.open(c.url)).pack(side="right", anchor="n")
            col = ctk.CTkFrame(row, fg_color="transparent")
            col.pack(side="left", fill="x", expand=True)
            _wrapped(col, " + ".join(c.cards + c.needs), width=440)
            _wrapped(col, ", ".join(c.gives), T.MUTED, 12, 440)
        if len(combos) > 30:
            _wrapped(box, f"… and {len(combos) - 30} more.", T.MUTED, 12, pady=(8, 0))
        link = _wrapped(box, "Combos from Commander Spellbook (commanderspellbook.com)", T.MUTED, 12, pady=(12, 0))
        link.configure(cursor="hand2")
        link.bind("<Button-1>", lambda e: webbrowser.open(R.SPELLBOOK_SITE))


class CurveChart(tk.Canvas):
    """How many cards cost 0, 1, 2 ... 7 or more. One colour: it's one count per cost."""
    LABELS = ["0", "1", "2", "3", "4", "5", "6", "7+"]

    def __init__(self, master, counts: list[int], by_cost: list[list[str]]):
        super().__init__(master, height=230, bg=T.BG, highlightthickness=0)
        self.counts, self.by_cost = counts, by_cost
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda e: self.delete("tip"))

    def draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        self.step = w / len(self.counts)
        base, most = h - 26, max(self.counts) or 1
        bar = min(44, self.step * 0.6)
        self.create_line(0, base, w, base, fill=T.BORDER)
        for i, n in enumerate(self.counts):
            x = self.step * (i + 0.5)
            top = base - (base - 26) * n / most
            if n:
                r = min(4, (base - top) / 2)              # (round at the top, flat on the line)
                self.create_polygon(x - bar / 2, base, x - bar / 2, top + r, x - bar / 2, top, x - bar / 2 + r, top,
                                    x + bar / 2 - r, top, x + bar / 2, top, x + bar / 2, top + r, x + bar / 2, base,
                                    x + bar / 2, base, x - bar / 2, base, smooth=False, fill=T.ACCENT, outline="")
                self.create_text(x, top - 10, text=str(n), fill=T.TEXT, font=T.F(12, "bold"))
            self.create_text(x, base + 14, text=self.LABELS[i], fill=T.MUTED, font=T.F(12))

    def _hover(self, event) -> None:
        self.delete("tip")
        i = int(event.x // self.step)
        if not 0 <= i < len(self.counts) or not self.by_cost[i]:
            return
        names = self.by_cost[i]
        text = "\n".join(names[:10]) + (f"\n… and {len(names) - 10} more" if len(names) > 10 else "")
        t = self.create_text(0, 0, text=text, fill=T.TEXT, font=T.F(11), anchor="nw", tags="tip")
        x0, y0, x1, y1 = self.bbox(t)
        x = min(max(4, event.x + 12), self.winfo_width() - (x1 - x0) - 12)
        y = min(max(4, event.y - 10), max(4, self.winfo_height() - (y1 - y0) - 12))
        self.create_rectangle(x - 6, y - 4, x + x1 - x0 + 6, y + y1 - y0 + 4, fill=T.SURFACE, outline=T.BORDER, tags="tip")
        self.coords(t, x, y)
        self.tag_raise(t)


def curve_window(tab, deck: dict, lines) -> ctk.CTkToplevel:
    c = R.mana_curve(lines)
    win = T.window(tab.app.root, f"Mana curve of {deck['name']}", "600x500")
    body = ctk.CTkFrame(win, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=22, pady=20)
    T.title(body, "Mana curve").pack(anchor="w")
    _wrapped(body, "Cards by what they cost, lands left out. Point at a bar to see its cards.", T.MUTED, 12, pady=(2, 10))
    by_cost: list[list[str]] = [[] for _ in range(8)]
    for l in lines:
        if l.board != "side" and not R.is_land(l):
            by_cost[min(7, int(float(l.row.get("cmc") or 0)))].append(
                R.front(l.name) + (f" ×{l.quantity}" if l.quantity > 1 else ""))
    win.chart = CurveChart(body, c.counts, by_cost)
    win.chart.pack(fill="both", expand=True)
    deck_size = sum(l.quantity for l in lines if l.board == "main")
    lands = sum(l.quantity for l in lines if l.board == "main" and R.is_land(l))
    stats = ctk.CTkFrame(body, fg_color="transparent")
    stats.pack(fill="x", pady=(16, 0))
    tiles = T.stat_row(stats, [("avg", "Average cost", T.TEXT), ("lands", "Lands", T.TEXT),
                               ("good", "2 to 4 lands in hand", T.TEXT)])
    tiles["avg"].set(f"{c.average:.2f}")
    tiles["lands"].set(f"{c.lands} of {c.cards}")
    tiles["good"].set(f"{100 * R.chance_of_lands(deck_size, lands, 2, 4):.0f}%" if deck_size >= 7 else "–")
    if any(c.pips.values()):
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", pady=(14, 0))
        T.section(row, "Coloured mana in the costs").pack(side="left", padx=(0, 10))
        for sym, n in c.pips.items():
            if n:
                bg, fg = T.MANA[sym]
                ctk.CTkLabel(row, text=sym, width=20, height=20, corner_radius=10, fg_color=bg, text_color=fg,
                             font=T.F(10, "bold")).pack(side="left", padx=(0, 5))
                ctk.CTkLabel(row, text=str(n), font=T.F(13, "bold"), text_color=T.TEXT).pack(side="left", padx=(0, 14))
    return win
