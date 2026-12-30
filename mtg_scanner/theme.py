"""Colours, fonts and small helpers shared by every tab."""
from __future__ import annotations

import queue
import sys
import tkinter as tk
import tkinter.font
from tkinter import ttk

import customtkinter as ctk
from PIL import Image, ImageDraw

# Plain, neutral greys (no blue cast): the cards' own colours are the colour on screen
BG = "#111214"
PANEL = "#18191c"
SURFACE = "#222327"
STRIPE = "#1c1d20"
BORDER = "#2c2d32"
TEXT = "#e6e6e3"
MUTED = "#8d8e93"
SELECTED = "#34363b"        # the chosen part of a switcher, the chosen row of a table
SELECTED_HOVER = "#3d3f45"
RADIUS = 6
# The colour of buttons, switches, selections and progress bars. Users pick one in Settings.
#   accent / hover: filled buttons etc.   text: writing on them   soft / tint: tag chips
#   seg / seg_hover: the selected part of a segmented control (light text sits on it)
#   deep: a darker shade light text stays readable on
ACCENTS = {
    "Purple": dict(accent="#7c5cff", hover="#6747f0", text="#ffffff", soft="#2a2350", tint="#c9bcff",
                   seg=SELECTED, seg_hover=SELECTED_HOVER, deep="#5b44c9"),
    "Blue": dict(accent="#3b82f6", hover="#2563eb", text="#ffffff", soft="#1a2a47", tint="#b4d0ff",
                 seg=SELECTED, seg_hover=SELECTED_HOVER, deep="#2c5fb8"),
    "Green": dict(accent="#22a55a", hover="#1b8a4a", text="#ffffff", soft="#173325", tint="#a6e9c0",
                  seg=SELECTED, seg_hover=SELECTED_HOVER, deep="#1d7a45"),
    "Red": dict(accent="#e5484d", hover="#c93a3f", text="#ffffff", soft="#3a1c21", tint="#ffc0c3",
                seg=SELECTED, seg_hover=SELECTED_HOVER, deep="#a8363a"),
    "White": dict(accent="#eceef3", hover="#c9cdd6", text="#14161b", soft="#2c3038", tint="#f6f7fa",
                  seg=SELECTED, seg_hover=SELECTED_HOVER, deep="#4b5263"),
}
DEFAULT_ACCENT = "White"
ACCENT_NAME = DEFAULT_ACCENT
ACCENT = ACCENTS[DEFAULT_ACCENT]["accent"]
ACCENT_HOVER = ACCENTS[DEFAULT_ACCENT]["hover"]
ACCENT_TEXT = ACCENTS[DEFAULT_ACCENT]["text"]
ACCENT_SOFT = ACCENTS[DEFAULT_ACCENT]["soft"]
ACCENT_TINT = ACCENTS[DEFAULT_ACCENT]["tint"]
ACCENT_SEG = ACCENTS[DEFAULT_ACCENT]["seg"]
ACCENT_SEG_HOVER = ACCENTS[DEFAULT_ACCENT]["seg_hover"]
ACCENT_DEEP = ACCENTS[DEFAULT_ACCENT]["deep"]
OK = "#2fd17c"
BUSY = "#f5a524"
ERROR = "#ff5c6c"

RARITY = {"common": "#9aa3b5", "uncommon": "#a9c6d9", "rare": "#e0b84f",
          "mythic": "#ff7a45", "special": "#c86bff", "bonus": "#c86bff"}
MANA = {"W": ("#f8f3d6", "#111"), "U": ("#3d8fe0", "#fff"), "B": ("#2b2530", "#ddd"),
        "R": ("#e2503b", "#fff"), "G": ("#2f9e5b", "#fff"), "C": ("#b9b4ad", "#111")}

_family = "TkDefaultFont"


def init_fonts() -> None:
    """Pick the nicest installed UI font. Call once after the root window exists."""
    global _family
    families = set(tkinter.font.families())
    for f in ("Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Inter", "Cantarell"):
        if f in families:
            _family = f
            return


def family() -> str:
    return _family


def F(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=_family, size=size, weight=weight)


def rounded(img: Image.Image, radius: int, bg: str = PANEL) -> Image.Image:
    img = img.convert("RGBA")
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius, fill=255)
    out = Image.new("RGBA", img.size, bg)
    out.paste(img, (0, 0), mask)
    return out.convert("RGB")


