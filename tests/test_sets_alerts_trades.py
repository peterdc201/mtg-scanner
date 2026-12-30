"""Set completion, price alerts, trades and sorting piles (without the window)."""
import pytest

from mtg_scanner import alerts as A
from mtg_scanner import piles as P
from mtg_scanner import set_progress as S
from mtg_scanner.collection import Collection
from mtg_scanner.prices import MARKETS, Prices
from mtg_scanner.scryfall import Scryfall
from mtg_scanner.trade import MINE, THEIRS, Trade

USD, EUR, TIX = (m.label for m in MARKETS)


def card(n, name="Card", usd="1.00", **kw):
    return {"id": f"{n:08d}-1111-2222-3333-444444444444", "name": f"{name} {n}", "set": "tst", "set_name": "Test",
            "collector_number": str(n), "prices": {"usd": usd, "usd_foil": None, "eur": "2.00"}, **kw}


@pytest.fixture
def col(tmp_path):
    c = Collection(tmp_path / "c.db")
    c.prices = Prices()
    return c


# ------------------------------------------------------------------ sets
SET = {"code": "tst", "name": "Test Set", "printed_size": 4, "card_count": 6, "released_at": "2020-01-01"}


class SetOnly:
    def set_cards(self, code):
        return [card(n) for n in range(1, 7)]


def test_set_progress(col):
    for n in (1, 2, 5):
        col.add(card(n))
    col.add(card(1), foil=True)                              # (the same card again: still one)
    s, = S.progress(col, {"tst": SET})
    assert (s.owned, s.total, s.extras, s.name, s.percent) == (2, 4, 1, "Test Set", 50)
    assert [c["collector_number"] for c in S.missing(col, SetOnly(), SET)] == ["3", "4"]
    assert [c["collector_number"] for c in S.missing(col, SetOnly(), SET, everything=True)] == ["3", "4", "6"]
    assert S.shopping_list([card(3)]) == "1 Card 3 (TST) 3"
    s, = S.progress(col, {})                                 # the set's size isn't known
    assert s.total == 0 and s.percent == 0 and s.owned == 3
    assert not S.in_main_set("3p", SET) and not S.in_main_set("", SET)
    assert S.in_main_set("3p", {"card_count": 9}) and S.main_size({"card_count": 9}) == 9


def test_all_pages_and_kept(tmp_path, monkeypatch):
    """A set of more than one page, kept on this PC, and used when Scryfall can't be reached."""
    import requests
    sf, asked = Scryfall(tmp_path), []

    class Page:
        status_code = 200

        def __init__(self, data, more):
            self.data = {"data": data, "has_more": more, "next_page": "https://api.scryfall.com/next"}

        def json(self):
            return self.data

    def get(url, params=None, patient=False):
        asked.append(url)
        if "down" in asked:
            raise requests.ConnectionError("offline")
        return Page([card(2)], False) if url.endswith("/next") else Page([card(1)], True)
    monkeypatch.setattr(sf, "_get", get)
    assert [c["collector_number"] for c in sf.set_cards("TST")] == ["1", "2"] and len(asked) == 2
    assert len(sf.set_cards("tst")) == 2 and len(asked) == 2
    monkeypatch.setattr(sf.printings, "get", lambda k: (0.0, [card(9)]))     # old, and Scryfall is down
    asked.append("down")
    assert sf.set_cards("tst")[0]["collector_number"] == "9"
    assert sf.set_cards("../x") == []


# ------------------------------------------------------------------ alerts
class Priced:
    def __init__(self, usd):
        self.usd = usd

    def collection(self, idents, patient=False):
        return [dict(card(1), prices={"usd": self.usd, "eur": "3.00"}) for _ in idents], []


def test_an_alert_goes_off_once(col):
    col.add_alert(card(1), False, A.ABOVE, 5, "USD", USD)
    assert A.check(col, Priced("4.99")) == []
    fired, = A.check(col, Priced("5.00"))
    assert fired.name == "Card 1" and fired.price == 5
    a, = col.alerts()
    assert a.hit and not a.seen
    assert A.check(col, Priced("6.00")) == [] and not col.alerts()[0].seen       # still up, still not looked at
    col.alerts_seen()
    assert A.check(col, Priced("7.00")) == [] and col.alerts()[0].seen
    assert A.check(col, Priced(None)) == [] and col.alerts()[0].hit              # no price today: as it was
    A.check(col, Priced("4.00"))
    assert not col.alerts()[0].hit
    assert len(A.check(col, Priced("5.50"))) == 1                                # back up: again
    col.delete_alert(a.id)
    assert col.alerts() == []


