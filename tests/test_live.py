"""Live recognition: with the picture index, frames straight from the camera are matched over and
over from the moment a card shows, so a card is recognised without holding it still or waiting.
One very clear match, or two frames that agree, and that's the card. Made-up cards only."""
import time

import numpy as np
import pytest
import test_picture_database as P
import test_scan_retries as S
from conftest import pump
from test_app import Webcam

from mtg_scanner import gui as G
from mtg_scanner import recognize as R
from mtg_scanner.visual import VisualIndex

app = S.app
scanner = S.scanner


def match(name, points=40):
    return R.Match(points, f"{name}:0", name, name, "")


@pytest.fixture
def live(app, monkeypatch):
    monkeypatch.setattr(app, "_index_size", lambda: 100)
    started = []
    monkeypatch.setattr(app, "_start_scan", lambda img, auto=False, match=None: started.append(match))
    app.busy = app.waiting_for_removal = False
    app.auto_scan.set(True)
    app.last_corners = np.zeros((4, 2), np.float32)
    app._live_votes = []
    return app, started


def test_two_frames_that_agree(live):
    app, started = live
    crop = np.zeros((880, 630, 3), np.uint8)
    gen = app._live_gen
    app._live_result(gen, (match("a", 30), False), crop)
    assert started == []                                  # one look that isn't very clear: not yet
    app._live_result(gen, (match("b", 30), False), crop)
    assert started == []                                  # a different card: no agreement
    app._live_result(gen, (match("b", 45), False), crop)
    assert [m.points for m in started] == [45]            # two agree: the better of them


def test_one_very_clear_match_is_enough(live):
    app, started = live
    app._live_result(app._live_gen, (match("a", 90), True), np.zeros((880, 630, 3), np.uint8))
    assert len(started) == 1


def test_stale_or_unwanted_matches_are_ignored(live):
    app, started = live
    crop = np.zeros((880, 630, 3), np.uint8)
    app._live_result(app._live_gen - 1, (match("a", 90), True), crop)     # for a card lifted away since
    app.waiting_for_removal = True
    app._live_result(app._live_gen, (match("a", 90), True), crop)         # this card was already read
    app.waiting_for_removal, app.busy = False, True
    app._live_result(app._live_gen, (match("a", 90), True), crop)         # already reading it
    app.busy = False
    app._live_result(app._live_gen, None, crop)                           # the picture wasn't sure
    assert started == []


def test_live_recognition_through_a_webcam(scanner, monkeypatch, tmp_path):
    """The whole way: a card laid under the (simulated) webcam is matched live against the picture
    index and listed once, without the full read (combined frames, big pictures, the AI)."""
    index = VisualIndex(tmp_path / "visual_index.db")
    index.add_many([P.row(s) for s in P.CARDS])
    scanner.visual_index = scanner.recognizer.index = index
    scanner._index_cards = (0.0, 0)
    monkeypatch.setattr(scanner.recognizer, "scryfall", P.Offline())
    monkeypatch.setattr(scanner.recognizer, "identify", scanner.fails)    # the full read: not wanted here
    for s in P.CARDS:
        S.CARDS[s] = P.CARDS[s]
    scanner.scan_mode.set(G.KEEP_SCANNING)
    scanner._mode_changed(G.KEEP_SCANNING)
    S.RealisticWebcam.card = 12
    shown = time.monotonic()
    Webcam.mode = "card"
    assert pump(scanner.root, 10, until=lambda: scanner.scan_list.copies == 1), "the card wasn't recognised"
    took = time.monotonic() - shown
    pump(scanner.root, 2)
    assert scanner.scan_list.copies == 1 and scanner.calls == []
    assert took < G.LIVE_SECONDS + 1.0, f"took {took:.1f} s"
