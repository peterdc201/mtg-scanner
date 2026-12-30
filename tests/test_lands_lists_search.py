"""The land helper's sums, lists, the search's wording, open trades and the playtest's rules."""
import random
from types import SimpleNamespace

import pytest

from mtg_scanner import card_search as S
from mtg_scanner import lands as L
from mtg_scanner import playtest as P
from mtg_scanner.collection import Collection
from mtg_scanner.decks import Decks
from mtg_scanner.lists import Lists
from mtg_scanner.prices import Prices
from mtg_scanner.trade import MAX_TRADES, MINE, Trades


@pytest.fixture
def col(tmp_path):
    return Collection(tmp_path / "c.db")


def card(n, name="Card", usd="1.50", **kw):
    return {"id": f"{n:08d}-1111-2222-3333-444444444444", "name": f"{name} {n}", "set": "tst", "set_name": "Test",
            "collector_number": str(n), "lang": "en", "prices": {"usd": usd, "usd_foil": "9.00"},
            "type_line": "Creature", **kw}


def line(name, n=1, board="main", type_line="Creature", cmc=2, cost="{1}{G}"):
    return SimpleNamespace(name=name, quantity=n, board=board,
                           row={"type_line": type_line, "cmc": cmc, "mana_cost": cost})


def basic(name, n):
    return line(name, n, type_line=f"Basic Land — {name}", cmc=0, cost="")


def fact(type_="Creature", mana="", text="", identity="", **kw):
    return {"type": type_, "mana": mana, "text": text, "identity": identity, "legalities": {}, **kw}


# ------------------------------------------------------------------- lands
@pytest.mark.parametrize("deck, lands, sources, pips, turn, extra", [(99, 38, 18, 2, 3, 0), (60, 24, 12, 1, 2, -1)])
def test_the_chance_is_what_dealing_cards_gives(deck, lands, sources, pips, turn, extra):
    rng, cards = random.Random(4), [2] * sources + [1] * (lands - sources) + [0] * (deck - lands)
    good = all_ = 0
    for _ in range(40_000):
        seen = rng.sample(cards, 7 + turn + extra)
        if sum(c > 0 for c in seen) >= turn:
            all_ += 1
            good += seen.count(2) >= pips
    assert L.chance(deck, lands, sources, pips, turn, extra) == pytest.approx(good / all_, abs=0.015)


def test_chances_at_the_edges():
    assert L.chance(99, 38, 0, 1, 1) == 0 and L.chance(99, 38, 38, 3, 3) == pytest.approx(1)
    assert L.chance(0, 0, 0, 1, 1) == 0 and L.chance(5, 0, 0, 1, 1) == 0 and L.chance(7, 7, 7, 1, 12) == 0
    assert L.chance_of_lands_by(60, 0, 1, 7) == 0 and L.chance_of_lands_by(60, 60, 4, 11) == 1


def test_what_costs_ask_for():
    both, blue = {"W", "U"}, {"U"}
    assert L.pips("{2}{U}{U}", blue) == {"U": 2} and L.pips("{W/U}", both) == {} and L.pips("{W/U}", blue) == {"U": 1}
    assert L.pips("{2/U}{U/P}{X}{C}", blue) == {} and L.pips("{U} // {W}{W}", both) == {"U": 1}


def test_what_lands_make():
    fetch = "{T}, Pay 1 life, Sacrifice this land: Search your library for a Plains or Island card, put it"
    any_ = "Search your library for a basic land card, put it onto the battlefield tapped"
    assert L.makes("Land", "", "CUW", set()) == {"U", "W"} and L.makes("Basic Land — Forest", "", "", set()) == {"G"}
    assert L.makes("Land", fetch, "", {"U", "G"}) == {"U"} and L.makes("Land", any_, "", {"U", "G"}) == {"U", "G"}
    assert L.makes("Land", "Draw a card.", "", {"U"}) == set()


def two_colours(forests, islands):
    return [line("Boss", board="commander", cost="{G}{U}"), line("Elf", 30, cost="{G}", cmc=1),
            line("Sprite", 28, cost="{1}{U}"), line("Rock", 3, type_line="Artifact", cost="{2}"),
            line("Side", 4, "side", cost="{R}"), basic("Forest", forests), basic("Island", islands)]


FACTS = {"boss": fact(identity="GU"), "elf": fact(), "sprite": fact(),
         "rock": fact("Artifact", "WUBRG", "{T}: Add one mana of any color.")}


