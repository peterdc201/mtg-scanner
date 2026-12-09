"""A small price-history chart: the collection's value over time, or one card's price.

Drawn on a plain tk Canvas: one 2px line in the accent colour over a soft fill, a few faint
gridlines, the newest value with its change above, and a crosshair + readout on hover.
"""
from __future__ import annotations

import math
import tkinter as tk
from datetime import date, timedelta

import customtkinter as ctk

from . import theme as T

RANGES = {"1M": 31, "3M": 92, "1Y": 366, "All": None}


def _since(label: str) -> str:
    days = RANGES.get(label)
    return "" if days is None else (date.today() - timedelta(days=days)).isoformat()


def _short(day: str) -> str:
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{d.day} {d.strftime('%b')}" + ("" if d.year == date.today().year else f" {d.year}")


def nice_ticks(lo: float, hi: float, count: int = 3) -> list[float]:
    """Round gridline values covering lo..hi."""
    if hi <= lo:
        hi = lo + (abs(lo) * 0.1 or 1.0)
    raw = (hi - lo) / count
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw * 0.999)
    start = (lo // step) * step
    ticks, v = [], start
    while v <= hi + step * 0.001:
        ticks.append(round(v, 10))
        v += step
    if ticks[-1] < hi:
        ticks.append(round(v, 10))
    return ticks


class PriceChart(ctk.CTkFrame):
    """get_points(since) -> (title, [(day, value)]) in the market's currency; money(v) formats."""

    def __init__(self, master, get_points, money, height: int = 120):
        super().__init__(master, fg_color="transparent")
        self.get_points, self.money = get_points, money
        self.range = tk.StringVar(value="3M")
        self.points: list[tuple[str, float]] = []
        self._xy: list[tuple[float, float]] = []

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        self.title = ctk.CTkLabel(top, text="VALUE HISTORY", font=T.F(11, "bold"), text_color=T.MUTED, anchor="w")
        self.title.pack(side="left", fill="x", expand=True)
        self.on_close = None
        self.close_btn = ctk.CTkButton(top, text="✕", width=22, height=22, corner_radius=6, fg_color="transparent",
                                       hover_color=T.BORDER, text_color=T.MUTED, font=T.F(11),
                                       command=lambda: self.on_close and self.on_close())
        self.ranges = T.segmented(top, list(RANGES), self.range, command=lambda _: self.refresh(), height=22)
        self.ranges.pack(side="right")

        nums = ctk.CTkFrame(self, fg_color="transparent")
        nums.pack(fill="x", pady=(4, 0))
        self.value = ctk.CTkLabel(nums, text="", font=T.F(18, "bold"), text_color=T.TEXT, anchor="w")
        self.value.pack(side="left")
        self.delta = ctk.CTkLabel(nums, text="", font=T.F(12, "bold"), text_color=T.MUTED, anchor="w")
        self.delta.pack(side="left", padx=(8, 0), pady=(3, 0))

        self.canvas = tk.Canvas(self, height=height, bg=T.PANEL, highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", pady=(6, 0))
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("hover"))

    def closable(self, on: bool) -> None:
        """Show the ✕ that goes back from one card's price to the collection's value."""
        if on and not self.close_btn.winfo_manager():
            self.close_btn.pack(side="right", padx=(4, 0), before=self.ranges)
        elif not on:
            self.close_btn.pack_forget()

    # ------------------------------------------------------------ data
    def refresh(self) -> None:
        try:
            title, pts = self.get_points(_since(self.range.get()))
        except Exception:      # nosec B110 - a chart must never break the tab
            title, pts = "VALUE HISTORY", []
        self.full_title = title
        self.title.configure(text=(title if len(title) <= 17 else title[:16].rstrip() + "…").upper())
        self.points = pts
        if pts:
            self.value.configure(text=self.money(pts[-1][1]))
        else:
            self.value.configure(text="—")
        if len(pts) >= 2 and pts[0][1]:
            change = pts[-1][1] - pts[0][1]
            pct = 100 * change / pts[0][1]
            if abs(change) < 0.005:
                self.delta.configure(text="no change", text_color=T.MUTED)
            else:
                up = change > 0
                self.delta.configure(text=f"{'▲' if up else '▼'} {self.money(abs(change))}  ({pct:+.1f}%)",
                                     text_color=T.OK if up else T.ERROR)
        else:
            self.delta.configure(text="", text_color=T.MUTED)
        self.draw()

    # ------------------------------------------------------------ drawing
    def draw(self) -> None:
        c = self.canvas
        c.delete("all")
        c.configure(bg=self._bg())
        w, h = c.winfo_width(), c.winfo_height()
        if w < 40 or h < 40:
            return
        pts = self.points
        if len(pts) < 2:
            msg = ("Prices are saved once a day, so the\nline starts as the days go by."
                   if pts else "No prices yet.")
            c.create_text(w / 2, h / 2, text=msg, fill=T.MUTED, font=T.F(11), justify="center")
            self._xy = []
            return
        vals = [v for _, v in pts]
        ticks = nice_ticks(min(vals), max(vals))
        lo, hi = ticks[0], ticks[-1]
        label_w = max(len(self.money(t)) for t in ticks) * 6.5 + 6
        left, right, top, bottom = 2, w - label_w, 6, h - 16
        span = (hi - lo) or 1

        def y_of(v):
            return bottom - (v - lo) / span * (bottom - top)

        for t in ticks:      # recessive gridlines, labels on the right
            y = y_of(t)
            c.create_line(left, y, right, y, fill=T.BORDER, width=1)
            c.create_text(w - 2, y, text=self.money(t), fill=T.MUTED, font=T.F(10), anchor="e")
        n = len(pts)
        # x by date, so gaps in days stay honest
        d0 = date.fromisoformat(pts[0][0]).toordinal()
        dn = date.fromisoformat(pts[-1][0]).toordinal()
        dspan = max(dn - d0, 1)
        self._xy = [(left + (date.fromisoformat(d).toordinal() - d0) / dspan * (right - left - 6), y_of(v))
                    for d, v in pts]
        area = [left, bottom] + [p for xy in self._xy for p in xy] + [self._xy[-1][0], bottom]
        c.create_polygon(area, fill=T.ACCENT_SOFT, outline="")
        if n >= 2:
            c.create_line([p for xy in self._xy for p in xy], fill=self._line(), width=2,
                          capstyle="round", joinstyle="round")
        x, y = self._xy[-1]
        c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=self._line(), outline=self._bg(), width=2)
        c.create_text(left, h - 1, text=_short(pts[0][0]), fill=T.MUTED, font=T.F(10), anchor="sw")
        c.create_text(right, h - 1, text=_short(pts[-1][0]), fill=T.MUTED, font=T.F(10), anchor="se")

    def _bg(self) -> str:
        return T.PANEL

    @staticmethod
    def _line() -> str:
        # the White theme's accent is near the text colour; a grey-white keeps the line calmer
        return "#c9cdd6" if T.ACCENT_NAME == "White" else T.ACCENT

    def _hover(self, event) -> None:
        c = self.canvas
        c.delete("hover")
        if not self._xy:
            return
        i = min(range(len(self._xy)), key=lambda k: abs(self._xy[k][0] - event.x))
        x, y = self._xy[i]
        h, w = c.winfo_height(), c.winfo_width()
        c.create_line(x, 4, x, h - 16, fill=T.MUTED, width=1, tags="hover")
        c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=self._line(), outline=self._bg(), width=2, tags="hover")
        day, value = self.points[i]
        text = f"{_short(day)}   {self.money(value)}"
        tid = c.create_text(0, 0, text=text, fill=T.TEXT, font=T.F(11, "bold"), anchor="nw", tags="hover")
        x0, y0, x1, y1 = c.bbox(tid)
        tw, th = x1 - x0 + 12, y1 - y0 + 6
        tx = x + 10 if x + 10 + tw < w else x - 10 - tw
        ty = 2
        c.create_rectangle(tx, ty, tx + tw, ty + th, fill=T.SURFACE, outline=T.BORDER, tags="hover")
        c.coords(tid, tx + 6, ty + 3)
        c.tag_raise(tid)