# ------------------------------------------------------------- widgets
def panel(master, **kw) -> ctk.CTkFrame:
    return ctk.CTkFrame(master, fg_color=PANEL, corner_radius=RADIUS + 2, border_width=0, **kw)


_jobs: "queue.Queue" = queue.Queue()


def from_thread(fn) -> None:
    """Run fn on the window's thread, soon. For background jobs: tkinter refuses calls from another
    thread while the window is busy for more than a second, and the job's result would be lost.
    The app's camera loop runs these every 30 ms (run_thread_jobs)."""
    _jobs.put(fn)


def run_thread_jobs(failed, limit: int = 50) -> None:
    for _ in range(limit):
        try:
            fn = _jobs.get_nowait()
        except queue.Empty:
            return
        try:
            fn()
        except tk.TclError as e:
            if "invalid command name" not in str(e) and "bad window path" not in str(e):
                failed(*sys.exc_info())      # (a widget closed meanwhile: nothing left to show it in)
        except Exception:
            failed(*sys.exc_info())


def button(master, text, command, primary=False, danger=False, **kw) -> ctk.CTkButton:
    if primary:
        style = dict(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ACCENT_TEXT)
    elif danger:
        style = dict(fg_color=SURFACE, hover_color="#3a2124", text_color=ERROR, border_width=0)
    else:
        style = dict(fg_color=SURFACE, hover_color=SELECTED_HOVER, text_color=TEXT, border_width=0)
    kw.setdefault("height", 34)
    return ctk.CTkButton(master, text=text, command=command, corner_radius=RADIUS,
                         font=F(13, "bold" if primary else "normal"), **style, **kw)


def small_button(master, text, command, selected=False) -> ctk.CTkButton:
    """A small button for a short word (a set code): the selected one stands out."""
    return ctk.CTkButton(master, text=text, command=command, corner_radius=RADIUS, height=26,
                         width=max(34, len(text) * 8 + 14), font=F(11, "bold" if selected else "normal"),
                         fg_color=SELECTED if selected else SURFACE, hover_color=SELECTED_HOVER,
                         text_color=TEXT if selected else MUTED, border_width=0)


def section(master, text) -> ctk.CTkLabel:
    return ctk.CTkLabel(master, text=text, font=F(12), text_color=MUTED)


def title(master, text, size=18) -> ctk.CTkLabel:
    return ctk.CTkLabel(master, text=text, font=F(size, "bold"), text_color=TEXT, anchor="w")


def switch(master, text, variable, command=None) -> ctk.CTkSwitch:
    return ctk.CTkSwitch(master, text=text, variable=variable, command=command, progress_color=ACCENT,
                         button_color="#f2f2f0", button_hover_color="#d8d8d5", fg_color=SELECTED,
                         switch_width=34, switch_height=18,
                         font=F(13), text_color=TEXT)


def segmented(master, values, variable=None, command=None, **kw) -> ctk.CTkSegmentedButton:
    return ctk.CTkSegmentedButton(master, values=values, variable=variable, command=command,
                                  font=F(12), selected_color=ACCENT_SEG, selected_hover_color=ACCENT_SEG_HOVER,
                                  unselected_color=SURFACE, unselected_hover_color=SELECTED_HOVER, fg_color=SURFACE,
                                  text_color=TEXT, corner_radius=RADIUS, height=kw.pop("height", 30), **kw)


class TabBar(ctk.CTkFrame):
    """Tabs as plain words; the open one is bright, with a line under it."""
    def __init__(self, master, values, variable: tk.StringVar, command=None):
        super().__init__(master, fg_color="transparent")
        self.variable, self.command, self.tabs = variable, command, {}
        for v in values:
            box = ctk.CTkFrame(self, fg_color="transparent")
            box.pack(side="left", padx=(0, 2))
            b = ctk.CTkButton(box, text=v, width=len(v) * 9 + 16, height=32, corner_radius=RADIUS,
                              fg_color="transparent",
                              hover_color=SURFACE, font=F(15), command=lambda v=v: self._pick(v))
            b.pack(padx=4)
            line = ctk.CTkFrame(box, width=1, height=2, corner_radius=1, fg_color="transparent")
            line.pack(fill="x", padx=12)
            self.tabs[v] = (b, line)
        variable.trace_add("write", lambda *_: self._show())
        self._show()

    def _pick(self, v):
        if self.command:
            self.command(v)
        else:
            self.variable.set(v)

    def _show(self):
        for v, (b, line) in self.tabs.items():
            on = v == self.variable.get()
            b.configure(text_color=TEXT if on else MUTED, font=F(15, "bold" if on else "normal"))
            line.configure(fg_color=TEXT if on else "transparent")


