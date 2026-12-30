"""The real app window, with a pretend webcam and no internet: scanning, binders, the camera
watchdog, error recovery and the AI upgrade button."""
import time

import cv2
import numpy as np
import pytest
from conftest import DATA, pump

from mtg_scanner import camera as C
from mtg_scanner import crashlog, recognize, setup_ai, updater
from mtg_scanner import gui as G
from mtg_scanner import identify as I
from mtg_scanner import tab_collection as TC

CARD = {"id": "11111111-2222-3333-4444-555555555555", "name": "Lightning Bolt", "set": "m10",
        "set_name": "Magic 2010", "collector_number": "146", "type_line": "Instant", "rarity": "common",
        "lang": "en", "mana_cost": "{R}", "oracle_text": "Lightning Bolt deals 3 damage to any target.",
        "prices": {"usd": "1.50"}, "image_uris": {"normal": "https://cards.scryfall.io/normal/front/x.jpg"},
        "finishes": ["nonfoil", "foil"]}


class Webcam:
    """A pretend webcam: 'card' shows a card on a grey table, 'empty' the table, 'black' nothing."""
    mode = "card"
    opens = 0

    def __init__(self, *a):
        Webcam.opens += 1
        self.opened = True
        card = cv2.resize(cv2.imread(str(DATA / "card.jpg")), (300, 419))
        self.table = np.full((720, 1280, 3), 90, np.uint8)
        self.with_card = self.table.copy()
        self.with_card[150:569, 490:790] = card

    def isOpened(self):  # noqa: N802
        return self.opened

    def set(self, prop, value):
        return True

    def get(self, prop):
        return 0.0

    def read(self):
        time.sleep(1 / 30)
        if Webcam.mode == "black":
            return True, np.zeros((720, 1280, 3), np.uint8)
        frame = (self.with_card if Webcam.mode == "card" else self.table).copy()
        frame += np.random.randint(0, 3, frame.shape, np.uint8)          # sensor noise
        return True, frame

    def release(self):
        self.opened = False


@pytest.fixture
def app(tk_root, tmp_path, monkeypatch):
    Webcam.mode, Webcam.opens = "empty", 0
    monkeypatch.setattr(C.cv2, "VideoCapture", Webcam)
    monkeypatch.setattr(G, "camera_names", lambda: {})
    monkeypatch.setattr(G, "list_cameras", lambda in_use=None: [(0, "Pretend webcam")])
    monkeypatch.setattr(G.App, "start_tagging", lambda self: None)
    monkeypatch.setattr(G.App, "_offer_ai_setup", lambda self, err: None)
    monkeypatch.setattr(setup_ai, "find_ollama", lambda: None)
    monkeypatch.setattr(I.OcrReader, "__init__", lambda self: (_ for _ in ()).throw(RuntimeError("no OCR")))
    for box in (G.messagebox, TC.messagebox):
        monkeypatch.setattr(box, "askyesno", lambda *a, **k: True)
        monkeypatch.setattr(box, "showinfo", lambda *a, **k: None)
        monkeypatch.setattr(box, "showerror", lambda *a, **k: None)
    crashlog.install(tmp_path)
    a = G.App(tk_root, tmp_path / "data", ollama_url="http://127.0.0.1:9")
    pump(tk_root, 0.5)
    yield a
    a.camera.release()


def frames_shown(app, seconds):
    shown = []
    real = app._set_image
    app._set_image = lambda *a: (shown.append(1), real(*a))
    pump(app.root, seconds)
    app._set_image = real
    return len(shown)


def frames_shown_until_first(app, seconds):
    shown = []
    real = app._set_image
    app._set_image = lambda *a: (shown.append(1), real(*a))
    pump(app.root, seconds, until=lambda: shown)
    app._set_image = real
    return bool(shown)


def test_starts_and_shows_the_camera(app):
    # The very first frame can take a few seconds on Windows (OpenCV warms up), so wait for it.
    assert frames_shown_until_first(app, 20)
    assert frames_shown(app, 2) > 10
    assert app.collection.binders()[0]["name"] == "Main"


def test_scanning_a_card(app, monkeypatch):
    def identify(img, reader=None):
        return recognize.Result(card=dict(CARD), reading=I.CardReading(name="Lightning Bolt", confidence="high"),
                                method="AI", points=0)
    monkeypatch.setattr(app.recognizer, "identify", identify)
    monkeypatch.setattr(app.scryfall, "image_path", lambda c: DATA / "card.jpg")
    monkeypatch.setattr(app.scryfall, "image_path_for_url", lambda u: DATA / "card.jpg")
    monkeypatch.setattr(app, "_needs_tuning", lambda: False)     # (camera tuning has its own test)
    app.reader = object()
    app.scan_mode.set(G.ONE_BY_ONE)
    Webcam.mode = "card"
    assert pump(app.root, 10, until=lambda: app.current_card is not None), "the card was never scanned"
    app.add_current()
    assert app.collection.totals()[1] == 1


