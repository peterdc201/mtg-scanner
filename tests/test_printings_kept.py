"""Printing lists are kept on the PC: asked of Scryfall once, used again (also offline), asked
again after a few days, and a damaged file just starts afresh."""
import pytest
import requests

from mtg_scanner import scryfall as S

URL = "https://api.scryfall.com/cards/search?order=released&q=oracleid%3Aabc&unique=prints"
CARD = {"id": "1", "name": "Sol Ring", "prints_search_uri": URL}


class Resp:
    status_code = 200

    def json(self):
        return {"data": [{"id": "1", "set": "c21"}, {"id": "2", "set": "lea"}]}


@pytest.fixture
def sf(tmp_path, monkeypatch):
    s = S.Scryfall(tmp_path)
    s.asked = 0

    def get(url, params=None, patient=False):
        s.asked += 1
        if s.offline:
            raise requests.ConnectionError("no internet")
        return Resp()
    s.offline = False
    monkeypatch.setattr(s, "_get", get)
    return s


def test_asked_once_then_kept(sf, tmp_path, monkeypatch):
    assert [p["set"] for p in sf.prints_of(CARD)] == ["c21", "lea"]
    assert sf.prints_of(CARD)[1]["set"] == "lea" and sf.asked == 1
    again = S.Scryfall(tmp_path)                                  # the next time the app starts
    assert again.printings.get(URL)[1][0]["set"] == "c21"


def test_old_lists_are_asked_again_and_used_offline(sf, monkeypatch):
    sf.prints_of(CARD)
    monkeypatch.setattr(S, "PRINTS_MAX_AGE", -1)                 # (as if days had gone by)
    sf.prints_of(CARD)
    assert sf.asked == 2
    sf.offline = True
    assert len(sf.prints_of(CARD)) == 2                            # offline: the kept list
    with pytest.raises(requests.ConnectionError):
        sf.prints_of({**CARD, "prints_search_uri": URL + "x"})     # never asked before: nothing kept


def test_a_damaged_file_starts_afresh(tmp_path):
    (tmp_path / "printings.db").write_bytes(b"not a database" * 100)
    s = S.Scryfall(tmp_path)
    assert s.printings.get(URL) is None
    s.printings.put(URL, [CARD])
    assert s.printings.get(URL)[1] == [CARD]


def test_only_scryfall_is_asked(sf):
    assert sf.prints_of({"id": "1", "prints_search_uri": "https://example.com/x"})[0]["id"] == "1"
    assert sf.asked == 0