def test_a_lopsided_mana_base():
    b = L.analyse(two_colours(36, 2), FACTS, commander=True)
    assert (b.deck, b.lands) == (99, 38) and b.unknown == []
    blue, green = b.colours
    assert (blue.code, blue.lands, blue.others, blue.have) == ("U", 2, 3, 3.5) and green.lands == 36
    assert [c.code for c in b.short] == ["U"] and blue.short == blue.need - 3 and not green.short
    assert blue.average(blue.need) >= L.GOAL > blue.average(blue.need - 1)
    assert blue.hardest()[0][1] < 0.5 and green.hardest() == []
    assert sum(b.better.values()) == 38 and 12 < b.better["U"] < 26
    after = L.analyse(two_colours(b.better["G"], b.better["U"]), FACTS, commander=True)
    assert after.better == after.basics                       # nothing more to gain
    assert sum(c.average() for c in after.colours) > sum(c.average() for c in b.colours)


def test_a_colour_with_few_cards_isnt_forgotten():
    lines = [line("Elf", 40, cost="{G}{G}"), line("One", 1, cost="{B}"), basic("Forest", 20), basic("Swamp", 4)]
    assert L.analyse(lines, {}, commander=False).better["B"] >= 1


def test_odd_decks():
    for lines in ([], [line("Elf")], [basic("Forest", 7)], [line("Boss", board="commander")],
                  [line("Golem", 3, cost="{3}"), basic("Forest", 4)]):
        b = L.analyse(lines, {}, commander=True)
        assert sum(b.better.values()) == sum(b.basics.values())
        assert all(0 <= c.average() <= 1 and c.short >= 0 for c in b.colours)


def test_lands_you_own():
    b = L.analyse(two_colours(36, 2), FACTS, commander=True)
    row = lambda name, free=1: {"name": name, "free": free}
    facts = {"dual": fact("Land — Forest Island", "GU", identity="GU"), "red": fact("Land", "RU", identity="RU"),
             "blue": fact("Land", "U", identity="U"), "green": fact("Land", "G", identity="G"),
             "used": fact("Land", "GU"), "banned": fact("Land", "GU", legalities={"commander": "banned"})}
    rows = [row("Dual"), row("Red"), row("Blue"), row("Green"), row("Used", 0), row("Banned"), row("Unknown")]
    ideas = L.owned_lands(rows, two_colours(36, 2), facts, b, {"G", "U"}, "Commander")
    assert [(i.name, i.colours) for i in ideas] == [("Dual", "UG"), ("Blue", "U")]


# ------------------------------------------------------------------- lists
def test_lists(col, tmp_path):
    lists = Lists(col)
    wish, = lists.all()
    assert wish["name"] == "Wishlist"
    i = wish["id"]
    assert lists.add(i, [(card(1), 2, False), (card(1), 1, False), (card(1), 1, True), (card(2), 1, False)]) == 5
    col.add(card(2))
    assert [(r["name"], r["quantity"], r["foil"], r["owned"]) for r in lists.cards(i)] == [
        ("Card 1", 3, 0, 0), ("Card 1", 1, 1, 0), ("Card 2", 1, 0, 1)]
    assert col.totals()[1] == 1                               # nothing on a list counts as owned
    assert lists.text(i).splitlines() == ["3 Card 1", "1 Card 1", "1 Card 2"]
    a, foil, b = (r["id"] for r in lists.cards(i))
    lists.toggle_foil([a])                                    # now the same as the other: one line
    assert [(r["quantity"], r["foil"]) for r in lists.cards(i)] == [(4, 1), (1, 0)]
    lists.change_quantity([b], -1)
    assert len(lists.cards(i)) == 1
    assert col.undo_last() == "changing the list" and len(lists.cards(i)) == 2
    assert [r["cards"] for r in Lists(Collection(tmp_path / "c.db")).all()] == [5]


def test_got_it_is_one_step(col):
    lists = Lists(col)
    i = lists.all()[0]["id"]
    lists.add(i, [(card(1), 2, True), (card(2), 1, False)])
    rows = lists.cards(i)
    assert lists.got([(r["id"], card(n)) for n, r in enumerate(rows, 1)], "LP", 1) == 3
    assert lists.cards(i) == [] and {(r["name"], r["quantity"], r["foil"], r["condition"]) for r in col.list()} == {
        ("Card 1", 2, 1, "LP"), ("Card 2", 1, 0, "LP")}
    assert col.undo_last() == "moving cards to the collection"
    assert len(lists.cards(i)) == 2 and col.totals()[1] == 0


