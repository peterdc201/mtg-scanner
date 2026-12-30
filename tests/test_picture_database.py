"""The picture database (downloaded from Scryfall) is the main way cards are recognised: the photo's
fingerprint picks likely cards, and they're checked against their pictures kept on this PC, so a
clear card is recognised without downloads, even offline. Made-up cards only."""
import threading

import cv2
import numpy as np
import pytest
from conftest import fake_card
from test_matching import webcam

from mtg_scanner import recognize as R
from mtg_scanner.visual import SMALL_H, SMALL_W, IndexBuilder, VisualIndex, fingerprint, stored_picture

N = 30
CARDS = {s: fake_card(s) for s in range(1, N + 1)}


def small(card):
    return cv2.resize(card, (SMALL_W, SMALL_H), interpolation=cv2.INTER_AREA)


def url(s):
    return f"https://cards.scryfall.io/small/front/a/b/id{s}.jpg"


def row(s, with_picture=True):
    a, c, col = fingerprint(small(CARDS[s]))
    r = (f"id{s}:0", f"id{s}", f"Card {s}", "tst", str(s), url(s), a, c, col)
    return r + ((stored_picture(small(CARDS[s])),) if with_picture else ())


class Offline:
    """Scryfall when there's no internet: card details are known, but no picture can be downloaded."""
    session = None

    def __init__(self):
        self.downloads = 0

    def by_id(self, sid):
        return {"id": sid, "name": f"Card {sid[2:]}", "set": "tst", "collector_number": sid[2:],
                "finishes": ["nonfoil"]}

    def image_path_for_url(self, url):
        self.downloads += 1
        return None

    def cached_image(self, url):
        return False


class Response:
    def __init__(self, status, content=b"", data=None):
        self.status_code, self.content, self._data = status, content, data

    def json(self):
        return self._data


class SmallPictures:
    """A pretend cards.scryfall.io that serves the made-up cards' small pictures."""
    def __init__(self):
        self.asked = []

    def get(self, u, timeout=None):
        self.asked.append(u)
        s = int(u.rsplit("id", 1)[1].split(".")[0])
        return Response(200, cv2.imencode(".jpg", small(CARDS[s]))[1].tobytes())


@pytest.fixture
def index(tmp_path):
    idx = VisualIndex(tmp_path / "visual_index.db")
    idx.add_many([row(s) for s in CARDS])
    return idx


def photo(s, seed=0, height=300):
    return webcam(CARDS[s], np.random.default_rng(seed + s), height=height, glare=1)


def test_the_index_keeps_each_cards_picture(tmp_path):
    idx = VisualIndex(tmp_path / "v.db")
    idx.add_many([row(1), row(2)])
    assert idx.picture_count() == 2 and not idx.needs_pictures()
    pic = idx.picture("id1:0")
    assert pic.shape[:2] == (SMALL_H, SMALL_W) and np.allclose(pic[..., 0], pic[..., 1])   # greyscale
    assert idx.picture("nope:0") is None
    # an index from an older version: fingerprints only
    old = VisualIndex(tmp_path / "old.db")
    old.add_many([row(s, with_picture=False) for s in (1, 2, 3)])
    assert old.needs_pictures() and old.has_pictures(["id1:0"]) == set()


@pytest.mark.parametrize("s", [3, 11, 24])
def test_recognised_from_the_pictures_on_this_pc_offline(index, s):
    scry = Offline()
    result = R.Recognizer(scry, index).identify(photo(s))
    assert result.card["name"] == f"Card {s}" and result.reading.confidence == "high"
    assert "Matched by picture" in result.reading.notes


def test_upside_down_and_small_still_recognised(index):
    img = cv2.rotate(photo(7, seed=5, height=240), cv2.ROTATE_180)
    result = R.Recognizer(Offline(), index).identify(img)
    assert result.card["name"] == "Card 7" and result.reading.confidence == "high"


def test_an_older_index_fetches_the_small_pictures_it_needs_and_keeps_them(tmp_path):
    idx = VisualIndex(tmp_path / "old.db")
    idx.add_many([row(s, with_picture=False) for s in CARDS])
    scry = Offline()
    scry.session = SmallPictures()
    result = R.Recognizer(scry, idx).identify(photo(5))
    assert result.card["name"] == "Card 5" and result.reading.confidence == "high"
    assert scry.session.asked and idx.picture("id5:0") is not None
    # next time they're on this PC already
    asked = len(scry.session.asked)
    R.Recognizer(scry, idx).identify(photo(5, seed=9))
    assert len(scry.session.asked) == asked