def test_alerts_keep_their_own_market_and_currency(col):
    col.prices.rates = {"EUR": 1.0, "GBP": 0.5}
    col.add_alert(card(1), False, A.BELOW, 1.6, "GBP", EUR)
    fired, = A.check(col, Priced("99"))                      # €3.00 = £1.50, whatever is shown now
    assert fired.price == 1.5
    p = Prices()
    foil = {"prices": {"usd": "1", "usd_foil": "4"}}
    assert p.price_in(foil, True, USD, "USD") == 4 and p.price_in(foil, False, USD, "USD") == 1
    assert p.price_in(foil, False, USD, "GBP") is None and p.price_in(foil, False, "gone", "USD") is None


# ------------------------------------------------------------------ trades
def test_a_trade(col, tmp_path):
    t = Trade(tmp_path)
    col.add(card(1), quantity=3, condition="LP") if "quantity" in Collection.add.__code__.co_varnames else \
        [col.add(card(1), condition="LP") for _ in range(3)]
    t.sides[MINE].add(card(1), quantity=2)
    t.sides[MINE].add(card(2))
    t.sides[THEIRS].add(card(3, usd="7.50"), foil=True)
    t.sides[THEIRS].add(card(4, usd=None))
    price = lambda e: float(e.card["prices"]["usd"]) if e.card["prices"]["usd"] else None
    assert t.value(MINE, price) == (3, 0) and t.value(THEIRS, price) == (7.5, 1)
    assert len(Trade(tmp_path)) == 4                         # (it survives closing the app)
    assert t.finish(col, 1) == ["1× Card 2"]                 # not in the collection: said
    rows = {r["name"]: (r["quantity"], r["foil"]) for r in col.list()}
    assert rows == {"Card 1": (1, 0), "Card 3": (1, 1), "Card 4": (1, 0)}
    assert len(t) == 0 and len(Trade(tmp_path)) == 0
    assert col.undo_last() == "the trade"                    # the whole trade is one step
    assert {r["name"]: r["quantity"] for r in col.list()} == {"Card 1": 3}


def test_take_out_prefers_the_condition(col):
    for cond in ("NM", "LP"):
        for _ in range(2):
            col.add(card(1), condition=cond)
    assert col.take_out(card(1)["id"], False, "LP", 3) == 0
    assert [(r["condition"], r["quantity"]) for r in col.list()] == [("NM", 1)]
    assert col.take_out(card(1)["id"], True, "NM", 1) == 1   # a foil: there is none


# ------------------------------------------------------------------ piles
@pytest.mark.parametrize("rule, c, pile", [
    (P.OFF, {}, ""), (P.COLOUR, {"colors": ["U"]}, "Blue"), (P.COLOUR, {"colors": ["U", "R"]}, "Multicolour"),
    (P.COLOUR, {"colors": []}, "Colourless"), (P.COLOUR, {"colors": [], "type_line": "Basic Land — Island"}, "Land"),
    (P.COLOUR, {"card_faces": [{"colors": ["G"], "type_line": "Creature"}, {"colors": ["R"]}]}, "Green"),
    (P.KIND, {"type_line": "Artifact Creature — Golem"}, "Creature"), (P.KIND, {"type_line": "Conspiracy"}, "Other"),
    (P.KIND, {"type_line": "Instant // Land"}, "Instant"), (P.RARITY, {"rarity": "mythic"}, "Mythic"),
    (P.SET, {"set": "m11"}, "M11"), (P.LETTER, {"name": "+2 Mace"}, "2"), (P.LETTER, {"name": "Éomer"}, "É")])
def test_piles(rule, c, pile):
    assert P.pile_for(c, rule) == pile


def test_price_piles():
    pile = lambda p: P.pile_for({}, P.PRICE, p, 2.0, lambda v: f"${v:.2f}")
    assert (pile(2.0), pile(1.99), pile(None)) == ("$2.00 or more", "Under $2.00", "No price")
