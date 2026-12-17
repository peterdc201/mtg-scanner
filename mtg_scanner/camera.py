"""Webcam capture and card detection.

Finds the largest card-shaped quadrilateral in a frame and warps it to a flat,
upright image, which is much easier for the vision model or OCR to read.
"""
from __future__ import annotations

import threading
import time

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


# Black-bordered cards: from the outer edge to the coloured frame is about 2.45 mm at the sides
# and top, and about 6.2 mm at the bottom (where the set and artist line sit). In dim light that
# black border blends into a dark table, and the outline found is the frame inside it.
CARD_MM = (63.0, 88.0)
BORDER_MM = {"left": 2.45, "right": 2.45, "top": 2.45, "bottom": 6.2}
_UNIT = 200                   # pixels per card width in the straightened view
EDGE_STEP, EDGE_T, EDGE_SIDES = 2.0, 8.0, 3   # faintest edge accepted, its certainty, sides needed


def _step(prof: np.ndarray, j: int, w: int = 3) -> tuple[float, float]:
    """Brightness step at column j over all rows: (mean step, how sure: a t-value)."""
    step = prof[:, j + 1:j + 1 + w].mean(axis=1) - prof[:, max(0, j - w):j].mean(axis=1)
    return float(step.mean()), abs(float(step.mean())) / (float(step.std()) / np.sqrt(len(step)) + 1e-6)


