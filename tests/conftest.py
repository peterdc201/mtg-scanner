"""Shared test helpers. Run the tests with:  python -m pytest
(On Linux without a screen, GUI tests need a virtual one:  xvfb-run -a python -m pytest)"""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(__file__).resolve().parent / "data"
sys.path.insert(0, str(ROOT))


# --------------------------------------------------------------- no internet
@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Tests never reach the internet (Scryfall, GitHub, Ollama, ECB): only pretend local servers."""
    real = requests.Session.request

    def guarded(self, method, url, *a, **kw):
        if urlparse(url).hostname not in ("127.0.0.1", "localhost"):
            raise requests.ConnectionError(f"tests are offline: {url}")
        return real(self, method, url, *a, **kw)
    monkeypatch.setattr(requests.Session, "request", guarded)


# ------------------------------------------------------------ pretend servers
class Server:
    """A tiny local web server: routes = {(method, path): handler(request_json) -> (status, body)}."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw
                server.requests.append((method, self.path, body, dict(self.headers)))
                fn = server.routes.get((method, self.path)) or server.routes.get((method, "*"))
                if fn is None:
                    status, out = 404, {"error": "not found"}
                else:
                    status, out = fn(body, self)
                if out is None:          # the handler wrote the reply itself (streaming)
                    return
                data = out if isinstance(out, bytes) else json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_DELETE(self):
                self._handle("DELETE")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    made = []

    def make(routes):
        s = Server(routes)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


# ----------------------------------------------------------------------- GUI
@pytest.fixture
def tk_root():
    """A CustomTkinter main window, or skip when there's no screen to draw on."""
    import tkinter

    import customtkinter as ctk
    ctk.set_appearance_mode("dark")
    try:
        root = ctk.CTk()
    except tkinter.TclError as e:
        pytest.skip(f"no display: {e}")
    root.report_callback_exception = _raise_later
    _errors.clear()
    yield root
    try:
        root.destroy()
    except tkinter.TclError:
        pass
    # Tidy away this window's leftovers (fonts, pictures, settings) now, on the main thread. Left
    # to Python's garbage collector they could be freed later on a background thread, which then
    # waits forever for this closed window's Tk to answer. (The app has one window for its whole
    # life, so this only happens in tests.)
    import gc
    gc.collect()
    if _errors:
        raise _errors[0][1]


_errors: list = []


def _raise_later(exc_type, exc, tb):
    _errors.append((exc_type, exc, tb))


def pump(root, seconds: float, until=None) -> bool:
    """Let the window run for a while (or until `until()` is true). Returns whether `until` came true.

    It runs the real event loop in short stretches, as the app does, because the app's background
    threads hand their results to the window through it."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        due = time.monotonic() + 0.05

        def stop():
            # Again and again, until the loop has really stopped: on Windows, CustomTkinter draws the
            # window before its loop starts, and a "quit" that comes during that is forgotten. (Said
            # once, a slow PC then waited here forever.)
            nonlocal timer
            timer = root.after(10, stop)
            if time.monotonic() >= due:
                root.quit()
        timer = root.after(10, stop)
        root.mainloop()
        try:
            root.after_cancel(timer)
        except Exception:  # nosec B110 - the window was closed meanwhile
            pass
        if until is not None and until():
            return True
    return until() if until is not None else True


# -------------------------------------------------------------- pretend cards
def fake_card(seed: int = 1, size=(488, 680)):
    """A made-up card picture with as much detail as a real one (frame, art, name, rules text), so
    picture fingerprints and matching points behave as they do on real cards. Different seeds
    give different cards: as different as real ones (own words, art and layout).

    To try the tests on real card pictures instead, put some in a folder and set
    MTG_TEST_CARDS to it (they're used in name order, by seed)."""
    import os
    import string

    import cv2
    import numpy as np
    folder = os.environ.get("MTG_TEST_CARDS")
    if folder:
        pictures = sorted(Path(folder).glob("*.jpg"))
        return cv2.resize(cv2.imread(str(pictures[(seed - 1) % len(pictures)])), size,
                          interpolation=cv2.INTER_AREA)
    rng = np.random.default_rng(seed)
    w, h = size

    def word(lo=2, hi=9):
        return "".join(rng.choice(list(string.ascii_lowercase), int(rng.integers(lo, hi))))

    fonts = [cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_DUPLEX, cv2.FONT_HERSHEY_COMPLEX,
             cv2.FONT_HERSHEY_TRIPLEX]
    img = np.full((h, w, 3), 20, np.uint8)                                   # black border
    frame_color = tuple(int(c) for c in rng.integers(60, 230, 3))
    cv2.rectangle(img, (18, 18), (w - 18, h - 18), frame_color, -1)
    bar = tuple(int(c) for c in rng.integers(170, 240, 3))
    art_bottom = int(rng.integers(300, 380))
    cv2.rectangle(img, (30, 30), (w - 30, 70), bar, -1)                      # name bar
    cv2.putText(img, word(4, 9).capitalize() + " " + word(3, 8).capitalize(), (40, 60),
                fonts[int(rng.integers(0, 4))], 0.85, (15, 15, 15), 2, cv2.LINE_AA)
    art = np.zeros((art_bottom - 80, w - 60, 3), np.uint8)                   # the art
    art[:] = tuple(int(c) for c in rng.integers(20, 140, 3))
    aw, ah = w - 60, art_bottom - 80
    for _ in range(int(rng.integers(30, 60))):
        color = tuple(int(c) for c in rng.integers(0, 256, 3))
        kind = rng.random()
        if kind < 0.4:
            cv2.circle(art, (int(rng.integers(0, aw)), int(rng.integers(0, ah))), int(rng.integers(4, 60)),
                       color, -1, cv2.LINE_AA)
        elif kind < 0.8:
            n = int(rng.integers(3, 7))
            pts = np.stack([rng.integers(0, aw, n), rng.integers(0, ah, n)], 1).astype(np.int32)
            cv2.fillPoly(art, [pts], color, cv2.LINE_AA)
        else:
            cv2.line(art, (int(rng.integers(0, aw)), int(rng.integers(0, ah))),
                     (int(rng.integers(0, aw)), int(rng.integers(0, ah))), color, int(rng.integers(1, 6)),
                     cv2.LINE_AA)
    img[80:art_bottom, 30:w - 30] = cv2.GaussianBlur(art, (0, 0), 1.2)
    top = art_bottom + 8
    cv2.rectangle(img, (30, top), (w - 30, top + 34), bar, -1)              # type line
    cv2.putText(img, word(5, 9).capitalize() + " - " + word(4, 8).capitalize(), (40, top + 25),
                fonts[int(rng.integers(0, 4))], 0.65, (15, 15, 15), 1, cv2.LINE_AA)
    box = tuple(int(c) for c in rng.integers(200, 245, 3))
    cv2.rectangle(img, (36, top + 42), (w - 36, h - 60), box, -1)            # rules text
    font = fonts[int(rng.integers(0, 4))]
    y = top + 70
    while y < h - 75:
        x = 46 + int(rng.integers(0, 30))
        line = " ".join(word() for _ in range(int(rng.integers(3, 7))))
        cv2.putText(img, line, (x, y), font, 0.55, (25, 25, 25), 1, cv2.LINE_AA)
        y += int(rng.integers(24, 34))
    cv2.putText(img, f"{int(rng.integers(0, 13))}/{int(rng.integers(1, 13))}", (w - 110, h - 30),
                cv2.FONT_HERSHEY_DUPLEX, 0.8, (15, 15, 15), 2, cv2.LINE_AA)
    return img
