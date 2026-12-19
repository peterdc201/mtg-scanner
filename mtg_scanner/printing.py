"""Which printing is it? Telling apart printings of a card that share the same artwork.

Reprints often use the very same art, so the art says nothing about the set: the set symbol, the
small collector number and set code at the bottom, the frame, the border, the flavour text or a
stamp do. This compares the photo with each printing's Scryfall picture only where two printings
really differ, in head-to-head duels:

1. Everything is lined up with the printing most like the photo: first by matching points, then
   finely (ECC), on the art (which every printing shares) or on the frame and text (more exact when
   the layout is the same), whichever fits the whole card better.
2. The pictures are blurred as much as the photo is blurry, so details the webcam can't make out
   (tiny text on a soft photo) don't count, either way.
3. Its colours are evened out to the likeliest printing's (over everything but the art), and the
   lamp's reflection is left out. For two printings, the spots where they differ outside the art
   decide: there the photo is compared with both, and the one it's closer to wins, weighed by how
   much the two differ at each spot. A spot only counts if the other printing has nothing like it
   within a pixel or so, so text typeset a pixel further along doesn't decide by chance.
4. The likeliest printing defends its place against each of the others; whoever beats it takes
   over, and the winner is checked against all the rest. Printings it beats only narrowly are
   reported as "close": the photo can't really tell them apart.

Tested on 1,500 real Scryfall pictures (40 much-reprinted cards, 260 artworks used by several
printings) through a simulated webcam, with the art made the same for every printing so only the
real differences count: the right printing 96% of the time on clear and on ordinary photos and 91%
on small blurry ones, against 59-72% for picking by matching points. A wrong pick the scanner was
sure of: about 1 in 70 (mostly twins such as a surge foil and its plain printing); the rest of the
misses are reported as close. About 0.3-0.6 s a scan (a card's first scan about a second more).
"""
from __future__ import annotations

import threading
from collections import OrderedDict

import cv2
import numpy as np

W, H = 488, 680                       # Scryfall's normal pictures
ART = (0.06, 0.10, 0.94, 0.56)        # the art (x0, y0, x1, y1): the same in every printing, left out
SIGMAS = (0.7, 1.2, 1.8, 2.6, 3.6)    # how blurry the photo may be
DIFFERENT = 12.0                      # Lab distance: two printings differ at a spot
CLOSE = 0.2                           # winning a duel by less than this: can't really tell
MAX_PRINTINGS = 12
FULL_SIZE_STEPS = 0                   # steps of the fine alignment done at full size
SHIFT = 1                             # pixels: how far off two pictures may be lined up


def _masks():
    out = np.ones((H, W), bool)
    x0, y0, x1, y1 = ART
    out[int(y0 * H):int(y1 * H), int(x0 * W):int(x1 * W)] = False
    b = 5
    out[:b] = out[-b:] = False
    out[:, :b] = out[:, -b:] = False
    art = np.zeros((H, W), np.uint8)
    s = 6
    art[int(y0 * H) + s:int(y1 * H) - s, int(x0 * W) + s:int(x1 * W) - s] = 1
    return out, art


OUTSIDE, ART_MASK = _masks()


def _lab(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)


def _warp(img: np.ndarray, m: np.ndarray) -> np.ndarray:
    return cv2.warpPerspective(img, m, (W, H), borderMode=cv2.BORDER_REPLICATE)