def _grow_to_border(gray: np.ndarray, corners: np.ndarray) -> np.ndarray:
    """If the outline is the coloured frame inside a dark border, return the card's real edge."""
    px = _UNIT / CARD_MM[0]                                 # pixels per mm in the straightened view
    uw, uh = _UNIT, int(_UNIT * CARD_MM[1] / CARD_MM[0])
    m = int(10 * px)                                        # look up to 10 mm outside each side
    dst = np.float32([[m, m], [m + uw, m], [m + uw, m + uh], [m, m + uh]])
    to_view = cv2.getPerspectiveTransform(corners.astype(np.float32), dst)
    view = cv2.warpPerspective(gray, to_view, (uw + 2 * m, uh + 2 * m), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    # Each side as rows of pixels crossing the outline, from 3 mm inside to 10 mm outside
    # (middle 70% of the side only, away from the corners). Column `inn` is the outline.
    inn = int(3 * px)
    y0, y1, x0, x1 = m + int(0.15 * uh), m + int(0.85 * uh), m + int(0.15 * uw), m + int(0.85 * uw)
    lines = {"left": view[y0:y1, m + inn::-1], "right": view[y0:y1, m + uw - inn:],
             "top": view[m + inn::-1, x0:x1].T, "bottom": view[m + uh - inn:, x0:x1].T}
    interior = float(np.median(view[m + uh // 5:m + 4 * uh // 5, m + uw // 5:m + 4 * uw // 5]))
    found, hidden, frame_at = {}, [], {}
    for side, line in lines.items():
        expect = BORDER_MM[side] * px
        # 1. where exactly is the frame's edge? the strongest step within 1.5 mm of the outline
        near = range(inn - int(1.5 * px), inn + int(1.5 * px))
        fe = max(near, key=lambda j: abs(_step(line, j)[0]))
        frame_at[side] = fe - inn
        inside = line[:, fe - int(1.5 * px):fe - 1].mean()
        # 2. the border's outer edge: the surest step 0.4–1.5 border widths further out
        lo = 0.65 if side == "bottom" else 0.45                  # (the bottom border holds the set/artist line)
        best = None
        # (start where the step's "before" window is clear of the frame edge's blur)
        for j in range(fe + max(int(lo * expect), 7), min(fe + int(1.5 * expect), line.shape[1] - 5)):
            d, t = _step(line, j)
            if abs(d) >= EDGE_STEP and t >= EDGE_T and (best is None or t > best[1]):
                best = (j, t)
        if best is not None:
            band = line[:, fe + 2:best[0]]
            even = side == "bottom" or band.std() < 25           # (the bottom band has text on it)
            if band.mean() < inside and even:                    # a band darker than the frame: a border
                found[side] = (best[0] - fe) / expect
                continue
        # 3. no edge out there: a dark band, the same as everything beyond it, around a lighter
        #    frame? Then the border is there but invisible against the table.
        band = line[:, fe + int(0.6 * expect):fe + int(1.0 * expect)]       # (past the frame edge's blur)
        beyond = line[:, fe + int(1.3 * expect):fe + int(1.3 * expect) + int(2 * px)]
        if beyond.size and band.mean() < 0.6 * max(interior, 1) and \
                abs(band.mean() - beyond.mean()) < 3 + 0.2 * band.mean() and \
                inside > band.mean() + max(6.0, 0.15 * interior) and inside > 1.8 * band.mean():
            hidden.append(side)
    if len(found) >= EDGE_SIDES:
        typical = float(np.median(list(found.values())))
        scale = {s: found.get(s, typical) for s in BORDER_MM}
    elif len(found) + len(hidden) >= 3 and len(hidden) >= 2:
        scale = {s: found.get(s, 1.0) for s in BORDER_MM}  # border can't be seen: assume the usual width
    else:
        return corners
    k = {s: frame_at[s] + scale[s] * BORDER_MM[s] * px for s in BORDER_MM}
    grown = np.float32([[m - k["left"], m - k["top"]], [m + uw + k["right"], m - k["top"]],
                        [m + uw + k["right"], m + uh + k["bottom"]], [m - k["left"], m + uh + k["bottom"]]])
    back = cv2.perspectiveTransform(grown[None], np.linalg.inv(to_view))[0]
    h, w = gray.shape[:2]
    if back.min() < 1 or back[:, 0].max() > w - 2 or back[:, 1].max() > h - 2:
        return corners                                     # would run off the picture
    return back.astype(corners.dtype)


def find_card(frame: np.ndarray, min_area_frac: float = 0.06) -> np.ndarray | None:
    """Return the 4 ordered corners of the most card-like contour, or None."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    found = _find_outline(frame, gray, min_area_frac)
    return None if found is None else _grow_to_border(gray, found)


def _find_outline(frame: np.ndarray, gray: np.ndarray, min_area_frac: float) -> np.ndarray | None:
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


def warp_card(frame: np.ndarray, corners: np.ndarray, upscale: bool = False) -> np.ndarray:
    """Perspective-correct the card to a CARD_W x CARD_H portrait image.

    On a low-resolution webcam the card covers fewer pixels than that, so it's enlarged on the
    way; upscale=True does that with Lanczos, which keeps letters and edges crisper."""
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
    return cv2.warpPerspective(frame, m, (CARD_W, CARD_H),
                               flags=cv2.INTER_LANCZOS4 if upscale else cv2.INTER_LINEAR)


MAX_ZOOM = 4.0


def zoom_view(frame: np.ndarray, zoom: float = 1.0, cx: float = 0.5, cy: float = 0.5) -> np.ndarray:
    """Software zoom: the part of the picture around (cx, cy) (0..1 across and down), 1/zoom of
    its width and height. Only what the webcam really sees is used: nothing is made up, and the
    card is still straightened from these pixels at full detail."""
    zoom = min(max(float(zoom), 1.0), MAX_ZOOM)
    if zoom <= 1.0:
        return frame
    h, w = frame.shape[:2]
    cw, ch = max(int(round(w / zoom)), 2), max(int(round(h / zoom)), 2)
    x = int(round(min(max(cx * w - cw / 2, 0), w - cw)))
    y = int(round(min(max(cy * h - ch / 2, 0), h - ch)))
    return frame[y:y + ch, x:x + cw]


def clamp_centre(zoom: float, cx: float, cy: float) -> tuple[float, float]:
    """Keep the zoomed view's centre where the whole view stays inside the picture."""
    half = 0.5 / max(zoom, 1.0)
    return min(max(cx, half), 1 - half), min(max(cy, half), 1 - half)


def sharpness(img: np.ndarray) -> float:
    """Variance of the Laplacian: low values mean a blurry image."""
    return float(cv2.Laplacian(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


# Highest first; the first one the webcam actually delivers is used.
RESOLUTIONS = [(1920, 1080), (1280, 720), (640, 480)]


class _SafeCapture:
    """A webcam shared by the reading thread and the window: one call at a time.

    A webcam that hangs can keep a read() waiting for seconds. Settings changes from the window
    then give up after a moment instead of freezing it.
    """

    def __init__(self, cap):
        self._cap = cap
        self.lock = threading.Lock()
        self._waiting = 0          # settings changes waiting their turn
        self._count = threading.Lock()

    def read(self):
        # The reading thread reads again straight away; let a waiting settings change go first,
        # or it would hardly ever get the webcam.
        for _ in range(100):
            if not self._waiting:
                break
            time.sleep(0.002)
        with self.lock:
            return self._cap.read()

    def _turn(self) -> bool:
        with self._count:
            self._waiting += 1
        try:
            return self.lock.acquire(timeout=1.0)
        finally:
            with self._count:
                self._waiting -= 1

    def set(self, prop, value) -> bool:
        if not self._turn():
            return False
        try:
            return bool(self._cap.set(prop, value))
        finally:
            self.lock.release()

    def get(self, prop) -> float:
        if not self._turn():
            return 0.0
        try:
            return float(self._cap.get(prop))
        finally:
            self.lock.release()

    def isOpened(self) -> bool:   # noqa: N802 - same name as OpenCV's
        return bool(self._cap.isOpened())

    def release(self, wait: float = 1.0) -> bool:
        """Close the webcam. False if a read is stuck: the reading thread closes it when it returns."""
        if not self.lock.acquire(timeout=wait):
            return False
        try:
            if not getattr(self, "_released", False):
                self._released = True
                self._cap.release()
            return True
        finally:
            self.lock.release()


# Webcam controls offered under Settings → Advanced. OpenCV can't ask a webcam for its ranges, so
# each slider covers what webcams commonly use; the webcam keeps a value inside its own range and
# the slider then shows what it really took. (key, label, setting, automatic switch or None)
CONTROLS = [
    ("exposure", "Exposure", cv2.CAP_PROP_EXPOSURE, cv2.CAP_PROP_AUTO_EXPOSURE),
    ("brightness", "Brightness", cv2.CAP_PROP_BRIGHTNESS, None),
    ("contrast", "Contrast", cv2.CAP_PROP_CONTRAST, None),
    ("saturation", "Colour", cv2.CAP_PROP_SATURATION, None),
    ("gain", "Gain (boost in dim light)", cv2.CAP_PROP_GAIN, None),
    ("sharpness", "Sharpness", cv2.CAP_PROP_SHARPNESS, None),
    ("focus", "Focus", cv2.CAP_PROP_FOCUS, cv2.CAP_PROP_AUTOFOCUS),
    ("white_balance", "White balance (warm ↔ cool)", cv2.CAP_PROP_WB_TEMPERATURE, cv2.CAP_PROP_AUTO_WB),
]


def control_range(key: str, current: float | None = None) -> tuple[float, float]:
    """The slider's range for a control (stretched to take in the webcam's current value)."""
    if key == "exposure":
        lo, hi = (-13.0, 0.0) if _is_windows() else (1.0, 2000.0)   # DirectShow: log2 seconds
    else:
        lo, hi = {"brightness": (-64.0, 255.0), "focus": (0.0, 255.0),
                  "white_balance": (2000.0, 10000.0)}.get(key, (0.0, 255.0))
    if current is not None:
        lo, hi = min(lo, current), max(hi, current)
    return lo, hi


def auto_value(auto_prop: int, on: bool) -> float:
    """What a webcam expects for 'automatic on/off' (auto exposure differs by system)."""
    if auto_prop == cv2.CAP_PROP_AUTO_EXPOSURE:
        if _is_windows():
            return 0.75 if on else 0.25
        return 3.0 if on else 1.0
    return 1.0 if on else 0.0


class Camera:
    """A webcam. A background thread reads it, so a webcam that hangs never freezes the window;
    read() gives each new picture once (None when there's nothing new yet)."""

    def __init__(self, index: int = 0, tuning: dict | None = None, manual: dict | None = None):
        self.index = index
        self.resolution: tuple[int, int] | None = None
        self._frame = None
        self._fresh = False
        self._frame_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False
        backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and _is_windows() else cv2.CAP_ANY
        self.cap = _SafeCapture(cv2.VideoCapture(index, backend))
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
        if manual:
            self.apply_manual(manual)
        self._thread = threading.Thread(target=self._run, name=f"camera-{index}", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        failures = 0
        while not self._stop.is_set():
            try:
                ok, frame = self.cap.read()
            except Exception:
                ok, frame = False, None
            if self._stop.is_set():
                break
            if ok and frame is not None:
                failures = 0
                with self._frame_lock:
                    self._frame, self._fresh = frame, True
            else:
                failures += 1                       # unplugged or stuck: don't spin the CPU
                time.sleep(min(0.02 * failures, 0.5))
        if self._closed:
            self.cap.release(wait=5.0)              # a read was stuck when release() was asked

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

    def control(self, key: str) -> tuple[float | None, bool | None]:
        """(value, automatic on?) of a webcam control; None where the webcam doesn't say."""
        _, _, prop, auto_prop = next(c for c in CONTROLS if c[0] == key)
        try:
            value = self.cap.get(prop)
            auto = None
            if auto_prop is not None:
                a = self.cap.get(auto_prop)
                auto = a == auto_value(auto_prop, True) if auto_prop == cv2.CAP_PROP_AUTO_EXPOSURE else a >= 0.5
        except Exception:
            return None, None
        return (None if value == -1 else value), auto

    def set_control(self, key: str, value: float | None = None, auto: bool | None = None) -> float | None:
        """Change a control: turn its automatic mode on/off and/or set its value. Returns the value
        the webcam actually took (None if it refused or doesn't say)."""
        _, _, prop, auto_prop = next(c for c in CONTROLS if c[0] == key)
        try:
            if auto is not None and auto_prop is not None:
                self.cap.set(auto_prop, auto_value(auto_prop, auto))
            if value is not None:
                if auto_prop is not None and auto is None:
                    self.cap.set(auto_prop, auto_value(auto_prop, False))   # a value means manual
                if not self.cap.set(prop, float(value)):
                    return None
            got = self.cap.get(prop)
        except Exception:
            return None
        return None if got == -1 else got

    def apply_manual(self, manual: dict) -> None:
        """Re-apply the controls set by hand under Settings → Advanced.
        manual: {key: value, key + "_auto": bool}."""
        for key, _, _, auto_prop in CONTROLS:
            auto = manual.get(key + "_auto") if auto_prop is not None else None
            value = manual.get(key) if not auto else None
            if auto is not None or value is not None:
                self.set_control(key, value, auto)

    def open_driver_settings(self) -> bool:
        """The webcam maker's own settings window (Windows only). False where there's none."""
        try:
            return _is_windows() and bool(self.cap.set(cv2.CAP_PROP_SETTINGS, 1))
        except Exception:
            return False

    def is_open(self) -> bool:
        return not self._closed and self.cap.isOpened()

    def read(self) -> np.ndarray | None:
        with self._frame_lock:
            if not self._fresh:
                return None
            self._fresh = False
            return self._frame

    def release(self) -> None:
        self._closed = True
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
            if self._thread.is_alive():
                return                              # stuck in a read: the thread closes it itself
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


# --------------------------------------------------------------------- phone
PHONE_INDEX = -1          # stands for "the phone camera" wherever a camera number is used


def phone_url(text: str) -> str | None:
    """A phone/network camera's video address, cleaned up, or None if it isn't one.

    Phone apps show this address, e.g. IP Webcam (Android): http://192.168.1.20:8080/video,
    DroidCam: http://192.168.1.20:4747/video. Typing just the IP and port is fine too.
    """
    from urllib.parse import urlparse

    text = (text or "").strip()
    if not text or len(text) > 300 or any(c.isspace() for c in text):
        return None
    if "://" not in text:
        text = "http://" + text
    try:
        u = urlparse(text)
        port = u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https", "rtsp") or not u.hostname or u.username or u.password:
        return None
    if port is not None and not 0 < port < 65536:
        return None
    if u.scheme in ("http", "https") and u.path in ("", "/"):
        text = text.rstrip("/") + "/video"          # what IP Webcam and DroidCam serve
    return text


class PhoneCamera:
    """A phone (or any network camera) streaming video over Wi-Fi.

    A background thread keeps only the newest picture, so a slow or dropped connection never
    freezes the app and there's no lag building up. read() gives each new picture once.
    """

    def __init__(self, url: str, connect_timeout: float = 8.0):
        import threading
        import time

        self.index = PHONE_INDEX
        self.url = url
        self.resolution: tuple[int, int] | None = None
        self._frame = None
        self._fresh = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._opened = threading.Event()
        self._failed = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        deadline = time.time() + connect_timeout
        while not self._opened.is_set() and not self._failed and time.time() < deadline:
            time.sleep(0.05)

    def _open(self):
        params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 6000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 4000]
        try:
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG, params)
        except Exception:
            cap = cv2.VideoCapture(self.url)
        return cap

    def _run(self) -> None:
        import time

        misses = 0
        cap = self._open()
        if not cap.isOpened():
            self._failed = True
            return
        while not self._stop.is_set():
            ok, frame = cap.read()
            if not ok or frame is None:
                misses += 1
                if misses >= 3:            # connection lost: try again, the phone may have slept
                    cap.release()
                    time.sleep(1.0)
                    if self._stop.is_set():
                        break
                    cap = self._open()
                    misses = 0
                continue
            misses = 0
            with self._lock:
                self._frame, self._fresh = frame, True
                if self.resolution is None:
                    self.resolution = (frame.shape[1], frame.shape[0])
            self._opened.set()
        cap.release()

    def is_open(self) -> bool:
        return self._opened.is_set() and not self._stop.is_set()

    def read(self):
        with self._lock:
            if not self._fresh:
                return None
            self._fresh = False
            return self._frame

    def release(self) -> None:
        self._stop.set()
