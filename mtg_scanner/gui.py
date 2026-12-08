"""Main window: header with tabs, and the Scan tab (camera + result + recently added)."""
from __future__ import annotations

import collections
import json
import queue
import time
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
import cv2
from PIL import Image

from . import setup_ai
from . import theme as T
from .camera import Camera, CameraTuner, camera_names, find_card, list_cameras, sharpness, warp_card
from .cardview import CardView
from .collection import CONDITIONS, MAIN_BINDER, Collection
from .decks import Decks
from .identify import CardReading, OllamaReader, make_reader
from .scryfall import WEB_HOSTS, Scryfall, ScryfallError, is_allowed_url
from .tab_collection import CollectionTab
from .tab_decks import DecksTab
from .recognize import NotRecognised, Recognizer
from .tags import Tagger
from .visual import IndexBuilder, VisualIndex, best_of

PREVIEW_W = 520
STABLE_FRAMES = 8        # card must be steady this many frames before auto-scan
REMOVED_FRAMES = 10      # card must be gone this many frames before the next auto-scan
MIN_SHARPNESS = 15.0      # below this the card is probably moving
SETTLED_FRAMES = 60       # held still this long (~2 s): scan even if the webcam is just soft
TABS = ("Scan", "Collection", "Decks")


class App:
    def __init__(self, root: ctk.CTk, data_dir: Path, camera_index: int | None = None, reader_pref: str = "local",
                 model: str | None = None, ollama_url: str = "http://localhost:11434"):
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
        self.decks = Decks(self.collection)
        self.tagger = Tagger(self.collection, self.scryfall)
        self._stop = threading.Event()
        self._tag_job = None
        self.results: queue.Queue = queue.Queue()

        self.settings_path = Path(data_dir) / "settings.json"
        self.settings = self._load_settings()
        self.reader_pref, self.ollama_url, self.model_arg = reader_pref, ollama_url, model
        self._ollama_proc = None      # an Ollama this app started
        try:
            self.reader, reader_name = make_reader(reader_pref, model, ollama_url)
        except RuntimeError as e:
            self.reader, reader_name = None, "No reader"
            err = str(e)
            ollama = setup_ai.find_ollama() if reader_pref == "local" and setup_ai.is_local_url(ollama_url) else None
            if ollama and setup_ai.installed_models(ollama_url) is None:
                reader_name = "Starting local AI…"
                self.root.after(300, lambda: self._autostart_ollama(ollama, err))
            else:
                # shown once the main window is on screen, not over an empty one
                self.root.after(800, lambda: self._offer_ai_setup(err))
        start_cam = self._starting_camera(camera_index)
        self.camera = Camera(start_cam, self._tuning_for(camera_names().get(start_cam)))
        self._camera_choices: dict[str, int] = {}
        self.busy = False
        self.stable = 0
        self.absent = 0
        self.waiting_for_removal = False
        self.last_corners = None
        self.last_frame = None
        self.current_card: dict | None = None
        self.current_reading: CardReading | None = None
        self._images: dict[str, ctk.CTkImage] = {}

        root.title("MTG Card Scanner")
        root.geometry("1460x900")
        root.minsize(1300, 800)
        root.configure(fg_color=BG_COLOR)
        self._build_header(reader_name)
        self.pages = {}
        self.pages["Scan"] = self._build_scan_tab()
        self.pages["Collection"] = CollectionTab(root, self)
        self.pages["Decks"] = DecksTab(root, self)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=1)
        self.show_tab("Scan")
        self.data_changed()
        self.root.after(2000, self.start_tagging)
        self.root.after(8000, self._maybe_update_index)

        root.bind("<space>", lambda e: self._key(self.scan_now, e))
        root.bind("<Return>", lambda e: self._key(self.add_current, e))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(30, self.tick)

    # ------------------------------------------------------------ shell
    def _build_header(self, reader_name: str) -> None:
        header = ctk.CTkFrame(self.root, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(16, 12))
        ctk.CTkLabel(header, text="◆", font=T.F(22, "bold"), text_color=T.ACCENT).pack(side="left")
        ctk.CTkLabel(header, text="  Card Scanner", font=T.F(22, "bold"), text_color=T.TEXT).pack(side="left")

        self.tab = tk.StringVar(value="Scan")
        tabs = T.segmented(header, list(TABS), self.tab, command=self.show_tab, height=38,
                           width=380, dynamic_resizing=False)
        tabs.configure(font=T.F(14, "bold"))
        tabs.pack(side="left", padx=40)

        pill = ctk.CTkFrame(header, fg_color=T.SURFACE, corner_radius=14)
        pill.pack(side="right")
        self._pill = pill
        self.activity = ctk.CTkLabel(header, text="", font=T.F(12), text_color=T.MUTED)
        self.activity.pack(side="right", padx=14)
        self.reader_dot = ctk.CTkLabel(pill, text="●", font=T.F(12))
        self.reader_dot.pack(side="left", padx=(12, 4), pady=4)
        self.reader_label = ctk.CTkLabel(pill, text="", text_color=T.TEXT, font=T.F(12))
        self.reader_label.pack(side="left", padx=(0, 12))
        self.ai_button = T.button(header, "⬇  Set up local AI", self.open_ai_setup, primary=True, height=32)
        self._show_reader(reader_name)    # header order: [activity] [Set up local AI] [reader pill]

    def _show_reader(self, reader_name: str) -> None:
        dot = (T.BUSY if reader_name.startswith("Starting") else T.ERROR) if not self.reader else \
            (T.BUSY if "cloud" in reader_name else T.OK)
        self.reader_dot.configure(text_color=dot)
        self.reader_label.configure(text=reader_name)
        # offer the one-click setup whenever the local AI isn't what is reading cards
        if self.reader_pref == "local" and not isinstance(self.reader, OllamaReader):
            self.ai_button.pack(side="right", padx=(0, 10), after=self._pill)
        else:
            self.ai_button.pack_forget()

    def _offer_ai_setup(self, error: str) -> None:
        if self.reader_pref == "local":
            if messagebox.askyesno("Set up local AI?",
                                   "The card-reading AI isn't set up on this computer yet.\n\n"
                                   "Set it up now? It's free, runs on your own computer, and takes "
                                   "a few minutes (about 3–6 GB to download).\n\n"
                                   "You can also do it later with the “Set up local AI” button, "
                                   "and you can always add cards by name.", parent=self.root):
                self.open_ai_setup()
        else:
            messagebox.showwarning("No card reader", error + "\n\nYou can still add cards by name.",
                                   parent=self.root)

    def _autostart_ollama(self, path: Path, err: str) -> None:
        """Ollama is installed but not running: start it now, so you never have to."""
        def work():
            ok = False
            try:
                self._ollama_proc = setup_ai.start_ollama(path)
                setup_ai.wait_for_server(self.ollama_url, self._stop, 45, lambda *a: None, "")
                ok = True
            except Exception:  # nosec B110 - falls back to offering setup below
                pass
            self.root.after(0, lambda: self.reload_reader(self.model_arg, offer_setup=True) if ok else
                            (self._show_reader("No reader"), self._offer_ai_setup(err)))

        threading.Thread(target=work, daemon=True).start()

    def open_ai_setup(self) -> None:
        from .ai_setup_window import AISetupWindow
        win = getattr(self, "_ai_window", None)
        if win is not None and win.win.winfo_exists():
            win.win.lift()
            return
        self._ai_window = AISetupWindow(self)

    def reload_reader(self, model: str | None = None, offer_setup: bool = False) -> bool:
        """Switch to the local AI once it's running (after setup or after starting Ollama)."""
        try:
            self.reader, name = make_reader(self.reader_pref, model, self.ollama_url)
        except RuntimeError as e:
            self._show_reader("No reader")
            if offer_setup:
                self._offer_ai_setup(str(e))
            else:
                self.set_status(f"Local AI still not available: {e}", "error")
            return False
        self._show_reader(name)
        self.set_status("Local AI ready. Put a card under the camera.", "ok")
        return True

    def show_tab(self, name: str) -> None:
        self.tab.set(name)
        for n, page in self.pages.items():
            if n == name:
                page.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 24))
            else:
                page.grid_remove()

    def data_changed(self, retag: bool = True) -> None:
        """Something in the collection or decks changed: refresh every view."""
        self.refresh_recent()
        self.pages["Collection"].refresh()
        self.pages["Decks"].refresh()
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
            self.root.after(0, lambda: self.activity.configure(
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
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _key(self, fn, event):
        # Space / Enter only act on the Scan tab, and never while typing.
        if self.tab.get() != "Scan" or isinstance(event.widget, (tk.Entry, tk.Text)):
            return
        fn()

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
                                      height=int(PREVIEW_W * 9 / 16), fg_color="#000", corner_radius=12)
        self.cam_label.pack(padx=12, pady=(12, 10))
        status = ctk.CTkFrame(cam, fg_color=T.SURFACE, corner_radius=10)
        status.pack(fill="x", padx=12, pady=(0, 12))
        # the last picture that was scanned, small, so you can see what the app saw
        self.crop_label = ctk.CTkLabel(status, text="", width=1, height=1)
        self.crop_label.pack(side="right", padx=(6, 8), pady=4)
        self.status_dot = ctk.CTkLabel(status, text="●", text_color=T.MUTED, font=T.F(13))
        self.status_dot.pack(side="left", padx=(12, 6), pady=8)
        self.status_text = ctk.CTkLabel(status, text="Hold a card under the camera on a dark, plain background.",
                                        text_color=T.TEXT, font=T.F(13), anchor="w", justify="left",
                                        wraplength=PREVIEW_W - 100)
        self.status_text.pack(side="left", fill="x", expand=True, pady=8)

        pick = ctk.CTkFrame(cam, fg_color="transparent")
        pick.pack(fill="x", padx=12, pady=(0, 12))
        T.section(pick, "Camera").pack(side="left", padx=(2, 10))
        self.camera_var = tk.StringVar(value=f"Camera {self.camera.index + 1}")
        self.camera_menu = T.option_menu(pick, [self.camera_var.get()], self.camera_var,
                                         command=self._camera_picked, width=260)
        self.camera_menu.pack(side="left", fill="x", expand=True)
        self.camera_refresh = T.button(pick, "↻", self.find_cameras, width=40)
        self.camera_refresh.pack(side="left", padx=(8, 0))
        self.tune_btn = T.button(pick, "Tune", self.start_tuning, width=56)
        self.tune_btn.pack(side="left", padx=(8, 0))
        self.root.after(300, self.find_cameras)

        ctrl = T.panel(col)
        ctrl.pack(fill="x", pady=(14, 0))
        inner = ctk.CTkFrame(ctrl, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=14)
        inner.grid_columnconfigure((0, 1), weight=1)
        T.button(inner, "Scan now   ␣", self.scan_now, primary=True, height=44).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        T.button(inner, "Add by name…", self.manual_lookup, height=44).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.auto_scan = tk.BooleanVar(value=True)
        self.auto_add = tk.BooleanVar(value=False)
        self.foil = tk.BooleanVar(value=False)
        sw = ctk.CTkFrame(inner, fg_color="transparent")
        sw.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        T.switch(sw, "Auto-scan", self.auto_scan).pack(side="left")
        T.switch(sw, "Auto-add confident", self.auto_add).pack(side="left", padx=18)
        T.switch(sw, "Foil", self.foil).pack(side="left")
        cond = ctk.CTkFrame(inner, fg_color="transparent")
        cond.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        T.section(cond, "Condition").pack(side="left", padx=(0, 12))
        self.condition = tk.StringVar(value="NM")
        T.segmented(cond, CONDITIONS, self.condition).pack(side="left", fill="x", expand=True)
        self.close_ai = tk.BooleanVar(value=self.settings.get("close_ai_on_exit", True))
        T.switch(inner, "Shut down the local AI (Ollama) when I close the scanner", self.close_ai,
                 command=self._close_ai_changed).grid(row=3, column=0, columnspan=2, sticky="w", pady=(14, 0))
        pic = ctk.CTkFrame(inner, fg_color=T.SURFACE, corner_radius=10)
        pic.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.index_btn = T.button(pic, "Download", self.toggle_index_build, primary=True, width=96, height=32)
        self.index_btn.pack(side="right", padx=10, pady=10)
        self.index_label = ctk.CTkLabel(pic, text="", font=T.F(12), text_color=T.TEXT, anchor="w",
                                        justify="left", wraplength=380)
        self.index_label.pack(side="left", fill="x", expand=True, padx=(12, 0), pady=8)
        self._show_index_state()


        # Result
        card = T.panel(page, width=300)
        card.grid(row=0, column=1, sticky="ns", padx=10)
        card.pack_propagate(False)
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=18)
        self.card_view = CardView(body, self.scryfall, image_size=(250, 348),
                                  empty_text="No card yet\n\nScan a card to see it here", tags_for=self.tags_for)
        self.card_view.pack(fill="both", expand=True)
        T.button(body, "Add to collection   ↵", self.add_current, primary=True, height=42).pack(fill="x", pady=(10, 0))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        row.grid_columnconfigure((0, 1), weight=1)
        T.button(row, "Other printing", self.choose_printing).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        T.button(row, "Scryfall ↗", self.open_scryfall).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Recently added + binder choice
        rec = T.panel(page)
        rec.grid(row=0, column=2, sticky="nsew", padx=(10, 0))
        rb = ctk.CTkFrame(rec, fg_color="transparent")
        rb.pack(fill="both", expand=True, padx=18, pady=18)
        T.title(rb, "Adding to").pack(anchor="w")
        brow = ctk.CTkFrame(rb, fg_color="transparent")
        brow.pack(fill="x", pady=(10, 0))
        self.target_binder = tk.StringVar(value="Main")
        self.binder_menu = T.option_menu(brow, ["Main"], self.target_binder,
                                         command=lambda _: self.refresh_recent(), width=200)
        self.binder_menu.pack(side="left", fill="x", expand=True)
        T.button(brow, "+ Binder", self.pages_new_binder, width=80).pack(side="left", padx=(8, 0))
        stats = ctk.CTkFrame(rb, fg_color="transparent")
        stats.pack(fill="x", pady=(14, 0))
        self.recent_tiles = T.stat_row(stats, [("total", "Cards in binder", T.TEXT), ("value", "Value", T.OK)])
        T.section(rb, "Recently added").pack(anchor="w", pady=(16, 6))
        self.recent = T.Table(rb, [("qty", "QTY", 40, "center", False), ("name", "NAME", 150, "w", True),
                                   ("set", "SET", 48, "center", False), ("price", "USD", 60, "e", False)])
        self.recent.pack(fill="both", expand=True)
        acts = ctk.CTkFrame(rb, fg_color="transparent")
        acts.pack(fill="x", pady=(10, 0))
        T.button(acts, "−", lambda: self._recent_bump(-1), width=40).pack(side="left")
        T.button(acts, "+", lambda: self._recent_bump(1), width=40).pack(side="left", padx=6)
        T.button(acts, "Undo last", self._undo_last, width=90).pack(side="right")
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
        for r in self.collection.list(sort="added", binder_id=bid)[:200]:
            price = f"{r['unit_price']:.2f}" if r["unit_price"] is not None else "—"
            self.recent.add(r["id"], (r["quantity"], r["name"] + ("  ✦" if r["foil"] else ""), r["set_code"], price))
        if keep:
            self.recent.select(keep)
        _, total, value = self.collection.totals(bid)
        self.recent_tiles["total"].set(f"{total:,}")
        self.recent_tiles["value"].set(f"${value:,.2f}")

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
        rows = self.collection.list(sort="added", binder_id=self._binder_id())
        if rows:
            self.collection.change_quantity(rows[0]["id"], -1)
            self.set_status(f"Removed one {rows[0]['name']}.", "info")
            self.data_changed()

    # ------------------------------------------------------- settings
    def _load_settings(self) -> dict:
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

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
    def find_cameras(self) -> None:
        """List working cameras in the background and fill the Camera menu."""
        self.camera_refresh.configure(state="disabled")
        current = self.camera.index if self.camera.is_open() else None

        def work():
            try:
                cams = list_cameras(in_use=current)
            except Exception:
                cams = []
            self.root.after(0, lambda: self._show_cameras(cams))

        threading.Thread(target=work, daemon=True).start()

    def _show_cameras(self, cams: list[tuple[int, str]]) -> None:
        self.camera_refresh.configure(state="normal")
        self._camera_choices = {label: i for i, label in cams}
        labels = list(self._camera_choices) or ["No cameras found"]
        self.camera_menu.configure(values=labels)
        mine = next((label for label, i in self._camera_choices.items() if i == self.camera.index), None)
        if mine:
            self.camera_var.set(mine)
        elif not self.camera.is_open():
            self.camera_var.set("Pick a camera…" if cams else "No cameras found")

    def _camera_picked(self, label: str) -> None:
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
            old.release()
            cam = Camera(index, self._tuning_for(camera_names().get(index) or label))
            self.root.after(0, lambda: self._camera_ready(cam, label))

        self.camera = _NoCamera(index)   # nothing is read while the switch happens
        self.last_frame = self.last_corners = None
        self.stable = 0
        threading.Thread(target=work, daemon=True).start()

    def _camera_ready(self, cam: Camera, label: str | None) -> None:
        self.camera = cam
        self.camera_menu.configure(state="normal")
        if cam.is_open():
            self.settings.update(camera=cam.index, camera_name=camera_names().get(cam.index) or label)
            self._save_settings()
            self.set_status("Hold a card under the camera on a dark, plain background.", "info")
        else:
            self.set_status("That camera didn't start. It may be in use by another program.", "error")

    # ------------------------------------------------------- camera tuning
    def _camera_key(self) -> str:
        return self.settings.get("camera_name") or f"camera {self.camera.index}"

    def _tuning_for(self, name: str | None) -> dict | None:
        return (self.settings.get("camera_tuning") or {}).get(name or "")

    def _needs_tuning(self) -> bool:
        return (self.camera.is_open() and hasattr(self.camera, "cap")
                and self._camera_key() not in (self.settings.get("camera_tuning") or {}))

    def start_tuning(self, auto: bool = False) -> None:
        if self.tuner is not None or not self.camera.is_open():
            return
        self.tuner = CameraTuner(self.camera)
        self.tune_btn.configure(state="disabled")
        self.set_status(("First scan with this camera: " if auto else "") + self.tuner.message, "busy")

    def _tune_step(self, frame) -> None:
        crop = warp_card(frame, self.last_corners.astype("float32")) if self.last_corners is not None else None
        self.tuner.feed(crop)
        if not self.tuner.done:
            self.set_status(self.tuner.message, "busy")
            return
        tuner, self.tuner = self.tuner, None
        self.tune_btn.configure(state="normal")
        if not tuner.failed:
            self.settings.setdefault("camera_tuning", {})[self._camera_key()] = tuner.result
            self._save_settings()
        self.set_status(tuner.summary, "error" if tuner.failed else "ok")
        self.stable = 0          # start the scan afresh with the new settings

    # ------------------------------------------------------- picture index
    def _show_index_state(self, progress: str | None = None) -> None:
        n = self.visual_index.count()
        if self.index_builder.running:
            self.index_label.configure(text=progress or "Building the picture index…")
            self.index_btn.configure(text="Pause", fg_color=T.SURFACE, text_color=T.TEXT)
        elif self.visual_index.meta("complete"):
            self.index_label.configure(text=f"Picture matching ready: {n:,} card pictures. "
                                            "Cards are recognised by their picture, even when the text is blurry.")
            self.index_btn.configure(text="Update", fg_color=T.SURFACE, text_color=T.TEXT)
        else:
            started = f" ({n:,} done so far)" if n > 50 else ""
            self.index_label.configure(
                text="Picture matching: download a picture index of every card so cards are recognised by their "
                     f"picture, even on a poor webcam. One-time download, about 600 MB / 20 minutes{started}.")
            self.index_btn.configure(text="Resume" if n > 50 else "Download", fg_color=T.ACCENT, text_color="#fff")

    def _maybe_update_index(self) -> None:
        """Once a month, quietly add pictures of newly released cards."""
        done = self.visual_index.meta("complete")
        try:
            age_days = (time.time() - time.mktime(time.strptime(done, "%Y-%m-%d"))) / 86400 if done else 0
        except ValueError:
            age_days = 0
        if done and age_days > 30 and not self.index_builder.running:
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
            self.root.after(0, lambda: self._show_index_state(text))

        def work():
            try:
                self.index_builder.run(progress, stop)
                msg = None
            except Exception as e:
                msg = f"Picture index paused: {e}"
            self.root.after(0, lambda: (self._show_index_state(), msg and self.index_label.configure(text=msg)))

        self.index_builder.running = True
        self._show_index_state("Building the picture index: starting…")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------- camera loop
    def tick(self) -> None:
        self._drain_results()
        if self.tab.get() == "Scan":   # don't scan while you're building decks
            frame = self.camera.read() if self.camera.is_open() else None
            if frame is not None:
                self.last_frame = frame
                h, w = frame.shape[:2]
                scale = PREVIEW_W / w
                small = cv2.resize(frame, (PREVIEW_W, int(h * scale)))
                corners = find_card(small)
                self.last_corners = None if corners is None else corners / scale
                view = small.copy()
                if corners is not None:
                    color = (36, 165, 245) if self.busy else (255, 92, 124)  # BGR: amber / accent
                    cv2.polylines(view, [corners.astype(int)], True, color, 3, cv2.LINE_AA)
                img = T.rounded(Image.fromarray(cv2.cvtColor(view, cv2.COLOR_BGR2RGB)), 12)
                self._set_image(self.cam_label, "cam", img)
                if self.tuner is not None:
                    self._tune_step(frame)
                else:
                    self._auto_scan_step(frame)
            elif not self.camera.is_open() and not isinstance(self.camera, _NoCamera):
                self.set_status("This camera isn't working. Pick another one in the Camera menu below.", "error")
        self.root.after(30, self.tick)

    def _auto_scan_step(self, frame) -> None:
        if self.last_corners is None:
            self.stable = 0
            self.absent += 1
            if self.absent >= REMOVED_FRAMES:
                self.waiting_for_removal = False
            return
        self.absent = 0
        self.stable += 1
        if self.stable == 1:
            self.recent_crops.clear()
        if not self.busy and not self.waiting_for_removal:
            # keep the last few pictures of the card: they're combined into one cleaner picture
            self.recent_crops.append(warp_card(frame, self.last_corners.astype("float32")))
            if self.stable == STABLE_FRAMES and self._needs_tuning():
                self.start_tuning(auto=True)
                return
        if (self.auto_scan.get() and not self.busy and not self.waiting_for_removal
                and self.stable >= STABLE_FRAMES and self._can_recognise()):
            crop = best_of(list(self.recent_crops)) if self.recent_crops else \
                warp_card(frame, self.last_corners.astype("float32"))
            if sharpness(crop) >= MIN_SHARPNESS or self.stable >= SETTLED_FRAMES:
                self.waiting_for_removal = True
                self._start_scan(crop)

    def _can_recognise(self) -> bool:
        return self.reader is not None or self.visual_index.count() > 0

    def scan_now(self) -> None:
        if self.busy or self.last_frame is None:
            return
        if not self._can_recognise():
            messagebox.showinfo("Can't recognise cards yet",
                                "Set up the local AI or download the picture index first, "
                                "or use 'Add by name…'.")
            return
        if self.last_corners is not None:
            img = best_of(list(self.recent_crops)) if self.recent_crops else \
                warp_card(self.last_frame, self.last_corners.astype("float32"))
        else:
            img = self.last_frame  # no outline found: let the model look at the whole frame
        self.waiting_for_removal = True
        self._start_scan(img)

    def _start_scan(self, img) -> None:
        self.busy = True
        self.set_status("Reading card…", "busy")
        thumb = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        thumb.thumbnail((30, 42))
        self._set_image(self.crop_label, "crop", T.rounded(thumb, 4, bg=T.SURFACE))
        threading.Thread(target=self._scan_worker, args=(img,), daemon=True).start()

    def _scan_worker(self, img) -> None:
        try:
            result = self.recognizer.identify(img, self.reader)
            self.scryfall.image_path(result.card)  # warm the image cache off the UI thread
            self.results.put(("card", (result.card, result.reading)))
        except NotRecognised as e:
            self.results.put(("error", str(e) + ("" if self.visual_index.count() else
                                                 " Downloading the picture index helps with poor webcams.")))
        except ScryfallError as e:
            self.results.put(("error", str(e)))
        except Exception as e:  # network, model, parsing
            msg = f"{type(e).__name__}: {e}"
            if "authentication" in msg.lower() or "api_key" in msg.lower():
                msg = ("No Anthropic credentials. Run `ant auth login` or set ANTHROPIC_API_KEY, "
                       "or use the default local reader.")
            elif "ConnectionError" in msg or "Connection refused" in msg:
                msg = "Can't reach the AI model. Is Ollama still running?"
            elif "Timeout" in msg:
                msg = "The AI model took too long. A smaller model (e.g. qwen2.5vl:3b) is faster."
            self.results.put(("error", msg))

    def _drain_results(self) -> None:
        try:
            while True:
                kind, payload = self.results.get_nowait()
                self.busy = False
                if kind == "error":
                    self.set_status(payload, "error")
                    self.waiting_for_removal = True
                else:
                    card, reading = payload
                    self.show_card(card, reading)
                    if reading.foil:
                        self.foil.set(True)
                    if self.auto_add.get() and reading.confidence == "high":
                        self.add_current()
        except queue.Empty:
            pass

    # ------------------------------------------------------------ result
    def show_card(self, card: dict, reading: CardReading | None = None) -> None:
        self.current_card = card
        self.current_reading = reading
        note = ""
        if reading and reading.notes and ("picture" in reading.notes):
            note = f"{reading.notes} · {reading.confidence} confidence"
        elif reading:
            note = (f"Read as {reading.name} · {reading.set_code or '?'} {reading.collector_number or ''}"
                    f" · {reading.confidence} confidence")
            if reading.set_code and reading.set_code.lower() != card.get("set"):
                note += "\n⚠ Set differs from what was read: check the printing."
        self.card_view.show(card, note)
        self.set_status(f"Found {card['name']} ({card.get('set', '').upper()}). "
                        "Press Enter to add, or swap in the next card.", "ok")

    def add_current(self) -> None:
        if not self.current_card:
            return
        self.collection.add(self.current_card, foil=self.foil.get(), condition=self.condition.get(),
                            binder_id=self._binder_id())
        self.set_status(f"Added {self.current_card['name']}{' (foil)' if self.foil.get() else ''} "
                        f"to {self.target_binder.get()}. Next card!", "ok")
        self.foil.set(False)
        self.current_card = None
        self.data_changed()

    def choose_printing(self) -> None:
        if not self.current_card:
            return
        try:
            prints = self.scryfall.prints_of(self.current_card)
        except Exception as e:
            messagebox.showerror("Scryfall", str(e))
            return
        win = ctk.CTkToplevel(self.root)
        win.title(f"Printings of {self.current_card['name']}")
        win.geometry("480x560")
        win.configure(fg_color=T.BG)
        win.transient(self.root)
        ctk.CTkLabel(win, text=f"{len(prints)} printings", font=T.F(16, "bold"),
                     text_color=T.TEXT).pack(anchor="w", padx=18, pady=(16, 8))
        lst = ctk.CTkScrollableFrame(win, fg_color=T.PANEL, corner_radius=14)
        lst.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        def pick(p):
            self.show_card(p, self.current_reading)
            win.destroy()

        for p in prints:
            txt = (f"{p.get('set', '').upper():<6}  #{p.get('collector_number', ''):<6}  "
                   f"{p.get('set_name')}  ·  {p.get('released_at', '')[:4]}")
            ctk.CTkButton(lst, text=txt, anchor="w", command=lambda p=p: pick(p), height=34,
                          fg_color="transparent", hover_color=T.SURFACE, text_color=T.TEXT,
                          font=T.F(12), corner_radius=8).pack(fill="x", pady=1)

    def manual_lookup(self) -> None:
        res = T.form_dialog(self.root, "Add by name", [
            {"key": "name", "label": "Card name", "placeholder": "e.g. Sol Ring"},
            {"key": "set", "label": "Set code (optional)", "placeholder": "e.g. C21", "required": False}],
            ok_text="Find")
        if not res:
            return
        try:
            card = self.scryfall.named(res["name"], res.get("set") or None)
        except ScryfallError as e:
            messagebox.showerror("Scryfall", str(e))
            return
        if card:
            self.show_tab("Scan")
            self.show_card(card)
        else:
            self.set_status(f"No match for “{res['name']}”.", "error")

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

    def _close_ai_changed(self) -> None:
        self.settings["close_ai_on_exit"] = bool(self.close_ai.get())
        self._save_settings()

    def close(self) -> None:
        self._stop.set()
        self._index_stop.set()
        self.root.withdraw()          # disappear at once; the rest takes a moment
        self.camera.release()
        if self.reader_pref == "local":
            if self.close_ai.get():
                setup_ai.stop_ollama(self.ollama_url, self._ollama_proc)   # Ollama closes completely
            elif setup_ai.is_local_url(self.ollama_url):
                setup_ai.unload_models(self.ollama_url)   # Ollama keeps running but frees its memory
        self.root.destroy()


BG_COLOR = T.BG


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
