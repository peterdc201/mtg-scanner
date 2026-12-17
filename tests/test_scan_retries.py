"""A card is read once: a card that can't be read isn't tried over and over (in either scan mode,
as a foil whose sheen moves about, or after the camera restarts with a new brightness), a found
card isn't listed twice, a different card slid on top is still noticed, and a failure says why."""
import faulthandler
import sys
import time

import cv2
import numpy as np
import pytest
from conftest import DATA, fake_card, pump
import test_app
from test_app import CARD, Webcam

from mtg_scanner import camera as C
from mtg_scanner import gui as G
from mtg_scanner import identify as I
from mtg_scanner import recognize
from mtg_scanner.visual import PointMatcher, fingerprint

app = test_app.app                    # the app fixture, shared with test_app.py
CARD_W, CARD_H, X0, Y0 = 315, 440, 480, 140


_NOISE = [np.random.default_rng(i).normal(0, 3, (760, 1320, 3)).astype(np.int16) for i in range(3)]
_CARDS: dict = {}


def render(card, foil_t=None, gain=1.0, rng=None, glare=1.0):
    """A webcam's view of a card on a table: lens blur, sensor noise, exposure, and a foil's
    rainbow sheen and highlight sweeping across the card (never off its edges, like a real one)."""
    rng = rng if rng is not None else np.random.default_rng()
    if _CARDS.get("card") is not card:       # (kept, not just its id: a freed picture's id gets reused)
        _CARDS.update(card=card, big=cv2.resize(card, (CARD_W, CARD_H), interpolation=cv2.INTER_AREA)
                      .astype(np.float32))
    c = _CARDS["big"]
    if foil_t is not None:
        h, w = CARD_H // 4, CARD_W // 4                  # the sheen is smooth: work it out small
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) * 4
        phase = (xx * 0.6 + yy * 0.8) / 40.0 + foil_t * 2.0
        hue = ((phase * 30) % 180).astype(np.uint8)
        rainbow = cv2.cvtColor(np.dstack([hue, np.full_like(hue, 200), np.full_like(hue, 255)]), cv2.COLOR_HSV2BGR)
        band = (0.5 + 0.5 * np.sin(phase * 2.0)) * 0.35 * glare
        hx, hy = CARD_W * (0.5 + 0.35 * np.sin(foil_t * 1.3)), CARD_H * (0.5 + 0.35 * np.cos(foil_t * 0.9))
        spot = np.exp(-(((xx - hx) / 70) ** 2 + ((yy - hy) / 110) ** 2)) * 0.6 * glare
        big = (lambda a: cv2.resize(a, (CARD_W, CARD_H), interpolation=cv2.INTER_LINEAR))
        band, spot, rainbow = big(band)[..., None], big(spot)[..., None], big(rainbow).astype(np.float32)
        c = c * (1 - band - spot) + rainbow * band + 255 * spot
    m = 12                                                # blur the card and a margin of table only
    patch = np.empty((CARD_H + 2 * m, CARD_W + 2 * m, 3), np.float32)
    patch[:] = (70, 80, 85)
    patch[m:-m, m:-m] = c
    frame = np.empty((720, 1280, 3), np.uint8)
    frame[:] = (70, 80, 85)
    frame[Y0 - m:Y0 + CARD_H + m, X0 - m:X0 + CARD_W + m] = np.clip(cv2.GaussianBlur(patch, (0, 0), 1.3), 0, 255)
    noise = _NOISE[int(rng.integers(0, 3))]
    dy, dx = int(rng.integers(0, 40)), int(rng.integers(0, 40))
    out = cv2.convertScaleAbs(frame, alpha=gain).astype(np.int16) + noise[dy:dy + 720, dx:dx + 1280]
    return np.clip(out, 0, 255).astype(np.uint8)


EMPTY = np.full((CARD_H, CARD_W, 3), (70, 80, 85), np.uint8)
CARDS: dict = {}


