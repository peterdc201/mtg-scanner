"""Settings → Scanning: AI scanning and foil detection can each be switched off (and stay off)."""
import json

import numpy as np

import test_app
from conftest import pump

from mtg_scanner.settings_window import SettingsWindow

app = test_app.app                    # the app fixture, shared with test_app.py


def test_ai_scanning_and_foil_detection_switches(app, monkeypatch):
    ai = object()
    app.reader = ai
    assert app.ai_for_scanning() is ai and app.recognizer.detect_foil        # both on by default
    win = SettingsWindow(app)
    pump(app.root, 0.3)
    win.ai_var.set(False)
    app.set_use_ai(False)
    win.foil_var.set(False)
    app.set_detect_foil(False)
    assert app.ai_for_scanning() is None and app._can_recognise() is False   # (no picture index here)
    assert app.recognizer.detect_foil is False
    saved = json.loads(app.settings_path.read_text())
    assert saved["use_ai"] is False and saved["detect_foil"] is False
    # a scan gets no AI reader
    seen = []

    def identify(img, reader=None):
        seen.append(reader)
        raise RuntimeError("only checking which reader it got")
    monkeypatch.setattr(app.recognizer, "identify", identify)
    app._start_scan(np.zeros((880, 630, 3), np.uint8))
    assert pump(app.root, 5, until=lambda: seen) and seen == [None]
    win.win.destroy()
    app.set_use_ai(True)
    assert app.ai_for_scanning() is ai
