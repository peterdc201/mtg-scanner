"""Main window: header with tabs, and the Scan tab (camera + result + recently added)."""
from __future__ import annotations

import collections
import json
import math
import queue
import sqlite3
import sys
import time
import threading
from datetime import date
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
import cv2
import requests
from PIL import Image

from . import alerts, backups, copies, crashlog, updater, window_icon
from . import theme as T
from .camera import (MAX_ZOOM, PHONE_INDEX, Camera, CameraTuner, PhoneCamera, camera_names, clamp_centre,
                     find_card, list_cameras, phone_url, sharpness, warp_card, zoom_view)
from .cardview import CardView
from .collection import CONDITIONS, MAIN_BINDER, Collection
from .collection_windows import AlertsWindow
from .decks import Decks
from .lists import Lists
from .prices import CURRENCIES, MARKETS, TIX, Prices
from .scryfall import LANGUAGE_NAMES, WEB_HOSTS, Scryfall, ScryfallError, is_allowed_url, with_english_prices
from .tab_collection import CollectionTab
from .tab_decks import DecksTab
from .tab_lists import ListsTab
from .tab_search import SearchTab
from .recognize import CardReading, NotRecognised, Recognizer
from .history import ScanHistory
from .scan_helpers import ScanHelpers
from .scan_list import ScanList
from .tags import Tagger
from .settings_window import SettingsWindow
from .sounds import Sounds
from .trade import MINE, Trades
from .update_window import UpdateButton, Updates, UpdateWindow
from .visual import IndexBuilder, VisualIndex, adjust, best_of, fingerprint, sharpen, tone_table

PREVIEW_W = 520           # the camera picture is looked at this wide (it's shown smaller in a small window)
MIN_PREVIEW_W = 280
MIN_WINDOW = (1100, 640)  # fits a 1366x768 laptop, and a 1080p screen at 150 % scaling
STABLE_FRAMES = 8        # card must be steady this many frames before auto-scan
REMOVED_FRAMES = 10      # card must be gone this many frames before the next auto-scan
LIFTED_FRAMES = 45       # gone this long (~1.5 s): really lifted away, not just glare or a flicker
CAMERA_STALL = 2.5       # seconds of black / frozen / missing pictures before the camera is restarted
PHONE_STALL = 8.0        # a phone over Wi-Fi gets longer: its own connection retries first
MAX_AUTO_RESTARTS = 3    # automatic restarts in a row before it waits for the Restart button
MIN_SHARPNESS = 15.0      # below this the card is probably moving...
SHARP_SHARE = 0.7         # ...or below this share of how sharp this webcam's cards usually are, if that's less
SETTLED_SECONDS = 1.2     # held still this long: scan even if the webcam is just soft
# Live recognition: with the picture index, frames straight from the camera are matched over and
# over (about 0.2 s each) from the moment a card shows. One very clear match, or two frames in a row
# that agree, and that's the card: no holding still, no waiting. Only if that hasn't worked after
# LIVE_SECONDS is the card read the full way (combined frames, Scryfall's big pictures).
LIVE_FRAMES = 2           # the card outline seen this many frames: start matching
LIVE_SECONDS = 1.0
SWAP_DISTANCE = 30        # picture fingerprints this far apart: maybe a different card was slid on top...
SAME_CARD_POINTS = 50     # ...unless this many points still match (the same card's foil sheen moved, say)
SAME_CARD_LOOKS = 3       # frames looked at for that
MAX_FAILS_IN_PLACE = 2    # failed reads in a row without the card being lifted: stop reading by itself
SCAN_TIMEOUT = 120.0      # a read still going after this long has hung: give up on it
RESTART_GRACE = 10.0      # seconds after a camera restart in which the card under it isn't read again
SWAP_CHECK_FRAMES = 6     # look for a swapped card every this many frames
SWAP_CHECK_EVERY = 1.5    # ...and compare matching points at least this often (seconds)
ONE_BY_ONE, KEEP_SCANNING, TRADE = "One at a time", "Keep scanning", "Trade"
MODES = [ONE_BY_ONE, KEEP_SCANNING, TRADE]
LIST_VIEW, RECENT_VIEW, HISTORY_VIEW = "Scan list", "Recently added", "History"
TABS = ("Scan", "Collection", "Decks", "Lists", "Search")
OTHER_TABS = TABS[1:]


_BOOL_SETTINGS = ("advanced", "daily_prices", "pictures_offered", "prices_all_markets", "sounds", "update_check")
_OLD_SETTINGS = ("close_ai_on_exit", "detect_foil", "use_ai")      # (of older versions: not used any more)
_TEXT_SETTINGS = ("accent", "camera_name", "camera_source", "camera_url", "price_currency", "price_market",
                  "prices_updated", "scan_mode", "tidied_for", "export_format", "backup_folder", "sort_rule")
# Settings → Advanced → Picture: (smallest, largest) of each
_PICTURE = {"brightness": (-100, 100), "contrast": (50, 200), "sharpen": (0, 100), "zoom": (1.0, MAX_ZOOM),
            "zoom_x": (0.0, 1.0), "zoom_y": (0.0, 1.0)}


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _clean_controls(d: dict) -> dict:
    """One webcam's controls: numbers, on/off or nothing. "_original" holds the same: the values the
    webcam had before anything was set by hand (for Reset)."""
    out = {c: x for c, x in d.items() if isinstance(c, str) and (_number(x) or isinstance(x, bool) or x is None)}
    if isinstance(d.get("_original"), dict):
        out["_original"] = _clean_controls({k: x for k, x in d["_original"].items() if k != "_original"})
    return out


def clean_settings(data) -> dict:
    """The settings file as read, with anything of the wrong kind left out (a damaged or hand-edited
    file must never stop the app from starting: what's left out just goes back to normal)."""
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        if k in _OLD_SETTINGS:
            continue
        if k in _BOOL_SETTINGS:
            if isinstance(v, bool):
                out[k] = v
        elif k in _TEXT_SETTINGS:
            if isinstance(v, str) and len(v) < 2000:
                out[k] = v
        elif k == "price_flag":                            # flag price moves of this many % (0: off)
            if _number(v) and 0 <= v <= 1000:
                out[k] = int(v)
        elif k == "sort_limit":                            # sorting helper: the price that splits the piles
            if _number(v) and 0 <= v < 1e6:
                out[k] = float(v)
        elif k == "camera":
            if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 64:
                out[k] = v
        elif k == "picture":
            if isinstance(v, dict):
                pic = {n: min(max(float(x), _PICTURE[n][0]), _PICTURE[n][1])
                       for n, x in v.items() if n in _PICTURE and _number(x)}
                if isinstance(v.get("upscale"), bool):
                    pic["upscale"] = v["upscale"]
                out[k] = pic
        elif k in ("camera_manual", "camera_tuning"):      # {webcam name: {control: value}}
            if isinstance(v, dict):
                out[k] = {name: _clean_controls(d) for name, d in v.items()
                          if isinstance(name, str) and isinstance(d, dict)}
        elif k == "printings":                             # {card name: set code}
            if isinstance(v, dict):
                out[k] = {n: x for n, x in v.items() if isinstance(n, str) and isinstance(x, str)}
        else:
            out[k] = v                                     # (from a newer version: kept as it is)
    return out