class RealisticWebcam(Webcam):
    """The pretend webcam with a detailed card, and a different exposure each time it's opened
    (as a real webcam's automatic exposure settles differently after a restart)."""
    foil = False
    glare = 1.0       # how strong the foil's sheen and highlight are
    card = 1          # which made-up card is on the table

    def __init__(self, *a):
        super().__init__(*a)
        self.gain = (1.0, 0.75, 1.2)[(Webcam.opens - 1) % 3]
        self.t0 = time.monotonic()
        self.rng = np.random.default_rng(Webcam.opens)

    def read(self):
        start = time.monotonic()
        frame = self._frame()
        time.sleep(max(0.0, 1 / 30 - (time.monotonic() - start)))     # 30 frames a second
        return True, frame

    def _frame(self):
        if Webcam.mode == "black":
            return np.zeros((720, 1280, 3), np.uint8)
        if Webcam.mode == "empty":
            return render(EMPTY, gain=self.gain, rng=self.rng)
        card = CARDS.setdefault(RealisticWebcam.card, fake_card(RealisticWebcam.card))
        if RealisticWebcam.foil:
            return render(card, foil_t=time.monotonic() - self.t0, gain=self.gain, rng=self.rng,
                          glare=RealisticWebcam.glare)
        return render(card, gain=self.gain, rng=self.rng)


# ------------------------------------------------------------------ the pictures themselves
def look(frame):
    s = G.PREVIEW_W / frame.shape[1]
    corners = C.find_card(cv2.resize(frame, (G.PREVIEW_W, int(frame.shape[0] * s))))
    return None if corners is None else C.warp_card(frame, (corners / s).astype("float32"))


def test_what_tells_cards_apart():
    """Why the app checks matching points: a foil's moving sheen changes the picture's
    fingerprint as much as a different card does, but its points still match."""
    pm = PointMatcher()

    def bits(a, b):
        return bin(a[0] ^ b[0]).count("1") + bin(a[1] ^ b[1]).count("1")

    first = look(render(fake_card(1)))
    fp, pts = fingerprint(first), pm.features(first)
    foils = [look(render(fake_card(1), foil_t=t)) for t in np.linspace(0, 6, 8)]
    assert all(f is not None for f in foils), "a foil card's outline wasn't found"
    darker = look(render(fake_card(1), gain=0.75))
    others = [look(render(fake_card(seed))) for seed in (2, 3, 4)]
    # (on real cards a foil's sheen moved the fingerprint by up to 48 bits, and different cards
    # were 44 or more apart: so the fingerprint is only a hint, and points decide)
    assert max(bits(fp, fingerprint(f)) for f in foils) > 0
    assert min(pm.inliers(pm.features(f), pts) for f in foils + [darker]) >= G.SAME_CARD_POINTS
    assert max(pm.inliers(pm.features(o), pts) for o in others) < G.SAME_CARD_POINTS


def test_failure_says_why():
    card = fake_card(1)
    reader = object()
    assert "too dark" in recognize.why_not((card * 0.2).astype(np.uint8), reader, None, None, False)
    assert "blurry" in recognize.why_not(cv2.GaussianBlur(card, (0, 0), 9), reader, None, None, False)
    msg = recognize.why_not(card, reader, I.CardReading(name="Lightnig Bolt"), None, True)
    assert "“Lightnig Bolt”" in msg and "Scryfall has no card" in msg and "picture index" in msg
    assert "couldn't make out the card's name" in recognize.why_not(card, reader, I.CardReading(name=None), None, False)
    assert recognize.picture_problems(card) == []


