"""Recognise cards by their picture.

Two stages, like a person flicking through a binder:

1. **Fingerprints** (fast, rough): every Magic artwork on Scryfall is boiled down to a few
   numbers (perceptual hashes of the art box and the whole card, plus its colours). A
   webcam photo gets the same treatment and the closest few dozen cards are picked in
   milliseconds, even out of ~50,000.
2. **Point matching** (slow, precise): the best candidates are compared in detail with
   ORB keypoints + RANSAC. The number of points that line up ("inliers") is a reliable
   score even when the photo is blurry, dim or tinted, because it ignores text entirely.

Also here: cleaning up webcam pictures before they are read or matched.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

# Fingerprints are taken from a card scaled to Scryfall's "small" image size.
SMALL_W, SMALL_H = 146, 204
# Where the art sits on a normal card frame (fractions of width / height). The same box is
# cut from the photo and from the Scryfall picture, so unusual frames still compare fairly.
ART_BOX = (0.08, 0.11, 0.92, 0.555)
# Point matching works on this size (Scryfall's "normal" images are 488 x 680).
MATCH_W, MATCH_H = 488, 680


# ---------------------------------------------------------------------------
# Image cleanup
# ---------------------------------------------------------------------------
def white_balance(img: np.ndarray) -> np.ndarray:
    """Gray-world white balance: removes the yellow/blue tint of cheap webcams and lamps."""
    f = img.astype(np.float32)
    means = f.reshape(-1, 3).mean(axis=0) + 1e-6
    f *= means.mean() / means
    return np.clip(f, 0, 255).astype(np.uint8)


def enhance(img: np.ndarray) -> np.ndarray:
    """Make a webcam picture of a card easier to read and match.

    White balance, local contrast (CLAHE), light denoising and sharpening.
    """
    img = white_balance(img)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    img = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
    img = cv2.bilateralFilter(img, 5, 40, 5)                       # smooth noise, keep edges
    blur = cv2.GaussianBlur(img, (0, 0), 1.6)
    return cv2.addWeighted(img, 1.6, blur, -0.6, 0)                # unsharp mask


def tone_table(brightness: float = 0, contrast: float = 100) -> np.ndarray | None:
    """A look-up table that brightens (-100..100) and adds contrast (50..200 %) to a picture;
    None when it would change nothing. Settings → Advanced → Picture."""
    if not brightness and contrast == 100:
        return None
    x = np.arange(256, dtype=np.float32)
    return np.clip((x - 128) * (contrast / 100) + 128 + brightness * 1.28, 0, 255).astype(np.uint8)


def adjust(img: np.ndarray, table: np.ndarray | None) -> np.ndarray:
    return img if table is None else cv2.LUT(img, table)


def sharpen(img: np.ndarray, amount: float) -> np.ndarray:
    """Unsharp mask, amount 0..100 (100: strong)."""
    if amount <= 0:
        return img
    k = amount / 100 * 1.5
    return cv2.addWeighted(img, 1 + k, cv2.GaussianBlur(img, (0, 0), 1.2), -k, 0)


def _laplacian_var(img: np.ndarray) -> float:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def best_of(crops: list[np.ndarray], keep: int = 3) -> np.ndarray:
    """Combine several warped photos of the same card into one cleaner picture.

    Picks the sharpest few, lines them up and averages them: random webcam noise
    cancels out while the card's detail stays.
    """
    if not crops:
        raise ValueError("no pictures")
    ranked = sorted(crops, key=_laplacian_var, reverse=True)[:keep]
    base = ranked[0]
    if len(ranked) == 1:
        return base
    ref = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY).astype(np.float32)
    acc, n = base.astype(np.float32), 1
    for other in ranked[1:]:
        if other.shape != base.shape:
            continue
        try:
            g = cv2.cvtColor(other, cv2.COLOR_BGR2GRAY).astype(np.float32)
            warp = np.eye(2, 3, dtype=np.float32)
            _, warp = cv2.findTransformECC(ref, g, warp, cv2.MOTION_AFFINE,
                                           (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-4),
                                           None, 5)
            aligned = cv2.warpAffine(other, warp, (base.shape[1], base.shape[0]),
                                     flags=cv2.INTER_LINEAR + cv2.WARP_INVERSE_MAP,
                                     borderMode=cv2.BORDER_REPLICATE)
        except cv2.error:
            continue        # couldn't line it up: leave it out rather than blur the result
        acc += aligned.astype(np.float32)
        n += 1
    return np.clip(acc / n, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------
def _phash(gray: np.ndarray) -> int:
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].flatten()
    bits = low > np.median(low[1:])
    return int("".join("1" if b else "0" for b in bits), 2)


def _art(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    x0, y0, x1, y1 = ART_BOX
    return img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]


def fingerprint(img: np.ndarray) -> tuple[int, int, np.ndarray]:
    """(art hash, whole-card hash, colour signature) of a portrait card picture."""
    card = cv2.resize(white_balance(img), (SMALL_W, SMALL_H), interpolation=cv2.INTER_AREA)
    gray = cv2.equalizeHist(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY))
    art = _art(card)
    color = cv2.resize(cv2.cvtColor(art, cv2.COLOR_BGR2LAB), (4, 4), interpolation=cv2.INTER_AREA)
    return _phash(_art(gray)), _phash(gray), color.reshape(-1).astype(np.uint8)


def _to_signed(h: int) -> int:     # SQLite integers are signed 64-bit
    return h - (1 << 64) if h >= 1 << 63 else h


def _popcount64(x: np.ndarray) -> np.ndarray:
    return np.unpackbits(x.view(np.uint8).reshape(-1, 8), axis=1).sum(axis=1)


@dataclass
class Candidate:
    key: str             # "<scryfall id>:<face>"
    scryfall_id: str
    name: str
    set_code: str
    number: str
    image_url: str       # Scryfall "small" picture of this face
    distance: float

    @property
    def normal_url(self) -> str:
        return self.image_url.replace("/small/", "/normal/", 1)


# ---------------------------------------------------------------------------
# The index of every artwork
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS arts (
    key TEXT PRIMARY KEY, scryfall_id TEXT NOT NULL, name TEXT NOT NULL,
    set_code TEXT, number TEXT, image_url TEXT NOT NULL,
    art_hash INTEGER NOT NULL, card_hash INTEGER NOT NULL, color BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS pictures (key TEXT PRIMARY KEY, jpg BLOB NOT NULL);
"""
# Each card's small picture is kept too, in greyscale (about 7 KB, ~360 MB for every card), so the
# cards a photo's fingerprint points to can be checked point by point straight away, on this PC:
# no downloads while scanning, and it works offline. (Measured: matching against these is as good
# as against Scryfall's big pictures, better on small blurry photos.)
PICTURE_QUALITY = 60