class App(ScanHelpers):
    def __init__(self, root: ctk.CTk, data_dir: Path, camera_index: int | None = None):
        self.root = root
        T.init_fonts()
        self.scryfall = Scryfall(data_dir / "image_cache")
        self.collection = Collection(data_dir / "collection.db")
        self.visual_index = VisualIndex(data_dir / "visual_index.db")
        self.recognizer = Recognizer(self.scryfall, self.visual_index)
        self.index_builder = IndexBuilder(self.visual_index, self.scryfall)
        self._index_stop = threading.Event()
        self.tuner: CameraTuner | None = None
        self.recent_crops: collections.deque = collections.deque(maxlen=6)
        self._good_sharpness: collections.deque = collections.deque(maxlen=10)   # of cards read well
        self._scan_sharpness: float | None = None
        self._card_since = 0.0
        self._live_busy = False              # a live match is running
        self._live_gen = 0                   # which card placement the live matches are for
        self._live_votes: list = []          # this placement's recent live matches
        self._index_cards = (0.0, 0)         # (when counted, cards in the picture index)
        self.decks = Decks(self.collection)
        self.tagger = Tagger(self.collection, self.scryfall)
        self._stop = threading.Event()
        self._tag_job = None
        self.results: queue.Queue = queue.Queue()

        self.data_dir = Path(data_dir)
        self.settings_path = Path(data_dir) / "settings.json"
        self.settings = self._load_settings()
        prefs = self.settings.get("printings")
        self.recognizer.preferred = dict(prefs) if isinstance(prefs, dict) else {}
        self._tone, self._zoom = None, (1.0, 0.5, 0.5)
        self.stable = 0
        self._picture_changed()           # Settings → Advanced → Picture
        T.set_accent(self.settings.get("accent", T.DEFAULT_ACCENT))     # before anything is drawn
        self.sounds = Sounds(Path(data_dir), self.settings.get("sounds", True), bell=root.bell)
        self._list = ScanList(Path(data_dir) / "scan_list.json")
        self.trades = Trades(Path(data_dir))
        self.lists = Lists(self.collection)
        self.trading = False                       # Trade mode: cards are scanned into one side of the trade
        self.trade_side = tk.StringVar(value=MINE)
        self._early: dict | None = None            # the card being shown while its set is worked out
        self._add_when_ready = False               # Enter was pressed for it meanwhile
        self.history = ScanHistory(Path(data_dir) / "scan_history")
        self._scan_photo = None
        self.current_entry: int | None = None     # scan list entry shown in the card view
        self._scan_fp = None                       # fingerprint of the last scanned picture
        self._scan_time = 0.0
        self._swap_scan = False
        self._swap_checking = False                # a "different card?" check is running
        self._swap_checked = 0.0
        self._last_scan: dict | None = None        # the last card read: its points, and whether it worked
        self._restarted = 0.0                      # when the camera last restarted (monotonic time)
        self._fails_in_place = 0                   # failed reads in a row since a card was lifted away
        self._scan_started = 0.0
        self._scan_id = 0                          # which read a result belongs to
        self._last_listed: tuple | None = None     # (card id, foil) last put in the scan list
        self.prices = Prices(self.settings.get("price_market", MARKETS[0].label),
                             self.settings.get("price_currency"), rates_file=Path(data_dir) / "exchange_rates.json")
        self.collection.prices = self.prices
        self.prices.listeners.append(self._prices_changed)
        start_cam = self._starting_camera(camera_index)
        saved_phone = phone_url(self.settings.get("camera_url", "")) if camera_index is None and \
            self.settings.get("camera_source") == "phone" else None
        if saved_phone:            # the phone connects in the background once the window is up
            self.camera = _NoCamera(PHONE_INDEX)
            self.root.after(400, lambda: self.select_phone(saved_phone))
        else:
            # opened in the background (a webcam can take a few seconds), so the window shows at once
            self.camera = _NoCamera(start_cam)
            self._opening = threading.Thread(target=self._open_first_camera, args=(start_cam, self.camera),
                                             name="camera-open", daemon=True)
            self._opening.start()
        self._camera_choices: dict[str, int] = {}
        self.busy = False
        self.stable = 0
        self.absent = 0
        self._feed_ok = time.monotonic()      # camera watchdog: last time a live picture arrived
        self._feed_seen = time.monotonic()    # last time the feed was looked at (Scan tab open)
        self._feed_thumb = None
        self._feed_restarts = 0
        self._restart_note: str | None = None   # shown once the restarted camera is open
        self.waiting_for_removal = False
        self.last_corners = None
        self.last_frame = None
        self.current_card: dict | None = None
        self.current_reading: CardReading | None = None
        self._images: dict[str, ctk.CTkImage] = {}
        self._preview = (PREVIEW_W, int(PREVIEW_W * 9 / 16))   # how big the camera picture is shown
        self._hidden = False                  # the window is minimized: the camera picture isn't used
        self._layout_job = None

        root.title("MTG Card Scanner")
        root.geometry("1460x900")
        root.minsize(*MIN_WINDOW)
        root.configure(fg_color=BG_COLOR)
        self._build_header()
        self.pages = {}
        self._stale: set[str] = set()         # tabs to refresh when they're next opened
        self.pages["Scan"] = self._build_scan_tab()
        self.pages["Collection"] = CollectionTab(root, self)
        self.pages["Decks"] = DecksTab(root, self)
        self.pages["Lists"] = ListsTab(root, self)
        self.pages["Search"] = SearchTab(root, self)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=1)
        self.show_tab("Scan")
        root.bind("<Configure>", self._window_changed, add="+")
        self._logged = root.report_callback_exception       # (crashlog's: writes it to error.log)
        self._said_error = 0.0
        root.report_callback_exception = self._callback_failed
        self.data_changed()
        self.root.after(2000, self.start_tagging)
        self.root.after(800, self._offer_pictures)     # (once the window is on screen, not over an empty one)
        self.root.after(8000, self._maybe_update_index)
        self.root.after(15000, self._daily_backup)

        root.bind("<space>", lambda e: self._key(self.scan_now, e))
        root.bind("<Return>", lambda e: self._key(self.add_current, e))
        mod = "Command" if sys.platform == "darwin" else "Control"
        for key in ("z", "Z"):                   # undo, on every tab (not while typing: the text box's own)
            root.bind(f"<{mod}-{key}>", lambda e: None if isinstance(e.widget, (tk.Entry, tk.Text))
                      else self._undo_last())
        for i, name in enumerate(TABS, start=1):  # Ctrl+1 to 5: the tabs
            root.bind(f"<{mod}-Key-{i}>", lambda e, n=name: self.show_tab(n))
        for key in ("f", "F"):                   # Ctrl+F: the search box of the tab showing
            root.bind(f"<{mod}-{key}>", lambda e: self._focus_search())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(30, self.tick)

    # ------------------------------------------------------------ shell
    def _build_header(self) -> None:
        header = ctk.CTkFrame(self.root, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(16, 12))
        try:
            self._logo = ctk.CTkLabel(header, text="", image=window_icon.header_logo())
        except Exception:   # the logo is decoration: never let it stop the app
            self._logo = ctk.CTkLabel(header, text="◆", font=T.F(22, "bold"), text_color=T.ACCENT)
        self._logo.pack(side="left")
        self._title = ctk.CTkLabel(header, text="  Card Scanner", font=T.F(18, "bold"), text_color=T.TEXT)
        self._title.pack(side="left")

        self.tab = tk.StringVar(value="Scan")
        T.TabBar(header, list(TABS), self.tab, command=self.show_tab).pack(side="left", padx=(20, 12))

        self.activity = ctk.CTkLabel(header, text="", font=T.F(12), text_color=T.MUTED)
        self.activity.pack(side="right", padx=(14, 0))
        self._build_price_picker(header)
        self.updates = Updates(self)
        self.update_button = UpdateButton(header, self.updates, self.open_updates)
        self.update_button.btn.pack(side="left", padx=(0, 10))   # (left: never squeezed by the header)
        self.settings_btn = T.button(header, "⚙", self.open_settings, height=32, width=36)
        self.settings_btn.pack(side="left", padx=(0, 10))
        self.alert_btn = T.button(header, "", lambda: AlertsWindow(self), height=32, width=60)   # (only when needed)
        self.show_alert_button()
        if self.settings.get("update_check", True):
            self.root.after(4000, lambda: self.updates.check(quiet=True))
        self.root.after(8000, self.daily_prices)
        self.root.after(10000, self._remove_other_copies)

    # ------------------------------------------------------------- prices
    def _build_price_picker(self, header) -> None:
        """PRICES [market ▾] [currency ▾] in the header; the choice is saved in settings."""
        box = ctk.CTkFrame(header, fg_color="transparent")
        box.pack(side="right", padx=(0, 14))
        T.section(box, "Prices").pack(side="left", padx=(0, 8))
        self.market_var = tk.StringVar(value=self.prices.market.label)
        self.market_menu = T.option_menu(box, [m.label for m in MARKETS], self.market_var,
                                         command=self._market_picked, width=164)
        self.market_menu.configure(height=32)
        self.market_menu.pack(side="left")
        self.currency_var = tk.StringVar(value=self.prices.currency)
        self.currency_menu = T.option_menu(box, list(CURRENCIES), self.currency_var,
                                           command=self._currency_picked, width=74)
        self.currency_menu.configure(height=32)
        self.currency_menu.pack(side="left", padx=(6, 0))
        self._show_currency_menu()
        if self._needs_rates() and not self.prices.rates_fresh():
            self.root.after(500, self._fetch_rates)       # once the window is built
        elif not self.prices.rates_fresh():
            self.root.after(5000, lambda: self.prices.update_rates_async())   # ready for later switches

    def _show_currency_menu(self) -> None:
        if self.prices.market.currency == TIX:
            self.currency_var.set("tix")
            self.currency_menu.configure(state="disabled")
        else:
            self.currency_var.set(self.prices.currency)
            self.currency_menu.configure(state="normal")

    def _needs_rates(self) -> bool:
        m = self.prices.market
        return m.currency != TIX and self.prices.currency != m.currency

    def _market_picked(self, label: str) -> None:
        old = self.prices.market
        if self.prices.currency == old.currency:
            # you were seeing the market's own money: follow the new market's currency
            new = next(m for m in MARKETS if m.label == label)
            if new.currency != TIX:
                self.prices.currency = new.currency
        self.prices.set_market(label)
        if not self.settings.get("prices_all_markets"):
            # cards saved before we kept every market's prices: fetch them once
            self.settings["prices_all_markets"] = True
            self._save_settings()
            if self.collection.totals()[1]:
                self.pages["Collection"].update_prices()

    def _currency_picked(self, code: str) -> None:
        self.prices.set_currency(code)
        if self._needs_rates() and self.prices.rate() is None:
            self._fetch_rates()

    def _fetch_rates(self) -> None:
        self.set_status("Getting today's exchange rates…", "busy")

        def done(ok):
            def ui():
                if ok:
                    self.set_status(f"Prices shown in {self.prices.code}.", "ok")
                else:
                    self.set_status(f"Couldn't get exchange rates (no internet?). Showing prices in "
                                    f"{self.prices.code} for now.", "error")
                self._prices_changed()
            self._post_ui(ui)
        self.prices.update_rates_async(done)

    def _prices_changed(self) -> None:
        self.settings["price_market"] = self.prices.market.label
        self.settings["price_currency"] = self.prices.currency
        self._save_settings()
        self._show_currency_menu()
        code = self.prices.code
        self._show_helpers()                          # (the sorting price is in the currency shown)
        self.recent.tree.heading("price", text=code)
        self.list_table.tree.heading("price", text=code)
        for name in OTHER_TABS:
            self.pages[name].prices_changed()
        for view in (self.card_view, *(self.pages[n].preview for n in OTHER_TABS)):
            view.refresh_prices()
        self.data_changed(retag=False)

    def _offer_pictures(self) -> None:
        """The first time, offer to download the card pictures: without them no card is recognised."""
        if self.visual_index.count() or self.index_builder.running:
            return
        if not self.settings.get("pictures_offered"):
            self.settings["pictures_offered"] = True
            self._save_settings()
            if messagebox.askyesno("Download the card pictures?",
                                   "The scanner recognises cards by their picture, so it needs a small picture of "
                                   "every Magic card on this PC.\n\nDownload them now? It's free: about 600 MB, "
                                   "20 minutes, once. You can use the app meanwhile, and the newest sets come "
                                   "first.\n\nYou can also do it later with the Download button on the Scan tab, "
                                   "and you can always add cards by name.", parent=self.root):
                self.toggle_index_build()
                return
        self.set_status("To recognise cards, press Download below first (once, about 20 minutes).", "info")

    def show_tab(self, name: str) -> None:
        self.tab.set(name)
        if name in self._stale:
            self._stale.discard(name)
            self.pages[name].refresh()
        for n, page in self.pages.items():
            if n == name:
                page.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 24))
            else:
                page.grid_remove()

    def data_changed(self, retag: bool = True) -> None:
        """Something in the collection, decks or lists changed: refresh what's on screen now, and the other
        tabs when they're opened (with thousands of cards that takes too long for every scan)."""
        self.refresh_recent()
        for name in OTHER_TABS:
            if self.tab.get() == name:
                self._stale.discard(name)
                self.pages[name].refresh()
            else:
                self._stale.add(name)
        self._show_undo()
        if self.card_view.card is not None:
            self._show_owned(self.card_view.card)         # (just added, or undone)
        if retag and hasattr(self, "tagger"):
            # New cards get tagged a few seconds later, so a stack of scans is done in one go.
            if self._tag_job:
                self.root.after_cancel(self._tag_job)
            self._tag_job = self.root.after(5000, self.start_tagging)

    def tags_for(self, name: str) -> list[str]:
        return self.collection.tags_for(name)

    def start_tagging(self) -> None:
        """Tag any untagged cards with Scryfall tags, in the background."""
        self._tag_job = None
        if self.tagger.running or not self.collection.untagged_names():
            return

        def progress(i, total):
            self._post_ui(lambda: self.activity.configure(
                text=f"● Tagging cards with Scryfall tags  {round(100 * i / total)}%", text_color=T.BUSY))

        def work():
            try:
                n = self.tagger.run(progress, self._stop)
                msg, color = (f"✓ Tagged {n} cards", T.OK) if n else ("", T.MUTED)
            except Exception as e:  # offline, Scryfall down ...
                msg, color = f"Tagging paused: {type(e).__name__}", T.ERROR
            if self._stop.is_set():
                return

            def done():
                self.activity.configure(text=msg, text_color=color)
                self.data_changed(retag=False)
                self.card_view.show_tags()
                self.root.after(8000, lambda: self.activity.configure(text=""))
            self._post_ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _key(self, fn, event):
        # Space / Enter only act on the Scan tab, and never while typing.
        if self.tab.get() != "Scan" or isinstance(event.widget, (tk.Entry, tk.Text)):
            return
        fn()

    def ask_new_list(self, parent=None) -> int | None:
        """Make a list (or find the one with that name). Returns its id."""
        res = T.form_dialog(parent or self.root, "New list", [
            {"key": "name", "label": "Name", "placeholder": "e.g. Christmas"}], ok_text="Create")
        if not res:
            return None
        i = self.lists.create(res["name"])
        self.data_changed(retag=False)
        return i

    def pick_list(self, parent=None) -> int | None:
        """Ask which list; a name typed makes a new one."""
        names = [r["name"] for r in self.lists.all()]
        res = T.form_dialog(parent or self.root, "Add to a list", [
            {"key": "list", "label": "List", "kind": "choice", "options": names},
            {"key": "new", "label": "Or a new list", "placeholder": "its name", "required": False}], ok_text="Add")
        return self.lists.create(res["new"] or res["list"]) if res else None

    def _focus_search(self) -> None:
        page = self.pages.get(self.tab.get())
        box = getattr(page, "search", None)
        if box is not None:
            box.focus_set()
            box.select_range(0, "end")

    def set_status(self, text: str, level: str = "info") -> None:
        self.status_text.configure(text=text)
        self.status_dot.configure(text_color={"info": T.MUTED, "ok": T.OK, "busy": T.BUSY, "error": T.ERROR}[level])

    # --------------------------------------------------------- scan tab
    def _build_scan_tab(self) -> ctk.CTkFrame:
        page = ctk.CTkFrame(self.root, fg_color="transparent")
        page.grid_columnconfigure(2, weight=1)
        page.grid_rowconfigure(0, weight=1)

        # Camera + controls
        col = ctk.CTkFrame(page, fg_color="transparent")
        col.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        cam = T.panel(col)
        cam.pack(fill="x")
        self.cam_label = ctk.CTkLabel(cam, text="Starting camera…", text_color=T.MUTED, width=PREVIEW_W,
                                      height=int(PREVIEW_W * 9 / 16), fg_color="#000", corner_radius=T.RADIUS)
        self.cam_label.pack(padx=12, pady=(12, 10))
        # Settings → Advanced: scroll on the picture to zoom, drag to move, double-click for 1x
        for seq, fn in (("<MouseWheel>", self._wheel_zoom), ("<Button-4>", self._wheel_zoom),
                        ("<Button-5>", self._wheel_zoom), ("<ButtonPress-1>", self._drag_start),
                        ("<B1-Motion>", self._drag), ("<ButtonRelease-1>", self._drag_end),
                        ("<Double-Button-1>", lambda e: self._set_zoom(1.0, 0.5, 0.5))):
            self.cam_label.bind(seq, fn)
        self._drag_from = None
        status = ctk.CTkFrame(cam, fg_color="transparent")
        status.pack(fill="x", padx=12, pady=(0, 8))
        # the last picture that was scanned, small, so you can see what the app saw
        self.crop_label = ctk.CTkLabel(status, text="", width=1, height=1)
        self.crop_label.pack(side="right", padx=(6, 8), pady=4)
        self.status_dot = ctk.CTkLabel(status, text="●", text_color=T.MUTED, font=T.F(13))
        self.status_dot.pack(side="left", padx=(2, 6), pady=4)
        self.status_text = ctk.CTkLabel(status, text="Hold a card under the camera on a dark, plain background.",
                                        text_color=T.TEXT, font=T.F(13), anchor="w", justify="left",
                                        wraplength=PREVIEW_W - 60)
        self.status_text.pack(side="left", fill="x", expand=True, pady=4)

        pick = ctk.CTkFrame(cam, fg_color="transparent")
        pick.pack(fill="x", padx=12, pady=(0, 12))
        T.section(pick, "Camera").pack(side="left", padx=(2, 10))
        self.camera_var = tk.StringVar(value=PHONE_LABEL if self.camera.index == PHONE_INDEX
                                       else f"Camera {self.camera.index + 1}")
        self.camera_menu = T.option_menu(pick, [self.camera_var.get()], self.camera_var,
                                         command=self._camera_picked, width=150)
        self.camera_menu.pack(side="left", fill="x", expand=True)
        self.camera_refresh = T.button(pick, "↻", self.find_cameras, width=40)
        self.camera_refresh.pack(side="left", padx=(8, 0))
        self.restart_btn = T.button(pick, "Restart", lambda: self.restart_camera(), width=64)
        self.restart_btn.pack(side="left", padx=(8, 0))
        self.tune_btn = T.button(pick, "Tune", self.start_tuning, width=56)
        self.tune_btn.pack(side="left", padx=(8, 0))
        self.root.after(300, self._find_cameras_once_open)

        ctrl = T.panel(col)
        ctrl.pack(fill="x", pady=(14, 0))
        inner = ctk.CTkFrame(ctrl, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=14)
        inner.grid_columnconfigure((0, 1), weight=1)
        T.button(inner, "Scan now", self.scan_now, primary=True, height=40).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        T.button(inner, "Add by name…", self.manual_lookup, height=40).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.auto_scan = tk.BooleanVar(value=True)
        self.auto_add = tk.BooleanVar(value=False)
        self.foil = tk.BooleanVar(value=False)
        self._foil_by_scan = False            # switched on by the last scan (a card only made in foil)
        sw = ctk.CTkFrame(inner, fg_color="transparent")
        sw.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.auto_scan_sw = T.switch(sw, "Auto-scan", self.auto_scan)
        self.auto_scan_sw.pack(side="left")
        self.auto_add_sw = T.switch(sw, "Auto-add confident", self.auto_add)
        self.auto_add_sw.pack(side="left", padx=18)
        T.switch(sw, "Foil", self.foil).pack(side="left")
        cond = ctk.CTkFrame(inner, fg_color="transparent")
        cond.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        T.section(cond, "Condition").pack(side="left", padx=(0, 12))
        self.condition = tk.StringVar(value="NM")
        T.segmented(cond, CONDITIONS, self.condition).pack(side="left", fill="x", expand=True)
        self._build_helpers(inner).grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        pic = ctk.CTkFrame(inner, fg_color=T.SURFACE, corner_radius=T.RADIUS)
        pic.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.index_btn = T.button(pic, "Download", self.toggle_index_build, primary=True, width=90, height=28)
        self.index_btn.pack(side="right", padx=8, pady=6)
        self.index_label = ctk.CTkLabel(pic, text="", font=T.F(12), text_color=T.TEXT, anchor="w",
                                        justify="left", wraplength=380)
        self.index_label.pack(side="left", fill="x", expand=True, padx=(12, 0), pady=6)
        self._show_index_state()

        # Result
        card = self._result_panel = T.panel(page, width=300)
        card.grid(row=0, column=1, sticky="ns", padx=10)
        card.pack_propagate(False)
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)
        self.card_view = CardView(body, self.scryfall, image_size=(250, 348), prices=self.prices,
                                  empty_text="No card yet\n\nScan a card to see it here", tags_for=self.tags_for)
        self.card_view.pack(fill="both", expand=True)
        self.add_btn = T.button(body, "Add to collection", self.add_current, primary=True, height=40)
        self.add_btn.pack(side="bottom", fill="x", pady=(10, 0), before=self.card_view)   # (always in view)
        self.sets_row = ctk.CTkFrame(body, fg_color="transparent", height=28)     # the card's other printings
        self.sets_row.pack(side="bottom", fill="x", pady=(8, 0), before=self.card_view)
        self._sets_for = None
        self.have_label = ctk.CTkLabel(body, text="", font=T.F(12), text_color=T.MUTED, anchor="w",
                                       justify="left", wraplength=260)             # "You have 3: Main 2, …"
        self.have_label.pack(side="bottom", fill="x", pady=(6, 0), before=self.card_view)
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(8, 0), before=self.add_btn)
        row.grid_columnconfigure((0, 1), weight=1)
        T.button(row, "Other printing", self.choose_printing).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        T.button(row, "Scryfall ↗", self.open_scryfall).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Where scanned cards go: binder, mode, scan list / recently added
        rec = T.panel(page)
        rec.grid(row=0, column=2, sticky="nsew", padx=(10, 0))
        rb = ctk.CTkFrame(rec, fg_color="transparent")
        rb.pack(fill="both", expand=True, padx=18, pady=18)
        T.title(rb, "Adding to").pack(anchor="w")
        brow = ctk.CTkFrame(rb, fg_color="transparent")
        brow.pack(fill="x", pady=(10, 0))
        self.target_binder = tk.StringVar(value="Main")
        self.binder_menu = T.option_menu(brow, ["Main"], self.target_binder,
                                         command=lambda _: self.data_changed(retag=False), width=120)
        T.button(brow, "+ Binder", self.pages_new_binder, width=80).pack(side="right", padx=(8, 0))
        self.binder_menu.pack(side="left", fill="x", expand=True)
        mrow = ctk.CTkFrame(rb, fg_color="transparent")
        mrow.pack(fill="x", pady=(10, 0))
        saved = self.settings.get("scan_mode")
        self.scan_mode = tk.StringVar(value=saved if saved in MODES else ONE_BY_ONE)
        T.segmented(mrow, MODES, self.scan_mode, command=self._mode_changed,
                    height=32).pack(side="left", fill="x", expand=True)
        self._mode_row = mrow
        stats = self._binder_stats = ctk.CTkFrame(rb, fg_color="transparent")
        stats.pack(fill="x", pady=(14, 0))
        self.recent_tiles = T.stat_row(stats, [("total", "Cards in binder", T.TEXT), ("value", "Value", T.OK)])

        vrow = ctk.CTkFrame(rb, fg_color="transparent")
        vrow.pack(fill="x", pady=(16, 6))
        self.view = tk.StringVar(value=LIST_VIEW)
        T.segmented(vrow, [LIST_VIEW, RECENT_VIEW, HISTORY_VIEW], self.view, command=lambda _: self._show_view(),
                    height=28).pack(side="left")
        self.list_count = ctk.CTkLabel(vrow, text="", font=T.F(12), text_color=T.MUTED)
        self.list_count.pack(side="right")
        holder = ctk.CTkFrame(rb, fg_color="transparent")
        holder.pack(fill="both", expand=True)

        # scan list: cards waiting to be checked and added
        self.list_frame = ctk.CTkFrame(holder, fg_color="transparent")
        self._build_trade_bar(self.list_frame)
        self.list_table = T.Table(self.list_frame, [
            ("flag", "", 26, "center", False), ("qty", "Qty", 40, "center", False),
            ("name", "Name", 140, "w", True), ("set", "Set", 46, "center", False),
            ("foil", "✦", 26, "center", False), ("price", self.prices.code, 58, "e", False)], multi=True)
        self.list_table.pack(fill="both", expand=True)
        self.list_table.on_select(self._list_selected)
        self.list_table.tree.bind("<Delete>", lambda e: self._list_remove())
        self.list_table.tree.bind("<BackSpace>", lambda e: self._list_remove())
        row = T.WrapRow(self.list_frame)
        la = row.left
        T.button(la, "−", lambda: self._list_bump(-1), width=36).pack(side="left")
        T.button(la, "+", lambda: self._list_bump(1), width=36).pack(side="left", padx=5)
        T.button(la, "✦ Foil", self._list_foil, width=62).pack(side="left")
        T.button(la, "Fix…", self._list_fix, width=50).pack(side="left", padx=5)
        T.button(row.right, "Remove", self._list_remove, danger=True, width=70).pack(side="left", padx=(0, 5))
        T.button(row.right, "Clear", self._list_clear, width=56).pack(side="right")
        self.add_all_btn = T.button(self.list_frame, "Add all", self.add_all, primary=True, height=40)
        self.add_all_btn.pack(side="bottom", fill="x", pady=(8, 0), before=self.list_table)   # (always in view)
        row.pack(side="bottom", fill="x", pady=(10, 0), before=self.add_all_btn)

        # recently added to the collection
        self.recent_frame = ctk.CTkFrame(holder, fg_color="transparent")
        self.recent = T.Table(self.recent_frame, [("qty", "Qty", 40, "center", False), ("name", "Name", 150, "w", True),
                                                  ("set", "Set", 48, "center", False),
                                                  ("price", self.prices.code, 60, "e", False)])
        self.recent.pack(fill="both", expand=True)
        acts = ctk.CTkFrame(self.recent_frame, fg_color="transparent")
        acts.pack(side="bottom", fill="x", pady=(10, 0), before=self.recent)
        T.button(acts, "−", lambda: self._recent_bump(-1), width=40).pack(side="left")
        T.button(acts, "+", lambda: self._recent_bump(1), width=40).pack(side="left", padx=6)
        self.undo_btn = T.button(acts, "Undo", self._undo_last, width=80)
        self.undo_btn.pack(side="right")
        # scan history: the last cards scanned, with what the camera saw
        self.history_frame = ctk.CTkFrame(holder, fg_color="transparent")
        self.history_table = T.Table(self.history_frame, [("time", "When", 52, "w", False),
                                                          ("name", "Read as", 150, "w", True),
                                                          ("set", "Set", 48, "center", False)])
        self.history_table.pack(fill="both", expand=True)
        self.history_table.on_select(self._history_selected)
        hrow = ctk.CTkFrame(self.history_frame, fg_color="transparent")
        hrow.pack(side="bottom", fill="x", pady=(10, 0), before=self.history_table)
        self.history_photo = ctk.CTkLabel(hrow, text="", width=60, height=84, fg_color=T.SURFACE,
                                          corner_radius=T.RADIUS)
        self.history_photo.pack(side="left")
        self.history_how = ctk.CTkLabel(hrow, text="Pick a scan to see the photo and the card again.",
                                        font=T.F(11), text_color=T.MUTED, justify="left", anchor="w", wraplength=170)
        self.history_how.pack(side="left", fill="x", expand=True, padx=10)
        self.view.set(LIST_VIEW if self._keep_scanning() or len(self.scan_list) else RECENT_VIEW)
        self._show_view()
        self._mode_changed(self.scan_mode.get(), startup=True)
        return page

    def _binder_id(self) -> int:
        for b in self.collection.binders():
            if b["name"] == self.target_binder.get():
                return b["id"]
        return MAIN_BINDER

    def refresh_recent(self) -> None:
        names = [b["name"] for b in self.collection.binders()]
        self.binder_menu.configure(values=names)
        if self.target_binder.get() not in names:
            self.target_binder.set("Main")
        bid = self._binder_id()
        keep = self.recent.selected()
        self.recent.clear()
        for r in self.collection.list(sort="added", binder_id=bid, limit=200):
            price = self.prices.number(r["unit_price"])
            self.recent.add(r["id"], (r["quantity"], r["name"] + ("  ✦" if r["foil"] else ""), r["set_code"], price))
        if keep:
            self.recent.select(keep)
        _, total, value = self.collection.totals(bid)
        self.recent_tiles["total"].set(f"{total:,}")
        self.recent_tiles["value"].set(self.prices.money(value))
        self.refresh_list()

    # ------------------------------------------------------- scan list
    def _show_view(self) -> None:
        frames = {LIST_VIEW: self.list_frame, RECENT_VIEW: self.recent_frame, HISTORY_VIEW: self.history_frame}
        for name, frame in frames.items():
            if name != self.view.get():
                frame.pack_forget()
        frames.get(self.view.get(), self.recent_frame).pack(fill="both", expand=True)
        if self.view.get() == HISTORY_VIEW:
            self._refresh_history()

    # ------------------------------------------------------- scan history
    def _note_scan(self, card: dict, reading: CardReading | None) -> None:
        how = f"Picture match · {reading.confidence} confidence" if reading else ""
        self.history.add(self._scan_photo, card, how)
        if self.view.get() == HISTORY_VIEW:
            self._refresh_history()

    def _refresh_history(self) -> None:
        keep = self.history_table.selected()
        self.history_table.clear()
        today = time.strftime("%Y-%m-%d")
        for s in reversed(self.history.entries):
            t = time.localtime(s.at)
            when = time.strftime("%H:%M" if time.strftime("%Y-%m-%d", t) == today else "%d %b", t)
            self.history_table.add(s.id, (when, s.card.get("name", "?"), (s.card.get("set") or "").upper()))
        if keep:
            self.history_table.reselect([keep])      # (not a click: the card just scanned stays up)

    def _history_selected(self) -> None:
        s = self.history.get(self.history_table.selected() or "")
        if not s:
            return
        path = self.history.photo_path(s)
        try:
            with Image.open(path) as pic:
                pic.thumbnail((60, 84))
                small = T.rounded(pic, 4, bg=T.PANEL)
        except (OSError, ValueError, AttributeError, TypeError):      # (no photo, or damaged)
            small = Image.new("RGB", (60, 84), T.SURFACE)
        self._set_image(self.history_photo, "history", small)
        when = time.strftime("%d %b %H:%M", time.localtime(s.at))
        self.history_how.configure(text=f"{when} · {s.how or 'Scanned'}.\nShown again on the left: add it, or "
                                        "pick another printing if it was wrong.")
        self.current_entry, self.current_reading = None, None
        self.current_card = dict(s.card)
        self.card_view.show(self.current_card, f"From the scan history ({when})")
        self._show_owned(self.current_card)
        self._show_sets(self.current_card)

    def _mode_changed(self, mode: str, startup: bool = False) -> None:
        keep = mode in (KEEP_SCANNING, TRADE)
        if self.trading != (mode == TRADE):
            self.trading = mode == TRADE
            if not startup:
                self._forget_list_card()
        if self.trading:
            self.trade_bar.pack(fill="x", before=self.list_table)
            self._binder_stats.pack_forget()          # (room for both sides' totals)
        else:
            self._binder_stats.pack(fill="x", pady=(14, 0), after=self._mode_row)
            self.trade_bar.pack_forget()
        if keep:
            self.auto_scan.set(True)
        self.auto_scan_sw.configure(state="disabled" if keep else "normal")
        self.auto_add_sw.configure(state="disabled" if keep else "normal")
        self.add_btn.configure(text="Add to trade" if self.trading else "Add to scan list" if keep else "Add to collection")
        if keep:
            self.view.set(LIST_VIEW)
            self._show_view()
        if not startup:
            self.settings["scan_mode"] = mode
            self._save_settings()
            self.refresh_list([])
            self.set_status("Trade: scan the cards you give, switch to Their cards, and scan what you get."
                            if self.trading else "Keep scanning: swap cards under the camera one after another. Each card goes into "
                            "the scan list; check it, then press Add all." if keep else
                            "One at a time: press Enter (or Add to collection) for each card.", "info")
        elif len(self.scan_list):
            self.root.after(1200, lambda: self.set_status(
                "The trade from last time is still here." if self.trading else
                f"{self.scan_list.copies} scanned cards from last time are waiting in the scan list.", "info"))

    def _keep_scanning(self) -> bool:
        return self.scan_mode.get() in (KEEP_SCANNING, TRADE)

    def refresh_list(self, select: list[int] | None = None) -> None:
        keep = select if select is not None else [int(i) for i in self.list_table.selected_all()]
        self.list_table.clear()
        for e in reversed(self.scan_list.entries):        # newest first
            self.list_table.add(e.id, ("⚠" if e.unsure else "", e.quantity, e.name.split(" // ")[0],
                                       (e.card.get("set") or "").upper(), "✦" if e.foil else "",
                                       self.prices.number(self._entry_price(e))), tags=("warn",) if e.unsure else ())
        self.list_table.reselect(keep)
        n, unsure = self.scan_list.copies, sum(e.quantity for e in self.scan_list.entries if e.unsure)
        self.list_count.configure(text=(f"{n} card{'s' if n != 1 else ''}" + (f" · ⚠ {unsure} to check" if unsure else ""))
                                  if n else "empty")
        if self.trading:
            self._show_trade()
            return
        total = sum(e.quantity * (self._entry_price(e) or 0) for e in self.scan_list.entries)
        self.add_all_btn.configure(
            text=f"Add all {n} to {self.target_binder.get()}  ·  {self.prices.money(total)}" if n else "Add all",
            state="normal" if n else "disabled")

    def _list_name(self) -> str:
        return self.trade_side.get() if self.trading else "In the scan list"

    def _list_ids(self) -> list[int]:
        return [int(i) for i in self.list_table.selected_all()]

    def _list_selected(self) -> None:
        ids = self._list_ids()
        if len(ids) != 1:
            return
        e = self.scan_list.get(ids[0])
        if not e:
            return
        note = f"{self._list_name()}: {e.quantity}×" + (" foil" if e.foil else "") + f", {e.condition}."
        if e.unsure:
            note += "\n⚠ The scanner wasn't sure. Check the card and printing; use Fix… or Other printing if wrong."
        self.current_card, self.current_reading = e.card, None
        self.current_entry = e.id
        self.card_view.show(e.card, note)
        self._show_owned(e.card)
        self._show_sets(e.card)

    def _list_bump(self, delta: int) -> None:
        for i in self._list_ids():
            self.scan_list.bump(i, delta)
        self._after_list_edit()

    def _list_foil(self) -> None:
        ids = self._list_ids()
        entries = [self.scan_list.get(i) for i in ids]
        turn_on = not all(e.foil for e in entries if e)
        sel = [self.scan_list.update(i, foil=turn_on) for i in ids]
        self._after_list_edit([e.id for e in sel if e])

    def _list_remove(self) -> None:
        ids = self._list_ids()
        if not ids:
            return
        for i in ids:
            self.scan_list.remove(i)
        self._after_list_edit([])
        self.set_status(f"Removed {len(ids)} from the {'trade' if self.trading else 'scan list'}.", "info")

    def _list_clear(self) -> None:
        if not len(self.scan_list):
            return
        if messagebox.askyesno(
                "Clear", f"Remove all {self.scan_list.copies} cards from "
                f"{self.trade_side.get().lower() if self.trading else 'the scan list'}?\n\n"
                "Your collection doesn't change.", parent=self.root):
            self.scan_list.clear()
            self._after_list_edit([])

    def _list_fix(self) -> None:
        ids = self._list_ids()
        if len(ids) != 1:
            self.set_status("Select one card in the scan list to fix.", "info")
            return
        e = self.scan_list.get(ids[0])
        res = T.form_dialog(self.root, "Fix this card", [
            {"key": "name", "label": "What card is it really?", "default": e.name.split(" // ")[0]},
            {"key": "set", "label": "Set code (optional)", "placeholder": "e.g. C21", "required": False}],
            ok_text="Find")
        if not res:
            return
        card = self._find_by_name(res)
        if not card:
            return
        new = self.scan_list.update(e.id, card=card)
        self._after_list_edit([new.id])
        self.set_status(f"Changed to {card['name']} ({card.get('set', '').upper()}).", "ok")

    def _after_list_edit(self, select: list[int] | None = None) -> None:
        if self.current_entry is not None and not self.scan_list.get(self.current_entry):
            self.current_entry = None
            self.current_card = None
            self.card_view.clear("Removed from the list")
            self._show_owned(None)
            self._show_sets(None)
        self.refresh_list(select)
        if (select and len(select) == 1) or self._list_ids() == [self.current_entry]:
            self._list_selected()

    def add_all(self) -> None:
        if self.trading:
            self.finish_trade()
            return
        if not len(self.scan_list):
            return
        unsure = sum(e.quantity for e in self.scan_list.entries if e.unsure)
        if unsure and not messagebox.askyesno(
                "Add all", f"{unsure} card{'s are' if unsure > 1 else ' is'} marked ⚠ because the scanner wasn't "
                f"sure.\n\nAdd {'them' if unsure > 1 else 'it'} anyway? (Click a card to check it.)", parent=self.root):
            return
        binder = self.target_binder.get()
        n = self.scan_list.add_all_to(self.collection, self._binder_id())
        self.current_entry = None
        self.set_status(f"Added {n} card{'s' if n != 1 else ''} to {binder}.", "ok")
        self.data_changed()

    def _to_list(self, card: dict, reading: CardReading | None, swap: bool = False) -> None:
        """Keep scanning or Trade: put a recognised card in the list."""
        foil = self.foil.get() or bool(reading and reading.foil)
        key = (card.get("id"), foil)
        if swap and key == self._last_listed:
            # a re-read of the card that is still there, not a new one
            self.set_status(f"Still {card['name']}. Slide in the next card, or lift this one away to scan "
                            "another copy.", "info")
            return
        e = self.scan_list.add(card, foil=foil, condition=self.condition.get(),
                               confidence=reading.confidence if reading else "high")
        self._last_listed = key
        self.view.set(LIST_VIEW)
        self._show_view()
        self.refresh_list([e.id])
        self.current_entry = e.id
        self._list_selected()
        n = self.scan_list.copies
        msg = (f"{card['name']}{' (foil)' if foil else ''} → {self.trade_side.get().lower() if self.trading else 'scan list'} "
               f"({n} card{'' if n == 1 else 's'}).")
        if e.unsure:
            self.set_status("⚠ " + msg + " Not sure about this one: check it in the list.", "busy")
            self.sounds.play("check")
        else:
            self.set_status(msg + " Next card!", "ok")
            self.sounds.play("added")

    def pages_new_binder(self) -> None:
        res = T.form_dialog(self.root, "New binder", [
            {"key": "name", "label": "Name", "placeholder": "e.g. Trade, Rares"}], ok_text="Create")
        if res:
            try:
                self.collection.add_binder(res["name"])
            except Exception:
                messagebox.showerror("Binder", f"A binder called “{res['name']}” already exists.")
                return
            self.target_binder.set(res["name"])
            self.data_changed()

    def _recent_bump(self, delta: int) -> None:
        iid = self.recent.selected()
        if iid:
            self.collection.change_quantity(int(iid), delta)
            self.data_changed()

    def _undo_last(self) -> None:
        """Undo the last change to the collection (up to 20, one at a time; also Ctrl+Z)."""
        if not self.collection.can_undo():
            self.set_status("Nothing to undo.", "info")
            return
        what = self.collection.undo_last()
        if what:
            left = self.collection.can_undo()
            self.set_status(f"Undid {what}." + (f" Next undo: {left}." if left else ""), "info")
        else:
            self.set_status("That can't be undone any more: it was changed again since.", "error")
        self.data_changed()
        self._show_undo()

    def _show_undo(self) -> None:
        try:
            self.undo_btn.configure(state="normal" if self.collection.can_undo() else "disabled")
        except (AttributeError, tk.TclError):
            pass

    # ------------------------------------------------------- settings
    def _load_settings(self) -> dict:
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return clean_settings(data)

    def _save_settings(self) -> None:
        try:
            tmp = self.settings_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
            tmp.replace(self.settings_path)
        except OSError:
            pass

    def _starting_camera(self, asked: int | None) -> int:
        """--camera wins; otherwise the camera picked last time (found by name if it moved)."""
        if asked is not None:
            return asked
        name, index = self.settings.get("camera_name"), self.settings.get("camera")
        if name:
            for i, n in camera_names().items():
                if n == name:
                    return i
        return index if isinstance(index, int) and 0 <= index < 64 else 0

    # ------------------------------------------------------- camera choice
    def _open_first_camera(self, index: int, stand_in) -> None:
        """(background) The camera used last time, opened as the window starts."""
        try:
            name = camera_names().get(index)
            cam = Camera(index, self._tuning_for(name), self._manual_for(name, index))
        except Exception:
            crashlog.write("camera", *sys.exc_info())
            cam = _NoCamera(index)
        if self.camera is not stand_in:          # (another camera was picked meanwhile)
            cam.release()
            return
        self._post_ui(lambda: self._first_camera_open(cam, stand_in))

    def _first_camera_open(self, cam, stand_in) -> None:
        if self.camera is not stand_in:
            cam.release()
            return
        self.camera = cam
        self._feed_ok = time.monotonic()
        if not cam.is_open() and not isinstance(cam, _NoCamera):
            self.set_status("This camera isn't working. Pick another one in the Camera menu below.", "error")

    def _find_cameras_once_open(self) -> None:
        """The other cameras are looked for once the first is open (not while it's opening: some
        webcams can't be opened twice at the same time)."""
        opening = getattr(self, "_opening", None)
        if opening is not None and opening.is_alive():
            self.root.after(200, self._find_cameras_once_open)
            return
        self.find_cameras()

    def find_cameras(self) -> None:
        """List working cameras in the background and fill the Camera menu."""
        self.camera_refresh.configure(state="disabled")
        current = self.camera.index if self.camera.is_open() else None

        def work():
            try:
                cams = list_cameras(in_use=current)
            except Exception:
                cams = []
            self._post_ui(lambda: self._show_cameras(cams))

        threading.Thread(target=work, daemon=True).start()

    def _show_cameras(self, cams: list[tuple[int, str]]) -> None:
        self.camera_refresh.configure(state="normal")
        self._camera_choices = {label: i for i, label in cams}
        labels = list(self._camera_choices) + [PHONE_LABEL]
        self.camera_menu.configure(values=labels)
        mine = PHONE_LABEL if self.camera.index == PHONE_INDEX else \
            next((label for label, i in self._camera_choices.items() if i == self.camera.index), None)
        if mine:
            self.camera_var.set(mine)
        elif not self.camera.is_open():
            self.camera_var.set("Pick a camera…" if cams else "No cameras found")

    def _camera_picked(self, label: str) -> None:
        if label == PHONE_LABEL:
            self.ask_phone()
            return
        index = self._camera_choices.get(label)
        if index is None or (index == self.camera.index and self.camera.is_open()):
            return
        self.select_camera(index, label)

    def select_camera(self, index: int, label: str | None = None) -> None:
        """Switch to another camera. Opening one can take a second, so it's done in the background."""
        self.camera_menu.configure(state="disabled")
        self.set_status(f"Switching to {label or f'camera {index + 1}'}…", "busy")
        old = self.camera

        def work():
            opening = getattr(self, "_opening", None)
            if opening is not None:
                opening.join(timeout=20)     # (some webcams can't be opened twice at once)
            old.release()
            name = camera_names().get(index) or label
            cam = Camera(index, self._tuning_for(name), self._manual_for(name, index))
            self._post_ui(lambda: self._camera_ready(cam, label))

        self.camera = _NoCamera(index)   # nothing is read while the switch happens
        self.last_frame = self.last_corners = None
        self.stable = 0
        threading.Thread(target=work, daemon=True).start()

    def _camera_ready(self, cam, label: str | None) -> None:
        self.camera = cam
        self.camera_menu.configure(state="normal")
        if isinstance(cam, PhoneCamera):
            self.camera_var.set(PHONE_LABEL)
            if cam.is_open():
                self.settings.update(camera_source="phone", camera_url=cam.url, camera_name="Phone camera")
                self._save_settings()
                note, self._restart_note = self._restart_note, None
                self.set_status(note or "Phone connected. Point it down at the card from about 25 cm.",
                                "busy" if note else "ok")
                self._remind_failure()
            else:
                self.set_status("Couldn't reach the phone. Is the camera app running, and are the phone "
                                "and this PC on the same Wi-Fi? Check the address in Camera → Phone camera.",
                                "error")
            return
        if cam.is_open():
            self.settings.update(camera=cam.index, camera_name=camera_names().get(cam.index) or label,
                                 camera_source="webcam")
            self._save_settings()
            note, self._restart_note = self._restart_note, None
            self.set_status(note or "Hold a card under the camera on a dark, plain background.",
                            "busy" if note else "info")
            self._remind_failure()
        else:
            self.set_status("That camera didn't start. It may be in use by another program.", "error")

    # -------------------------------------------------------- phone camera
    def ask_phone(self) -> None:
        """Ask for the phone camera app's video address, then connect."""
        win = ctk.CTkToplevel(self.root)
        win.title("Use your phone as the camera")
        win.configure(fg_color=T.BG)
        T.keep_on_screen(win)
        win.resizable(False, False)
        win.transient(self.root)
        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)
        T.title(body, "Use your phone as the camera", 17).pack(anchor="w")
        ctk.CTkLabel(body, justify="left", anchor="w", wraplength=470, font=T.F(12), text_color=T.MUTED, text=(
            "Phones take much sharper pictures than most webcams.\n\n"
            "1. Install a free camera-streaming app on the phone:\n"
            "    Android: IP Webcam    iPhone: an \"IP camera\" app that shows a video address\n"
            "    (DroidCam works on both: its PC program makes the phone a normal webcam instead)\n"
            "2. Put the phone and this PC on the same Wi-Fi, and start the app's camera.\n"
            "3. Type the address the app shows, e.g. 192.168.1.20:8080, below.\n\n"
            "Mount the phone pointing straight down at the card, about 25 cm above it."
        )).pack(fill="x", pady=(6, 12))
        T.section(body, "The app's video address").pack(anchor="w", pady=(0, 4))
        entry = T.entry(body, "e.g. 192.168.1.20:8080", width=470)
        entry.pack(fill="x")
        if self.settings.get("camera_url"):
            entry.insert(0, self.settings["camera_url"])
        err = ctk.CTkLabel(body, text="", font=T.F(12), text_color=T.ERROR, anchor="w")
        err.pack(fill="x", pady=(4, 0))

        def go(_=None):
            url = phone_url(entry.get())
            if not url:
                err.configure(text="That isn't a video address. It looks like 192.168.1.20:8080 or "
                                   "http://192.168.1.20:8080/video")
                return
            win.destroy()
            self.select_phone(url)

        def cancel(_=None):
            win.destroy()
            self._show_cameras([(i, label) for label, i in self._camera_choices.items()])

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", pady=(14, 0))
        T.button(row, "Connect", go, primary=True, width=120).pack(side="right")
        T.button(row, "Cancel", cancel, width=100).pack(side="right", padx=8)
        win.bind("<Return>", go)
        win.bind("<Escape>", cancel)
        win.protocol("WM_DELETE_WINDOW", cancel)
        win.after(100, lambda: (win.grab_set(), entry.focus_set()))

    def select_phone(self, url: str) -> None:
        self.camera_menu.configure(state="disabled")
        self.camera_var.set(PHONE_LABEL)
        self.set_status("Connecting to the phone…", "busy")
        old = self.camera

        def work():
            old.release()
            cam = PhoneCamera(url)
            self._post_ui(lambda: self._camera_ready(cam, PHONE_LABEL))

        self.camera = _NoCamera(PHONE_INDEX)
        self.last_frame = self.last_corners = None
        self.stable = 0
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------- camera tuning
    def _camera_key(self) -> str:
        return self.settings.get("camera_name") or f"camera {self.camera.index}"

    def _tuning_for(self, name: str | None) -> dict | None:
        return (self.settings.get("camera_tuning") or {}).get(name or "")

    # ------------------------------------------- advanced: webcam controls and picture
    def _manual_for(self, name: str | None, index: int | None = None) -> dict | None:
        """Webcam controls set by hand for this webcam (only while advanced settings are on)."""
        if not self.settings.get("advanced"):
            return None
        saved = self.settings.get("camera_manual") or {}
        return saved.get(name or "") or (saved.get(f"camera {index}") if index is not None else None)

    def _picture(self) -> dict:
        return (self.settings.get("picture") or {}) if self.settings.get("advanced") else {}

    def _picture_changed(self) -> None:
        pic = self._picture()
        self._tone = tone_table(pic.get("brightness", 0), pic.get("contrast", 100))
        zoom = min(max(float(pic.get("zoom", 1.0)), 1.0), MAX_ZOOM)
        self._zoom = (zoom, *clamp_centre(zoom, pic.get("zoom_x", 0.5), pic.get("zoom_y", 0.5)))
        self.recent_crops.clear()
        self.stable = 0

    def _warp(self, frame):
        """The card, straightened, with the picture options from Settings → Advanced."""
        pic = self._picture()
        crop = warp_card(frame, self.last_corners.astype("float32"), upscale=bool(pic.get("upscale")))
        return sharpen(crop, pic.get("sharpen", 0))

    def set_advanced(self, on: bool) -> None:
        """Advanced settings on: the hand-set webcam controls and picture options apply.
        Off: everything goes back to how the app normally works."""
        if on == bool(self.settings.get("advanced")):
            return
        manual = (self.settings.get("camera_manual") or {}).get(self._camera_key()) or {}
        self.settings["advanced"] = bool(on)
        self._save_settings()
        if hasattr(self.camera, "set_control") and self.camera.is_open():
            if on:
                self.camera.apply_manual(manual)
            else:
                self._restore_controls(manual)
        self._picture_changed()

    def set_manual_control(self, key: str, value=None, auto=None):
        """Change one webcam control now and keep it for this webcam. Returns what it took."""
        cam = self.camera
        if not hasattr(cam, "set_control") or not cam.is_open():
            return None
        manual = self.settings.setdefault("camera_manual", {}).setdefault(self._camera_key(), {})
        originals = manual.setdefault("_original", {})
        if key not in originals:               # so "Reset" can put the webcam back as it was
            was, was_auto = cam.control(key)
            originals[key] = was
            if was_auto is not None:
                originals[key + "_auto"] = was_auto
        got = cam.set_control(key, value, auto)
        if auto is not None:
            manual[key + "_auto"] = bool(auto)
        if value is not None:
            manual[key] = value if got is None else got
            if key + "_auto" in originals:
                manual[key + "_auto"] = False
        self._save_settings()
        self.stable = 0
        self.recent_crops.clear()
        return got

    def _restore_controls(self, manual: dict) -> None:
        """Put back the values the webcam had before they were set by hand."""
        originals = manual.get("_original") or {}
        for key in {k[:-5] if k.endswith("_auto") else k for k in originals}:
            if originals.get(key + "_auto"):
                self.camera.set_control(key, auto=True)
            elif originals.get(key) is not None:
                self.camera.set_control(key, originals[key])

    def reset_manual_controls(self) -> None:
        """Put this webcam back the way it was before anything was set by hand."""
        saved = self.settings.get("camera_manual") or {}
        manual = saved.pop(self._camera_key(), None) or {}
        self._save_settings()
        if hasattr(self.camera, "set_control") and self.camera.is_open():
            self._restore_controls(manual)
        self.stable = 0

    # ---------------------------------------------------------- software zoom
    def _set_zoom(self, zoom: float, cx: float, cy: float, save: bool = True) -> None:
        if not self.settings.get("advanced"):
            return
        zoom = min(max(zoom, 1.0), MAX_ZOOM)
        if zoom < 1.05:
            zoom, cx, cy = 1.0, 0.5, 0.5
        cx, cy = clamp_centre(zoom, cx, cy)
        pic = self.settings.setdefault("picture", {})
        pic.update(zoom=round(zoom, 2), zoom_x=round(cx, 4), zoom_y=round(cy, 4))
        if save:
            self._save_settings()
        self._picture_changed()
        win = getattr(self, "_settings_window", None)
        if win is not None:
            win.show_zoom()

    def _wheel_zoom(self, e) -> None:
        zoom, cx, cy = self._zoom
        new = zoom * 1.25 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else zoom / 1.25
        new = min(max(new, 1.0), MAX_ZOOM)
        # keep the spot under the mouse where it is
        w, h = max(e.widget.winfo_width(), 1), max(e.widget.winfo_height(), 1)
        fx, fy = min(max(e.x / w, 0.0), 1.0), min(max(e.y / h, 0.0), 1.0)
        px, py = cx + (fx - 0.5) / zoom, cy + (fy - 0.5) / zoom
        self._set_zoom(new, px - (fx - 0.5) / new, py - (fy - 0.5) / new)

    def _drag_start(self, e) -> None:
        self._drag_from = (e.x, e.y, *self._zoom) if self._zoom[0] > 1 else None

    def _drag(self, e) -> None:
        if self._drag_from is None:
            return
        x0, y0, zoom, cx, cy = self._drag_from
        w, h = max(e.widget.winfo_width(), 1), max(e.widget.winfo_height(), 1)
        self._set_zoom(zoom, cx - (e.x - x0) / w / zoom, cy - (e.y - y0) / h / zoom, save=False)

    def _drag_end(self, e) -> None:
        if self._drag_from is not None:
            self._drag_from = None
            self._save_settings()

    def set_picture(self, **changes) -> None:
        self.settings.setdefault("picture", {}).update(changes)
        self._save_settings()
        self._picture_changed()

    def _needs_tuning(self) -> bool:
        manual = self._manual_for(self._camera_key(), self.camera.index) or {}
        set_by_hand = any(manual.get(k) is not None for k in ("exposure", "focus"))
        return (self.camera.is_open() and hasattr(self.camera, "cap") and not set_by_hand
                and self._camera_key() not in (self.settings.get("camera_tuning") or {}))

    def start_tuning(self, auto: bool = False) -> None:
        if self.tuner is not None or not self.camera.is_open():
            return
        if not hasattr(self.camera, "cap"):
            if not auto:
                self.set_status("A phone camera is tuned in its own app (focus, exposure), not here.", "info")
            return
        self.tuner = CameraTuner(self.camera)
        self.tune_btn.configure(state="disabled")
        self.set_status(("First scan with this camera: " if auto else "") + self.tuner.message, "busy")

    def _tune_step(self, frame) -> None:
        crop = self._warp(frame) if self.last_corners is not None else None
        self.tuner.feed(crop)
        if not self.tuner.done:
            self.set_status(self.tuner.message, "busy")
            return
        tuner, self.tuner = self.tuner, None
        self.tune_btn.configure(state="normal")
        if not tuner.failed:
            self.settings.setdefault("camera_tuning", {})[self._camera_key()] = tuner.result
            manual = (self.settings.get("camera_manual") or {}).get(self._camera_key())
            for k in ("exposure", "exposure_auto", "focus", "focus_auto"):   # tuning replaces them
                (manual or {}).pop(k, None)
            self._save_settings()
        self.set_status(tuner.summary, "error" if tuner.failed else "ok")
        self.stable = 0          # start the scan afresh with the new settings

    # ------------------------------------------------------- picture index
    def _show_index_state(self, progress: str | None = None) -> None:
        n = self.visual_index.count()
        if self.index_builder.running:
            self.index_label.configure(text=progress or "Building the picture index…")
            self.index_btn.configure(text="Pause", fg_color=T.SURFACE, text_color=T.TEXT)
        elif self.visual_index.meta("complete") and self.visual_index.needs_pictures():
            # built by an older version: fingerprints only
            self.index_label.configure(
                text=f"Picture matching: {n:,} cards. Update to keep their pictures on this PC: faster, surer "
                     "and offline (about 600 MB, 20 minutes).")
            self.index_btn.configure(text="Update", fg_color=T.ACCENT, text_color=T.ACCENT_TEXT)
        elif self.visual_index.meta("complete"):
            self.index_label.configure(text=f"Picture matching ready: {n:,} cards on this PC.")
            self.index_btn.configure(text="Update", fg_color=T.SURFACE, text_color=T.TEXT)
        else:
            started = f" ({n:,} done so far)" if n > 50 else ""
            self.index_label.configure(
                text="Cards are recognised by their picture, so the app needs every card's picture on this PC. "
                     f"Download once: about 600 MB, 20 minutes{started}.")
            self.index_btn.configure(text="Resume" if n > 50 else "Download", fg_color=T.ACCENT, text_color=T.ACCENT_TEXT)

    def _maybe_update_index(self) -> None:
        """Once a week, quietly add pictures of newly released cards."""
        done = self.visual_index.meta("complete")
        try:
            age_days = (time.time() - time.mktime(time.strptime(done, "%Y-%m-%d"))) / 86400 if done else 0
        except ValueError:
            age_days = 0
        if done and age_days > 7 and not self.index_builder.running and not self.visual_index.needs_pictures():
            # (an older index without the pictures is only brought up to date when you press Update)
            self.toggle_index_build()

    def toggle_index_build(self) -> None:
        if self.index_builder.running:
            self._index_stop.set()
            self.index_label.configure(text="Pausing…")
            return
        self._index_stop = threading.Event()
        stop = self._index_stop
        started = time.monotonic()

        def progress(done: int, total: int) -> None:
            elapsed = time.monotonic() - started
            eta = ""
            if done > 500 and total:
                left = elapsed / done * (total - done)
                eta = f" · about {max(1, round(left / 60))} min left"
            text = f"Building the picture index: {done:,} of {total:,} cards{eta}. You can keep scanning."
            self._post_ui(lambda: self._show_index_state(text))

        def work():
            try:
                self.index_builder.run(progress, stop)
                msg = None
            except Exception as e:
                msg = f"Picture index paused: {e}"
            self._post_ui(lambda: (self._show_index_state(), msg and self.index_label.configure(text=msg)))

        self.index_builder.running = True
        self._show_index_state("Building the picture index: starting…")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------- camera loop
    def tick(self) -> None:
        # Whatever goes wrong in one frame, the camera loop must keep running.
        try:
            self._tick()
        except Exception:
            crashlog.write("camera loop", *sys.exc_info())
            now = time.monotonic()
            if now - getattr(self, "_last_loop_error", 0) > 10:
                self._last_loop_error = now
                self.set_status("Something went wrong with that frame; scanning carries on. "
                                "(Details are in error.log in the app's data folder.)", "error")
        finally:
            self.root.after(30, self.tick)

    def _tick(self) -> None:
        T.run_thread_jobs(self._callback_failed)
        self._drain_results()
        if self.busy and time.monotonic() - self._scan_started > SCAN_TIMEOUT:
            self._scan_id += 1                 # its answer, if it ever comes, is ignored
            self.busy = False
            if self._early:                    # the card is known, only its set isn't: go on with that
                self.results.put(("card", (self._early, CardReading(
                    self._early["name"], confidence="medium", notes="Couldn't work out the set: check it "
                    "(Other printing)"), None)))
                return
            self.set_status("Reading the card took far too long, so it was stopped. "
                            "Press Scan now to try again.", "error")
        if self._window_hidden():      # minimized: nothing is scanned (and it starts afresh after)
            return
        if self.tab.get() == "Scan":   # don't scan while you're building decks
            frame = self.camera.read() if self.camera.is_open() else None
            self._watch_feed(frame)
            if frame is not None:
                frame = adjust(zoom_view(frame, *self._zoom), self._tone)   # Settings → Advanced → Picture
                self.last_frame = frame
                h, w = frame.shape[:2]
                scale = PREVIEW_W / w
                small = cv2.resize(frame, (PREVIEW_W, int(h * scale)))
                corners = find_card(small)
                self.last_corners = None if corners is None else corners / scale
                view = small.copy()
                if corners is not None:
                    color = (36, 165, 245) if self.busy else (124, 209, 47)  # BGR: amber / green
                    cv2.polylines(view, [corners.astype(int)], True, color, 3, cv2.LINE_AA)
                if self._zoom[0] > 1:
                    label = f"{self._zoom[0]:.1f}x"
                    cv2.putText(view, label, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4, cv2.LINE_AA)
                    cv2.putText(view, label, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2,
                                cv2.LINE_AA)
                if view.shape[1] != self._preview[0]:     # a smaller window: shown smaller
                    pw = self._preview[0]
                    view = cv2.resize(view, (pw, int(view.shape[0] * pw / view.shape[1])),
                                      interpolation=cv2.INTER_AREA)
                img = T.rounded(Image.fromarray(cv2.cvtColor(view, cv2.COLOR_BGR2RGB)), T.RADIUS)
                self._set_image(self.cam_label, "cam", img)
                if self.tuner is not None:
                    self._tune_step(frame)
                else:
                    self._auto_scan_step(frame)
            elif not self.camera.is_open() and not isinstance(self.camera, _NoCamera):
                self.set_status("This camera isn't working. Pick another one in the Camera menu below.", "error")

    # ------------------------------------------------------ the window itself
    def _callback_failed(self, kind, error, tb) -> None:
        """A button or key press went wrong: it's written to error.log, and the user is told it
        didn't work (rather than nothing seeming to happen). Said at most every few seconds."""
        try:
            self._logged(kind, error, tb)
        except Exception:  # nosec B110 - the log is best effort
            pass
        if time.monotonic() - self._said_error < 4:
            return
        self._said_error = time.monotonic()
        full = isinstance(error, (OSError, sqlite3.Error)) and ("full" in str(error).lower()
                                                                 or getattr(error, "errno", None) == 28)
        text = ("That didn't work: the disk is full. Free some space, then try again." if full else
                f"That didn't work ({type(error).__name__}). Try again; if it keeps happening, the details "
                f"are in error.log.")
        try:
            self.set_status(text, "error")
            self.activity.configure(text=text, text_color=T.ERROR)
            self.root.after(10000, lambda: self.activity.cget("text") == text and self.activity.configure(text=""))
        except Exception:  # nosec B110 - the window itself is going: nothing more to say
            pass

    def _window_hidden(self) -> bool:
        """Minimized (or not on screen at all). Coming back, the card under the camera is looked at
        afresh, and the camera watchdog starts counting again (no restart for the time away)."""
        try:
            hidden = self.root.state() in ("iconic", "withdrawn")
        except tk.TclError:
            hidden = True
        if hidden != self._hidden:
            self._hidden = hidden
            self.stable = 0
            self.recent_crops.clear()
            self._live_gen += 1               # (a live match from before isn't used)
            self._feed_ok = self._feed_seen = time.monotonic()
        return hidden

    def _window_changed(self, event) -> None:
        """The window was resized (or moved): fit the layout once it settles."""
        if event.widget is not self.root:
            return
        if self._layout_job is not None:
            try:
                self.root.after_cancel(self._layout_job)
            except tk.TclError:
                pass  # nosec B110 - it had run already
        self._layout_job = self.root.after(150, self._fit_layout)

    def _fit_layout(self) -> None:
        """Camera picture and card picture as big as the window allows (full size from about
        1460x900; never so big that the buttons below them are cut off)."""
        self._layout_job = None
        try:
            scale = ctk.ScalingTracker.get_window_scaling(self.root)
            w, h = self.root.winfo_width() / scale, self.root.winfo_height() / scale
        except Exception:
            return
        if w < 200 or h < 200:                # (not drawn yet, or minimized)
            return
        narrow = w < 1250
        middle = 280 if narrow else 300                   # the card in the middle
        if int(self._result_panel.cget("width")) != middle:
            self._result_panel.configure(width=middle)
        by_width = w - 48 - 20 - middle - 340 - 48        # margins, result panel, binder panel, padding
        by_height = (h - 64 - 24 - 130 - 14 - 282) * 16 / 9   # header, margins, status, controls
        pw = int(max(MIN_PREVIEW_W, min(PREVIEW_W, by_width, by_height)))
        preview = (pw, int(pw * 9 / 16))
        if preview != self._preview:
            self._preview = preview
            self.cam_label.configure(width=preview[0], height=preview[1])
            self.status_text.configure(wraplength=preview[0] - 60)
            self.index_label.configure(wraplength=max(220, preview[0] - 140))
        roomy = h >= 800                      # room for the card's text and the other markets' prices
        ih = int(max(190, min(348, h - 64 - 24 - 36 - (428 if roomy else 330))))   # what's under the picture (set buttons, "you have", …)
        size = (round(ih * 250 / 348), ih)
        self.card_view.set_roomy(roomy)
        decks = self.pages.get("Decks")
        if decks is not None:
            decks.show_preview(h >= 980)        # (a short window: the list and its buttons come first)
            decks.set_narrow(narrow)
        coll = self.pages.get("Collection")
        if coll is not None and int(coll.side.cget("width")) != (260 if narrow else 300):
            coll.side.configure(width=260 if narrow else 300)
        for name in ("Lists", "Search"):
            if name in self.pages:
                self.pages[name].set_narrow(narrow)
        if narrow:                            # a narrow window: the tabs say where you are
            self._title.pack_forget()
        elif not self._title.winfo_manager():
            self._title.pack(side="left", after=self._logo)
        for view in (self.card_view, *(getattr(self.pages.get(n), "preview", None)
                                       for n in ("Collection", "Lists", "Search"))):
            if view is not None and view.image_size != size:
                view.set_image_size(size)

    def _daily_backup(self) -> None:
        """Copy the collection to the backups folder once a day (in the background), and to the
        folder chosen in Settings, if there is one."""
        chosen = self.settings.get("backup_folder")

        def work():
            try:
                backups.daily(self.collection.db, self.data_dir, self.collection.lock)
            except Exception:
                crashlog.write("backup", *sys.exc_info())
            if chosen:
                try:
                    backups.to_folder(self.collection.db, chosen, self.collection.lock)
                except OSError as e:
                    msg = f"Couldn't back up to {chosen}: {e.strerror or e}. Trying again next start."
                    self._post_ui(lambda: self.set_status(msg, "error"))
        threading.Thread(target=work, name="backup", daemon=True).start()

    def back_up_now(self, done=None) -> None:
        """Settings → Backups → Back up now: to the chosen folder (or only on this PC)."""
        chosen = self.settings.get("backup_folder")

        def work():
            try:
                if chosen:
                    where = backups.to_folder(self.collection.db, chosen, self.collection.lock, again=True)
                else:
                    where = backups.folder(self.data_dir) / f"collection-{date.today().isoformat()}.db"
                    backups._copy(self.collection.db, where, self.collection.lock)
                ok, msg = True, f"Backed up to {where}"
            except (OSError, sqlite3.Error) as e:
                ok, msg = False, f"Couldn't back up to {chosen or 'this PC'}: {getattr(e, 'strerror', None) or e}"
            self._post_ui(lambda: (self.set_status(msg, "ok" if ok else "error"), done and done(ok, msg)))
        threading.Thread(target=work, name="backup", daemon=True).start()

    def _post_ui(self, fn) -> None:
        """Run fn on the window's thread, soon (from a background job): see theme.from_thread."""
        T.from_thread(fn)

    # ------------------------------------------------------- camera watchdog
    def _watch_feed(self, frame) -> None:
        """Restart the camera by itself when its picture goes black, freezes or stops coming."""
        now = time.monotonic()
        if now - self._feed_seen > 1.0:      # back on the Scan tab: start counting afresh
            self._feed_ok = now
        self._feed_seen = now
        if isinstance(self.camera, _NoCamera) or (not self.camera.is_open() and not self._feed_restarts):
            self._feed_ok = now              # switching, or no camera: nothing to watch
            return
        # (a camera that didn't come back after a restart is tried again, up to MAX_AUTO_RESTARTS)
        if frame is not None and not self._feed_bad(frame):
            self._feed_ok = now
            if self._feed_restarts:
                self._feed_restarts = 0
                self.set_status("Camera is back. Put a card under it.", "ok")
            return
        limit = PHONE_STALL if self.camera.index == PHONE_INDEX else CAMERA_STALL
        if now - self._feed_ok < limit or self._feed_restarts >= MAX_AUTO_RESTARTS:
            return
        self._feed_restarts += 1
        if self._feed_restarts >= MAX_AUTO_RESTARTS:
            self.restart_camera("The camera keeps going black. Trying once more… If it stays black, "
                                "check its cable (try another USB port) and that nothing covers the lens, "
                                "then press Restart.")
        else:
            self.restart_camera("The camera stopped sending a picture. Restarting it…")

    def _feed_bad(self, frame) -> bool:
        """A black picture, or exactly the same picture over and over (a stuck driver)."""
        small = cv2.resize(frame, (32, 24), interpolation=cv2.INTER_AREA)
        if float(small.max()) < 12:           # all black
            return True
        # Every few pixels as they are, not averaged: a working webcam's picture always flickers a
        # little (sensor noise), even of a still scene; a stuck driver repeats it bit for bit.
        sample = frame[::7, ::7].copy()
        frozen = self._feed_thumb is not None and self._feed_thumb.shape == sample.shape and \
            not cv2.absdiff(sample, self._feed_thumb).any()
        self._feed_thumb = sample
        return frozen and self.camera.index != PHONE_INDEX   # a phone only sends new pictures

    def restart_camera(self, message: str | None = None) -> None:
        """Close the camera and open it again: fixes a feed that went black or froze."""
        if isinstance(self.camera, _NoCamera):
            return                            # already switching
        if message is None:                   # pressed by hand: try automatic restarts again too
            self._feed_restarts = 0
        if self.tuner is not None:
            self.tuner.cancel()
            self.tuner = None
        self._feed_ok = time.monotonic() + 5  # give the camera time to wake up
        self._restart_note = message
        self._restarted = time.monotonic()    # the card under it isn't read again by itself
        self._feed_thumb = None
        if self.camera.index == PHONE_INDEX:
            url = getattr(self.camera, "url", None) or self.settings.get("camera_url")
            if url:
                self.select_phone(url)
        else:
            self.select_camera(self.camera.index, self.camera_var.get())
        self.set_status(message or "Restarting the camera…", "busy")

    def _auto_scan_step(self, frame) -> None:
        if self.last_corners is None:
            self.stable = 0
            self.absent += 1
            if self.absent >= REMOVED_FRAMES:
                self.waiting_for_removal = False
            if self.absent >= LIFTED_FRAMES:
                self._fails_in_place = 0
                self._swap_scan = False
            return
        self.absent = 0
        self.stable += 1
        if self.stable == 1:
            self.recent_crops.clear()
            self._card_since = time.monotonic()
            self._live_gen += 1
            self._live_votes = []
        if not self.busy and not self.waiting_for_removal:
            # keep the last few pictures of the card: they're combined into one cleaner picture
            self.recent_crops.append(self._warp(frame))
            if self.stable == STABLE_FRAMES and self._needs_tuning():
                self.start_tuning(auto=True)
                return
        if (self.waiting_for_removal and not self.busy and self._keep_scanning() and self._scan_fp
                and not self._swap_checking and self._fails_in_place < MAX_FAILS_IN_PLACE
                and self.stable >= STABLE_FRAMES
                and self.stable % SWAP_CHECK_FRAMES == 0 and time.time() - self._scan_time > 1.5
                and time.time() - self._swap_checked > 0.5):
            # A different card slid on top of the last one, without lifting it away? A big change in
            # the picture's fingerprint says look now; but two cards can have alike fingerprints, so
            # matching points are checked every so often anyway.
            crop = self._warp(frame)
            fp = fingerprint(crop)
            d = bin(fp[0] ^ self._scan_fp[0]).count("1") + bin(fp[1] ^ self._scan_fp[1]).count("1")
            if d > SWAP_DISTANCE or time.time() - self._swap_checked > SWAP_CHECK_EVERY:
                self._check_swap(crop, fp)
        live = self._index_size() > 0
        if (live and self.auto_scan.get() and not self.busy and not self.waiting_for_removal
                and not self._live_busy and self._fails_in_place < MAX_FAILS_IN_PLACE
                and self.stable >= LIVE_FRAMES):
            self._live_busy = True
            crop = self.recent_crops[-1] if self.recent_crops else self._warp(frame)
            try:
                threading.Thread(target=self._live_worker, args=(crop, self._live_gen), name="live",
                                 daemon=True).start()
            except Exception:                # (out of threads: the full read still happens)
                self._live_busy = False
        if (self.auto_scan.get() and not self.busy and not self.waiting_for_removal
                and self._fails_in_place < MAX_FAILS_IN_PLACE and self.stable >= STABLE_FRAMES
                and self.stable % 2 == 0 and self._can_recognise()
                and (not live or time.monotonic() - self._card_since >= LIVE_SECONDS)):
            crops = list(self.recent_crops) or [self._warp(frame)]
            sharp = sharpness(crops[-1])
            if sharp >= self._sharp_enough() or time.monotonic() - self._card_since >= SETTLED_SECONDS:
                self.waiting_for_removal = True
                self._scan_sharpness = sharp
                self._start_scan(crops, auto=True)    # (combined into one picture in the background)

    def _index_size(self) -> int:
        """Cards in the picture index (counted every few seconds, not every frame)."""
        when, n = self._index_cards
        if time.monotonic() - when > 5:
            try:
                n = self.visual_index.count()
            except Exception:
                n = 0
            self._index_cards = (time.monotonic(), n)
        return n

    def _live_worker(self, crop, gen: int) -> None:
        try:
            found = self.recognizer.quick(crop)
        except Exception:
            crashlog.write("live recognition", *sys.exc_info())
            found = None
        self.results.put(("live", (gen, found, crop)))

    def _live_result(self, gen: int, found, crop) -> None:
        """A live match came back: one very clear match, or two of the last three frames agreeing,
        and that's the card."""
        if (gen != self._live_gen or found is None or self.busy or self.waiting_for_removal
                or not self.auto_scan.get() or self.last_corners is None):
            return
        match, clear = found
        agree = [m for m in self._live_votes[-2:] if m.name.lower() == match.name.lower()]
        self._live_votes.append(match)
        if clear or agree:
            best = max(agree + [match], key=lambda m: m.points)
            self.waiting_for_removal = True
            self._scan_sharpness = None
            self._start_scan(crop, auto=True, match=best)

    def _sharp_enough(self) -> float:
        """How sharp the card's picture must be to read it before SETTLED_SECONDS: sharp enough not
        to be moving. A cheap webcam is never very sharp, so its own usual sharpness counts too."""
        if not self._good_sharpness:
            return MIN_SHARPNESS
        usual = sorted(self._good_sharpness)[len(self._good_sharpness) // 2]
        return min(MIN_SHARPNESS, SHARP_SHARE * usual)

    def _check_swap(self, crop, fp) -> None:
        """The picture changed a lot: a different card, or the same one with its foil sheen moved
        or the light changed? Matching points tell (in the background: it takes a moment)."""
        last = self._last_scan
        if last is None or last.get("points") is None:
            self.results.put(("swap", (True, fp, None, None)))
            return
        self._swap_checking = True

        def work():
            feats, same = None, False
            try:
                points = self.recognizer.points
                feats = points.features(crop)
                same = self._same_card(feats, last)
            except Exception:  # nosec B110 - can't tell: treat it as a different card
                pass
            self.results.put(("swap", (not same, fp, last, feats if same else None)))
        threading.Thread(target=work, name="swap-check", daemon=True).start()

    @staticmethod
    def _still_failing(message: str) -> str:
        head = "Couldn't recognise this card: "
        text = "Still can't read this card: " + message[len(head):] if message.startswith(head) else \
            "Still can't read this card. " + message
        return text + " Then press Scan now to try again, or use Add by name."

    def _remind_failure(self) -> None:
        """The camera is back while the card it couldn't read is still there: say why again."""
        last = self._last_scan
        if last and not last["ok"] and self.waiting_for_removal:
            self.set_status(self._still_failing(last["message"]), "error")

    def _same_card(self, feats, last: dict) -> bool:
        """Is this the card last read? Compared with how it looked then and lately (a foil's sheen
        moves about, the light changes): any of them matching well enough says so."""
        pm = self.recognizer.points
        return any(pm.inliers(feats, ref) >= SAME_CARD_POINTS
                   for ref in [last["points"]] + list(last.get("seen") or []) if ref is not None)

    def _swap_found(self, different: bool, fp, last, feats) -> None:
        self._swap_checking = False
        if feats is not None and last is self._last_scan:
            # the same card: remember how it looks now too (sheen, light), next to how it looked
            last["seen"] = (last.get("seen") or [])[-(SAME_CARD_LOOKS - 1):] + [feats]
        self._swap_checked = time.time()
        if not (self.waiting_for_removal and not self.busy and self.last_corners is not None):
            return                                  # the card was lifted away meanwhile
        if different:
            self.waiting_for_removal = False
            self._swap_scan = True
            self.recent_crops.clear()
            self.stable = 1
        else:
            self._scan_fp = fp[:2]                  # the same card: compare with how it looks now

    def _can_recognise(self) -> bool:
        return self._index_size() > 0

    def scan_now(self) -> None:
        if self.busy or self.last_frame is None:
            return
        if not self._can_recognise():
            messagebox.showinfo("Can't recognise cards yet",
                                "Download the card pictures first (the Picture matching box on the Scan tab), "
                                "or use 'Add by name…'.")
            return
        if self.last_corners is None:
            self.set_status("Can't see a whole card. Lay it on a plain, darker background with all four edges in "
                            "the picture.", "error")
            return
        img = list(self.recent_crops) or self._warp(self.last_frame)   # (combined in the background)
        self.waiting_for_removal = True
        self._fails_in_place = 0
        self._scan_sharpness = None
        self._start_scan(img, auto=False)

    def _start_scan(self, img, auto: bool = False, match=None) -> None:
        """img: the card's picture, or several pictures of it (the last few frames), which are
        combined into one cleaner picture in the background."""
        self.busy = True
        crops = img if isinstance(img, list) else None
        if crops is not None:
            img = crops[-1]                  # (for the fingerprint and the thumbnail, until it's combined)
        last = self._last_scan
        # The card that was just read (or couldn't be) is seen again: the camera restarted, the
        # outline flickered, or glare moved. Don't read it again by itself: only Scan now does.
        just_restarted = time.monotonic() - self._restarted < RESTART_GRACE
        # (a suspected swap gets a second opinion too, on a fresh picture)
        skip_same = last if auto and last and (not last["ok"] or just_restarted or self._swap_scan) else None
        try:
            fp = fingerprint(img)
            self._scan_fp, self._scan_time = (fp[0], fp[1]), time.time()
        except Exception:
            self._scan_fp = None
        if skip_same is None:
            self.set_status("Reading card…", "busy")   # (otherwise said once it's clear it's a new card)
        thumb = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        thumb.thumbnail((30, 42))
        self._set_image(self.crop_label, "crop", T.rounded(thumb, 4, bg=T.SURFACE))
        self._scan_id += 1
        self._early, self._add_when_ready = None, False
        self._scan_started = time.monotonic()
        self._scan_photo = img                           # (kept with the result in the scan history)
        try:
            threading.Thread(target=self._scan_worker, args=(crops or img, skip_same, self._scan_id, match),
                             name="scan", daemon=True).start()
        except Exception:                                # (e.g. the PC has run out of threads)
            crashlog.write("scan", *sys.exc_info())
            self.busy = False
            self.set_status("Couldn't start reading the card. Press Scan now to try again.", "error")

    def _scan_worker(self, img, skip_same: dict | None, scan_id: int, match=None) -> None:
        """Read the card in the background. Whatever happens, it reports back, so the scanner
        is never left waiting for it."""
        def post(kind, payload):
            self.results.put((kind, payload, scan_id))
        try:
            self._read_card(img, skip_same, post, match)
        except BaseException as e:                       # (anything unexpected)
            crashlog.write("scan", *sys.exc_info())
            post("error", (f"Reading the card failed ({type(e).__name__}). Press Scan now to try again.", None))

    def _read_card(self, img, skip_same: dict | None, post, match=None) -> None:
        """match: the card live recognition found (then only the details are left to work out)."""
        crops = img if isinstance(img, list) else [img]
        img = best_of(crops) if len(crops) > 1 else crops[0]
        try:
            points = self.recognizer.points.features(img)
        except Exception:
            points = None
        if skip_same and points is not None and skip_same.get("points") is not None:
            # the same card? Checked on the last few frames too: a foil's sheen moves about, so one
            # of them shows it clearly (a different card matches none of them)
            try:
                pm = self.recognizer.points
                for feats in [points] + [pm.features(c) for c in crops[-SAME_CARD_LOOKS:]]:
                    if self._same_card(feats, skip_same):
                        post("same", skip_same)
                        return
            except Exception:  # nosec B110 - can't tell: read it
                pass
        if skip_same is not None:
            post("reading", None)
        try:
            def early(card):
                post("early", card)
            result = self.recognizer.finish(img, match, early) if match is not None else \
                self.recognizer.identify(img, early)
            post("card", (result.card, result.reading, points))   # (its picture loads in the background)
        except NotRecognised as e:
            post("error", (str(e), points))
        except ScryfallError as e:
            post("error", (str(e), points))
        except requests.RequestException:
            post("error", ("Couldn't reach Scryfall for the card's details. Check your internet connection, "
                           "then press Scan now.", points))
        except Exception as e:
            crashlog.write("scan", *sys.exc_info())
            post("error", (f"Reading the card failed ({type(e).__name__}). Press Scan now to try again.", points))

    def _drain_results(self) -> None:
        try:
            while True:
                kind, payload, *scan_id = self.results.get_nowait()
                if scan_id and scan_id[0] != self._scan_id:
                    continue                       # a read that was given up on finished after all
                if kind == "live":                 # not a scan (yet): a live match
                    self._live_busy = False
                    self._live_result(*payload)
                    continue
                if kind == "swap":                 # not a scan: the "different card?" check
                    self._swap_found(*payload)
                    continue
                if kind == "reading":              # it's a new card after all: it's being read
                    self.set_status("Reading card…", "busy")
                    continue
                if kind == "early":                # it's this card; which set is still being worked out
                    self._show_early(payload)
                    continue
                self.busy = False
                if kind == "same":                 # the card just read is back: not read again
                    self._restarted = 0.0
                    self.waiting_for_removal = True
                    self._swap_scan = False
                    if not payload["ok"]:
                        self.set_status(self._still_failing(payload["message"]), "error")
                    continue
                if kind == "error":
                    message, points = payload
                    if self._early:
                        self._early = None
                        self.card_view.clear()
                    self._last_scan = {"ok": False, "points": points, "message": message}
                    self._fails_in_place += 1
                    self._restarted = 0.0
                    self._swap_scan = False
                    self.set_status(message, "error")
                    self.sounds.play("error")
                    self.waiting_for_removal = True
                else:
                    card, reading, points = payload
                    self._last_scan = {"ok": True, "points": points, "message": ""}
                    if reading.confidence == "high" and self._scan_sharpness is not None:
                        self._good_sharpness.append(self._scan_sharpness)
                    self._fails_in_place = 0
                    self._restarted = 0.0
                    swap, self._swap_scan = self._swap_scan, False
                    self._early, wanted = None, self._add_when_ready
                    self._add_when_ready = False
                    self._note_scan(card, reading)
                    self._show_pile(card, reading.foil or (self.foil.get() and not self._foil_by_scan))
                    if self._keep_scanning():
                        self._to_list(card, reading, swap)
                        continue
                    self.show_card(card, reading)
                    if reading.foil and not self.foil.get():
                        self.foil.set(True)
                        self._foil_by_scan = True
                    elif not reading.foil and self._foil_by_scan:     # (the last card's, not this one's)
                        self._reset_foil()
                    if (wanted or self.auto_add.get()) and reading.confidence == "high":
                        self.add_current()
                    else:
                        if wanted:             # (Enter was pressed before this was known)
                            self.set_status(f"Not added yet: it's {card['name']}, but the set isn't certain. Check it, "
                                            "then press Enter.", "busy")
                        self.sounds.play("found" if reading.confidence == "high" else "check")
        except queue.Empty:
            pass

    # ------------------------------------------------------------ result
    def _show_early(self, card: dict) -> None:
        """Recognised: shown at once, while the set (and with it the price) is still worked out."""
        self._early = card
        self.current_card = self.current_entry = self.current_reading = None
        self.card_view.show({k: v for k, v in card.items() if k not in ("set", "set_name", "rarity", "prices")},
                            "Working out which set it's from…")
        self._show_owned(None)
        self._show_sets(None)
        self._show_pile(card, final=False)
        self.set_status(f"Found {card['name']}. Working out which set…", "busy")

    def show_card(self, card: dict, reading: CardReading | None = None) -> None:
        self.current_entry = None
        self.current_card = card
        self.current_reading = reading
        note = ""
        if reading:
            note = " · ".join(t for t in (reading.notes, f"{reading.confidence} confidence") if t)
        self.card_view.show(card, note)
        self._show_owned(card)
        self._show_sets(card)
        self.set_status(f"Found {card['name']} ({card.get('set', '').upper()}). "
                        "Press Enter to add, or swap in the next card.", "ok")

    def _reset_foil(self) -> None:
        """For the next card: not foil, unless the whole batch is."""
        self.foil.set(self.batch_foil)
        self._foil_by_scan = False

    def add_current(self) -> None:
        if self._early and not self.current_card:
            self._add_when_ready = True              # (its set is known in a moment: added then)
            self.set_status(f"{self._early['name']} is added as soon as its set is known…", "busy")
            return
        if not self.current_card:
            return
        if self.current_entry is not None:
            self.set_status("This card is already in the list. Press "
                            f"{'Finish trade' if self.trading else 'Add all'} when you're done.", "info")
            return
        if self._keep_scanning():
            self._to_list(self.current_card, self.current_reading)
            return
        self.collection.add(self.current_card, foil=self.foil.get(), condition=self.condition.get(),
                            binder_id=self._binder_id())
        self.set_status(f"Added {self.current_card['name']}{' (foil)' if self.foil.get() else ''} "
                        f"to {self.target_binder.get()}. Next card!", "ok")
        self.sounds.play("added")
        self._reset_foil()
        self.current_card = None
        self.data_changed()

    def choose_printing(self) -> None:
        if not self.current_card:
            return
        card, entry = self.current_card, self.current_entry
        try:
            prints = self.scryfall.prints_of(card)
        except Exception as e:
            messagebox.showerror("Scryfall", str(e))
            return
        win = ctk.CTkToplevel(self.root)
        win.title(f"Printings of {self.current_card['name']}")
        win.geometry("480x560")
        win.configure(fg_color=T.BG)
        T.keep_on_screen(win)
        win.transient(self.root)
        head = ctk.CTkFrame(win, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(16, 8))
        ctk.CTkLabel(head, text=f"{len(prints)} printings", font=T.F(16, "bold"),
                     text_color=T.TEXT).pack(side="left")
        names = list(LANGUAGE_NAMES.values())
        now = LANGUAGE_NAMES.get(self.current_card.get("lang", "en"), "English")
        lang_var = tk.StringVar(value=now)
        T.option_menu(head, names, lang_var, width=170).pack(side="right")
        T.section(head, "Language").pack(side="right", padx=8)
        lst = ctk.CTkScrollableFrame(win, fg_color=T.PANEL, corner_radius=14)
        lst.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        def pick(p):
            lang = next((k for k, v in LANGUAGE_NAMES.items() if v == lang_var.get()), "en")
            if lang != p.get("lang", "en"):
                try:
                    alt = self.scryfall.by_set_number(p.get("set", ""), p.get("collector_number", ""), lang)
                except Exception:
                    alt = None
                if alt and alt.get("lang") == lang:
                    p = with_english_prices(alt, p)
                else:
                    messagebox.showinfo("Language", f"Scryfall doesn't list {p.get('set', '').upper()} "
                                        f"#{p.get('collector_number', '')} in {lang_var.get()}. "
                                        "Pick another printing, or English.", parent=win)
                    return
            win.destroy()
            self._use_printing(p, card, entry)

        for p in prints:
            txt = (f"{p.get('set', '').upper():<6}  #{p.get('collector_number', ''):<6}  "
                   f"{p.get('set_name')}  ·  {p.get('released_at', '')[:4]}")
            ctk.CTkButton(lst, text=txt, anchor="w", command=lambda p=p: pick(p), height=34,
                          fg_color="transparent", hover_color=T.SURFACE, text_color=T.TEXT,
                          font=T.F(12), corner_radius=8).pack(fill="x", pady=1)

    def _use_printing(self, p: dict, card: dict | None = None, entry: int | None = None) -> None:
        """The printing picked for the card showing (Other printing, or a set button). card, entry:
        what was showing when it was asked for: by now, that can be the next card scanned."""
        self.remember_printing(p)
        if self.pile and (card is None or (self.card_view.card or {}).get("id") == card.get("id")):
            e = self.scan_list.get(self.current_entry) if self.current_entry is not None else None
            self._show_pile(p, e.foil if e else self.foil.get())
        if card is not None and (entry != self.current_entry
                                 or (self.card_view.card or {}).get("id") != card.get("id")):
            e = self.scan_list.get(entry) if entry is not None else None
            if e is not None and e.card.get("id") == card.get("id"):
                self.scan_list.update(entry, card=p)       # its own line in the list, not the new card's
                self._after_list_edit()
                self.set_status(f"Changed {card.get('name')} to {p.get('set', '').upper()} "
                                f"#{p.get('collector_number', '')}.", "ok")
            else:
                self.set_status(f"Another card is showing by now, so it was left alone. Scan {card.get('name')} "
                                "again to change its printing.", "info")
            return
        if self.current_entry is not None and self.scan_list.get(self.current_entry):
            e = self.scan_list.update(self.current_entry, card=p)
            self._after_list_edit([e.id])
            self.set_status(f"Changed to {p.get('set', '').upper()} #{p.get('collector_number', '')}.", "ok")
        else:
            self.show_card(p, self.current_reading)

    # ------------------------------------------------ set buttons, "you have"
    def _show_owned(self, card: dict | None) -> None:
        """"You have 3 · Main 2, Trade 1 (1 of this printing)" under the card."""
        if not card:
            self.have_label.configure(text="")
            return
        binders, same = self.collection.owned(card.get("name", ""), card.get("id", ""))
        total = sum(q for _, q in binders)
        if not total:
            self.have_label.configure(text="Not in your collection yet", text_color=T.MUTED)
            return
        where = ", ".join(f"{b} {q}" for b, q in binders[:3]) + ("…" if len(binders) > 3 else "")
        this = f" · {same} of this printing" if same and same != total else (" · all this printing" if same else
                                                                             " · none of this printing")
        self.have_label.configure(text=f"You have {total}: {where}{this}", text_color=T.TEXT)

    def _show_sets(self, card: dict | None) -> None:
        """Buttons for the card's other printings (the same picture first): one click picks one."""
        for w in self.sets_row.winfo_children():
            w.destroy()
        self._sets_for = job = object()                  # (only the newest job may fill the row)
        if not card or not card.get("prints_search_uri"):
            return
        want = card.get("id")

        def work():
            try:
                prints = self.scryfall.prints_of(card)
            except Exception:
                return                                   # (offline and never seen: no buttons)
            ill = card.get("illustration_id") or ((card.get("card_faces") or [{}])[0].get("illustration_id"))

            def art(p):
                return p.get("illustration_id") or ((p.get("card_faces") or [{}])[0].get("illustration_id"))
            paper = [p for p in prints if "paper" in (p.get("games") or ["paper"]) and p.get("id") != want]
            paper.sort(key=lambda p: (art(p) != ill, p.get("released_at", "") and -int(
                p.get("released_at", "0000")[:4] or 0)))
            try:
                self._post_ui(lambda: self._fill_sets(job, card, paper))
            except RuntimeError:
                pass
        threading.Thread(target=work, name="sets", daemon=True).start()

    def _fill_sets(self, job, card: dict, others: list[dict]) -> None:
        if self._sets_for is not job or not others:
            return                                       # (another card is showing by now)
        def wide(text):                                  # (as theme.small_button sizes them)
            return max(34, len(text) * 8 + 14) + 4
        room = (self.sets_row.winfo_width() if self.sets_row.winfo_width() > 50 else 264) - 34
        room -= wide((card.get("set") or "").upper())
        shown = []
        for i, p in enumerate(others):
            more = len(others) - i - 1
            need = wide((p.get("set") or "").upper()) + (wide(f"+{more}") if more else 0)
            if need > room:
                break
            shown.append(p)
            room -= wide((p.get("set") or "").upper())
        T.section(self.sets_row, "Set").pack(side="left", padx=(0, 6))
        T.small_button(self.sets_row, (card.get("set") or "").upper(), lambda: None, selected=True).pack(side="left")
        for p in shown:
            T.small_button(self.sets_row, (p.get("set") or "").upper(),
                           lambda p=p: self._quick_printing(p)).pack(side="left", padx=(4, 0))
        if len(others) > len(shown):
            T.small_button(self.sets_row, f"+{len(others) - len(shown)}",
                           self.choose_printing).pack(side="left", padx=(4, 0))

    def _quick_printing(self, p: dict) -> None:
        card, entry = self.current_card or self.card_view.card or {}, self.current_entry
        lang = card.get("lang", "en")
        if lang == "en" or p.get("lang") == lang:
            self._use_printing(p)
            return

        def work():                                      # the same printing in the card's language
            try:
                alt = self.scryfall.by_set_number(p.get("set", ""), p.get("collector_number", ""), lang)
            except Exception:
                alt = None
            pick = with_english_prices(alt, p) if alt and alt.get("lang") == lang else p
            self._post_ui(lambda: self._use_printing(pick, card, entry))
        threading.Thread(target=work, name="printing", daemon=True).start()

    def remember_printing(self, card: dict) -> None:
        """You picked this printing: when a photo can't tell this card's printings apart, it's
        the one taken from now on (so the same card comes out the same every time)."""
        names = {card.get("name", "")} | {f.get("name", "") for f in card.get("card_faces") or []}
        prefs = self.recognizer.preferred
        for n in filter(None, names):
            prefs.pop(n.lower(), None)
            prefs[n.lower()] = card.get("id", "")
        while len(prefs) > 3000:
            prefs.pop(next(iter(prefs)))
        self.settings["printings"] = prefs
        self._save_settings()

    def manual_lookup(self) -> None:
        res = T.form_dialog(self.root, "Add by name", [
            {"key": "name", "label": "Card name", "placeholder": "e.g. Sol Ring"},
            {"key": "set", "label": "Set code (optional)", "placeholder": "e.g. C21", "required": False}],
            ok_text="Find")
        if not res:
            return
        card = self._find_by_name(res)
        if card:
            self.show_tab("Scan")
            self.show_card(card)

    def _find_by_name(self, res: dict) -> dict | None:
        """The card typed into Add by name or Fix…; says so when it can't be found."""
        try:
            card = self.scryfall.named(res["name"], res.get("set") or None)
        except ScryfallError as e:
            messagebox.showerror("Scryfall", str(e))
            return None
        except requests.RequestException:
            messagebox.showerror("Scryfall", "Couldn't reach Scryfall. Check your internet connection and "
                                             "try again.")
            return None
        if not card:
            self.set_status(f"No match for “{res['name']}”.", "error")
        return card

    def open_scryfall(self) -> None:
        url = (self.card_view.card or {}).get("scryfall_uri")
        if is_allowed_url(url, WEB_HOSTS):  # only ever open Scryfall pages in the browser
            webbrowser.open(url)

    # ------------------------------------------------------------ helpers
    def _set_image(self, label: ctk.CTkLabel, key: str, img: Image.Image) -> None:
        old = self._images.get(key)   # keep the old picture alive until the label has switched
        self._images[key] = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
        label.configure(image=self._images[key], text="", fg_color="transparent")
        del old

    def open_settings(self) -> None:
        win = getattr(self, "_settings_window", None)
        try:
            if win and win.win.winfo_exists():
                win.win.lift()
                return
        except tk.TclError:
            pass  # nosec B110 - it was closed; open a new one
        self._settings_window = SettingsWindow(self)

    def _remove_other_copies(self) -> None:
        """Once per version (so after each update): remove other copies of the app on this PC and their
        shortcuts. Windows, Setup-installed copies only (see copies.py)."""
        version = updater.installed_commit()
        if not version or self.settings.get("tidied_for") == version or not copies.available():
            return

        def work():
            done = copies.remove_others()
            self._post_ui(lambda: finished(done))

        def finished(done):
            self.settings["tidied_for"] = version
            self._save_settings()
            apps = sum(line.startswith("Removed old copy") for line in done)
            links = sum(line.startswith("Removed shortcut") for line in done)
            if apps or links:
                parts = ([f"{apps} other {'copy' if apps == 1 else 'copies'} of the app"] if apps else []) + \
                        ([f"{links} extra {'shortcut' if links == 1 else 'shortcuts'}"] if links else [])
                self.set_status("Tidied up: removed " + " and ".join(parts) + ". Your collection is untouched.", "ok")
        threading.Thread(target=work, name="tidy-copies", daemon=True).start()

    def set_daily_prices(self, on: bool) -> None:
        self.settings["daily_prices"] = bool(on)
        self._save_settings()
        if on:
            self.daily_prices()

    def daily_prices(self) -> None:
        """Once a day, refresh every card's price in the background, so the price history grows
        and the price alerts are checked."""
        today = date.today().isoformat()
        if self.settings.get("prices_updated") == today:
            return
        if not self.settings.get("daily_prices", True) or not self.collection.totals()[1]:
            if self.collection.alerts():          # only the watched cards, then
                self._check_alerts()
            return
        self.collection.forget_old_history()
        self.pages["Collection"].update_prices(quiet=True)

    def _check_alerts(self) -> None:
        def work():
            try:
                fired = alerts.check(self.collection, self.scryfall)
            except Exception:                     # (offline: checked again at the next start)
                return
            self._post_ui(lambda: self.alerts_fired(fired))
        threading.Thread(target=work, name="alerts", daemon=True).start()

    def alerts_fired(self, fired: list) -> None:
        """Price alerts went off: a button at the top until you've looked."""
        self.show_alert_button()
        if fired:
            a = fired[0]
            more = f" (and {len(fired) - 1} more)" if len(fired) > 1 else ""
            self.set_status(f"Price alert: {a.name} is now {Prices.format(a.price, a.currency)}{more}.", "ok")
            self.sounds.play("found")

    def show_alert_button(self) -> None:
        n = sum(a.hit and not a.seen for a in self.collection.alerts())
        if n:
            self.alert_btn.configure(text=f"{n} price alert{'s' if n > 1 else ''}", text_color=T.OK)
            self.alert_btn.pack(side="left", padx=(0, 10), after=self.settings_btn)
        else:
            self.alert_btn.pack_forget()

    def set_sounds(self, on: bool) -> None:
        self.sounds.enabled = bool(on)
        self.settings["sounds"] = bool(on)
        self._save_settings()
        if on:
            self.sounds.play("added")

    def set_accent(self, name: str) -> None:
        """Change the button colour now, everywhere, and remember it."""
        if name not in T.ACCENTS or name == T.ACCENT_NAME:
            return
        old = T.ACCENT_NAME
        T.set_accent(name)
        T.recolor(self.root, old)
        self.update_button.refresh()
        self.pages["Collection"].chart.refresh()
        self.settings["accent"] = name
        self._save_settings()

    def open_updates(self) -> None:
        win = getattr(self, "_update_window", None)
        try:
            if win and win.win.winfo_exists():
                win.win.lift()
                return
        except tk.TclError:
            pass  # nosec B110 - it was closed; open a new one
        self._update_window = UpdateWindow(self, self.updates)

    def close(self) -> None:
        self._stop.set()
        self._index_stop.set()
        self.root.withdraw()          # disappear at once; the rest takes a moment
        self.camera.release()
        self.root.destroy()


BG_COLOR = T.BG
PHONE_LABEL = "📱  Phone camera…"


class _NoCamera:
    """Stands in while cameras are being switched."""

    def __init__(self, index: int):
        self.index = index

    def is_open(self) -> bool:
        return False

    def read(self):
        return None

    def release(self) -> None:
        pass
