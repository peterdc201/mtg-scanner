"""Webcam capture and card detection.

Finds the largest card-shaped quadrilateral in a frame and warps it to a flat,
upright image, which is much easier for the vision model or OCR to read.
"""
from __future__ import annotations

import cv2
import numpy as np

# A Magic card is 63 x 88 mm.
CARD_W, CARD_H = 630, 880
CARD_RATIO = CARD_W / CARD_H  # ~0.716


def order_corners(pts: np.ndarray) -> np.ndarray:
    """Order 4 points as top-left, top-right, bottom-right, bottom-left."""
    pts = pts.reshape(4, 2).astype("float32")
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype="float32",
    )


def _card_corners(c: np.ndarray, frame_shape: tuple, min_area_frac: float) -> tuple[np.ndarray, float] | None:
    """Corners of a contour if it looks like a card (4 corners, right shape), else None."""
    h, w = frame_shape[:2]
    area = cv2.contourArea(c)
    if area < min_area_frac * w * h or area > 0.8 * w * h:
        return None
    x, y, bw, bh = cv2.boundingRect(c)
    if x <= 2 or y <= 2 or x + bw >= w - 2 or y + bh >= h - 2:
        return None     # touches the edge of the picture: that's the frame, or a card cut off
    hull = cv2.convexHull(c)
    quad = None
    for eps in (0.02, 0.035, 0.05):          # rounded corners / glare can need a looser fit
        approx = cv2.approxPolyDP(hull, eps * cv2.arcLength(hull, True), True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            quad = approx
            break
    if quad is None:
        # last resort: the tightest rotated rectangle, if the outline fills it well
        rect = cv2.minAreaRect(hull)
        (rw, rh) = rect[1]
        if rw * rh == 0 or cv2.contourArea(hull) / (rw * rh) < 0.85:
            return None
        quad = cv2.boxPoints(rect).astype(np.float32)
    tl, tr, br, bl = order_corners(quad)
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    height = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if width == 0 or height == 0:
        return None
    ratio = min(width, height) / max(width, height)
    if abs(ratio - CARD_RATIO) > 0.12:
        return None
    return order_corners(quad), area


def _edge_masks(gray: np.ndarray):
    """Different ways of outlining the card, from strict to forgiving."""
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    yield cv2.dilate(cv2.Canny(blur, 40, 120), np.ones((3, 3), np.uint8), iterations=2)
    # dim or blurry webcams: thresholds relative to the picture's own brightness
    med = float(np.median(blur))
    lo, hi = max(5, int(0.5 * med)), max(20, int(1.2 * med))
    yield cv2.dilate(cv2.Canny(blur, lo, hi), np.ones((3, 3), np.uint8), iterations=3)
    # card brighter (or darker) than the table: split by brightness, then tidy up
    _, th = cv2.threshold(cv2.GaussianBlur(gray, (9, 9), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    for mask in (th, 255 - th):
        yield cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)


def find_card(frame: np.ndarray, min_area_frac: float = 0.06) -> np.ndarray | None:
    """Return the 4 ordered corners of the most card-like contour, or None."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    for i, mask in enumerate(_edge_masks(gray)):
        # the strict pass keeps the outermost shapes; the forgiving ones also look inside others
        mode = cv2.RETR_EXTERNAL if i == 0 else cv2.RETR_LIST
        contours, _ = cv2.findContours(mask, mode, cv2.CHAIN_APPROX_SIMPLE)
        best, best_area = None, 0.0
        for c in contours:
            if cv2.contourArea(c) <= best_area:
                continue
            found = _card_corners(c, frame.shape, min_area_frac)
            if found and found[1] > best_area:
                best, best_area = found
        if best is not None:
            return best
    return None


def warp_card(frame: np.ndarray, corners: np.ndarray) -> np.ndarray:
    """Perspective-correct the card to a CARD_W x CARD_H portrait image."""
    tl, tr, br, bl = corners
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    height = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if width > height:  # card is lying sideways: rotate corner order
        corners = np.array([bl, tl, tr, br], dtype="float32")
    dst = np.array(
        [[0, 0], [CARD_W - 1, 0], [CARD_W - 1, CARD_H - 1], [0, CARD_H - 1]],
        dtype="float32",
    )
    m = cv2.getPerspectiveTransform(corners, dst)
    return cv2.warpPerspective(frame, m, (CARD_W, CARD_H))


def sharpness(img: np.ndarray) -> float:
    """Variance of the Laplacian: low values mean a blurry image."""
    return float(cv2.Laplacian(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


# Highest first; the first one the webcam actually delivers is used.
RESOLUTIONS = [(1920, 1080), (1280, 720), (640, 480)]


class Camera:
    def __init__(self, index: int = 0, tuning: dict | None = None):
        self.index = index
        self.resolution: tuple[int, int] | None = None
        backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and _is_windows() else cv2.CAP_ANY
        self.cap = cv2.VideoCapture(index, backend)
        if not self.cap.isOpened():
            return
        # MJPG lets most USB webcams send HD pictures at a decent frame rate
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self.resolution = self._best_resolution()
        try:  # helps cards stay in focus on webcams that support it
            self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
        except Exception:  # nosec B110 - autofocus is optional; some webcams don't support it
            pass
        if tuning:
            self.apply(tuning)

    def _best_resolution(self) -> tuple[int, int] | None:
        for w, h in RESOLUTIONS:
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            ok, frame = self.cap.read()
            if ok and frame is not None and frame.shape[1] >= 0.9 * w:
                return frame.shape[1], frame.shape[0]
        ok, frame = self.cap.read()
        return (frame.shape[1], frame.shape[0]) if ok and frame is not None else None

    def apply(self, tuning: dict) -> None:
        """Re-apply focus/exposure found by CameraTuner earlier."""
        try:
            if tuning.get("focus") is not None:
                self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
                self.cap.set(cv2.CAP_PROP_FOCUS, float(tuning["focus"]))
            if tuning.get("exposure") is not None and tuning.get("manual_mode") is not None:
                self.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, float(tuning["manual_mode"]))
                self.cap.set(cv2.CAP_PROP_EXPOSURE, float(tuning["exposure"]))
        except Exception:  # nosec B110 - a webcam that refuses just keeps its automatic settings
            pass

    def is_open(self) -> bool:
        return self.cap.isOpened()

    def read(self) -> np.ndarray | None:
        ok, frame = self.cap.read()
        return frame if ok else None

    def release(self) -> None:
        self.cap.release()


def picture_score(crop: np.ndarray) -> tuple[float, float, float]:
    """(score, glare fraction, brightness) of a card picture: sharp, not washed out, not too dark."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    glare = float((gray >= 250).mean())
    mean = float(gray.mean())
    # detail relative to brightness, so a darker but glare-free picture isn't marked down
    lap = float(cv2.Laplacian(gray, cv2.CV_64F).var()) / max(mean, 1.0) ** 2 * 1e4
    score = lap * (1 - min(glare * 8, 0.8)) * min(mean / 70, 1.0)
    return score, glare, mean


class CameraTuner:
    """Finds the webcam settings that give the clearest picture of a card.

    It runs inside the app's camera loop: call feed() with the warped card picture of
    each frame (or None when no card is visible). It tries focus positions (if the webcam
    allows manual focus) and, when there's glare or the card is too dark, a few exposure
    levels, measures each, and keeps the best. Webcams that don't allow these controls
    are left on automatic; the app's software cleanup still helps those.
    """

    SAMPLES = 3

    def __init__(self, camera: Camera):
        self.cam = camera
        self.done = False
        self.failed = False
        self.message = "Tuning the camera: hold a card still under it…"
        self.result: dict = {}
        self.summary = ""
        self._scores: list[tuple[float, float, float]] = []
        self._wait = 10
        self._missing = 0
        self._plan = self._steps()
        self._advance(None)

    def feed(self, crop: np.ndarray | None) -> None:
        if self.done:
            return
        if crop is None:
            self._missing += 1
            if self._missing > 150:          # ~5 seconds without a card
                self._finish(failed=True)
            return
        self._missing = 0
        if self._wait > 0:
            self._wait -= 1
            return
        self._scores.append(picture_score(crop))
        if len(self._scores) >= self.SAMPLES:
            best = sorted(self._scores)[len(self._scores) // 2]       # median: ignores a stray frame
            self._scores = []
            self._advance(best)

    def cancel(self) -> None:
        self._finish(failed=True)

    def _advance(self, value) -> None:
        try:
            self.message, self._wait = self._plan.send(value) if value is not None else next(self._plan)
        except StopIteration:
            self._finish()

    def _finish(self, failed: bool = False) -> None:
        if self.done:
            return
        self.done, self.failed = True, failed
        if failed:
            self._restore_auto()
            self.summary = "Camera tuning stopped: keep a card under the camera while it tunes."

    def _restore_auto(self) -> None:
        try:
            self.cam.cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
            self.cam.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 3 if not _is_windows() else 0.75)
        except Exception:  # nosec B110
            pass

    def _steps(self):
        cap = self.cam.cap
        base, glare, mean = yield ("Tuning the camera: measuring the picture…", 10)
        notes = []

        # --- focus -------------------------------------------------------------
        focus_ok = False
        if cap.set(cv2.CAP_PROP_AUTOFOCUS, 0):
            f0 = cap.get(cv2.CAP_PROP_FOCUS)
            probe = f0 + 20 if f0 < 200 else f0 - 20
            cap.set(cv2.CAP_PROP_FOCUS, probe)
            focus_ok = abs(cap.get(cv2.CAP_PROP_FOCUS) - f0) >= 1
        if focus_ok:
            scores = {}
            coarse = list(range(0, 256, 20))
            for n, v in enumerate(coarse):
                cap.set(cv2.CAP_PROP_FOCUS, v)
                scores[v] = (yield (f"Tuning the camera: finding the sharpest focus ({n + 1}/{len(coarse)})…", 8))[0]
            b = max(scores, key=scores.get)
            for v in (b - 10, b - 5, b + 5, b + 10):
                if 0 <= v <= 255 and v not in scores:
                    cap.set(cv2.CAP_PROP_FOCUS, v)
                    scores[v] = (yield ("Tuning the camera: fine-tuning focus…", 8))[0]
            b = max(scores, key=scores.get)
            if scores[b] > base * 1.1:
                cap.set(cv2.CAP_PROP_FOCUS, b)
                self.result["focus"] = b
                notes.append("focus locked on the card")
                base = scores[b]
            else:
                cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
                notes.append("autofocus was already best")

        # --- exposure (only when there's glare or the card is dark) -----------------
        if glare > 0.01 or mean > 190 or mean < 70:
            manual = None
            for mode in ((0.25,) if _is_windows() else (1, 0.25)):
                if cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, mode):
                    manual = mode
                    break
            e0 = cap.get(cv2.CAP_PROP_EXPOSURE) if manual is not None else None
            if e0 is not None:
                brighter = mean < 70 and glare <= 0.01
                if e0 <= 0:      # DirectShow: steps of 2x (log2 seconds)
                    tries = [e0 + 1, e0 + 2] if brighter else [e0 - 1, e0 - 2]
                else:            # V4L2 and others: absolute units
                    tries = [e0 * 1.4, e0 * 1.8] if brighter else [e0 * 0.7, e0 * 0.5]
                scores = {e0: base}
                for e in tries:
                    cap.set(cv2.CAP_PROP_EXPOSURE, e)
                    if abs(cap.get(cv2.CAP_PROP_EXPOSURE) - e0) < 1e-6:
                        break                       # the webcam ignores manual exposure
                    scores[e] = (yield ("Tuning the camera: adjusting exposure…", 12))[0]
                b = max(scores, key=scores.get)
                if b != e0 and scores[b] > base * 1.05:
                    cap.set(cv2.CAP_PROP_EXPOSURE, b)
                    self.result.update(exposure=b, manual_mode=manual)
                    notes.append("exposure " + ("raised for a dark card" if brighter else "lowered to cut glare"))
                else:
                    self._restore_auto_exposure()
        res = f"{self.cam.resolution[0]}×{self.cam.resolution[1]}" if self.cam.resolution else "camera"
        if not notes:
            notes.append("this webcam doesn't allow manual focus or exposure, so pictures are cleaned up in software")
        self.summary = f"Camera tuned ({res}): " + ", ".join(notes) + "."

    def _restore_auto_exposure(self) -> None:
        try:
            self.cam.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 3 if not _is_windows() else 0.75)
        except Exception:  # nosec B110
            pass


