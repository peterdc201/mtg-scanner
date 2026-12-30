"""The Lists and Search tabs, the land helper, the playtest and the trades menu in the app's window."""
import pytest
import requests
import test_app
from conftest import pump
from test_scan_helpers import card

from mtg_scanner import card_search as S
from mtg_scanner import collection_windows as CW
from mtg_scanner import deck_rules as R
from mtg_scanner import gui as G
from mtg_scanner import land_window, playtest_window, scan_helpers, tab_lists
from mtg_scanner import playtest as P
from mtg_scanner import theme as T
from mtg_scanner.trade import MINE

app = test_app.app


@pytest.fixture(autouse=True)
def asked(app, monkeypatch):
    """Pretend answers: every question is said yes to; forms get what's in asked.forms."""
    class Asked(list):
        forms: list = []
    said = Asked()
    said.forms = []
    for box in (scan_helpers.messagebox, tab_lists.messagebox, land_window.messagebox, CW.messagebox):
        monkeypatch.setattr(box, "showinfo", lambda title, text, **k: said.append(text))
        monkeypatch.setattr(box, "showerror", lambda title, text, **k: said.append(text))
        monkeypatch.setattr(box, "askyesno", lambda title, text, **k: said.append(text) or True)
    monkeypatch.setattr(T, "form_dialog", lambda *a, **k: said.forms.pop(0))
    return said


def results(app, monkeypatch, pages):
    calls = []

    def page(query, unique, order, direction, n):
        calls.append((query, unique, order, direction, n))
        out = pages[n - 1]
        if isinstance(out, Exception):
            raise out
        return out, sum(len(p) for p in pages if isinstance(p, list)), n < len(pages)
    monkeypatch.setattr(app.scryfall, "search_page", page)
    return calls


def test_search_and_add(app, monkeypatch, asked):
    calls = results(app, monkeypatch, [[card(1), card(2)], [card(2), card(3)]])
    app.collection.add(card(1))
    app.data_changed()
    app.show_tab("Search")
    tab = app.pages["Search"]
    tab.start()
    assert "at least one box" in tab.note.cget("text") and not calls
    tab.price[0].insert(0, "cheap")
    tab.start()
    assert "Price has to be a number" in tab.note.cget("text") and not calls
    tab.clear()
    tab.search.insert(0, "card")
    tab._colour("G")
    tab._colour("C")
    assert tab.colours == {"C"}                               # colourless is a choice of its own
    tab.sort.set("Cheapest first")
    tab.start()
    assert pump(app.root, 5, until=lambda: tab.page == 1)
    assert calls == [('name:"card" c=c game:paper', "cards", "usd", "asc", 1)]
    assert tab.more_btn.winfo_manager() and tab.table.tree.set(card(1)["id"], "own") in (1, "1")
    tab._next_page()
    assert pump(app.root, 5, until=lambda: tab.page == 2)
    assert len(tab.found) == 3 and not tab.more_btn.winfo_manager()

    wish = app.lists.all()[0]["id"]
    tab.table.tree.selection_set([card(1)["id"], card(3)["id"]])
    tab.add()                                                 # the wishlist comes first in the menu
    assert [r["name"] for r in app.lists.cards(wish)] == ["Card 1", "Card 3"]
    deck = app.decks.create("My deck")
    app.data_changed()
    tab.place.set("Deck: My deck")
    tab.add()
    assert len(app.decks.lines(deck)) == 2 and tab.place.get() == "Deck: My deck"
    asked.forms = [{"name": "Gifts"}]
    tab._place_picked("+ New list…")
    assert tab.place.get() == "List: Gifts"
    tab.place.set("Binder: Main")
    tab.add()
    assert app.collection.totals()[1] == 3 and tab.table.tree.set(card(3)["id"], "own") in (1, "1")