# ------------------------------------------------------------------ in the app
@pytest.fixture
def scanner(request, monkeypatch):
    app = request.getfixturevalue("app")
    monkeypatch.setattr(C.cv2, "VideoCapture", RealisticWebcam)
    monkeypatch.setattr(app, "_needs_tuning", lambda: False)
    monkeypatch.setattr(app.scryfall, "image_path", lambda c: DATA / "card.jpg")
    monkeypatch.setattr(app.scryfall, "image_path_for_url", lambda u: DATA / "card.jpg")
    app.reader = object()
    RealisticWebcam.foil, RealisticWebcam.card, RealisticWebcam.glare = False, 1, 1.0
    app.restart_camera()                       # use the realistic webcam from now on
    pump(app.root, 3, until=lambda: app.camera.is_open() and app.last_frame is not None)
    app._restarted = 0.0
    calls = []

    def fails(img, reader=None):
        calls.append(time.monotonic())
        raise recognize.NotRecognised("Couldn't recognise this card: the picture is blurry. Hold it still.")

    def works(img, reader=None):
        calls.append(time.monotonic())
        n = RealisticWebcam.card
        return recognize.Result(card={**CARD, "id": f"card-{n}", "name": f"Card {n}"},
                                reading=I.CardReading(name=f"Card {n}", confidence="high"), method="AI", points=0)
    app.calls, app.fails, app.works = calls, fails, works
    return app


def scan(app, monkeypatch, mode, result, foil=False, restart=False, seconds=10.0):
    monkeypatch.setattr(app.recognizer, "identify", app.fails if result == "fails" else app.works)
    app.scan_mode.set(mode)
    app._mode_changed(mode)
    RealisticWebcam.foil = foil
    Webcam.mode = "card"
    if not pump(app.root, 25, until=lambda: app.calls):
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)     # where is it stuck?
    assert app.calls, (
        "the card was never read: " + ", ".join(f"{k}={getattr(app, k)!r}" for k in (
            "stable", "absent", "busy", "waiting_for_removal", "_swap_checking", "_fails_in_place", "_restarted"))
        + f", corners={app.last_corners is not None}, auto={app.auto_scan.get()}, tab={app.tab.get()}")
    pump(app.root, 1)
    if restart:
        app.restart_camera()
    pump(app.root, seconds)
    return len(app.calls)


MODES = [G.ONE_BY_ONE, G.KEEP_SCANNING]
MAX_FAILS = G.MAX_FAILS_IN_PLACE


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("foil", [False, True], ids=["plain", "foil"])
@pytest.mark.parametrize("restart", [False, True], ids=["still", "restarted"])
def test_unreadable_card_is_tried_once(scanner, monkeypatch, mode, foil, restart):
    n = scan(scanner, monkeypatch, mode, "fails", foil=foil, restart=restart)
    assert n == 1, f"the same card was read {n} times"
    status = scanner.status_text.cget("text")
    assert "blurry" in status, status              # and it still says why


@pytest.mark.parametrize("foil", [False, True], ids=["plain", "foil"])
@pytest.mark.parametrize("restart", [False, True], ids=["still", "restarted"])
def test_found_card_is_listed_once(scanner, monkeypatch, foil, restart):
    n = scan(scanner, monkeypatch, G.KEEP_SCANNING, "works", foil=foil, restart=restart)
    assert n == 1, f"the same card was read {n} times"
    assert scanner.scan_list.copies == 1


@pytest.mark.parametrize("mode", MODES)
def test_blinding_glare_doesnt_loop(scanner, monkeypatch, mode):
    """Glare so strong the card hardly looks like itself: it may be tried a second time, never more."""
    RealisticWebcam.glare = 4 / 3
    n = scan(scanner, monkeypatch, mode, "fails", foil=True, seconds=12)
    assert n <= MAX_FAILS, f"the same card was read {n} times"
    pump(scanner.root, 5, until=lambda: not scanner.busy)
    assert "Scan now" in scanner.status_text.cget("text") or "blurry" in scanner.status_text.cget("text")


def test_scan_now_tries_again(scanner, monkeypatch):
    scan(scanner, monkeypatch, G.ONE_BY_ONE, "fails", seconds=1)
    scanner.scan_now()
    assert pump(scanner.root, 10, until=lambda: len(scanner.calls) == 2), "Scan now didn't read it again"


def test_another_card_is_still_read(scanner, monkeypatch):
    """After a card that couldn't be read is lifted away, the next card is read as usual."""
    scan(scanner, monkeypatch, G.ONE_BY_ONE, "fails", seconds=1)
    Webcam.mode = "empty"
    pump(scanner.root, 1.5)
    RealisticWebcam.card = 2
    Webcam.mode = "card"
    assert pump(scanner.root, 12, until=lambda: len(scanner.calls) == 2), "the next card wasn't read"


