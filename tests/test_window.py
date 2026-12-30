"""The window can be minimized, resized and messed about with: nothing breaks, nothing is scanned
while it's minimized, the layout fits a small window, and pop-up windows stay on the screen."""
import sys
import time

import customtkinter as ctk
import pytest
from conftest import pump
import test_app
from test_app import CARD, Webcam

from mtg_scanner import gui as G
from mtg_scanner import recognize

app = test_app.app                    # the app fixture, shared with test_app.py


def errors(tmp_path) -> str:
    log = tmp_path / "error.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


@pytest.fixture
def counting(app, monkeypatch):
    """The app with a pretend card under the camera, and the reads counted."""
    calls = []

    def identify(img, early=None):
        calls.append(time.monotonic())
        return recognize.Result(card=dict(CARD), reading=recognize.CardReading(name=CARD["name"], confidence="high"),
                                points=0)
    monkeypatch.setattr(app, "_can_recognise", lambda: True)
    monkeypatch.setattr(app.recognizer, "identify", identify)
    app.calls = calls
    return app


def minimize(root):
    """Minimize the window. (Where nothing manages the windows, as on a test machine's virtual
    screen, minimizing does nothing: hiding it is then the same for the app.)"""
    root.iconify()
    pump(root, 0.3)
    if root.state() != "iconic":
        root.withdraw()
        pump(root, 0.2)
    assert root.state() in ("iconic", "withdrawn")


def restore(root):
    root.deiconify()
    pump(root, 0.3)


def frames_shown(app, seconds):
    shown = []
    real = app._set_image
    app._set_image = lambda label, key, img: (shown.append(key), real(label, key, img))
    pump(app.root, seconds)
    app._set_image = real
    return shown.count("cam")


def test_nothing_is_scanned_while_minimized(counting, tmp_path):
    app = counting
    Webcam.mode = "empty"
    pump(app.root, 2, until=lambda: app.last_frame is not None)
    minimize(app.root)
    assert app._window_hidden()
    Webcam.mode = "card"                       # a card put down while the window is minimized
    assert frames_shown(app, 3) == 0           # the camera picture isn't even drawn
    assert app.calls == [], "a card was read while the window was minimized"
    restore(app.root)
    assert pump(app.root, 15, until=lambda: app.calls), "after restoring, the card wasn't read"
    assert len(app.calls) == 1
    assert "Traceback" not in errors(tmp_path)


def test_minimizing_does_not_restart_the_camera(app, tmp_path):
    Webcam.mode = "empty"
    pump(app.root, 2, until=lambda: app.last_frame is not None)
    opens = Webcam.opens
    minimize(app.root)
    pump(app.root, G.CAMERA_STALL + 2)         # longer than a stalled camera is given
    restore(app.root)
    pump(app.root, 2)
    assert Webcam.opens == opens, "the camera was restarted just because the window was minimized"
    assert frames_shown(app, 1) > 5
    assert "Traceback" not in errors(tmp_path)


def test_the_layout_fits_a_small_window(app):
    root = app.root
    root.geometry("1460x900")
    pump(root, 1)
    scale = ctk.ScalingTracker.get_window_scaling(root)
    # (Windows doesn't make a window bigger than the screen: GitHub's test PCs have a small one)
    full = root.winfo_width() >= 1460 * scale - 4 and root.winfo_height() >= 900 * scale - 4
    assert full or sys.platform == "win32"
    if full:
        assert app._preview[0] == G.PREVIEW_W and app.card_view.image_size == (250, 348)
    w, h = G.MIN_WINDOW
    root.geometry(f"{w}x{h}")
    pump(root, 1)
    assert app._preview[0] < G.PREVIEW_W and app.card_view.image_size[1] < 348
    # what matters most is still in the window: the buttons under the card and the camera
    bottom = root.winfo_rooty() + h * scale
    for button in (app.add_btn, app.index_btn):
        assert button.winfo_rooty() + button.winfo_height() <= bottom + 2, f"{button.cget('text')} is cut off"
    if full:
        root.geometry("1460x900")
        pump(root, 1)
        assert app._preview[0] == G.PREVIEW_W and app.card_view.image_size == (250, 348)


def test_resizing_about_and_switching_tabs_breaks_nothing(app, tmp_path):
    root = app.root
    Webcam.mode = "card"
    for i in range(30):
        w, h = (1100 + (i * 97) % 500, 640 + (i * 53) % 300)
        root.geometry(f"{w}x{h}")
        if i % 7 == 0:
            app.show_tab(G.TABS[(i // 7) % len(G.TABS)])
        if i % 11 == 0:
            minimize(root)
        elif i % 11 == 1:
            restore(root)
        pump(root, 0.05)
    restore(root)
    app.show_tab("Scan")
    root.geometry("1460x900")
    pump(root, 1)
    assert frames_shown(app, 1) > 5, "the camera picture stopped"
    assert "Traceback" not in errors(tmp_path)


def test_pop_ups_stay_on_the_screen(app, tmp_path):
    app.open_settings()
    pump(app.root, 0.5)
    win = app._settings_window.win
    win.geometry(f"+{win.winfo_screenwidth() + 300}+{-200}")     # pushed off the screen
    pump(app.root, 0.2)
    from mtg_scanner import theme as T
    T.keep_on_screen(win, 10)
    pump(app.root, 0.5)
    assert 0 <= win.winfo_x() <= win.winfo_screenwidth() - 50 and win.winfo_y() >= 0
    assert win.winfo_height() <= win.winfo_screenheight()
    minimize(app.root)                         # minimized with a pop-up open, then back
    restore(app.root)
    win.destroy()
    pump(app.root, 0.5)
    assert frames_shown(app, 1) > 5
    assert "Traceback" not in errors(tmp_path)
