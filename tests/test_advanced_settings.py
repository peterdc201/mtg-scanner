"""Settings → Advanced: the webcam's own controls (exposure, focus, …) and the picture options
(upscale, sharpen, brightness, contrast). Hidden until "Show advanced settings" is ticked, kept per
webcam, and put back the way they were when it's unticked."""
import customtkinter as ctk
import cv2
import numpy as np
import pytest
import test_app
from conftest import pump
from test_app import Webcam

from mtg_scanner import camera as C
from mtg_scanner import visual as V
from mtg_scanner.settings_window import SettingsWindow

app = test_app.app                    # the app fixture, shared with test_app.py


class Knobs:
    """A webcam's settings, as a driver keeps them: values are kept inside its own range."""
    RANGES = {cv2.CAP_PROP_BRIGHTNESS: (-64, 64), cv2.CAP_PROP_EXPOSURE: (-11, -2)}

    def __init__(self):
        self.values = {cv2.CAP_PROP_BRIGHTNESS: 0.0, cv2.CAP_PROP_EXPOSURE: -6.0, cv2.CAP_PROP_GAIN: 10.0,
                       cv2.CAP_PROP_AUTO_EXPOSURE: C.auto_value(cv2.CAP_PROP_AUTO_EXPOSURE, True),
                       cv2.CAP_PROP_FOCUS: 30.0, cv2.CAP_PROP_AUTOFOCUS: 1.0}

    def set(self, prop, value):
        lo, hi = self.RANGES.get(prop, (-1e9, 1e9))
        self.values[prop] = float(min(max(value, lo), hi))
        return True

    def get(self, prop):
        return self.values.get(prop, -1.0)


@pytest.fixture
def knobs(monkeypatch):
    k = Knobs()
    monkeypatch.setattr(Webcam, "set", lambda self, p, v: k.set(p, v))
    monkeypatch.setattr(Webcam, "get", lambda self, p: k.get(p))
    return k


def test_controls_change_the_webcam(monkeypatch, knobs):
    monkeypatch.setattr(C.cv2, "VideoCapture", Webcam)
    cam = C.Camera(0)
    try:
        assert cam.control("brightness") == (0.0, None)
        assert cam.control("exposure") == (-6.0, True)
        assert cam.set_control("brightness", 100) == 64          # kept inside the webcam's own range
        assert cam.set_control("exposure", -8) == -8
        assert knobs.values[cv2.CAP_PROP_AUTO_EXPOSURE] == C.auto_value(cv2.CAP_PROP_AUTO_EXPOSURE, False)
        cam.set_control("focus", auto=True)
        assert cam.control("focus")[1] is True
        assert cam.control("sharpness") == (None, None)            # a control this webcam hasn't got
    finally:
        cam.release()


def test_saved_controls_come_back_when_the_webcam_opens(monkeypatch, knobs):
    monkeypatch.setattr(C.cv2, "VideoCapture", Webcam)
    cam = C.Camera(0, manual={"brightness": 20, "exposure": -9, "exposure_auto": False, "focus_auto": True})
    try:
        assert knobs.values[cv2.CAP_PROP_BRIGHTNESS] == 20
        assert knobs.values[cv2.CAP_PROP_EXPOSURE] == -9
        assert cam.control("exposure")[1] is False
        assert knobs.values[cv2.CAP_PROP_AUTOFOCUS] == 1
    finally:
        cam.release()


def test_picture_options():
    img = np.full((50, 50, 3), 100, np.uint8)
    assert V.tone_table() is None                                   # nothing to do: nothing done
    assert V.adjust(img, V.tone_table(brightness=50)).mean() > 150
    assert V.adjust(img, V.tone_table(contrast=200)).mean() < 100   # (darks get darker)
    edge = np.zeros((40, 40, 3), np.uint8)
    edge[:, 20:] = 200
    assert np.abs(np.diff(V.sharpen(edge, 80).astype(int), axis=1)).max() > 200
    assert V.sharpen(edge, 0) is edge
    frame = np.random.randint(0, 255, (480, 640, 3), np.uint8)
    corners = np.float32([[200, 100], [400, 100], [400, 380], [200, 380]])
    assert C.warp_card(frame, corners, upscale=True).shape == (C.CARD_H, C.CARD_W, 3)


