"""How sure a match is, and what counts as a foil, on webcam-like photos of cards.

The thresholds were tuned on real Scryfall pictures photographed by the same kind of simulated
webcam (small and blurry, noisy, tinted lamps, a brightness slope across the card, shiny spots
where the lamp reflects); these tests use made-up cards so no real card art is kept in the
repository (set MTG_TEST_CARDS to try real ones)."""
import cv2
import numpy as np
import pytest
from conftest import fake_card

from mtg_scanner import recognize as R
from mtg_scanner.visual import PointMatcher, enhance

CW, CH = 630, 880        # the straightened card the camera code hands over


def webcam(card, rng, height=300, glare=0, foil=0.0, enhanced=True):
    """A webcam photo of `card`, straightened as the app does it (corners found a pixel or two off),
    and enhanced as the app does it before matching (unless enhanced=False)."""
    h = height
    w = int(h * 0.716)
    img = cv2.resize(card, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    if foil:          # a foil's rainbow sheen: bands of every colour across the card
        phase = (xx * rng.uniform(.4, .9) + yy * rng.uniform(.4, .9)) / (h / 6) + rng.uniform(0, 6)
        hue = ((phase * 30) % 180).astype(np.uint8)
        rainbow = cv2.cvtColor(np.dstack([hue, np.full_like(hue, 170), np.full_like(hue, 255)]),
                               cv2.COLOR_HSV2BGR).astype(np.float32)
        band = ((0.5 + 0.5 * np.sin(phase * 1.7)) * foil)[..., None]
        img = img * (1 - band) + rainbow * band
    cast = np.array([rng.uniform(.8, 1.1), rng.uniform(.92, 1.05), rng.uniform(.95, 1.25)], np.float32)
    slope = 1 + rng.uniform(-.25, .25) * (xx / w - .5) + rng.uniform(-.25, .25) * (yy / h - .5)
    img = img * cast * rng.uniform(.75, 1.2) * slope[..., None]
    for _ in range(glare):                 # the lamp reflected: white, washed-out spots
        cx, cy = rng.uniform(.15, .85) * w, rng.uniform(.15, .85) * h
        rx, ry = rng.uniform(.08, .3) * w, rng.uniform(.05, .2) * h
        spot = np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)) * rng.uniform(.5, 1.0)
        img = img * (1 - spot[..., None]) + 255 * spot[..., None]
    img = cv2.GaussianBlur(img, (0, 0), rng.uniform(.6, 1.4)) + rng.normal(0, 4, (h, w, 3))
    ok, jpg = cv2.imencode(".jpg", np.clip(img, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 75])
    img = cv2.imdecode(jpg, cv2.IMREAD_COLOR)
    j = (lambda: rng.uniform(-2.5, 2.5))
    src = np.float32([[j(), j()], [w - 1 + j(), j()], [w - 1 + j(), h - 1 + j()], [j(), h - 1 + j()]])
    dst = np.float32([[0, 0], [CW - 1, 0], [CW - 1, CH - 1], [0, CH - 1]])
    img = cv2.warpPerspective(img, cv2.getPerspectiveTransform(src, dst), (CW, CH), borderMode=cv2.BORDER_REPLICATE)
    return enhance(img) if enhanced else img


CARDS = {seed: fake_card(seed) for seed in range(1, 9)}


@pytest.fixture(scope="module")
def pm():
    return PointMatcher()


def ranked(pm, img):
    photo = (pm.features(img), pm.features(cv2.rotate(img, cv2.ROTATE_180)))
    out = [R.Match(max(pm.inliers(photo[0], pm.features(c, f"t{s}")), pm.inliers(photo[1], pm.features(c, f"t{s}"))),
                   f"t{s}", f"t{s}", f"card {s}", "") for s, c in CARDS.items()]
    return sorted(out, key=lambda m: -m.points)


def sure(ranking):
    return R.Recognizer._sure(R.Recognizer.__new__(R.Recognizer), ranking)