def test_binder_drop_down(app):
    app.show_tab("Collection")
    tab = app.pages["Collection"]
    trade = app.collection.add_binder("Trade")
    app.collection.add(CARD, quantity=4)
    tab.refresh()
    assert tab.binder_menu.cget("values") == ["All binders · 4 cards", "Main · 4 cards", "Trade · 0 cards",
                                              "+ New binder…"]
    assert tab.rename_btn.cget("state") == "disabled"
    tab._binder_picked("Trade · 0 cards")
    assert tab.current_binder() == trade and tab.delete_btn.cget("state") == "normal"
    tab._binder_picked("Main · 4 cards")
    assert tab.delete_btn.cget("state") == "disabled"          # Main can't be deleted
    TC.T.form_dialog = lambda *a, **k: {"name": "  Commander  "}
    tab._binder_picked(TC.NEW_BINDER)
    assert tab.binder.get() == "Commander" and tab.binder_choice.get() == "Commander · 0 cards"
    rows = [r for r in app.collection.list() if r["name"] == "Lightning Bolt"]
    tab.move_to(rows, "Trade")
    assert {r["binder"] for r in app.collection.list()} == {"Trade"}


def test_camera_loop_survives_errors(app, monkeypatch, tmp_path):
    monkeypatch.setattr(G, "find_card", lambda *a: 1 / 0)
    pump(app.root, 0.8)
    monkeypatch.setattr(G, "find_card", C.find_card)
    assert frames_shown(app, 1.5) > 10                      # still running after the errors
    log = (tmp_path / "error.log").read_text()
    assert "ZeroDivisionError" in log and log.count("division by zero") <= 3
    assert "carries on" in app.status_text.cget("text")


def test_black_camera_is_restarted(app):
    opens = Webcam.opens
    Webcam.mode = "black"
    assert pump(app.root, 8, until=lambda: Webcam.opens > opens), "the camera wasn't restarted"
    Webcam.mode = "empty"
    assert pump(app.root, 10, until=lambda: app._feed_restarts == 0)
    assert "back" in app.status_text.cget("text") or app.camera.is_open()


def test_restart_button(app):
    opens = Webcam.opens
    app.restart_btn.invoke()
    assert pump(app.root, 5, until=lambda: Webcam.opens > opens and app.camera.is_open())


def test_upgrade_offered_to_old_ai_model(app, monkeypatch):
    class OldModel(I.OllamaReader):
        def __init__(self):
            self.model, self.is_local = "qwen2.5vl:7b", True
    app.reader = OldModel()
    app._show_reader("Local AI · qwen2.5vl:7b")
    assert app.ai_button.winfo_manager() and "newer" in app.ai_button.cget("text")
    app.reader.model = I.DEFAULT_LOCAL_MODEL
    app._show_reader("Local AI · " + I.DEFAULT_LOCAL_MODEL)
    assert not app.ai_button.winfo_manager()


def test_update_window_needs_no_key(app, server, monkeypatch):
    new = "b" * 40
    repo = f"/repos/{updater.REPO}"
    gh = server({("GET", f"{repo}/commits/main"): lambda b, h: (200, {
        "sha": new, "commit": {"message": "Faster scanning", "committer": {"date": "2026-12-11T10:00:00Z"}}})})
    monkeypatch.setattr(updater, "API", gh.url)
    monkeypatch.setattr(updater, "installed_commit", lambda: "a" * 40)
    monkeypatch.setattr(updater, "changes_since", lambda old, new: ["Faster scanning"])
    app.open_updates()
    win = app._update_window
    assert pump(app.root, 10, until=lambda: "Faster scanning" in win.changes.get("1.0", "end"))
    assert win.main_btn.cget("state") == "normal"
    assert not any("Authorization" in r[3] for r in gh.requests)
    win.close()


def test_a_failed_button_press_is_said(app, monkeypatch):
    import sqlite3

    def full(*a, **k):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(app.collection, "add", full)
    app.current_card = dict(CARD)
    app.root.after(0, app.add_btn.cget("command"))      # (as a click runs it: through the window)
    pump(app.root, 0.3)
    assert "disk is full" in app.status_text.cget("text")
    assert "disk is full" in app.activity.cget("text")      # (seen on the other tabs too)
    import conftest
    assert [t for t, _, _ in conftest._errors] == [sqlite3.OperationalError]   # (and still logged)
    conftest._errors.clear()                                 # (expected here: not a test failure)