def test_upscaling_keeps_small_letters_sharper():
    """A card seen by a 640x480 webcam covers about 200x280 pixels; enlarged, its letters should
    stay crisper with upscaling on."""
    rng = np.random.default_rng(1)
    big = np.full((880, 630, 3), 235, np.uint8)
    for _ in range(40):
        x, y = int(rng.integers(20, 500)), int(rng.integers(30, 850))
        cv2.putText(big, "Flying haste", (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
    small = cv2.resize(big, (200, 280), interpolation=cv2.INTER_AREA)
    frame = np.full((480, 640, 3), 60, np.uint8)
    frame[100:380, 220:420] = small
    corners = np.float32([[220, 100], [419, 100], [419, 379], [220, 379]])
    plain = C.warp_card(frame, corners)
    upscaled = C.warp_card(frame, corners, upscale=True)
    err = [float(np.abs(x.astype(int) - big).mean()) for x in (plain, upscaled)]
    assert C.sharpness(upscaled) > C.sharpness(plain)
    assert err[1] <= err[0] * 1.02                                  # sharper, not just noisier


def test_advanced_settings_are_hidden_until_ticked(app, knobs):
    win = SettingsWindow(app)
    try:
        assert win.adv is None
        win.adv_var.set(True)
        win._toggle_advanced()
        pump(app.root, 0.2)
        assert win.adv is not None and app.settings["advanced"] is True
        assert set(win.controls) == {c[0] for c in C.CONTROLS}
        assert win.controls["exposure"]["auto"].get() is True        # shows what the webcam is doing
    finally:
        win.win.destroy()


def test_setting_exposure_by_hand_and_unticking_puts_it_back(app, knobs):
    win = SettingsWindow(app)
    try:
        win.adv_var.set(True)
        win._toggle_advanced()
        win._set_control("exposure", value=-20)                     # further than this webcam goes
        assert knobs.values[cv2.CAP_PROP_EXPOSURE] == -11
        assert float(win.controls["exposure"]["shown"].cget("text")) == -11   # shows what it took
        assert win.controls["exposure"]["auto"].get() is False
        win._set_control("brightness", value=40)
        saved = app.settings["camera_manual"][app._camera_key()]
        assert saved["exposure"] == -11 and saved["exposure_auto"] is False and saved["brightness"] == 40
        assert not app._needs_tuning()                               # set by hand: auto-tuning keeps off

        win.adv_var.set(False)
        win._toggle_advanced()                                       # unticked: back to how it was
        assert win.adv is None
        assert knobs.values[cv2.CAP_PROP_BRIGHTNESS] == 0
        assert knobs.values[cv2.CAP_PROP_AUTO_EXPOSURE] == C.auto_value(cv2.CAP_PROP_AUTO_EXPOSURE, True)
        assert app._manual_for(app._camera_key()) is None

        win.adv_var.set(True)
        win._toggle_advanced()                                       # ticked again: the settings return
        assert knobs.values[cv2.CAP_PROP_BRIGHTNESS] == 40
        assert knobs.values[cv2.CAP_PROP_EXPOSURE] == -11
        win._reset_webcam()
        assert knobs.values[cv2.CAP_PROP_BRIGHTNESS] == 0
        assert knobs.values[cv2.CAP_PROP_AUTO_EXPOSURE] == C.auto_value(cv2.CAP_PROP_AUTO_EXPOSURE, True)
        assert app._camera_key() not in app.settings.get("camera_manual", {})
    finally:
        win.win.destroy()


def test_slider_changes_wait_for_the_last_move(app, knobs):
    win = SettingsWindow(app)
    try:
        win.adv_var.set(True)
        win._toggle_advanced()
        calls = []
        real = app.set_manual_control
        app.set_manual_control = lambda *a, **k: (calls.append(a), real(*a, **k))[1]
        slider = win.controls["gain"]["slider"]
        for v in (20, 30, 40, 50):
            slider._command(v)                                     # dragging the slider
        pump(app.root, 0.5)
        assert len(calls) == 1 and knobs.values[cv2.CAP_PROP_GAIN] == 50
    finally:
        win.win.destroy()


def test_picture_options_change_the_picture(app, knobs):
    Webcam.mode = "card"
    pump(app.root, 1, until=lambda: app.last_frame is not None)
    before = float(app.last_frame.mean())
    app.set_picture(brightness=60)
    assert app._tone is None                                         # advanced settings are off
    win = SettingsWindow(app)
    try:
        win.adv_var.set(True)
        win._toggle_advanced()
        app.last_frame = None
        pump(app.root, 1, until=lambda: app.last_frame is not None)
        assert float(app.last_frame.mean()) > before + 40
        win._reset_picture()
        app.last_frame = None
        pump(app.root, 1, until=lambda: app.last_frame is not None)
        assert abs(float(app.last_frame.mean()) - before) < 3
    finally:
        win.win.destroy()


class Phone:
    index = C.PHONE_INDEX

    def is_open(self):
        return True

    def read(self):
        return None

    def release(self):
        pass


def test_phone_camera_gets_a_note_instead_of_webcam_controls(app, knobs):
    real, app.camera = app.camera, Phone()
    app.settings["advanced"] = True
    win = SettingsWindow(app)
    try:
        assert win.adv is not None and win.controls == {}
        assert set(win.picture_sliders) == {"zoom", "sharpen", "brightness", "contrast"}
        assert app.set_manual_control("exposure", -5) is None          # nothing to change on a phone
    finally:
        win.win.destroy()
        app.camera = real


# ------------------------------------------------------------------ software zoom
def test_zoom_view_takes_part_of_the_picture():
    frame = np.arange(480 * 640 * 3, dtype=np.uint32).reshape(480, 640, 3)
    assert C.zoom_view(frame, 1.0) is frame
    view = C.zoom_view(frame, 2.0)
    assert view.shape == (240, 320, 3) and (view == frame[120:360, 160:480]).all()   # the webcam's own pixels
    corner = C.zoom_view(frame, 4.0, 0.0, 0.0)                    # held inside the picture
    assert corner.shape == (120, 160, 3) and (corner == frame[:120, :160]).all()
    assert C.zoom_view(frame, 99).shape == (120, 160, 3)          # at most 4x
    assert C.clamp_centre(2.0, 0.1, 0.9) == (0.25, 0.75)


def far_away_card():
    """A webcam mounted high up: the card is a small part of a 1280x720 picture."""
    card = np.full((880, 630, 3), 230, np.uint8)
    cv2.rectangle(card, (30, 30), (600, 850), (40, 90, 160), 8)
    rng = np.random.default_rng(3)
    for _ in range(30):
        x, y = int(rng.integers(40, 450)), int(rng.integers(60, 830))
        cv2.putText(card, "Flying", (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 2)
    frame = np.full((720, 1280, 3), 45, np.uint8)
    frame += np.random.default_rng(4).integers(0, 6, frame.shape, dtype=np.uint8)
    frame[300:440, 700:800] = cv2.resize(card, (100, 140), interpolation=cv2.INTER_AREA)
    return frame


def test_zooming_finds_a_card_too_small_to_find_otherwise():
    frame = far_away_card()
    small = lambda f: cv2.resize(f, (520, int(f.shape[0] * 520 / f.shape[1])))   # as the app looks
    assert C.find_card(small(frame)) is None                     # too small a part of the picture
    view = C.zoom_view(frame, 3.0, 750 / 1280, 370 / 720)
    assert C.find_card(small(view)) is not None


def test_zoom_on_the_camera_picture(app, knobs):
    Webcam.mode = "card"
    pump(app.root, 1, until=lambda: app.last_frame is not None)
    full = app.last_frame.shape
    label = app.cam_label
    # On a small screen (GitHub's Windows PCs) the picture is made smaller just after the start: measure
    # it once that's done.
    pump(app.root, 0.5)
    assert pump(app.root, 5, until=lambda: app._layout_job is None and label.winfo_height() == round(
        app._preview[1] * ctk.ScalingTracker.get_window_scaling(app.root)))
    w, h = label.winfo_width(), label.winfo_height()

    class Wheel:
        def __init__(self, up, x=w / 2, y=h / 2):
            self.num, self.delta, self.x, self.y, self.widget = (4 if up else 5), (120 if up else -120), x, y, label

    app._wheel_zoom(Wheel(True))
    assert app._zoom[0] == 1.0                                    # advanced settings off: no zoom
    app.open_settings()
    win = app._settings_window
    try:
        win.adv_var.set(True)
        win._toggle_advanced()
        for _ in range(3):
            app._wheel_zoom(Wheel(True))
        assert abs(app._zoom[0] - 1.25 ** 3) < 0.01
        assert abs(float(win.picture_sliders["zoom"]["shown"].cget("text")[:-1]) - 1.95) < 0.06   # it follows
        app.last_frame = None
        pump(app.root, 1, until=lambda: app.last_frame is not None)
        assert app.last_frame.shape[1] < full[1] * 0.6
        assert app.settings["picture"]["zoom"] == 1.95

        cx = app._zoom[1]
        app._drag_start(Wheel(True, 100, 100))
        app._drag(Wheel(True, 0, 100))                            # drag left: look further right
        app._drag_end(None)
        assert app._zoom[1] > cx

        app._wheel_zoom(Wheel(True, 0, 0))                        # zooms in towards the mouse
        zoom, x, y = app._zoom
        assert y < 0.5

        app.settings["advanced"] = True
        for _ in range(20):
            app._wheel_zoom(Wheel(False))
        assert app._zoom == (1.0, 0.5, 0.5)                       # all the way out: the whole picture

        app._set_zoom(3.0, 0.5, 0.5)
        win._reset_picture()
        assert app._zoom == (1.0, 0.5, 0.5)
        app._set_zoom(3.0, 0.5, 0.5)
        win.adv_var.set(False)
        win._toggle_advanced()                                    # unticked: the whole picture again
        assert app._zoom[0] == 1.0
    finally:
        win.win.destroy()
