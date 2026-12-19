"""Which printing: reprints with the very same art are told apart by what really differs (set
symbol, collector number, frame colour), the same card comes out the same every time, and what
the photo can't tell apart is said, not guessed silently. Made-up cards only."""
import cv2
import numpy as np
import pytest
from conftest import fake_card
from test_matching import webcam

from mtg_scanner import recognize as R
from mtg_scanner.printing import PrintingChooser
from mtg_scanner.visual import SMALL_H, SMALL_W, PointMatcher, VisualIndex, fingerprint, stored_picture

SHAPES = {1: "triangle", 2: "circle", 3: "square", 4: "diamond"}
COLOURS = {1: (40, 40, 40), 2: (30, 160, 220), 3: (200, 200, 205), 4: (20, 90, 200)}


def printing(n: int, seed: int = 5) -> np.ndarray:
    """Printing n of a made-up card: the same art and words, its own set symbol (shape and rarity
    colour) on the type line, and its own collector number and set code at the bottom."""
    img = fake_card(seed).copy()
    cx, cy, r = 430, 405, 13
    colour = COLOURS[n]
    cv2.rectangle(img, (cx - 20, cy - 18), (cx + 20, cy + 18), (225, 225, 220), -1)
    if SHAPES[n] == "triangle":
        cv2.fillPoly(img, [np.int32([[cx, cy - r], [cx + r, cy + r], [cx - r, cy + r]])], colour, cv2.LINE_AA)
    elif SHAPES[n] == "circle":
        cv2.circle(img, (cx, cy), r, colour, -1, cv2.LINE_AA)
    elif SHAPES[n] == "square":
        cv2.rectangle(img, (cx - r + 2, cy - r + 2), (cx + r - 2, cy + r - 2), colour, -1)
    else:
        cv2.fillPoly(img, [np.int32([[cx, cy - r], [cx + r, cy], [cx, cy + r], [cx - r, cy]])], colour, cv2.LINE_AA)
    cv2.rectangle(img, (24, 640), (250, 668), (20, 20, 20), -1)
    cv2.putText(img, f"{(17, 203, 88, 141)[n - 1]:03d}/280  S{n}X", (28, 660), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                (235, 235, 235), 1, cv2.LINE_AA)
    return img


def photo(n, seed, height=380):
    """As the camera sees it: the recogniser enhances it for matching, but the printing is decided
    on the photo itself (enhancing darkens small symbols unevenly)."""
    return webcam(printing(n), np.random.default_rng(seed), height=height, enhanced=False)


@pytest.fixture(scope="module")
def chooser():
    return PrintingChooser(PointMatcher())


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_same_art_printings_are_told_apart(chooser, n):
    refs = {f"p{k}": printing(k) for k in (2, 4, 1, 3)}
    for seed in (1, 2):
        chosen, close = chooser.choose(photo(n, seed), refs)
        assert chosen == f"p{n}", f"photo of printing {n} taken for {chosen}"


def test_what_cant_be_told_apart_is_said(chooser):
    same = printing(2)
    chosen, close = chooser.choose(photo(2, 3), {"a": same, "b": same.copy(), "c": printing(4)})
    assert chosen in ("a", "b") and close == [{"a": "b", "b": "a"}[chosen]]


# ------------------------------------------------------------------ in the recogniser
class Pictures:
    """Scryfall, offline: the card details and the printings' pictures (saved in a folder)."""
    session = None

    def __init__(self, folder):
        self.folder = folder

    def by_id(self, sid):
        n = int(sid[-1])
        return {"id": sid, "name": "Card Five", "set": f"s{n}x", "collector_number": str((17, 203, 88, 141, 9, 10)[n - 1]),
                "finishes": ["nonfoil"], "games": ["paper"], "illustration_id": "art-a" if n < 5 else "art-b",
                "image_uris": {"small": f"https://cards.scryfall.io/small/front/a/b/print{n}.jpg"}}

    def prints_of(self, card):
        """Its printings: four with the same art, one with other art, one only online."""
        out = [self.by_id(f"print{n}") for n in (1, 2, 3, 4, 5, 6)]
        out[-1]["games"] = ["mtgo"]
        return out

    def image_path_for_url(self, url):
        n = int(url.rsplit("print", 1)[1][0])
        path = self.folder / f"print{n}.jpg"
        if not path.exists():
            cv2.imwrite(str(path), printing(n))
        return path

    def cached_image(self, url):
        return None


@pytest.fixture
def index(tmp_path):
    """Like the real one: one printing per artwork (the rest come from Scryfall); the small
    pictures of the others as if downloaded before."""
    idx = VisualIndex(tmp_path / "visual_index.db")
    small = {n: cv2.resize(printing(n), (SMALL_W, SMALL_H), interpolation=cv2.INTER_AREA) for n in (1, 2, 3, 4)}
    a, c, col = fingerprint(small[3])
    idx.add_many([("print3:0", "print3", "Card Five", "s3x", "3",
                   "https://cards.scryfall.io/small/front/a/b/print3.jpg", a, c, col, stored_picture(small[3]))])
    for n in (1, 2, 4):
        idx.add_picture_only(f"print{n}:0", small[n])
    return idx


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_the_printing_in_the_photo_is_the_one_found(index, tmp_path, n):
    rec = R.Recognizer(Pictures(tmp_path), index)
    sets = {rec.identify(photo(n, seed)).card["set"] for seed in (4, 5)}
    assert sets == {f"s{n}x"}, "the same card must come out as the same printing"


def test_printings_it_cant_tell_apart_need_checking_and_your_pick_is_kept(index, tmp_path):
    rec = R.Recognizer(Pictures(tmp_path), index)
    # (as if the photo couldn't tell printings 1 and 2 apart)
    rec.printing_chooser.choose = lambda img, refs, pool=None: ("print1:0", ["print2:0"])
    result = rec.identify(photo(1, 6))
    assert result.card["set"] == "s1x" and result.reading.confidence == "medium"
    assert "the set could also be S2X #203" in result.reading.notes
    rec.preferred["card five"] = "print2"               # you picked that one before (Choose printing)
    assert rec.identify(photo(1, 7)).card["set"] == "s2x"
    rec.preferred["card five"] = "print4"               # one the photo can tell apart: not taken
    assert rec.identify(photo(1, 7)).card["set"] == "s1x"
