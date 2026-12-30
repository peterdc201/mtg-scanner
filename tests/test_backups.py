"""Backups to a folder you choose (a USB stick, OneDrive, Google Drive): a copy a day there too,
"Back up now", the newest good one put back from there, and a folder that isn't there is said."""
from datetime import date

import pytest

from mtg_scanner import backups as B
from mtg_scanner.collection import Collection

CARD = {"id": "11111111-2222-3333-4444-555555555555", "name": "Sol Ring", "set": "c21", "collector_number": "263",
        "lang": "en", "prices": {"usd": "1"}}


@pytest.fixture
def col(tmp_path):
    (tmp_path / "data").mkdir()
    c = Collection(tmp_path / "data" / "collection.db")
    c.add(CARD, quantity=3)
    yield c
    c.db.close()


def test_a_copy_a_day_in_the_chosen_folder(col, tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    dest = B.to_folder(col.db, usb, col.lock)
    assert dest == usb / B.ELSEWHERE / f"collection-{date.today().isoformat()}.db" and B.is_good(dest)
    assert B.to_folder(col.db, usb, col.lock) is None                  # once a day
    col.add(CARD)
    assert B.to_folder(col.db, usb, col.lock, again=True) == dest       # Back up now: again
    for i in range(1, 20):                                              # older copies tidied away
        (usb / B.ELSEWHERE / f"collection-2020-01-{i:02d}.db").write_bytes(dest.read_bytes())
    B.to_folder(col.db, usb, col.lock, again=True)
    assert len(list((usb / B.ELSEWHERE).glob("collection-*.db"))) == B.KEEP_ELSEWHERE


def test_a_folder_that_isnt_there(col, tmp_path):
    with pytest.raises(OSError):
        B.to_folder(col.db, tmp_path / "unplugged", col.lock)


def test_put_back_from_the_chosen_folder(col, tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    B.to_folder(col.db, usb, col.lock)
    data = tmp_path / "data"
    assert B.newest_good(data) is None                                  # none on this PC
    good = B.newest_good(data, usb)
    assert good is not None and good.parent == usb / B.ELSEWHERE
    assert B.newest_good(data, tmp_path / "unplugged") is None          # (a folder that's gone: no error)