def stored_picture(img: np.ndarray) -> bytes:
    """A card's small picture as kept in the index: greyscale JPEG."""
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ok, jpg = cv2.imencode(".jpg", gray, [cv2.IMWRITE_JPEG_QUALITY, PICTURE_QUALITY])
    return jpg.tobytes() if ok else b""


class VisualIndex:
    """Fingerprints of card pictures, stored in visual_index.db next to the collection."""

    def __init__(self, path: Path):
        try:
            self.db = self._open(path)
        except sqlite3.DatabaseError as e:
            if "locked" in str(e):       # in use by another copy of the app: nothing wrong with it
                raise
            # damaged (e.g. the PC went off while it was being written): it can always be built
            # again, so it's put aside and the app starts with an empty one
            path = Path(path)
            try:
                path.replace(path.with_name(path.stem + "-damaged" + path.suffix))
            except OSError:
                path.unlink(missing_ok=True)
            self.db = self._open(path)
        self.lock = threading.RLock()
        self._arrays = None
        self._loaded_count = -1

    @staticmethod
    def _open(path) -> sqlite3.Connection:
        db = sqlite3.connect(str(path), check_same_thread=False)
        try:
            db.executescript(SCHEMA)
            db.execute("SELECT COUNT(*) FROM arts").fetchone()
        except sqlite3.DatabaseError:
            db.close()
            raise
        return db

    def count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM arts").fetchone()[0]

    def meta(self, k: str) -> str | None:
        with self.lock:
            row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def set_meta(self, k: str, v: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, v))
            self.db.commit()

    def has(self, keys: list[str]) -> set[str]:
        found = set()
        with self.lock:
            for i in range(0, len(keys), 500):
                chunk = keys[i:i + 500]
                q = "SELECT key FROM arts WHERE key IN (%s)" % ",".join("?" * len(chunk))  # nosec B608 - placeholders only
                found.update(r[0] for r in self.db.execute(q, chunk))
        return found

    def add_many(self, rows: list[tuple]) -> None:
        """rows: (key, scryfall_id, name, set, number, image_url, art_hash, card_hash, color[, picture])"""
        with self.lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO arts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(*r[:6], _to_signed(r[6]), _to_signed(r[7]), r[8].tobytes()) for r in rows])
            self.db.executemany("INSERT OR REPLACE INTO pictures VALUES (?, ?)",
                                [(r[0], r[9]) for r in rows if len(r) > 9 and r[9]])
            self.db.commit()

    def picture_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM pictures").fetchone()[0]

    def has_pictures(self, keys: list[str]) -> set[str]:
        found = set()
        with self.lock:
            for i in range(0, len(keys), 500):
                chunk = keys[i:i + 500]
                q = "SELECT key FROM pictures WHERE key IN (%s)" % ",".join("?" * len(chunk))  # nosec B608 - placeholders only
                found.update(r[0] for r in self.db.execute(q, chunk))
        return found

    def picture(self, key: str) -> np.ndarray | None:
        """The card's small picture kept on this PC (greyscale), or None if it isn't kept yet."""
        with self.lock:
            row = self.db.execute("SELECT jpg FROM pictures WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        img = cv2.imdecode(np.frombuffer(row[0], np.uint8), cv2.IMREAD_GRAYSCALE)
        return None if img is None else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)

    def add_picture_only(self, key: str, img: np.ndarray) -> None:
        jpg = stored_picture(img)
        if jpg:
            with self.lock:
                self.db.execute("INSERT OR REPLACE INTO pictures VALUES (?, ?)", (key, jpg))
                self.db.commit()

    def needs_pictures(self) -> bool:
        """An index built by an older version: fingerprints only, without the cards' pictures."""
        n = self.count()
        return n > 0 and self.picture_count() < 0.98 * n

    def add_picture(self, card: dict, face: int, img: np.ndarray, image_url: str) -> None:
        """Index one picture we already have (e.g. a card just looked up)."""
        a, c, col = fingerprint(img)
        name = card["card_faces"][face]["name"] if card.get("card_faces") and face < len(card["card_faces"]) else card["name"]
        small = cv2.resize(img, (SMALL_W, SMALL_H), interpolation=cv2.INTER_AREA)
        self.add_many([(f"{card['id']}:{face}", card["id"], name, card.get("set", ""),
                        card.get("collector_number", ""), image_url, a, c, col, stored_picture(small))])

    def _load(self):
        n = self.count()
        if self._arrays is None or n != self._loaded_count:
            with self.lock:
                rows = self.db.execute("SELECT key, scryfall_id, name, set_code, number, image_url, "
                                       "art_hash, card_hash, color FROM arts").fetchall()
            meta = [r[:6] for r in rows]
            art = np.array([r[6] for r in rows], dtype=np.int64).view(np.uint64)
            card = np.array([r[7] for r in rows], dtype=np.int64).view(np.uint64)
            color = (np.frombuffer(b"".join(r[8] for r in rows), dtype=np.uint8).reshape(-1, 48)
                     .astype(np.int16) if rows else np.zeros((0, 48), np.int16))
            self._arrays = (meta, art, card, color)
            self._loaded_count = n
        return self._arrays

    def search(self, img: np.ndarray, k: int = 12) -> list[Candidate]:
        """The k cards whose fingerprints are closest to this picture (either way up)."""
        meta, art, card, color = self._load()
        if not meta:
            return []
        best = np.full(len(meta), np.inf)
        for pic in (img, cv2.rotate(img, cv2.ROTATE_180)):   # a card can be scanned upside down
            a, c, col = fingerprint(pic)
            d_art = _popcount64(art ^ np.uint64(a))
            d_card = _popcount64(card ^ np.uint64(c))
            d_col = np.abs(color - col.astype(np.int16)).mean(axis=1)
            best = np.minimum(best, d_art + 1.0 * d_card + 0.5 * d_col)
        top = np.argsort(best)[:k]
        return [Candidate(meta[i][0], meta[i][1], meta[i][2], meta[i][3], meta[i][4], meta[i][5],
                          float(best[i])) for i in top]