def option_menu(master, values, variable=None, command=None, width=120) -> ctk.CTkOptionMenu:
    return ctk.CTkOptionMenu(master, values=values, variable=variable, command=command, width=width, height=34,
                             corner_radius=RADIUS, fg_color=SURFACE, button_color=SURFACE,
                             button_hover_color=SELECTED_HOVER,
                             text_color=TEXT, font=F(13), dropdown_fg_color=SURFACE,
                             dropdown_text_color=TEXT, dropdown_hover_color=BORDER, dropdown_font=F(13))


def entry(master, placeholder="", **kw) -> ctk.CTkEntry:
    return ctk.CTkEntry(master, placeholder_text=placeholder, height=kw.pop("height", 34), corner_radius=RADIUS,
                        fg_color=SURFACE, border_color=BORDER, text_color=TEXT,
                        placeholder_text_color=MUTED, font=F(13), **kw)


class StatTile(ctk.CTkFrame):
    """A figure and what it is, written plainly (no box around it)."""
    def __init__(self, master, label, color=TEXT):
        super().__init__(master, fg_color="transparent")
        ctk.CTkLabel(self, text=label, font=F(12), text_color=MUTED, height=18).pack(anchor="w")
        self.value = ctk.CTkLabel(self, text="–", font=F(17, "bold"), text_color=color, height=24)
        self.value.pack(anchor="w")

    def set(self, text, color=None):
        self.value.configure(text=text, **({"text_color": color} if color else {}))


def stat_row(master, specs) -> dict[str, StatTile]:
    """specs: [(key, label, colour)]. Returns {key: tile}."""
    row = ctk.CTkFrame(master, fg_color="transparent")
    row.pack(fill="x")
    row.grid_columnconfigure(tuple(range(len(specs))), weight=1, uniform="stat")
    tiles = {}
    for i, (key, label, color) in enumerate(specs):
        t = StatTile(row, label, color)
        t.grid(row=0, column=i, sticky="w", padx=(0 if i == 0 else 4, 0))
        tiles[key] = t
    return tiles


# --------------------------------------------------------------- tables
_styled = False


