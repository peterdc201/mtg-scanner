"""Getting started without the card pictures, how soon a card is read, and what a scan does with
the Foil switch."""
import pytest

import requests
import test_app
from conftest import pump

from mtg_scanner import gui as G
from mtg_scanner.recognize import CardReading

app = test_app.app                    # the app fixture, shared with test_app.py


OFFER = G.App._offer_pictures          # (the app fixture switches it off)


def test_the_card_pictures_are_offered_once(app, monkeypatch):
    asked, started = [], []
    monkeypatch.setattr(G.messagebox, "askyesno", lambda *a, **k: asked.append(a[0]) or len(asked) > 1)
    monkeypatch.setattr(app, "toggle_index_build", lambda: started.append(1))
    OFFER(app)                                           # "No"
    assert len(asked) == 1 and not started and "press Download" in app.status_text.cget("text")
    OFFER(app)                                           # the next start: not asked again, still said
    assert len(asked) == 1 and app._load_settings()["pictures_offered"] is True
    app.settings.pop("pictures_offered")
    OFFER(app)                                           # "Yes"
    assert started == [1]
    monkeypatch.setattr(app.visual_index, "count", lambda: 50000)
    app.settings.pop("pictures_offered")
    OFFER(app)                                           # it has them
    assert len(asked) == 2


def test_scan_now_says_whats_missing(app, monkeypatch):
    said = []
    monkeypatch.setattr(G.messagebox, "showinfo", lambda title, text, **k: said.append(text))
    assert pump(app.root, 10, until=lambda: app.last_frame is not None)
    app.scan_now()
    assert "Download the card pictures" in said[0] and not app.busy
    monkeypatch.setattr(app, "_can_recognise", lambda: True)
    app.scan_now()                                       # an empty table
    assert "all four edges" in app.status_text.cget("text") and not app.busy


def test_no_internet_is_said(app, monkeypatch):
    def offline(img, early=None):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(app.recognizer, "identify", offline)
    app._start_scan(test_app.np.zeros((880, 630, 3), "uint8"))
    assert pump(app.root, 5, until=lambda: not app.busy)
    assert "internet connection" in app.status_text.cget("text")


def test_foil_switch_is_only_the_scans_for_foil_only_cards(app):
    def scanned(name, foil):
        app.scan_mode.set(G.ONE_BY_ONE)
        app.results.put(("card", (dict(test_app.CARD, name=name), CardReading(name, foil=foil, confidence="high"),
                                  None), app._scan_id))
        pump(app.root, 0.3)
        assert app.current_card["name"] == name
        return app.foil.get()
    assert scanned("Only in foil", True) is True
    assert scanned("The next card", False) is False      # not a foil because the last one was
    app.foil.set(True)                                   # you said foil: that stays until it's added
    assert scanned("Yours", False) is True
    app.add_current()
    assert app.foil.get() is False and app.collection.list()[0]["foil"]


def test_a_soft_webcam_isnt_kept_waiting(app):
    """A cheap webcam is never as sharp as MIN_SHARPNESS: once it has read cards well, its own
    usual sharpness is what counts (so the card is read as soon as it's still, not after a wait)."""
    app._good_sharpness.clear()
    assert app._sharp_enough() == G.MIN_SHARPNESS
    app._good_sharpness.extend([8.0, 9.0, 10.0])
    assert app._sharp_enough() == pytest.approx(G.SHARP_SHARE * 9.0)
    app._good_sharpness.extend([50.0] * 5)        # a sharp camera: still at least MIN_SHARPNESS
    assert app._sharp_enough() == G.MIN_SHARPNESS
    assert G.SETTLED_SECONDS <= 1.5
