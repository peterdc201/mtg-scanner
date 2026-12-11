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
        root.after(50, root.quit)
        root.mainloop()
        if until is not None and until():
            return True
    return until() if until is not None else True