# ---------------------------------------------------------------------------
# Building the index from Scryfall
# ---------------------------------------------------------------------------
def card_pictures(card: dict) -> list[tuple[int, str, str]]:
    """(face, face name, small image url) for each picture of a card."""
    if card.get("image_uris"):
        return [(0, card["name"], card["image_uris"]["small"])]
    out = []
    for i, f in enumerate(card.get("card_faces") or []):
        if f.get("image_uris"):
            out.append((i, f["name"], f["image_uris"]["small"]))
    return out


class IndexBuilder:
    """Downloads a small picture of every Magic artwork and stores its fingerprint and the
    picture itself (greyscale, for point matching on this PC).

    About 50,000 artworks, ~600 MB of downloads, taking about half an hour once; ~360 MB kept.
    Stopping and starting again carries on where it left off; running it later only fetches new
    cards (and, for an index from an older version, the pictures it didn't keep).
    """

    QUERY = "game:paper"
    WORKERS = 6

    def __init__(self, index: VisualIndex, scryfall):
        self.index = index
        self.scryfall = scryfall
        self.running = False

    def _fetch(self, url: str) -> np.ndarray | None:
        from .scryfall import IMAGE_HOSTS, MAX_IMAGE_BYTES, is_allowed_url

        if not is_allowed_url(url, IMAGE_HOSTS):
            return None
        for attempt in range(3):
            try:
                resp = self.scryfall.session.get(url, timeout=20)
                if resp.status_code == 200 and len(resp.content) <= MAX_IMAGE_BYTES:
                    img = cv2.imdecode(np.frombuffer(resp.content, np.uint8), cv2.IMREAD_COLOR)
                    return img
                if resp.status_code == 404:
                    return None
            except Exception:  # nosec B110 - network hiccup: retry below
                pass
            time.sleep(1 + attempt * 2)
        return None

    def run(self, progress: Callable[[int, int], None], stop: threading.Event) -> int:
        """Index everything not indexed yet. Returns how many pictures were added."""
        from .scryfall import API, API_HOSTS, ScryfallError, is_allowed_url

        self.running = True
        added = 0
        try:
            url, params = API + "/cards/search", {"q": self.QUERY, "unique": "art", "order": "released",
                                                  "dir": "desc"}   # newest first: most likely to be scanned
            total, seen = None, 0
            with ThreadPoolExecutor(self.WORKERS) as pool:
                while url and not stop.is_set():
                    resp = self.scryfall._get(url, params, patient=True)
                    if resp.status_code != 200:
                        raise ScryfallError(f"Scryfall {resp.status_code} while building the picture index")
                    data = resp.json()
                    total = total or data.get("total_cards", 0)
                    todo = []
                    for card in data.get("data", []):
                        for face, name, small in card_pictures(card):
                            todo.append((f"{card['id']}:{face}", card, name, small))
                    have = self.index.has_pictures([t[0] for t in todo])
                    todo = [t for t in todo if t[0] not in have]

                    def work(t):
                        key, card, name, small = t
                        img = None if stop.is_set() else self._fetch(small)
                        if img is None:
                            return None
                        a, c, col = fingerprint(img)
                        return (key, card["id"], name, card.get("set", ""), card.get("collector_number", ""),
                                small, a, c, col, stored_picture(img))

                    rows = [r for r in pool.map(work, todo) if r]
                    if rows:
                        self.index.add_many(rows)
                        added += len(rows)
                    seen += len(data.get("data", []))
                    progress(min(seen, total), total)
                    url, params = (data.get("next_page"), None) if data.get("has_more") else (None, None)
                    if url and not is_allowed_url(url, API_HOSTS):
                        break
            if not stop.is_set():
                self.index.set_meta("complete", time.strftime("%Y-%m-%d"))
        finally:
            self.running = False
        return added


