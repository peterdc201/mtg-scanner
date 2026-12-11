"""App updates: the header button, the check at start-up and the "App updates" window."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path

import customtkinter as ctk

from . import theme as T
from . import updater

IDLE, CHECKING, CURRENT, AVAILABLE, WORKING, READY, FAILED = (
    "idle", "checking", "current", "available", "working", "ready", "failed")


class Updates:
    """What the updater is doing. Lives as long as the app, so an update keeps going with the window shut."""

    def __init__(self, app):
        self.app = app
        self.data_dir = Path(app.data_dir)
        self.state, self.message, self.fraction = IDLE, "", None
        self.latest: updater.Latest | None = None
        self.changes: list[str] = []
        self.new_program: Path | None = None
        self.listeners: list = []
        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.key = updater.load_key(self.data_dir)
        updater.tidy(self.data_dir)
        app.root.after(200, self._drain)

    # --------------------------------------------------------------- state
    @property
    def busy(self) -> bool:
        return bool(self.worker and self.worker.is_alive())

    def _set(self, state: str, message: str = "", fraction: float | None = None) -> None:
        self.state, self.message, self.fraction = state, message, fraction
        for fn in list(self.listeners):
            try:
                fn()
            except tk.TclError:
                self.listeners.remove(fn)

    def _drain(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "progress":
                    self._set(WORKING, *payload)
                elif kind == "checked":
                    self.latest, self.changes = payload
                    if self.latest.sha == updater.installed_commit():
                        self._set(CURRENT, "You have the newest version.")
                    else:
                        if self.state != AVAILABLE:
                            self.app.set_status("A new version of the app is on GitHub: click ⬆ at the top "
                                                "to update.", "ok")
                        self._set(AVAILABLE, "A new version is ready to install.")
                elif kind == "built":
                    self.new_program = payload
                    self._set(READY, "The new version is ready. Restart to start using it.", 1.0)
                    self.app.set_status("The update is ready: click ↻ at the top to restart into it.", "ok")
                elif kind == "error":
                    self._set(FAILED, payload)
        except queue.Empty:
            pass
        try:
            self.app.root.after(200, self._drain)
        except tk.TclError:
            pass  # nosec B110 - the app is closing

    def _start(self, job) -> None:
        if self.busy:
            return

        def run():
            try:
                job()
            except updater.UpdateError as e:
                self.events.put(("error", str(e)))
            except Exception as e:  # keep the app alive whatever happens in the background
                self.events.put(("error", f"The update stopped: {e or type(e).__name__}"))

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    # ------------------------------------------------------------- actions
    def set_key(self, key: str) -> None:
        updater.save_key(self.data_dir, key)          # raises UpdateError for something that isn't a key
        self.key = key.strip()

    def forget_key(self) -> None:
        updater.forget_key(self.data_dir)
        self.key = ""
        self.latest, self.changes = None, []
        self._set(IDLE)

    def check(self, quiet: bool = False) -> None:
        if not self.key or self.busy or self.state == READY:
            return
        if not quiet:
            self._set(CHECKING, "Checking GitHub…")
        key, installed = self.key, updater.installed_commit()

        def job():
            latest = updater.latest(key)
            changes = updater.changes_since(key, installed, latest.sha) if latest.sha != installed else []
            self.events.put(("checked", (latest, changes)))

        if quiet:   # the start-up check says nothing unless there's news
            def job_quiet():
                try:
                    job()
                except updater.UpdateError:
                    pass  # nosec B110 - offline at start-up is fine; the window shows errors on demand
            self._start(job_quiet)
        else:
            self._start(job)

    def update(self) -> None:
        if not self.latest or self.busy:
            return
        key, latest, sha, data_dir = self.key, self.latest, self.latest.sha, self.data_dir

        def progress(msg, frac):
            self.events.put(("progress", (msg, frac)))

        def job():
            if latest.program_asset:        # GitHub already built and tested it: just download it
                self.events.put(("built", updater.download_program(key, latest, data_dir, progress)))
                return
            src = updater.download(key, sha, data_dir, progress)
            ready = updater.build(src, data_dir, progress) if updater.is_frozen() \
                else updater.prepare_source(src, data_dir, progress)
            self.events.put(("built", ready))

        self._set(WORKING, "Starting…", 0.0)
        self._start(job)

    def restart(self) -> None:
        if self.state != READY or not self.new_program:
            return
        try:
            cmd = updater.install(self.new_program, self.data_dir)
        except updater.UpdateError as e:
            self._set(FAILED, str(e))
            return
        self.app.close()
        updater.start(cmd)


class UpdateButton:
    """The small header button; it lights up when there's something to install."""

    def __init__(self, master, updates: Updates, open_window):
        self.updates = updates
        self.btn = T.button(master, "⟳", open_window, height=32, width=36)
        updates.listeners.append(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        u = self.updates
        if u.state == AVAILABLE:
            text, primary, width = "⬆", True, 36
        elif u.state == WORKING:
            text, primary, width = f"{int((u.fraction or 0) * 100)}%", False, 48
        elif u.state == READY:
            text, primary, width = "↻", True, 36
        else:
            text, primary, width = "⟳", False, 36
        style = dict(fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, text_color=T.ACCENT_TEXT) if primary else \
            dict(fg_color=T.SURFACE, hover_color=T.BORDER, text_color=T.TEXT)
        self.btn.configure(text=text, width=width, **style)


class UpdateWindow:
    def __init__(self, app, updates: Updates):
        self.app, self.u = app, updates
        win = self.win = ctk.CTkToplevel(app.root)
        win.title("App updates")
        win.configure(fg_color=T.BG)
        win.resizable(False, False)
        win.transient(app.root)
        body = self.body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)
        T.title(body, "App updates", 18).pack(anchor="w")
        self.version = ctk.CTkLabel(body, text="", font=T.F(13), text_color=T.MUTED, justify="left", anchor="w",
                                    wraplength=480)
        self.version.pack(fill="x", pady=(4, 14))

        # --- the GitHub key
        T.section(body, "GitHub key").pack(anchor="w")
        self.key_box = ctk.CTkFrame(body, fg_color="transparent")
        self.key_box.pack(fill="x", pady=(6, 14))

        # --- what's new + progress
        T.section(body, "What's new").pack(anchor="w")
        self.changes = ctk.CTkTextbox(body, height=130, width=480, fg_color=T.SURFACE, text_color=T.TEXT,
                                      font=T.F(12), corner_radius=10, border_width=1, border_color=T.BORDER,
                                      wrap="word")
        self.changes.pack(fill="x", pady=(6, 12))
        self.status = ctk.CTkLabel(body, text="", font=T.F(13), text_color=T.TEXT, anchor="w", justify="left",
                                   wraplength=480)
        self.status.pack(fill="x")
        self.bar = ctk.CTkProgressBar(body, progress_color=T.ACCENT, fg_color=T.SURFACE, height=10,
                                      corner_radius=5, width=480)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(8, 12))

        self.auto = tk.BooleanVar(value=app.settings.get("update_check", True))
        T.switch(body, "Check for updates when the app starts", self.auto, self._auto_changed).pack(anchor="w")

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", pady=(16, 0))
        self.main_btn = T.button(row, "Update now", self._main, primary=True, width=190)
        self.main_btn.pack(side="right")
        self.check_btn = T.button(row, "Check now", lambda: self.u.check(), width=110)
        self.check_btn.pack(side="right", padx=8)
        T.button(row, "Close", self.close, width=90).pack(side="left")

        self.u.listeners.append(self.refresh)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        self._build_key_box()
        self.refresh()
        if self.u.key and self.u.state in (IDLE, FAILED):
            self.u.check()
        win.after(50, self._place)

    def _place(self) -> None:
        root, win = self.app.root, self.win
        win.update_idletasks()
        x = root.winfo_rootx() + (root.winfo_width() - win.winfo_reqwidth()) // 2
        y = root.winfo_rooty() + (root.winfo_height() - win.winfo_reqheight()) // 4
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.lift()
        win.focus_force()

    def close(self) -> None:
        if self.refresh in self.u.listeners:
            self.u.listeners.remove(self.refresh)
        self.win.destroy()

    # ----------------------------------------------------------------- key
    def _build_key_box(self) -> None:
        for w in self.key_box.winfo_children():
            w.destroy()
        box = self.key_box
        if self.u.key:
            ctk.CTkLabel(box, text=f"✓  Saved (…{self.u.key[-4:]})", font=T.F(13), text_color=T.OK
                         ).pack(side="left")
            T.button(box, "Remove", self._remove_key, danger=True, width=90, height=30).pack(side="right")
            T.button(box, "Change", self._change_key, width=90, height=30).pack(side="right", padx=8)
            return
        ctk.CTkLabel(box, text=f"Your app's code is in a private GitHub repository ({updater.REPO}), so the app "
                               "needs a read-only key to download updates. You only do this once:\n"
                               "1. Click Make a key and sign in to GitHub.\n"
                               "2. Repository access: Only select repositories → mtg-scanner.\n"
                               "3. Permissions: Contents → Read-only. Pick an expiry (up to a year).\n"
                               "4. Generate the key, copy it and paste it here.",
                     font=T.F(12), text_color=T.MUTED, justify="left", anchor="w", wraplength=480
                     ).pack(fill="x", pady=(0, 8))
        line = ctk.CTkFrame(box, fg_color="transparent")
        line.pack(fill="x")
        self.key_entry = T.entry(line, "github_pat_…", show="•", width=250)
        self.key_entry.pack(side="left", fill="x", expand=True)
        self.key_entry.bind("<Return>", lambda e: self._save_key())
        T.button(line, "Save key", self._save_key, primary=True, width=90).pack(side="left", padx=(8, 0))
        T.button(line, "Make a key", lambda: webbrowser.open(updater.NEW_KEY_URL), width=100
                 ).pack(side="left", padx=(8, 0))

    def _save_key(self) -> None:
        try:
            self.u.set_key(self.key_entry.get())
        except updater.UpdateError as e:
            self.status.configure(text=str(e), text_color=T.ERROR)
            return
        self._build_key_box()
        self.u.check()

    def _change_key(self) -> None:
        self.u.key = ""
        self._build_key_box()
        self.refresh()
        self.u.key = updater.load_key(self.u.data_dir)   # still saved until a new one replaces it

    def _remove_key(self) -> None:
        self.u.forget_key()
        self._build_key_box()

    # -------------------------------------------------------------- display
    def _auto_changed(self) -> None:
        self.app.settings["update_check"] = bool(self.auto.get())
        self.app._save_settings()

    def _main(self) -> None:
        if self.u.state == READY:
            self.u.restart()
        else:
            self.u.update()

    def refresh(self) -> None:
        u = self.u
        installed = updater.installed_commit()
        mine = f"Installed: version {installed[:7]}" if installed else "Installed: version not known yet"
        if u.latest:
            mine += f"\nNewest on GitHub: version {u.latest.sha[:7]} from {u.latest.date}"
        self.version.configure(text=mine)

        lines = u.changes or ([u.latest.message] if u.latest and u.state != CURRENT else [])
        if u.state == CURRENT:
            text = "Nothing new. You're up to date."
        elif lines:
            text = "\n".join(f"•  {line}" for line in lines)
        elif not u.key:
            text = "Add your GitHub key above to see what's new."
        else:
            text = ""
        self.changes.configure(state="normal")
        self.changes.delete("1.0", "end")
        self.changes.insert("1.0", text)
        self.changes.configure(state="disabled")

        color = {FAILED: T.ERROR, CURRENT: T.OK, READY: T.OK}.get(u.state, T.TEXT)
        message = u.message
        if u.state == AVAILABLE and updater.is_frozen() and not (u.latest and u.latest.program_asset):
            message += " The app rebuilds itself: about 5 minutes the first time, quicker after. " \
                       "You can keep scanning meanwhile."
        self.status.configure(text=message, text_color=color)
        self.bar.set(u.fraction if u.fraction is not None else (1.0 if u.state in (CURRENT, READY) else 0.0))

        main_text = {READY: "Restart now", WORKING: "Updating…"}.get(u.state, "Update now")
        can_main = (u.state == AVAILABLE) or (u.state == READY) or (u.state == FAILED and u.latest is not None
                                                                     and u.latest.sha != installed)
        self.main_btn.configure(text=main_text, state="normal" if can_main and u.key else "disabled")
        self.check_btn.configure(state="disabled" if u.busy or not u.key or u.state == READY else "normal")