@pytest.mark.parametrize("seed", [1, 4, 7])
@pytest.mark.parametrize("height", [380, 260])
def test_a_clear_photo_is_sure_of_the_right_card(pm, seed, height):
    rng = np.random.default_rng(seed * 100 + height)
    img = webcam(CARDS[seed], rng, height=height, glare=1)
    if seed == 4:
        img = cv2.rotate(img, cv2.ROTATE_180)                 # put down upside down
    best = ranked(pm, img)
    assert best[0].name == f"card {seed}" and sure(best), [(m.name, m.points) for m in best[:3]]


def test_a_twisted_fit_doesnt_count(pm):
    """Points that only line up on a turned or shrunken copy of the card are a coincidence: both
    pictures are straightened whole cards, so the same card's points land in the same places."""
    card = CARDS[2]
    ref = pm.features(card)
    assert pm.inliers(pm.features(card), ref) > 100
    turn = cv2.getRotationMatrix2D((card.shape[1] / 2, card.shape[0] / 2), 30, 0.6)
    twisted = cv2.warpAffine(card, turn, (card.shape[1], card.shape[0]), borderValue=(40, 40, 40))
    assert pm.inliers(pm.features(twisted), ref) == 0
    # a little off (the corners found a few pixels out, a sleeve's edge) still counts
    off = cv2.warpPerspective(card, cv2.getPerspectiveTransform(
        np.float32([[0, 0], [488, 0], [488, 680], [0, 680]]),
        np.float32([[12, 8], [478, 14], [484, 666], [6, 672]])), (488, 680))
    assert pm.inliers(pm.features(off), ref) > 50


@pytest.mark.parametrize("seed", [1, 3, 5, 6, 8])
def test_lamp_glare_isnt_a_foil(pm, seed):
    rng = np.random.default_rng(seed)
    for glare in (0, 2, 3):
        score = pm.foil_score(webcam(CARDS[seed], rng, glare=glare), CARDS[seed])
        assert score is not None and score < R.FOIL_SCORE, (glare, score)


@pytest.mark.parametrize("seed", [2, 4, 7])
def test_a_foils_sheen_is_noticed(pm, seed):
    rng = np.random.default_rng(seed)
    score = pm.foil_score(webcam(CARDS[seed], rng, glare=1, foil=0.4), CARDS[seed])
    assert score is not None and score >= R.FOIL_SCORE


class PictureOnly:
    """Just enough of the Scryfall client for the foil decision: the printing's picture is on disk."""
    def __init__(self, path):
        self.path = path

    def image_path_for_url(self, url):
        return self.path

    def image_path(self, card):
        return self.path


@pytest.mark.parametrize("sheen", [0.0, 0.4])
def test_the_ai_saying_foil_is_checked_against_the_picture(tmp_path, sheen):
    """Coloured or uneven light can fool the AI too: when it says foil and the picture shows no
    sheen, Foil stays off (with a note); a picture with a sheen keeps it on."""
    from mtg_scanner.identify import CardReading
    path = tmp_path / "card.png"
    cv2.imwrite(str(path), CARDS[4])
    rec = R.Recognizer(PictureOnly(path), None)
    card = {"id": "x", "name": "Card 4", "finishes": ["nonfoil", "foil"]}
    reading = CardReading(name="Card 4", foil=True, confidence="high")
    photo = webcam(CARDS[4], np.random.default_rng(4), glare=1, foil=sheen)
    result = rec._foil(photo, R.Result(card, reading, "picture + AI", 80), R.Match(80, "x:0", "x", "Card 4", "u"))
    assert result.reading.foil is bool(sheen)
    assert ("no foil sheen" in result.reading.notes) is (not sheen)
    # with no picture to compare (the AI alone), its word stands
    reading = CardReading(name="Card 4", foil=True)
    assert rec._foil(photo, R.Result(card, reading, "AI", 0), None).reading.foil is True