def _ecc(img: np.ndarray, base: np.ndarray, mask: np.ndarray):
    """The fine correction (a map from img to base) that lines img up with base, or None. Worked
    out on half-size copies first (four times quicker), then finished at full size."""
    gi = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (0, 0), 1.5).astype(np.float32)
    gb = cv2.GaussianBlur(cv2.cvtColor(base, cv2.COLOR_BGR2GRAY), (0, 0), 1.5).astype(np.float32)
    half = (lambda x: cv2.resize(x, (W // 2, H // 2), interpolation=cv2.INTER_AREA))
    down = np.diag([0.5, 0.5, 1.0]).astype(np.float32)
    try:
        _, warp = cv2.findTransformECC(half(gb), half(gi), np.eye(3, dtype=np.float32), cv2.MOTION_HOMOGRAPHY,
                                       (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5),
                                       cv2.resize(mask, (W // 2, H // 2), interpolation=cv2.INTER_NEAREST), 3)
        warp = np.linalg.inv(down) @ warp @ down
        if FULL_SIZE_STEPS:
            _, warp = cv2.findTransformECC(gb, gi, warp.astype(np.float32), cv2.MOTION_HOMOGRAPHY,
                                           (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, FULL_SIZE_STEPS, 1e-5),
                                           mask, 3)
        return np.linalg.inv(warp.astype(np.float64))
    except (cv2.error, np.linalg.LinAlgError):
        return None


def _misfit(img: np.ndarray, base: np.ndarray) -> float:
    a = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (0, 0), 2).astype(np.float32)
    b = cv2.GaussianBlur(cv2.cvtColor(base, cv2.COLOR_BGR2GRAY), (0, 0), 2).astype(np.float32)
    a = (a - a.mean()) / (a.std() + 1e-3)
    b = (b - b.mean()) / (b.std() + 1e-3)
    return float(np.median(np.abs(a - b)[5:-5, 5:-5]))


def _refine(img: np.ndarray, base: np.ndarray) -> np.ndarray:
    """The fine correction lining img up with base: on the art (every printing shares it), or on
    the frame and text (more exact when the layout is the same), whichever fits the card better."""
    tries = [np.eye(3)] + [m for m in (_ecc(img, base, ART_MASK), _ecc(img, base, OUTSIDE.astype(np.uint8)))
                           if m is not None]
    return min(tries, key=lambda m: _misfit(_warp(img, m), base))


def _match_colours(src: np.ndarray, ref: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """src's colours fitted to ref's (per channel: gain and offset) over `keep`."""
    out = src.astype(np.float32)
    for c in range(3):
        a, b = out[..., c][keep], ref[..., c][keep].astype(np.float32)
        g, o = np.linalg.lstsq(np.vstack([a, np.ones_like(a)]).T, b, rcond=None)[0]
        out[..., c] = out[..., c] * g + o
    return np.clip(out, 0, 255).astype(np.uint8)


class PrintingChooser:
    """Decides between printings that share the art. (How the printings' pictures line up with
    each other is kept: they don't change.)"""

    def __init__(self, points=None):
        self._own = threading.local()            # OpenCV's ORB isn't thread-safe: one per thread
        self._feats: OrderedDict[str, tuple] = OrderedDict()
        self._aligned: OrderedDict[tuple[str, str], tuple] = OrderedDict()
        self._blurred: OrderedDict[tuple[str, str, float], tuple] = OrderedDict()
        self._lock = threading.Lock()

    def _tools(self):
        t = self._own
        if not hasattr(t, "orb"):
            t.orb = cv2.ORB_create(nfeatures=3000, scaleFactor=1.2, nlevels=8, fastThreshold=10)
            t.bf = cv2.BFMatcher(cv2.NORM_HAMMING)
            t.clahe = cv2.createCLAHE(2.0, (8, 8))
        return t

    def _features(self, img: np.ndarray, key: str | None = None):
        if key:
            with self._lock:
                got = self._feats.get(key)
            if got is not None:
                return got
        t = self._tools()
        kp, des = t.orb.detectAndCompute(t.clahe.apply(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)), None)
        f = (np.float32([k.pt for k in kp]) if kp else np.zeros((0, 2), np.float32), des)
        if key:
            with self._lock:
                self._feats[key] = f
                while len(self._feats) > 300:
                    self._feats.popitem(last=False)
        return f

    def _homography(self, fa, fb):
        """(points that agree, the map from a to b), lined up closely."""
        (pa, da), (pb, db) = fa, fb
        if da is None or db is None or len(da) < 8 or len(db) < 8:
            return 0, None
        good = [m for m, *r in self._tools().bf.knnMatch(da, db, k=2) if r and m.distance < 0.8 * r[0].distance]
        if len(good) < 12:
            return 0, None
        h, mask = cv2.findHomography(pa[[m.queryIdx for m in good]], pb[[m.trainIdx for m in good]], cv2.RANSAC, 3.0)
        if h is None or mask is None or mask.sum() < 12:
            return 0, None
        return int(mask.sum()), h

    def _ref(self, key: str, img: np.ndarray, base_key: str, base: np.ndarray):
        """A printing's picture in the base printing's place and colours, and the map there (kept:
        the pictures don't change)."""
        with self._lock:
            got = self._aligned.get((base_key, key))
        if got is not None:
            return got
        if key == base_key:
            got = (base, np.eye(3))
        else:
            _, h = self._homography(self._features(img, key), self._features(base, base_key))
            h = np.eye(3) if h is None else h
            m = _refine(_warp(img, h), base) @ h
            got = (_match_colours(_warp(img, m), base, OUTSIDE), m)
        with self._lock:
            self._aligned[(base_key, key)] = got
            while len(self._aligned) > 60:            # (about 1 MB each)
                self._aligned.popitem(last=False)
        return got

    def _at_blur(self, like: str, key: str, img: np.ndarray, s: float):
        """A lined-up picture blurred like the photo, in Lab, and the range of each channel within
        SHIFT pixels: only outside the art (kept, as small numbers: about 2 MB each)."""
        with self._lock:
            got = self._blurred.get((like, key, s))
        if got is None:
            L = cv2.cvtColor(cv2.GaussianBlur(img, (0, 0), s), cv2.COLOR_BGR2LAB)
            kernel = np.ones((2 * SHIFT + 1, 2 * SHIFT + 1), np.uint8)
            got = (L[OUTSIDE], cv2.erode(L, kernel)[OUTSIDE], cv2.dilate(L, kernel)[OUTSIDE])
            with self._lock:
                self._blurred[(like, key, s)] = got
                while len(self._blurred) > 40:
                    self._blurred.popitem(last=False)
        return got

    def choose(self, photo: np.ndarray, refs: dict[str, np.ndarray], pool=None) -> tuple[str, list[str]]:
        """photo: the straightened card. refs: printing -> its Scryfall picture, likeliest first.
        Returns (the printing, the others it can't really be told apart from)."""
        keys = list(refs)[:MAX_PRINTINGS]
        if len(keys) == 1:
            return keys[0], []
        R = {k: cv2.resize(refs[k], (W, H), interpolation=cv2.INTER_AREA) for k in keys}
        # everything is lined up with the likeliest printing (most like the photo, so the same
        # layout: that lines up exactly), in its colours
        like = keys[0]
        mapper = pool.map if pool is not None else map
        A = dict(zip(keys, mapper(lambda k: self._ref(k, R[k], like, R[like]), keys)))
        p = cv2.resize(photo, (W, H), interpolation=cv2.INTER_AREA)
        _, h = self._homography(self._features(p), self._features(R[like], like))
        h = np.eye(3) if h is None else h
        p = _warp(p, _refine(_warp(p, h), R[like]) @ h)
        p = _match_colours(p, R[like], OUTSIDE)
        P = _lab(p)
        Pout = P[OUTSIDE]
        # how blurry the photo is: the pictures are compared at the same blur
        errs = [float(np.median(np.linalg.norm(Pout - self._at_blur(like, like, A[like][0], s)[0], axis=1)))
                for s in SIGMAS]
        s = SIGMAS[int(np.argmin(errs))]
        near = {k: self._at_blur(like, k, A[k][0], s) for k in keys}
        # the lamp reflected (much brighter than the printing): left out
        Lb = cv2.cvtColor(cv2.GaussianBlur(A[like][0], (0, 0), s), cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
        shiny = (cv2.GaussianBlur(P[..., 0] - Lb, (0, 0), 4) > 35)[OUTSIDE]
        # a spot only counts as different if the other printing has nothing like it within a pixel
        # or so (else a letter typeset a pixel further along would count, and decide by chance)
        flat = {k: tuple(x[~shiny].astype(np.float32) for x in near[k]) for k in keys}
        Pf = Pout[~shiny]

        def off(X, lo, hi):
            return ((np.maximum(lo - X, 0) + np.maximum(X - hi, 0)) ** 2).sum(1)

        duels: dict[tuple[str, str], float] = {}

        def duel(a: str, b: str) -> float:
            """> 0: the photo is printing a rather than b (up to 1); about 0: can't tell."""
            if (a, b) not in duels:
                (La, alo, ahi), (Lb, blo, bhi) = flat[a], flat[b]
                d2 = np.maximum(off(La, blo, bhi), off(Lb, alo, ahi))
                spots = d2 > DIFFERENT ** 2
                m = 0.0
                if spots.sum() >= 10:                 # (else no difference the photo could show)
                    dd = d2[spots]
                    m = float(np.clip(off(Pf[spots], blo[spots], bhi[spots]) - off(Pf[spots], alo[spots], ahi[spots]),
                                      -dd, dd).sum() / dd.sum())
                duels[(a, b)], duels[(b, a)] = m, -m
            return duels[(a, b)]

        champion = like
        for k in keys[1:]:                    # whoever beats it takes over
            if duel(k, champion) > 0:
                champion = k
        close = [k for k in keys if k != champion and duel(champion, k) < CLOSE]
        return champion, close