# ---------------------------------------------------------------------------
# Point matching
# ---------------------------------------------------------------------------
# Foil check: a colour shift bigger than SHEEN (in Lab units) counts; a spot more than SHINY brighter
# than the card's picture is a reflection of the lamp and is left out.
SHEEN, SHINY = 11, 25
# The rules text box of a modern card, as a share of the card's height.
TEXT_TOP, TEXT_BOTTOM = 0.63, 0.90


# Both pictures are straightened, whole cards, so the points of the same card line up almost
# exactly: its corners land on its corners. Points that only fit a twisted, shrunken or skewed
# version of the card are a coincidence, and don't count. (Measured on real cards photographed
# by a simulated webcam: right cards are always within a few percent; wrong cards' coincidental
# fits were 75% of the card's width or more off.) The photo upside down is checked separately.
STRAIGHT = 0.25          # how far (as a share of the card's width) a corner may land from its place
ON_THE_SPOT = 20         # pixels: the same card has many points this close to their own place
_CORNERS = np.float32([[0, 0], [MATCH_W, 0], [MATCH_W, MATCH_H], [0, MATCH_H]]).reshape(-1, 1, 2)


def _straight(H: np.ndarray) -> bool:
    try:
        moved = cv2.perspectiveTransform(_CORNERS, H)
    except cv2.error:
        return False
    return bool(np.isfinite(moved).all()) and float(np.abs(moved - _CORNERS).max()) <= STRAIGHT * MATCH_W