@pytest.mark.parametrize("restart", [False, True], ids=["", "camera restarted in between"])
def test_second_copy_is_read(scanner, monkeypatch, restart):
    """Keep scanning: lift a card away and lay down another copy of it: that's read and listed too
    (also when the camera restarted while there was no card, a while before)."""
    monkeypatch.setattr(G, "RESTART_GRACE", 1.0)
    scan(scanner, monkeypatch, G.KEEP_SCANNING, "works", seconds=1)
    Webcam.mode = "empty"
    pump(scanner.root, 1.5)
    if restart:
        scanner.restart_camera()
        pump(scanner.root, 2.5)
    Webcam.mode = "card"
    assert pump(scanner.root, 25, until=lambda: scanner.scan_list.copies == 2), "the second copy wasn't read"


@pytest.mark.parametrize("first,second,foil", [(1, 2, False), (1, 2, True), (10, 35, False)],
                         ids=["plain", "foil", "alike fingerprints"])
def test_card_slid_on_top_is_noticed(scanner, monkeypatch, first, second, foil):
    """Keep scanning: a different card slid over the last one (without lifting it) is read too,
    even one whose picture fingerprint happens to be alike (made-up cards 10 and 35 are only
    SWAP_DISTANCE bits apart, so only the regular matching-points check notices)."""
    RealisticWebcam.card = first
    scan(scanner, monkeypatch, G.KEEP_SCANNING, "works", foil=foil, seconds=1)
    RealisticWebcam.card = second
    assert pump(scanner.root, 15, until=lambda: scanner.scan_list.copies == 2), "the new card wasn't read"
    pump(scanner.root, 4)
    assert scanner.scan_list.copies == 2 and len(scanner.calls) == 2


# ------------------------------------------------------------------ never stuck "busy"
class Unexpected(BaseException):
    """Something no reader is prepared for."""


def test_reader_that_dies_is_reported(scanner, monkeypatch):
    def dies(img, reader=None):
        scanner.calls.append(time.monotonic())
        raise Unexpected()
    monkeypatch.setattr(scanner.recognizer, "identify", dies)
    scanner.scan_mode.set(G.ONE_BY_ONE)
    Webcam.mode = "card"
    assert pump(scanner.root, 25, until=lambda: scanner.calls)
    assert pump(scanner.root, 5, until=lambda: not scanner.busy), "the scanner was left waiting"
    assert "Scan now" in scanner.status_text.cget("text")


def test_read_that_hangs_is_given_up(scanner, monkeypatch):
    import threading
    release = threading.Event()

    def hangs(img, reader=None):
        scanner.calls.append(time.monotonic())
        release.wait(30)
        return recognize.Result(card=dict(CARD), reading=I.CardReading(name="Late card", confidence="high"),
                                method="AI", points=0)
    monkeypatch.setattr(G, "SCAN_TIMEOUT", 2.0)
    monkeypatch.setattr(scanner.recognizer, "identify", hangs)
    scanner.scan_mode.set(G.ONE_BY_ONE)
    Webcam.mode = "card"
    assert pump(scanner.root, 25, until=lambda: scanner.calls)
    assert pump(scanner.root, 6, until=lambda: not scanner.busy), "the scanner was left waiting"
    assert "too long" in scanner.status_text.cget("text")
    release.set()                                  # the hung read finishes after all: ignored
    pump(scanner.root, 1.5)
    assert scanner.current_card is None


def test_scan_that_cant_start_is_reported(scanner, monkeypatch):
    real = G.threading.Thread

    class NoScanThreads(real):
        def start(self):
            if self.name == "scan":
                raise RuntimeError("can't start new thread")
            super().start()
    monkeypatch.setattr(G.threading, "Thread", NoScanThreads)
    scanner.scan_mode.set(G.ONE_BY_ONE)
    Webcam.mode = "card"
    assert pump(scanner.root, 25, until=lambda: "Couldn't start reading" in scanner.status_text.cget("text"))
    assert not scanner.busy