def test_search_troubles(app, monkeypatch):
    app.show_tab("Search")
    tab = app.pages["Search"]
    tab.search.insert(0, "x")
    for trouble, words in ((requests.ConnectionError(), "Couldn't reach"), (ValueError("?"), "fewer words"),
                           ([], "Nothing found")):
        results(app, monkeypatch, [trouble])
        tab.start()
        assert pump(app.root, 5, until=lambda: words in tab.note.cget("text"))
    no = tab._search_no
    tab._got(no - 1, 1, [card(9)], 1, False, {})              # an older search's answer, too late
    assert not tab.found
    tab.add()
    assert "Pick a card" in tab.note.cget("text")


def test_lists_tab(app, monkeypatch, asked):
    app.show_tab("Lists")
    tab = app.pages["Lists"]
    assert tab.head.cget("text") == "Wishlist" and tab.empty.winfo_manager()
    monkeypatch.setattr(app.scryfall, "named", lambda name, *a: card(1) if name == "card" else None)
    for text in ("nope", "card"):
        tab.name.delete(0, "end")
        tab.name.insert(0, text)
        tab.add_by_name()
        assert pump(app.root, 5, until=lambda: tab.add_btn.cget("state") == "normal")
    rows = app.lists.cards(tab.list_id)
    assert [r["name"] for r in rows] == ["Card 1"] and not tab.empty.winfo_manager()
    tab.table.select(rows[0]["id"])
    tab.bump(1)
    tab.toggle_foil()
    assert tab.tiles["cards"].value.cget("text") == "2"
    tab.copy()
    assert app.root.clipboard_get() == "2 Card 1"
    asked.forms = [{"binder": "Main", "cond": "LP"}]
    tab.got_it()
    assert app.lists.cards(tab.list_id) == [] and app.collection.totals()[1] == 2
    app._undo_last()
    assert len(app.lists.cards(tab.list_id)) == 1 and app.collection.totals()[1] == 0
    asked.forms = [{"name": "Gifts"}, {"name": "wishlist"}, {"name": "Presents"}]
    tab.new_list()
    assert tab.head.cget("text") == "Gifts"
    tab.rename_list()
    assert "already a list" in asked[-1]
    tab.rename_list()
    assert tab.head.cget("text") == "Presents"
    tab.delete_list()
    assert tab.head.cget("text") == "Wishlist"
    pump(app.root, 0.3)


def test_onto_a_list_from_elsewhere(app, asked):
    app.collection.add(card(1), foil=True)
    app.show_tab("Collection")
    asked.forms = [{"list": "Wishlist", "new": ""}, {"list": "Wishlist", "new": "Trade me"}, None]
    page = app.pages["Collection"]
    rows = [dict(r) for r in app.collection.list()]
    for _ in range(3):
        page._to_list([app.collection.get(rows[0]["id"])])
    assert [(r["name"], r["cards"]) for r in app.lists.all()] == [("Wishlist", 1), ("Trade me", 1)]


def fact(type_, mana="", identity=""):
    return {"legalities": {"commander": "legal"}, "identity": identity, "text": "", "type": type_, "mana": mana, "at": 0}