def test_list_names(col):
    lists = Lists(col)
    first = lists.all()[0]["id"]
    other = lists.create(" Gifts ")
    assert lists.create("gifts") == other                     # that name is taken: the same list
    assert not lists.rename(other, "wishlist") and lists.rename(other, "GIFTS")
    lists.add(other, [(card(1), 1, False)])
    lists.delete(other)
    assert [r["id"] for r in lists.all()] == [first]
    assert col.undo_last() == "deleting the list" and len(lists.cards(other)) == 1
    lists.delete(other)
    lists.delete(first)
    assert [r["name"] for r in lists.all()] == ["Wishlist"]   # there's always one


def test_prices_on_lists_are_updated(col):
    lists = Lists(col)
    i = lists.all()[0]["id"]
    lists.add(i, [(card(1), 1, False)])
    asked = []

    class Sf:
        def collection(self, ids, patient=False):
            asked.extend(ids)
            return [card(1, usd="7.00")], []
    assert col.update_prices(Sf()) == 1 and asked == [{"id": card(1)["id"]}]
    assert lists.cards(i)[0]["price_usd"] == 7


# ------------------------------------------------------------------ search
def test_the_search_in_scryfalls_words():
    p = Prices()
    q = lambda **k: S.query(S.Filters(**k), p, SETS)
    assert q() == "" and q(name='  "" ') == ""
    assert q(name="jace mind") == 'name:"jace" name:"mind" game:paper'
    assert q(text='draw "a" card\\') == 'o:"draw  a  card" game:paper'
    assert q(type="elf", colours="GW") == 't:"elf" c<=wg game:paper'
    assert q(colours="C") == "c=c game:paper" and q(colours="UR", colour_mode=S.FITS) == "id<=ur game:paper"
    assert q(colours="U", colour_mode=S.EXACTLY) == "c=u game:paper"
    assert q(cost_from="2", cost_to="4", price_to="1,5") == "mv>=2 mv<=4 usd<=1.50 game:paper"
    assert q(rarity="Mythic", format="Modern", role="Ramp") == "r:mythic f:modern otag:ramp game:paper"
    assert q(set="dominaria") == "s:dom game:paper" and q(set="NEO") == "s:neo game:paper"
    assert q(set="nothing: like this") == "s:nothinglikethis game:paper"
    for bad in ("cheap", "-1", "1e9", "1 or 2"):
        with pytest.raises(S.NotANumber, match="Price"):
            q(price_from=bad)


SETS = {"dom": {"code": "dom", "name": "Dominaria", "released_at": "2018-04-27", "set_type": "expansion"},
        "dmu": {"code": "dmu", "name": "Dominaria United", "released_at": "2022-09-09", "set_type": "expansion"},
        "tdmu": {"code": "tdmu", "name": "Dominaria United Tokens", "released_at": "2023-09-09", "set_type": "token"},
        "neo": {"code": "neo", "name": "Kamigawa: Neon Dynasty", "released_at": "2022-02-18", "set_type": "expansion"}}


def test_sets_by_name():
    assert S.set_code("dominaria u", SETS) == "dmu" and S.set_code("Neon", SETS) == "neo" and S.set_code("", SETS) == ""


def test_search_prices_in_your_currency():
    p = Prices("Cardmarket (EUR)", "GBP")
    p.rates = {"EUR": 1.0, "GBP": 0.5}
    assert S.query(S.Filters(price_to="5"), p) == "eur<=10.00 game:paper"
    assert S.order("Cheapest first", p) == ("eur", "asc") and S.order("gone", p) == ("name", "asc")
    p.set_market("Cardhoarder (MTGO, tix)")
    assert S.query(S.Filters(price_to="5"), p) == "tix<=5.00 game:mtgo"