def _style_tables(force: bool = False) -> None:
    global _styled
    if _styled and not force:
        return
    style = ttk.Style()
    style.theme_use("clam")
    style.layout("Card.Treeview", [("Card.Treeview.treearea", {"sticky": "nswe"})])
    style.configure("Card.Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                    rowheight=30, borderwidth=0, font=(_family, 11))
    style.map("Card.Treeview", background=[("selected", ACCENT_SEG)], foreground=[("selected", "#fff")])
    style.configure("Card.Treeview.Heading", background=PANEL, foreground=MUTED, borderwidth=0,
                    relief="flat", font=(_family, 10), padding=(6, 6))
    style.map("Card.Treeview.Heading", background=[("active", PANEL)])
    _styled = True


def set_accent(name: str) -> None:
    """Switch the accent colour for everything built from now on (see recolor for what's on screen)."""
    global ACCENT_NAME, ACCENT, ACCENT_HOVER, ACCENT_TEXT, ACCENT_SOFT, ACCENT_TINT, ACCENT_SEG, \
        ACCENT_SEG_HOVER, ACCENT_DEEP
    p = ACCENTS.get(name) or ACCENTS[DEFAULT_ACCENT]
    ACCENT_NAME = name if name in ACCENTS else DEFAULT_ACCENT
    ACCENT, ACCENT_HOVER, ACCENT_TEXT = p["accent"], p["hover"], p["text"]
    ACCENT_SOFT, ACCENT_TINT, ACCENT_SEG, ACCENT_SEG_HOVER = p["soft"], p["tint"], p["seg"], p["seg_hover"]
    ACCENT_DEEP = p["deep"]
    if _styled:
        _style_tables(force=True)


# which palette entry each colour option of a widget comes from
_OPTION_ROLES = {
    "fg_color": ("accent", "soft", "deep"), "hover_color": ("hover", "accent", "deep"),
    "progress_color": ("accent",), "button_color": ("accent",), "border_color": ("accent",),
    "text_color": ("accent", "tint"), "selected_color": ("seg",), "selected_hover_color": ("seg_hover",),
}


def recolor(root, old_name: str) -> None:
    """Repaint every widget on screen that uses the old accent colour (only those)."""
    old, new = ACCENTS.get(old_name) or ACCENTS[DEFAULT_ACCENT], ACCENTS[ACCENT_NAME]
    if old is new:
        return

    def swap(w):
        if isinstance(w, ctk.CTkBaseClass):
            changes = {}
            for option, roles in _OPTION_ROLES.items():
                try:
                    value = w.cget(option)
                except (ValueError, tk.TclError, AttributeError):
                    continue
                if not isinstance(value, str):
                    continue
                for role in roles:
                    if value.lower() == old[role].lower():
                        changes[option] = new[role]
                        break
            if isinstance(w, ctk.CTkButton) and changes.get("fg_color") == new["accent"]:
                changes["text_color"] = new["text"]      # writing on a filled button
            if changes:
                try:
                    w.configure(**changes)
                except (ValueError, tk.TclError):
                    pass  # nosec B110 - a widget that can't take a colour keeps its own
        elif isinstance(w, tk.Label) and str(w.cget("bg")).lower() == old["accent"]:
            w.configure(bg=new["accent"], fg=new["text"])
        for child in w.winfo_children():
            swap(child)

    swap(root)


class Table(ctk.CTkFrame):
    """A dark, striped ttk.Treeview with a slim scrollbar.

    columns: [(key, label, width, anchor, stretch)]
    optional: columns left out when the table is too narrow for the names (e.g. the card type)
    """

    def __init__(self, master, columns, multi=False, optional=()):
        super().__init__(master, fg_color=PANEL, corner_radius=0)
        _style_tables()
        self.keys = [c[0] for c in columns]
        self.tree = ttk.Treeview(self, columns=self.keys, show="headings",
                                 selectmode="extended" if multi else "browse",
                                 style="Card.Treeview")
        for key, label, width, anchor, stretch in columns:
            self.tree.heading(key, text=label, anchor=anchor)
            self.tree.column(key, width=width, minwidth=min(width, 40), stretch=stretch, anchor=anchor)
        self._widths = [(c[0], c[2], c[4]) for c in columns]
        self._optional = tuple(optional)
        self._hidden: tuple = ()
        self.tree.bind("<Configure>", self._fit_columns, add="+")
        self._quiet = 0                  # selections being put back (see reselect)
        self.tree.bind("<<Reselected>>", self._reselected)
        for tag, kw in {"odd": {"background": PANEL}, "even": {"background": STRIPE},
                        "header": {"background": PANEL, "foreground": MUTED, "font": (_family, 10, "bold")},
                        "ok": {"foreground": OK}, "warn": {"foreground": BUSY},
                        "bad": {"foreground": ERROR}, "muted": {"foreground": MUTED}}.items():
            self.tree.tag_configure(tag, **kw)
        sb = ctk.CTkScrollbar(self, command=self.tree.yview, button_color=SURFACE, width=10,
                              button_hover_color=MUTED, fg_color="transparent")
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")         # (first: the table narrows, not the scrollbar)
        self.tree.pack(side="left", fill="both", expand=True)
        self._n = 0

    def _fit_columns(self, event) -> None:
        """The columns that stretch (names, types) take what the fixed ones leave, narrower or
        wider: so every column stays in view however narrow the window is."""
        def share(hide):
            cols = [c for c in self._widths if c[0] not in hide]
            fixed = sum(w for _, w, stretch in cols if not stretch)
            return cols, event.width - fixed - 4

        cols, room = share(())
        hide: tuple = ()
        first = next((w for _, w, s in cols if s), 0)            # the first stretching column: the name
        if self._optional and room * first / max(1, sum(w for _, w, s in cols if s)) < 150:
            hide = self._optional
            cols, room = share(hide)
        try:
            if hide != self._hidden:
                self._hidden = hide
                self.tree.configure(displaycolumns=[k for k in self.keys if k not in hide])
            stretching = [(k, w) for k, w, s in cols if s]
            if not stretching or room <= 0:
                return
            # each gets 60 first, then the name is filled up to its normal width before the others
            left = room - 60 * len(stretching)
            widths = {}
            for k, w in stretching:
                extra = max(0, min(w - 60, left))
                widths[k] = 60 + extra
                left -= extra
            for k, w in stretching:                     # what is still left: shared out
                widths[k] += max(0, left) * w // sum(w for _, w in stretching)
            for k, w in widths.items():
                self.tree.column(k, width=int(w))
        except tk.TclError:
            return

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self._n = 0

    def add(self, iid, values, tags=()):
        stripe = "even" if self._n % 2 else "odd"
        self._n += 1
        self.tree.insert("", "end", iid=str(iid), values=values, tags=(stripe, *tags))

    def add_header(self, iid, values):
        self.tree.insert("", "end", iid=str(iid), values=values, tags=("header",))
        self._n = 0

    def selected(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def selected_all(self) -> list[str]:
        return list(self.tree.selection())

    def select(self, iid):
        if self.tree.exists(str(iid)):
            self.tree.selection_set(str(iid))
            self.tree.see(str(iid))

    def reselect(self, iids) -> None:
        """After refilling the table: select the same rows again, without it counting as a click
        (on_select isn't called: nobody picked anything)."""
        self._quiet += 1
        alive = [str(i) for i in iids if self.tree.exists(str(i))]
        if alive:
            self.tree.selection_set(alive)
            self.tree.see(alive[0])
        # (the table says "selected" a moment later: this marker comes right behind it)
        self.tree.event_generate("<<Reselected>>", when="tail")

    def _reselected(self, _event) -> None:
        self._quiet = max(0, self._quiet - 1)

    def on_select(self, fn):
        self.tree.bind("<<TreeviewSelect>>", lambda e: None if self._quiet else fn())

    def on_double(self, fn):
        self.tree.bind("<Double-1>", lambda e: fn())


def menu(master) -> tk.Menu:
    """A dark right-click menu."""
    return tk.Menu(master, tearoff=0, bg=SURFACE, fg=TEXT, activebackground=ACCENT_SEG, activeforeground="#fff",
                   disabledforeground=MUTED, bd=0, relief="flat", font=(_family, 11))


# --------------------------------------------------------------- dialogs
class WrapRow(ctk.CTkFrame):
    """A row of buttons in two groups, left and right; when the window is too narrow for both, the
    right group moves onto a line of its own (instead of being cut off)."""
    def __init__(self, master, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.left = ctk.CTkFrame(self, fg_color="transparent")
        self.right = ctk.CTkFrame(self, fg_color="transparent")
        self.grid_columnconfigure(1, weight=1)
        self.left.grid(row=0, column=0, sticky="w")
        self.right.grid(row=0, column=1, sticky="e")
        self._wrapped = False
        self.bind("<Configure>", lambda e: self.after_idle(self._fit), add="+")

    def _fit(self):
        try:
            need = self.left.winfo_reqwidth() + self.right.winfo_reqwidth() + 16
            wrap = self.winfo_width() > 1 and need > self.winfo_width()
        except tk.TclError:
            return
        if wrap != self._wrapped:
            self._wrapped = wrap
            if wrap:
                self.right.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
            else:
                self.right.grid(row=0, column=1, columnspan=1, sticky="e", pady=0)


def keep_on_screen(win, delay: int = 200) -> None:
    """Once a window is drawn, make sure it fits the screen and its title bar is on it (a small
    laptop screen, or Windows scaling at 150 %), so it can always be moved and closed."""
    def fit():
        try:
            if not win.winfo_exists():
                return
            if getattr(win, "_cut_to_screen", False):   # cut down before: let it take its own size again
                tk.Wm.wm_geometry(win, "")
                win._cut_to_screen = False
            win.update_idletasks()
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            w, h = win.winfo_width(), win.winfo_height()
            x, y = win.winfo_x(), win.winfo_y()
            nw, nh = min(w, sw - 16), min(h, sh - 90)          # (room for the taskbar and title bar)
            nx, ny = min(max(x, 0), max(sw - nw, 0)), min(max(y, 0), max(sh - nh - 60, 0))
            if (nw, nh) != (w, h):
                tk.Wm.wm_geometry(win, f"{nw}x{nh}+{nx}+{ny}")  # (screen pixels: not scaled again)
                win._cut_to_screen = True
            elif (nx, ny) != (x, y):
                tk.Wm.wm_geometry(win, f"+{nx}+{ny}")
        except tk.TclError:
            pass  # nosec B110 - closed meanwhile
    win.after(delay, fit)


def window(root, heading: str, size: str) -> ctk.CTkToplevel:
    """An empty window belonging to the main one; Escape closes it."""
    win = ctk.CTkToplevel(root)
    win.title(heading)
    win.geometry(size)
    win.configure(fg_color=BG)
    win.transient(root)
    win.bind("<Escape>", lambda e: win.destroy())
    keep_on_screen(win)
    return win


def form_dialog(root, heading: str, fields: list[dict], ok_text="OK") -> dict | None:
    """Small modal form. fields: [{key, label, kind: text|choice|number, default, options}]."""
    win = ctk.CTkToplevel(root)
    win.title(heading)
    win.configure(fg_color=BG)
    win.resizable(False, False)
    win.transient(root)
    keep_on_screen(win)
    result: dict = {}
    body = ctk.CTkFrame(win, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=22, pady=20)
    title(body, heading, 16).pack(anchor="w", pady=(0, 12))
    widgets = {}
    for f in fields:
        section(body, f["label"]).pack(anchor="w", pady=(6, 4))
        if f.get("kind") == "choice":
            var = tk.StringVar(value=f.get("default") or f["options"][0])
            option_menu(body, f["options"], var, width=320).pack(fill="x")
            widgets[f["key"]] = var
        else:
            e = entry(body, f.get("placeholder", ""), width=320)
            if f.get("default") is not None:
                e.insert(0, str(f["default"]))
            e.pack(fill="x")
            widgets[f["key"]] = e
    first = next((w for w in widgets.values() if isinstance(w, ctk.CTkEntry)), None)

    def ok(_=None):
        for f in fields:
            v = widgets[f["key"]].get().strip()
            if f.get("kind") == "number":
                try:
                    v = int(v)
                except ValueError:
                    return
            if f.get("required", True) and v in ("", None):
                return
            result[f["key"]] = v
        win.destroy()

    row = ctk.CTkFrame(body, fg_color="transparent")
    row.pack(fill="x", pady=(18, 0))
    button(row, ok_text, ok, primary=True, width=120).pack(side="right")
    button(row, "Cancel", win.destroy, width=100).pack(side="right", padx=8)
    win.bind("<Return>", ok)
    win.bind("<Escape>", lambda e: win.destroy())
    win.after(100, lambda: (win.grab_set(), (first or win).focus_set()))
    root.wait_window(win)
    return result or None


def text_dialog(root, heading: str, text: str = "", hint: str = "", buttons=(), top=None):
    """A window with a big text box. buttons: [(label, fn(text_widget, window), primary)].
    top(body), if given, adds widgets above the box. The window's .box is the text box."""
    win = ctk.CTkToplevel(root)
    win.title(heading)
    win.geometry("560x620")
    win.configure(fg_color=BG)
    win.transient(root)
    keep_on_screen(win)
    body = ctk.CTkFrame(win, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=22, pady=20)
    title(body, heading, 16).pack(anchor="w")
    if hint:
        ctk.CTkLabel(body, text=hint, font=F(12), text_color=MUTED, justify="left",
                     anchor="w", wraplength=500).pack(fill="x", pady=(4, 10))
    if top:
        top(body)
    box = ctk.CTkTextbox(body, fg_color=SURFACE, text_color=TEXT, font=(_family, 12),
                         corner_radius=RADIUS, border_width=0)
    box.pack(fill="both", expand=True)
    win.box = box
    box.insert("1.0", text)
    row = ctk.CTkFrame(body, fg_color="transparent")
    row.pack(fill="x", pady=(14, 0))
    for label, fn, primary in reversed(list(buttons)):
        button(row, label, lambda fn=fn: fn(box, win), primary=primary).pack(side="right", padx=(8, 0))
    button(row, "Close", win.destroy, width=90).pack(side="left")
    win.after(100, box.focus_set)
    return win