def test_a_card_further_down_the_fingerprint_list_is_still_found(index, monkeypatch):
    """Glare or a dark corner can push a card's fingerprint down the list: if nothing near the top
    matches, the app looks further down before giving up."""
    real = index.search

    def pushed_down(img, k=12):
        found = real(img, k=N)
        right = [c for c in found if c.key == "id9:0"]
        others = [c for c in found if c.key != "id9:0"]
        return (others * 3)[:R.SHORTLIST + 5] + right            # the right card at place 46
    monkeypatch.setattr(index, "search", pushed_down)
    result = R.Recognizer(Offline(), index).identify(photo(9))
    assert result.card["name"] == "Card 9" and result.reading.confidence == "high"


def test_building_the_index_keeps_the_pictures(tmp_path):
    cards = [{"id": f"id{s}", "name": f"Card {s}", "set": "tst", "collector_number": str(s),
              "image_uris": {"small": url(s)}} for s in (1, 2, 3)]

    class Scryfall:
        session = SmallPictures()

        def _get(self, u, params=None, patient=False):
            return Response(200, data={"data": cards, "total_cards": 3, "has_more": False})

    idx = VisualIndex(tmp_path / "v.db")
    idx.add_many([row(1, with_picture=False)])            # from an older version: no picture yet
    IndexBuilder(idx, Scryfall()).run(lambda done, total: None, threading.Event())
    assert idx.count() == 3 and idx.picture_count() == 3 and not idx.needs_pictures()
    assert idx.meta("complete")


@pytest.mark.parametrize("finishes, foil", [(["nonfoil", "foil"], False), (["foil"], True), (["etched"], True),
                                            (["nonfoil"], False), ([], False)])
def test_foil_is_yours_to_say_except_for_foil_only_cards(index, monkeypatch, finishes, foil):
    real = Offline.by_id
    monkeypatch.setattr(Offline, "by_id", lambda self, sid: dict(real(self, sid), finishes=finishes))
    reading = R.Recognizer(Offline(), index).identify(photo(3)).reading
    assert reading.foil is foil and reading.confidence == "high"


def test_a_photo_that_isnt_clear_is_a_guess_or_nothing(index, monkeypatch):
    """Without a sure match there's nobody else to ask: the best card is a guess to check, and a
    picture that looks like no card says so."""
    monkeypatch.setattr(R.Recognizer, "_sure", lambda self, ranked: False)
    monkeypatch.setattr(R.Recognizer, "_rank", lambda self, photo, pool: [])
    result = R.Recognizer(Offline(), index).identify(photo(3))
    assert result.card["name"] == "Card 3" and result.reading.confidence == "low"
    assert "Best guess" in result.reading.notes
    with pytest.raises(R.NotRecognised, match="no card picture|blurry"):
        R.Recognizer(Offline(), index).identify(np.random.default_rng(1).integers(0, 255, (880, 630, 3), np.uint8))


def test_a_clear_card_is_found_without_checking_every_candidate(index):
    """Closest first, a few at a time: once one stands out clearly the rest aren't checked, and
    the card's details are looked up once (while the pictures are compared), then remembered."""
    class Counting(Offline):
        looked_up = 0

        def by_id(self, sid):
            Counting.looked_up += 1
            return super().by_id(sid)
    rec = R.Recognizer(Counting(), index)
    checked = []
    rank = rec._rank_local
    rec._rank_local = lambda p, cands, ways=(0, 1): (checked.append(len(cands)), rank(p, cands, ways))[1]
    for seed in (1, 2):
        checked.clear()
        result = rec.identify(photo(12, seed=seed, height=450))
        assert result.card["name"] == "Card 12" and result.reading.confidence == "high"
        assert result.points >= R.STOP_POINTS
        assert sum(checked) < N, f"checked {sum(checked)} of {N} candidates"
    assert Counting.looked_up <= 2        # (the closest guess, looked up early, may be another printing)


def test_a_damaged_index_is_put_aside(tmp_path):
    path = tmp_path / "visual_index.db"
    path.write_bytes(b"this is not a database" * 500)
    index = VisualIndex(path)
    assert index.count() == 0                                  # starts empty: it can be built again
    assert (tmp_path / "visual_index-damaged.db").exists()