def camera_names() -> dict[int, str]:
    """Camera names by index, where the system can tell us cheaply (no camera is opened).

    Windows: DirectShow device names (same order OpenCV uses), via the small optional
    'pygrabber' package. Linux: names from /sys. Elsewhere: none, cameras are numbered.
    """
    names: dict[int, str] = {}
    if _is_windows():
        try:
            import comtypes
            from pygrabber.dshow_graph import FilterGraph

            comtypes.CoInitialize()      # needed when called from a background thread
            try:
                names = dict(enumerate(FilterGraph().get_input_devices()))
            finally:
                comtypes.CoUninitialize()
        except Exception:  # nosec B110 - optional; fall back to numbering
            pass
    else:
        from pathlib import Path

        for dev in sorted(Path("/sys/class/video4linux").glob("video*")):
            try:
                names[int(dev.name[5:])] = (dev / "name").read_text().strip()
            except (OSError, ValueError):
                continue
    return names


def list_cameras(in_use: int | None = None, max_index: int = 6) -> list[tuple[int, str]]:
    """Working cameras as (index, label). Opens each briefly, so call it off the UI thread.

    The camera that's already open (in_use) is listed without being opened again.
    """
    names = camera_names()
    backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and _is_windows() else cv2.CAP_ANY
    candidates = sorted(names) if (names and _is_windows()) else range(max_index)
    found = []
    for i in candidates:
        if i != in_use:
            cap = cv2.VideoCapture(i, backend)
            try:
                works = cap.isOpened() and cap.read()[0]
            finally:
                cap.release()
            if not works:
                continue
        label = names.get(i) or f"Camera {i + 1}"
        found.append((i, label))
    # the same model twice (e.g. two identical webcams) → tell them apart
    counts: dict[str, int] = {}
    for _, label in found:
        counts[label] = counts.get(label, 0) + 1
    return [(i, f"{label} ({i + 1})" if counts[label] > 1 else label) for i, label in found]


def _is_windows() -> bool:
    import sys

    return sys.platform.startswith("win")
