"""The webcam is read on its own thread: new pictures arrive once each, and a stuck webcam never
holds anything up."""
import time

import numpy as np

from mtg_scanner import camera as C


class FakeCapture:
    hang_until = 0.0

    def __init__(self, *a):
        self.opened = True

    def isOpened(self):  # noqa: N802
        return self.opened

    def set(self, prop, value):
        return True

    def get(self, prop):
        return 0.0

    def read(self):
        while time.time() < FakeCapture.hang_until:
            time.sleep(0.05)
        time.sleep(1 / 60)
        return True, np.random.randint(0, 255, (480, 640, 3), np.uint8)

    def release(self):
        self.opened = False


def test_pictures_arrive_once_each(monkeypatch):
    monkeypatch.setattr(C.cv2, "VideoCapture", FakeCapture)
    cam = C.Camera(0)
    try:
        deadline = time.time() + 3
        frame = None
        while frame is None and time.time() < deadline:
            frame = cam.read()
            time.sleep(0.01)
        assert frame is not None and frame.shape == (480, 640, 3)
        assert cam.read() is None or cam.read() is not frame       # never the same picture twice
    finally:
        cam.release()
    assert not cam.is_open()


def test_stuck_webcam_doesnt_hold_up_closing(monkeypatch):
    monkeypatch.setattr(C.cv2, "VideoCapture", FakeCapture)
    cam = C.Camera(0)
    FakeCapture.hang_until = time.time() + 4
    time.sleep(0.2)
    start = time.time()
    try:
        assert cam.cap.set(0, 1) is False or time.time() - start < 1.5     # settings give up, don't freeze
        t = time.time()
        cam.release()
        assert time.time() - t < 1.6
    finally:
        FakeCapture.hang_until = 0.0
