"""The window shows at once, even with a webcam that's slow to open; Ctrl+Z undoes from the keyboard."""
import threading
import time

import test_app
from conftest import pump
from test_app import CARD, Webcam

from mtg_scanner import camera as C
from mtg_scanner import gui as G

app = test_app.app


class SlowWebcam(Webcam):
    go = threading.Event()

    def __init__(self, *a):
        self.go.wait(60)                      # (some webcams take seconds to open)
        super().__init__(*a)


def test_a_slow_webcam_doesnt_hold_up_the_window(app, tk_root, tmp_path, monkeypatch):
    app.camera.release()
    monkeypatch.setattr(C.cv2, "VideoCapture", SlowWebcam)
    SlowWebcam.go.clear()
    t = time.perf_counter()
    a = G.App(tk_root, tmp_path / "data2", ollama_url="http://127.0.0.1:9")
    pump(tk_root, 0.3)
    assert time.perf_counter() - t < 50 and not a.camera.is_open()   # the window didn't wait for the camera
    SlowWebcam.go.set()
    assert pump(tk_root, 6, until=lambda: a.camera.is_open())  # it's there a moment later
    assert pump(tk_root, 3, until=lambda: a._camera_choices)   # and then the Camera menu is filled
    a.camera.release()


def test_ctrl_z_undoes(app):
    app.collection.add(dict(CARD))
    app.data_changed(retag=False)
    assert app.collection.totals()[0] == 1
    app.root.focus_force()
    pump(app.root, 0.2)
    app.root.event_generate("<Control-z>")
    pump(app.root, 0.5)
    assert app.collection.totals()[0] == 0 and not app.collection.can_undo()
