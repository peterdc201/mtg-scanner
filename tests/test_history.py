"""Scan history: kept on the PC with a small photo, the oldest ones tidied away, a damaged line
skipped; in the app, a scanned card shows up in it and can be shown again."""
import json

import numpy as np
from conftest import pump
import test_app
from test_app import CARD, DATA, Webcam

from mtg_scanner import gui as G
from mtg_scanner import history as H
from mtg_scanner import identify as I
from mtg_scanner import recognize

app = test_app.app


def test_kept_with_photo_and_tidied(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "KEEP", 5)
    h = H.ScanHistory(tmp_path / "h")
    photo = np.full((419, 300, 3), 120, np.uint8)
    for i in range(60):
        assert h.add(photo, {"name": f"Card {i}"}, "Read · high confidence")
    assert len(h.entries) <= 5 + 50
    h = H.ScanHistory(tmp_path / "h")                           # the next time the app starts
    assert [s.card["name"] for s in h.entries][-1] == "Card 59" and len(h.entries) == 5
    assert len(list((tmp_path / "h").glob("*.jpg"))) <= 5 + 50
    assert h.photo_path(h.entries[-1]).stat().st_size < 60_000


def test_damaged_lines_are_skipped(tmp_path):
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "history.jsonl").write_text('{"id": "1", "at": 1, "card": {"name": "A"}}\nnot json\n'
                                                  + json.dumps({"id": "2", "card": "x"}) + "\n")
    h = H.ScanHistory(tmp_path / "h")
    assert [s.card["name"] for s in h.entries] == ["A"]
    assert h.add(None, {"name": "B"}) and h.entries[-1].photo == ""


def test_a_scan_shows_up_and_can_be_shown_again(app, monkeypatch):
    monkeypatch.setattr(app.recognizer, "identify", lambda img, reader=None: recognize.Result(
        card=dict(CARD), reading=I.CardReading(name=CARD["name"], confidence="high"), method="AI", points=0))
    monkeypatch.setattr(app.scryfall, "image_path_for_url", lambda u: DATA / "card.jpg")
    monkeypatch.setattr(app.scryfall, "prints_of", lambda c: [c])
    monkeypatch.setattr(app, "_needs_tuning", lambda: False)
    app.reader = object()
    app.scan_mode.set(G.ONE_BY_ONE)
    Webcam.mode = "card"
    assert pump(app.root, 10, until=lambda: app.current_card is not None)
    assert app.history.entries and app.history.entries[-1].card["name"] == "Lightning Bolt"
    assert app.history.photo_path(app.history.entries[-1]) is not None
    assert "Not in your collection yet" in app.have_label.cget("text")
    app.add_current()
    app.view.set(G.HISTORY_VIEW)
    app._show_view()
    sid = app.history.entries[-1].id
    app.history_table.select(sid)
    app._history_selected()
    assert app.current_card["name"] == "Lightning Bolt"
    assert app.have_label.cget("text").startswith("You have 1: Main 1")


def test_set_buttons_pick_a_printing(app, monkeypatch):
    other = dict(CARD, id="99999999-2222-3333-4444-555555555555", set="2xm", collector_number="117",
                 illustration_id="art-1")
    digital = dict(CARD, id="88888888-2222-3333-4444-555555555555", set="prm", games=["mtgo"])
    card = dict(CARD, illustration_id="art-1", prints_search_uri="https://api.scryfall.com/cards/search?q=x")
    monkeypatch.setattr(app.scryfall, "prints_of", lambda c: [card, digital, other])
    monkeypatch.setattr(app.scryfall, "image_path_for_url", lambda u: DATA / "card.jpg")
    app.show_card(card)
    assert pump(app.root, 5, until=lambda: len(app.sets_row.winfo_children()) >= 3)
    labels = [w.cget("text") for w in app.sets_row.winfo_children()]
    assert labels == ["Set", "M10", "2XM"]                         # (not the MTGO-only printing)
    app.sets_row.winfo_children()[2].invoke()
    pump(app.root, 0.3)
    assert app.current_card["set"] == "2xm"
    assert app.recognizer.preferred["lightning bolt"] == other["id"]   # (remembered for next time)
