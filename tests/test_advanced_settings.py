"""Settings → Advanced: the webcam's own controls (exposure, focus, …) and the picture options
(upscale, sharpen, brightness, contrast). Hidden until "Show advanced settings" is ticked, kept per
webcam, and put back the way they were when it's unticked."""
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
        assert set(win.picture_sliders) == {"sharpen", "brightness", "contrast"}
        assert app.set_manual_control("exposure", -5) is None          # nothing to change on a phone
    finally:
        win.win.destroy()
        app.camera = real