class PointMatcher:
    """Counts how many distinctive points of two card pictures line up."""

    def __init__(self):
        self._own = threading.local()      # OpenCV's ORB and CLAHE objects aren't thread-safe: one set per thread
        self._cache: dict[str, tuple] = {}
        self._lock = threading.Lock()

    def _tools(self):
        t = self._own
        if not hasattr(t, "orb"):
            t.orb = cv2.ORB_create(nfeatures=1500, scaleFactor=1.2, nlevels=8, fastThreshold=10)
            t.bf = cv2.BFMatcher(cv2.NORM_HAMMING)
            t.clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        return t

    @property
    def bf(self):
        return self._tools().bf

    def features(self, img: np.ndarray, key: str | None = None, scale: int = 1):
        """Distinctive points of a card picture, in MATCH_W x MATCH_H coordinates. scale=2 finds them
        on a half-size copy (quicker; for small pictures, which have no more detail than that)."""
        if key and key in self._cache:
            return self._cache[key]
        size = (MATCH_W // scale, MATCH_H // scale)
        gray = cv2.cvtColor(cv2.resize(img, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        tools = self._tools()
        kp, des = tools.orb.detectAndCompute(tools.clahe.apply(gray), None)
        feats = (np.float32([p.pt for p in kp]) * scale if kp else np.zeros((0, 2), np.float32), des)
        if key:
            with self._lock:
                if len(self._cache) > 1000:          # (about 60 MB)
                    self._cache.clear()
                self._cache[key] = feats
        return feats

    def inliers(self, a, b) -> int:
        """Matching points between two feature sets that agree on one geometric transform."""
        return self._matched(a, b)[0]

    def text_match(self, a, b) -> tuple[int, int]:
        """(matching points, how many of them are in b's rules text box).

        A card printed in another language matches its English picture on the art and frame, but
        hardly at all in the text box.
        """
        n, dst = self._matched(a, b)
        if not n:
            return 0, 0
        y = dst[:, 1] / MATCH_H
        return n, int(((y > TEXT_TOP) & (y < TEXT_BOTTOM)).sum())

    def _matched(self, a, b):
        (pa, da), (pb, db) = a, b
        if da is None or db is None or len(da) < 8 or len(db) < 8:
            return 0, None
        pairs = self.bf.knnMatch(da, db, k=2)
        good = [m for m, *rest in pairs if rest and m.distance < 0.8 * rest[0].distance]
        if len(good) < 8:
            return 0, None
        src = pa[[m.queryIdx for m in good]]
        dst = pb[[m.trainIdx for m in good]]
        # the same card's points land close to their own place (see STRAIGHT): ones far off can't be
        # part of a straight fit, and leaving them out first makes the fit much quicker
        shift = np.abs(dst - src).max(axis=1)
        near = shift <= STRAIGHT * MATCH_W
        if near.sum() < 8 or (shift <= ON_THE_SPOT).sum() < 6:
            return 0, None             # (a different card: only a few land on their spot, by chance)
        src, dst = src[near], dst[near]
        H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 6.0, maxIters=1000)
        if mask is None or H is None or not _straight(H):
            return 0, None
        keep = mask.ravel().astype(bool)
        return int(keep.sum()), dst[keep]

    def foil_score(self, photo: np.ndarray, reference: np.ndarray) -> float | None:
        """How much rainbow sheen the photo has that the card's picture doesn't (0 = none).

        The photo is lined up with the picture, the lamp's colour and brightness are evened out,
        and what's left is the colour difference. A lamp tints everything one way; a foil's sheen
        adds other colours, in many directions, over a large area. What a lamp does doesn't count: its
        tint is undone first, a shiny spot (much brighter than the picture there) is left out, and
        colour that is only paler or stronger than the picture's own is not a sheen.
        None = couldn't line them up.
        """
        p = cv2.resize(photo, (MATCH_W, MATCH_H), interpolation=cv2.INTER_AREA)
        r = cv2.resize(reference, (MATCH_W, MATCH_H), interpolation=cv2.INTER_AREA)
        fr = self.features(r)
        best = None
        for cand in (p, cv2.rotate(p, cv2.ROTATE_180)):
            n, H = self._homography(self.features(cand), fr)
            if H is not None and (best is None or n > best[0]):
                best = (n, H, cand)
        if best is None or best[0] < 20:
            return None
        w = cv2.warpPerspective(best[2], best[1], (MATCH_W, MATCH_H))
        m = int(MATCH_W * 0.06)                       # leave out the border
        w, r = w[m:-m, m:-m], r[m:-m, m:-m]
        # the lamp's tint: one gain per colour, in linear light (as a tint works), shiny spots left out
        lin_w, lin_r = (w.astype(np.float32) / 255) ** 2.2, (r.astype(np.float32) / 255) ** 2.2
        usable = (lin_w.max(2) < 0.9) & (lin_w.max(2) > 0.02)
        if usable.sum() > 1000:
            gains = [float((lin_w[..., c][usable] * lin_r[..., c][usable]).sum()
                           / ((lin_w[..., c][usable] ** 2).sum() + 1e-6)) for c in range(3)]
            w = (np.clip(lin_w * np.float32(gains), 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)
        lw = cv2.cvtColor(w, cv2.COLOR_BGR2LAB).astype(np.float32)
        lr = cv2.cvtColor(r, cv2.COLOR_BGR2LAB).astype(np.float32)
        smooth = (lambda x: cv2.GaussianBlur(x, (0, 0), 5))
        shiny = smooth(lw[..., 0] - lr[..., 0]) >= SHINY                  # a reflection of the lamp
        raw = lw.copy()
        for _ in range(2):        # even out brightness and colour, leaving the reflections out
            keep = ~shiny if (~shiny).sum() > 1000 else np.ones_like(shiny)
            for c in range(3):
                lw[..., c] = (raw[..., c] - raw[..., c][keep].mean()) / (raw[..., c][keep].std() + 1e-3) \
                    * lr[..., c][keep].std() + lr[..., c][keep].mean()
            shiny = smooth(lw[..., 0] - lr[..., 0]) >= SHINY
        pa, pb = smooth(lw[..., 1] - 128), smooth(lw[..., 2] - 128)       # the photo's colour
        ra, rb = smooth(lr[..., 1] - 128), smooth(lr[..., 2] - 128)       # the picture's colour
        da, db = pa - ra, pb - rb
        # paler or stronger in the picture's own colour (washed out, or the webcam's saturation):
        # not a sheen, which adds other colours. Only the rest of the difference counts.
        rn = np.hypot(ra, rb)
        ux, uy = ra / (rn + 1e-3), rb / (rn + 1e-3)
        along = np.where(rn > 6, da * ux + db * uy, 0)
        da, db = da - along * ux, db - along * uy
        strong = (np.hypot(da, db) > SHEEN) & ~shiny
        if strong.sum() < 50:
            return 0.0
        ang = np.arctan2(db[strong], da[strong])
        one_way = float(np.hypot(np.cos(ang).mean(), np.sin(ang).mean()))   # 1 = all the same hue shift
        return float(strong.mean()) * (1.0 - one_way)

    def _homography(self, a, b):
        (pa, da), (pb, db) = a, b
        if da is None or db is None or len(da) < 8 or len(db) < 8:
            return 0, None
        pairs = self.bf.knnMatch(da, db, k=2)
        good = [m for m, *rest in pairs if rest and m.distance < 0.8 * rest[0].distance]
        if len(good) < 8:
            return 0, None
        H, mask = cv2.findHomography(pa[[m.queryIdx for m in good]], pb[[m.trainIdx for m in good]], cv2.RANSAC, 6.0)
        return (int(mask.sum()), H) if mask is not None else (0, None)

    def score(self, photo: np.ndarray, reference: np.ndarray, ref_key: str | None = None) -> int:
        """Inliers between a photo and a reference picture, trying the photo both ways up."""
        ref = self.features(reference, ref_key)
        return max(self.inliers(self.features(photo), ref),
                   self.inliers(self.features(cv2.rotate(photo, cv2.ROTATE_180)), ref))
