"""Settings → Scanning: AI scanning and foil detection can each be switched off (and stay off); and
how soon a card is read."""
import json

import numpy as np
import pytest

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


def test_a_soft_webcam_isnt_kept_waiting(app):
    """A cheap webcam is never as sharp as MIN_SHARPNESS: once it has read cards well, its own
    usual sharpness is what counts (so the card is read as soon as it's still, not after a wait)."""
    from mtg_scanner import gui as G
    app._good_sharpness.clear()
    assert app._sharp_enough() == G.MIN_SHARPNESS
    app._good_sharpness.extend([8.0, 9.0, 10.0])
    assert app._sharp_enough() == pytest.approx(G.SHARP_SHARE * 9.0)
    app._good_sharpness.extend([50.0] * 5)        # a sharp camera: still at least MIN_SHARPNESS
    assert app._sharp_enough() == G.MIN_SHARPNESS
    assert G.SETTLED_SECONDS <= 1.5
