"""The "Set up local AI" window: pick a model, then install Ollama + download it with progress."""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from . import setup_ai
from . import theme as T


class AISetupWindow:
    def __init__(self, app):
        self.app = app
        self.stop = threading.Event()
        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None

        win = self.win = ctk.CTkToplevel(app.root)
        win.title("Set up local AI")
        win.configure(fg_color=T.BG)
        T.keep_on_screen(win)
        win.resizable(False, False)
        win.transient(app.root)
        win.protocol("WM_DELETE_WINDOW", self.close)
        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        T.title(body, "Set up local AI", 18).pack(anchor="w")
        installed = setup_ai.installed_models(app.ollama_url) is not None or setup_ai.find_ollama()
        have = setup_ai.installed_models(app.ollama_url) or []
        if setup_ai.old_models(have):
            steps = ("This downloads Qwen3-VL, the newer card-reading AI: it reads names, set codes and "
                     "foreign cards more reliably. Ollama is updated first if it's too old for it.")
        elif installed:
            steps = "Ollama is already installed. This downloads the card-reading model into it."
        elif sys.platform == "win32":
            steps = ("This downloads Ollama from ollama.com, checks it is signed by Ollama, and opens its "
                     "installer. Then it downloads the card-reading model.")
        else:
            steps = ("This opens the Ollama download page for you to install it. Once Ollama is running, "
                     "the card-reading model is downloaded automatically.")
        ctk.CTkLabel(body, text=f"Ollama is free and runs the AI on your own computer, so card photos never "
                                f"leave it.\n\n{steps}", font=T.F(13), text_color=T.MUTED, justify="left",
                     anchor="w", wraplength=440).pack(fill="x", pady=(6, 14))

        T.section(body, "Model").pack(anchor="w")
        self.labels = {label: (model, gb) for label, model, gb in setup_ai.MODELS}
        self.choice = tk.StringVar(value=setup_ai.MODELS[0][0])
        self.picker = T.segmented(body, list(self.labels), self.choice, height=34)
        self.picker.pack(fill="x", pady=(6, 4))
        ctk.CTkLabel(body, text="Use the lighter model if your PC has less than 16 GB of memory or no graphics card.",
                     font=T.F(11), text_color=T.MUTED, anchor="w", wraplength=440,
                     justify="left").pack(fill="x", pady=(0, 14))

        self.status = ctk.CTkLabel(body, text="Ready.", font=T.F(13), text_color=T.TEXT, anchor="w",
                                   justify="left", wraplength=440)
        self.status.pack(fill="x")
        self.bar = ctk.CTkProgressBar(body, progress_color=T.ACCENT, fg_color=T.SURFACE, height=10,
                                      corner_radius=5, width=440)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(8, 18))

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        self.start_btn = T.button(row, "Start setup", self.start, primary=True, width=150)
        self.start_btn.pack(side="right")
        self.cancel_btn = T.button(row, "Cancel", self.close, width=100)
        self.cancel_btn.pack(side="right", padx=8)

        win.after(100, self._drain)
        win.after(50, self._place)

    def _place(self) -> None:
        """Centre over the main window and bring to the front."""
        root, win = self.app.root, self.win
        win.update_idletasks()
        x = root.winfo_rootx() + (root.winfo_width() - win.winfo_reqwidth()) // 2
        y = root.winfo_rooty() + (root.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.lift()
        win.focus_force()

    # ----------------------------------------------------------- worker
    def start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        model, gb = self.labels[self.choice.get()]
        self.stop.clear()
        self.start_btn.configure(state="disabled", text="Working…")
        self.picker.configure(state="disabled")
        self.status.configure(text_color=T.TEXT)
        self.bar.configure(mode="indeterminate")
        self.bar.start()

        def progress(msg: str, frac: float | None) -> None:
            self.events.put(("progress", msg, frac))

        def work():
            try:
                name = setup_ai.run_setup(self.app.ollama_url, model, gb, self.stop, progress)
                self.events.put(("done", name, None))
            except setup_ai.Cancelled as e:
                self.events.put(("cancelled", str(e), None))
            except Exception as e:
                self.events.put(("error", str(e) or type(e).__name__, None))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _drain(self) -> None:
        try:
            while True:
                kind, msg, frac = self.events.get_nowait()
                if kind == "progress":
                    self.status.configure(text=msg)
                    if frac is None:
                        if self.bar.cget("mode") != "indeterminate":
                            self.bar.configure(mode="indeterminate")
                            self.bar.start()
                    else:
                        if self.bar.cget("mode") != "determinate":
                            self.bar.stop()
                            self.bar.configure(mode="determinate")
                        self.bar.set(frac)
                elif kind == "done":
                    self._finish(True, f"✓ All set! Using {msg}. Put a card under the camera to try it.")
                    self.app.reload_reader(msg)
                    self.cancel_btn.configure(text="Close")
                    self.start_btn.pack_forget()
                    self.win.after(300, self._offer_cleanup)
                else:
                    if kind == "cancelled" and not self.win.winfo_exists():
                        return
                    self._finish(False, msg)
        except queue.Empty:
            pass
        except tk.TclError:   # window closed
            return
        self.win.after(150, self._drain)

    def _offer_cleanup(self) -> None:
        """After switching to the new model, offer to delete the old one to free its disk space."""
        url = self.app.ollama_url
        if not setup_ai.is_local_url(url):
            return
        old = setup_ai.old_models(setup_ai.installed_models(url) or [])
        if not old:
            return
        names = ", ".join(old)
        if not messagebox.askyesno("Remove the old AI model?",
                                   f"The new model is ready. The old one ({names}) isn't needed any more.\n\n"
                                   "Remove it to free about 3 to 6 GB of disk space?", parent=self.win):
            return
        try:
            for name in old:
                setup_ai.delete_model(url, name)
            self.status.configure(text=self.status.cget("text") + f"\nRemoved {names}.")
        except Exception as e:
            self.status.configure(text=f"Couldn't remove {names}: {e}", text_color=T.ERROR)

    def _finish(self, ok: bool, msg: str) -> None:
        self.bar.stop()
        self.bar.configure(mode="determinate")
        self.bar.set(1 if ok else 0)
        self.status.configure(text=msg, text_color=T.OK if ok else T.ERROR)
        if not ok:
            self.start_btn.configure(state="normal", text="Retry")
            self.picker.configure(state="normal")

    def close(self) -> None:
        self.stop.set()      # stops downloads; a model download resumes next time
        self.win.destroy()