# ------------------------------------------------------------------ trades
def test_several_trades(tmp_path):
    t = Trades(tmp_path)
    t.current.sides[MINE].add(card(1))                        # (the trade from before there were more)
    assert t.name == "Trade 1" and t.new("Sam") and t.new("Sam")
    assert list(t.names.values()) == ["Trade 1", "Sam", "Sam (2)"] and t.name == "Sam (2)"
    t.current.sides[MINE].add(card(2), quantity=3)
    t = Trades(tmp_path)                                      # after closing the app
    assert t.name == "Sam (2)" and t.current.sides[MINE].copies == 3
    t.switch("Trade 1")
    assert t.current.sides[MINE].copies == 1
    t.rename("Alex")
    t.switch("not there")
    assert t.name == "Alex"
    t.close()
    assert list(t.names.values()) == ["Sam", "Sam (2)"] and not (tmp_path / "trade_yours.json").exists()
    t.close()
    t.close()
    assert list(t.names.values()) == ["Trade 1"] and len(t.current) == 0
    while len(t.names) < MAX_TRADES:
        t.new()
    assert not t.new("one too many")


@pytest.mark.parametrize("text", ["", "[]", "nonsense", '{"names": 3}', '{"names": {"x": "a", "-1": "b", "2": 5}}',
                                  '{"names": {"1": " "}, "current": "2"}'])
def test_damaged_trades_file(tmp_path, text):
    (tmp_path / "trades.json").write_text(text)
    t = Trades(tmp_path)
    assert t.name == "Trade 1" and len(t.current) == 0


# ---------------------------------------------------------------- playtest
def game(commander=True):
    return P.Game([line("Boss", board="commander"), line("Elf", 20), line("Bolt", 10, type_line="Instant"),
                   basic("Forest", 30), line("Side", 5, "side")], commander, random.Random(5))


def everything(g):
    return sum(len(z) for z in g.zones.values())


def test_a_practice_game():
    g = game()
    assert g.state.life == 40 and len(g.hand) == 7 and len(g.library) == 53 and len(g.zones[P.COMMAND]) == 1
    g.mulligan()
    g.mulligan()
    assert g.to_bottom == 2
    g.next_turn()
    assert g.turn == 0 and g.play(g.hand[0].id) is None       # first the cards to the bottom
    g.bottom(0)
    g.bottom(0)
    g.next_turn()
    assert g.turn == 1 and len(g.hand) == 6 and everything(g) == 61
    land = next(p for p in g.library if p.land)
    g.move(land.id, P.HAND)
    assert g.play(land.id) == P.TABLE and g.lands == (1, 1) and g.state.lands_played == 1
    g.tap(land.id)
    assert g.lands == (0, 1)
    bolt = next(p for p in g.library if p.name == "Bolt")
    assert g.play(bolt.id) == P.GRAVEYARD
    g.next_turn()
    assert g.lands == (1, 1) and g.state.lands_played == 0


def test_commander_tax_counters_and_tokens():
    g = game()
    boss = g.zones[P.COMMAND][0]
    assert g.tax(boss) == 0 and g.play(boss.id) == P.TABLE
    g.count(boss.id, 1)
    g.count(boss.id, -1)
    g.count(boss.id, -1)
    assert boss.counters == 0
    g.move(boss.id, P.COMMAND)
    assert g.tax(boss) == 2
    g.add_token("Goblin", 2)
    a, b = g.zones[P.TABLE]
    g.move(a.id, P.GRAVEYARD)                                 # a token that leaves is gone
    assert g.zones[P.TABLE] == [b] and g.zones[P.GRAVEYARD] == []
    top = g.hand[0]
    g.move(top.id, P.LIBRARY)
    assert g.library[0] is top
    g.move(top.id, P.LIBRARY, P.BOTTOM)
    assert g.library[-1] is top
    assert everything(g) == 62


def test_undo_in_a_game():
    g = game(commander=False)
    assert g.state.life == 20 and not g.undo()
    names = lambda: {z: [(p.id, p.tapped, p.counters) for p in cards] for z, cards in g.zones.items()}
    before = [names()]
    land = next(p for p in g.library if p.land).id
    for step in (g.next_turn, lambda: g.play(land), lambda: g.tap(land), lambda: g.change_life(-3),
                 lambda: g.count(land, 1), g.shuffle, g.draw):
        step()
        before.append(names())
    while len(before) > 1:
        assert names() == before.pop() and g.undo()
    assert names() == before[0] and g.state.life == 20 and g.turn == 0
    for _ in range(80):
        g.next_turn()                                         # the library runs out: no harm
    assert not g.library and len(g.hand) == 60


def test_the_deck_page_still_counts_only_owned_cards(col):
    lists, decks = Lists(col), Decks(col)
    lists.add(lists.all()[0]["id"], [(card(1), 1, False)])
    d = decks.create("D")
    decks.add_card(d, card(1))
    assert decks.lines(d)[0].status == "missing"