def test_land_helper_window(app, monkeypatch, asked):
    forest = card(1, type_line="Basic Land — Forest", mana_cost="")
    island = card(2, type_line="Basic Land — Island", mana_cost="")
    facts = {"card 1": fact("Basic Land — Forest", "G"), "card 2": fact("Basic Land — Island", "U"),
             "card 3": fact("Creature"), "card 4": fact("Creature"), "card 5": fact("Land", "GU", "GU")}
    monkeypatch.setattr(R, "facts_for", lambda c, s, names: {n.lower(): facts[n.lower()] for n in names})
    monkeypatch.setattr(app.scryfall, "named", lambda name, *a: island)
    app.collection.add(card(5, type_line="Land"))
    page = app.pages["Decks"]
    d = page.deck_id = app.decks.create("Simic", "Commander")
    app.decks.add_card(d, card(3, mana_cost="{G}", cmc=1.0, type_line="Creature"), 30)
    app.decks.add_card(d, card(4, mana_cost="{1}{U}", cmc=2.0, type_line="Creature"), 30)
    app.decks.add_card(d, forest, 38)
    w = page.open_window(land_window.LandHelper)
    assert pump(app.root, 5, until=lambda: w.base is not None)
    assert [c.code for c in w.base.short] == ["U"]
    better, w.base = dict(w.base.better), w.base
    first = w.base
    w._use_basics()
    assert pump(app.root, 5, until=lambda: w.base is not first)
    have = {l.name: l.quantity for l in app.decks.lines(d)}
    assert have["Card 1"] == better["G"] and have["Card 2"] == better["U"] and have["Card 1"] + have["Card 2"] == 38
    second = w.base
    w._add(land_window.L.Idea("Card 5", 1, "UG"))
    assert pump(app.root, 5, until=lambda: w.base is not second) and w.base.lands == 39
    monkeypatch.setattr(R, "facts_for", lambda *a: (_ for _ in ()).throw(R.CheckFailed("No internet.")))
    w._look_up()
    assert pump(app.root, 5, until=lambda: w.note.cget("text") == "No internet.")
    w.win.destroy()
    pump(app.root, 0.3)


def test_playtest_window(app):
    page = app.pages["Decks"]
    d = page.deck_id = app.decks.create("Play", "Commander")
    app.decks.add_card(d, card(1, type_line="Legendary Creature"), 1, "commander")
    app.decks.add_card(d, card(2, type_line="Basic Land — Forest"), 40)
    w = page.open_window(playtest_window.PlayTest)
    g = w.game
    w._do(g.mulligan)()
    assert "Click 1 card" in w.sub.cget("text") and w.turn_btn.cget("state") == "disabled"
    w._clicked(P.HAND, g.hand[0])
    w._do(g.next_turn)()
    assert w.head.cget("text") == "Turn 1" and len(w.tiles) == 1 + 7 and w.mull_btn.cget("state") == "disabled"
    w._clicked(P.HAND, g.hand[0])
    land = g.zones[P.TABLE][0]
    w._clicked(P.TABLE, land)
    assert "0 of 1 lands untapped" in w.sub.cget("text")
    w._clicked(P.COMMAND, g.zones[P.COMMAND][0])
    w._life(-1)()
    assert w.life.cget("text") == "39"
    w._undo()
    assert w.life.cget("text") == "40"
    w.look(g.hand[0])
    assert w.big.cget("text") == "Card 2"                     # (no pictures here: its name)
    pile = playtest_window.PileWindow(w, P.LIBRARY)
    n = len(g.library)
    pile.table.select(g.library[3].id)
    pile._move(P.HAND)
    assert len(g.library) == n - 1 and len(pile.table.tree.get_children()) == n - 1
    w.win.destroy()
    pump(app.root, 0.3)


def test_trades_menu(app, asked):
    app.scan_mode.set(G.TRADE)
    app._mode_changed(G.TRADE)
    app.scan_list.add(card(1))
    asked.forms = [{"name": "Sam"}, None, {"name": "Alex"}]
    app._trade_picked(scan_helpers.NEW_TRADE)
    assert app.trade_name.get() == "Sam" and app.scan_list.copies == 0
    app._trade_picked(scan_helpers.NEW_TRADE)                 # Cancel
    assert app.trade_name.get() == "Sam"
    app._trade_picked(scan_helpers.RENAME_TRADE)
    assert app.trade_name.get() == "Alex"
    app._trade_picked("Trade 1")
    assert app.scan_list.copies == 1 and app.trade.sides[MINE].copies == 1
    app._trade_picked(scan_helpers.DELETE_TRADE)
    assert "Delete “Trade 1”" in asked[-1] and app.trade_name.get() == "Alex" and app.trades.names == {2: "Alex"}


def test_every_tab_has_what_the_window_needs(app):
    for name in G.OTHER_TABS:
        app.show_tab(name)
        pump(app.root, 0.2)
        assert app.pages[name].preview is not None
    app._prices_changed()
    assert S.SORTS and app.pages["Search"].price_label.cget("text").startswith("Price")
