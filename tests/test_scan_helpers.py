"""Scanning extras in the app's window: the card shown before its set is known, batch settings,
sorting piles, trade mode, and the Collection's and Decks' new windows."""
import threading

import pytest
import test_app
from conftest import pump
from test_app import CARD

from mtg_scanner import collection_windows as CW
from mtg_scanner import deck_rules as R
from mtg_scanner import deck_windows as DW
from mtg_scanner import gui as G
from mtg_scanner import piles, recognize, scan_helpers
from mtg_scanner.recognize import CardReading, Match, Recognizer
from mtg_scanner.trade import MINE, THEIRS
from mtg_scanner.visual import Candidate

app = test_app.app


@pytest.fixture(autouse=True)
def answers(app, monkeypatch):
    said = []
    for box in (scan_helpers.messagebox, CW.messagebox):
        monkeypatch.setattr(box, "showinfo", lambda title, text, **k: said.append(text))
        monkeypatch.setattr(box, "askyesno", lambda title, text, **k: said.append(text) or True)
    return said


def card(n, name="Card", **kw):
    return dict(CARD, id=f"{n:08d}-1111-2222-3333-444444444444", name=f"{name} {n}", collector_number=str(n), **kw)


def read(app, c, kind="card", confidence="high"):
    app.results.put((kind, (c, CardReading(c["name"], confidence=confidence), None) if kind == "card" else c,
                     app._scan_id))
    pump(app.root, 0.2)


def photo():
    return test_app.np.zeros((880, 630, 3), "uint8")


# ------------------------------------------------------------- shown at once
def test_the_card_shows_before_its_set_is_known(app, monkeypatch):
    go = threading.Event()

    def identify(img, early=None):
        early(card(1))
        go.wait(20)
        return recognize.Result(card(2), CardReading("Card 2", confidence="high"), 90)
    monkeypatch.setattr(app.recognizer, "identify", identify)
    app._start_scan(photo())
    assert pump(app.root, 5, until=lambda: app._early is not None)
    assert app.card_view.name.cget("text") == "Card 1" and app.card_view.set.cget("text") == ""
    assert app.busy and app.current_card is None             # (nothing to add with the wrong set yet)
    app.add_current()                                        # Enter already: added once the set is known
    assert app.collection.totals()[1] == 0
    go.set()
    assert pump(app.root, 5, until=lambda: app.collection.totals()[1] == 1)
    assert app.collection.list()[0]["collector_number"] == "2" and app._early is None


def test_enter_doesnt_add_an_uncertain_set_unseen(app):
    read(app, card(1), "early")
    app.add_current()
    read(app, card(2), confidence="medium")
    assert app.collection.totals()[1] == 0 and "isn't certain" in app.status_text.cget("text")
    app.add_current()                                        # Enter again, having seen it
    assert app.collection.totals()[1] == 1


def test_a_set_that_never_comes(app, monkeypatch):
    monkeypatch.setattr(app.recognizer, "identify", lambda img, early=None: (early(card(1)), threading.Event().wait(9)))
    app._start_scan(photo())
    assert pump(app.root, 5, until=lambda: app._early is not None)
    app._scan_started -= G.SCAN_TIMEOUT + 1
    assert pump(app.root, 5, until=lambda: app.current_card is not None)
    assert app.current_card["name"] == "Card 1" and app.current_reading.confidence == "medium" and not app.busy


def test_an_early_card_that_turns_out_wrong(app):
    read(app, card(1), "early")
    app.results.put(("error", ("Couldn't recognise this card", None), app._scan_id))
    pump(app.root, 0.2)
    assert app._early is None and app.card_view.card is None and app.current_card is None


# ------------------------------------------------------------- batch
def test_batch_foil_stays_on(app, answers, monkeypatch):
    monkeypatch.setattr(app.scryfall, "sets", lambda: {"tst": {"code": "tst", "name": "Test Set"}})
    app.set_batch(True, "TST")
    assert app.foil.get() and app.recognizer.only_set == "tst" and "foil, TST" in app.batch_btn.cget("text")
    for n in (1, 2):
        read(app, card(n))
        app.add_current()
    assert app.foil.get() and all(r["foil"] for r in app.collection.list())
    app.set_batch(True, "nope")                              # no such set: said, nothing changes
    assert "no set" in answers[-1] and app.recognizer.only_set == "tst"
    app.set_batch(False)
    assert not app.foil.get() and app.recognizer.only_set == "" and app.batch_btn.cget("text") == "Batch: off"


def test_batch_set_picks_its_printing(monkeypatch):
    def printing(code):
        return Candidate(f"{code}:0", code, "Bolt", code, "1", "https://x/small/a.jpg", 0.0)
    r = Recognizer(None, object())
    monkeypatch.setattr(r, "_printings_with_art", lambda best: [printing("aaa"), printing("bbb"), printing("ccc")])
    monkeypatch.setattr(r, "_rank_local", lambda photo, prints: ([Match(50, p.key, p.scryfall_id, "Bolt", "")
                                                                  for p in prints], 0))
    best = Match(80, "aaa:0", "aaa", "Bolt", "")
    r.only_set = "bbb"
    pick, close = r._printing(None, None, best)
    assert pick.scryfall_id == "bbb" and pick.points == 80 and close == []       # and nothing left in doubt
    monkeypatch.setattr(r, "_card", lambda i: {"name": "Bolt", "set": i, "finishes": ["nonfoil"]})
    monkeypatch.setattr(r, "_text_differs", lambda *a: False)
    assert r._by_picture(photo(), None, best).reading.confidence == "high"
    monkeypatch.setattr(r, "_printings_with_art", lambda best: [printing("aaa")])
    result = r._by_picture(photo(), None, best)              # not a card of that set: said
    assert result.reading.confidence == "medium" and "BBB" in result.reading.notes


# ------------------------------------------------------------- sorting
def test_piles_are_shown(app):
    app.set_sorting(piles.PRICE, 2.0)
    cheap, dear = card(1, prices={"usd": "0.50", "usd_foil": "9.00"}), card(2, prices={"usd": "5.00"})
    read(app, dear, "early")
    assert app.pile == ""                                    # (the price depends on the set)
    read(app, dear)
    assert app.pile == "$2.00 or more" and app.pile_label.winfo_manager() == "place"
    read(app, cheap)
    assert app.pile == "Under $2.00"
    app.foil.set(True)
    read(app, cheap)
    assert app.pile == "$2.00 or more"                       # its foil price
    app.set_sorting(piles.LETTER)
    read(app, card(3, "Zebra"), "early")
    assert app.pile == "Z"
    assert app._load_settings()["sort_rule"] == piles.LETTER and app._load_settings()["sort_limit"] == 2.0
    app.set_sorting(piles.OFF)
    assert app.pile == "" and app.pile_label.winfo_manager() == ""


# ------------------------------------------------------------- trade
def test_trade_mode(app, answers):
    app.collection.add(card(1))
    app.scan_mode.set(G.KEEP_SCANNING)
    app._mode_changed(G.KEEP_SCANNING)
    read(app, card(7))
    app.scan_mode.set(G.TRADE)
    app._mode_changed(G.TRADE)
    assert len(app.scan_list) == 0 and app.trade_bar.winfo_manager()
    read(app, card(1, prices={"usd": "1.00"}))
    app.trade_side.set(THEIRS)
    app._trade_side_changed()
    assert app.current_entry is None
    read(app, card(2, prices={"usd": "4.00"}))
    assert app.trade_values[MINE].cget("text") == "$1.00" and app.trade_values[THEIRS].cget("text") == "$4.00"
    assert app.trade_diff.cget("text") == "You get $3.00 more."
    app.add_all()
    assert "1 of your cards leaves" in answers[-1]
    assert [r["name"] for r in app.collection.list()] == ["Card 2"] and not len(app.trade)
    app._undo_last()
    assert [r["name"] for r in app.collection.list()] == ["Card 1"]
    app.scan_mode.set(G.KEEP_SCANNING)                       # the scan list was left alone
    app._mode_changed(G.KEEP_SCANNING)
    assert [e.name for e in app.scan_list.entries] == ["Card 7"] and not app.trade_bar.winfo_manager()


# ------------------------------------------------------------- windows
def test_alert_button_and_window(app, monkeypatch):
    prices = {"usd": "1.00"}
    monkeypatch.setattr(app.scryfall, "collection", lambda ids, patient=False: ([card(1, prices=prices)], []))
    answers = [{"direction": "above", "amount": "2,50"}, {"direction": "above", "amount": "cheap"}, None]
    monkeypatch.setattr(CW.T, "form_dialog", lambda *a, **k: answers.pop(0))
    assert CW.new_alert(app, card(1, prices=prices), False) is True
    assert CW.new_alert(app, card(1), False) is False and CW.new_alert(app, card(1), False) is False
    app._check_alerts()
    pump(app.root, 0.5)
    assert not app.alert_btn.winfo_manager()
    prices["usd"] = "3.00"
    app._check_alerts()
    assert pump(app.root, 5, until=lambda: app.alert_btn.winfo_manager() == "pack")
    assert "Card 1 is now $3.00" in app.status_text.cget("text")
    w = CW.AlertsWindow(app)
    assert not app.alert_btn.winfo_manager()                 # looked at
    iid, = w.table.tree.get_children()
    w.table.select(iid)
    w._remove()
    assert app.collection.alerts() == []
    w.win.destroy()


def test_sets_window(app, monkeypatch):
    app.collection.add(card(1))
    code = CARD["set"]
    monkeypatch.setattr(app.scryfall, "sets", lambda: {code: {"code": code, "name": "Test Set", "printed_size": 3,
                                                              "card_count": 3}})
    monkeypatch.setattr(app.scryfall, "set_cards", lambda c: [card(n, prices={"usd": "2.00"}) for n in (1, 2, 3)])
    w = CW.SetsWindow(app)
    assert pump(app.root, 5, until=lambda: w.sets)
    w.table.select(code)
    assert pump(app.root, 5, until=lambda: w.missing)
    assert "2 missing, about $4.00" in w.head.cget("text")
    w._copy()
    assert app.root.clipboard_get().splitlines()[0].startswith("1 Card 2")
    w.win.destroy()


def test_deck_windows(app, monkeypatch):
    page = app.pages["Decks"]
    assert page.open_window(DW.DeckCheck) is None            # no deck yet
    page.deck_id = app.decks.create("Test", "Commander")
    app.decks.add_card(page.deck_id, card(1, type_line="Legendary Creature"), 1, "commander")
    app.decks.add_card(page.deck_id, card(2), 30, "main")
    fact = {"legalities": {"commander": "legal"}, "game_changer": True, "identity": "", "text": "", "keywords": [],
            "type": "Legendary Creature", "land_denial": False, "extra_turn": False, "at": 0}
    monkeypatch.setattr(R, "facts_for", lambda col, sf, names: {n.lower(): fact for n in names})
    monkeypatch.setattr(R, "spellbook_combos", lambda lines: (_ for _ in ()).throw(R.CheckFailed("Busy.")))
    w = page.open_window(DW.DeckCheck)
    assert pump(app.root, 5, until=lambda: hasattr(w, "bracket")) and w.bracket.number == 3
    w._combos()
    assert pump(app.root, 5, until=lambda: w.note.cget("text") == "Busy.")
    assert w.combo_btn.cget("state") == "normal"             # to try again
    monkeypatch.setattr(R, "spellbook_combos", lambda lines: (
        [R.Combo("1", ["Card 1", "Card 2"], ["Win"])], [R.Reason("Two-card combo.", 4, ["Card 1 + Card 2"])]))
    w._combos()
    assert pump(app.root, 5, until=lambda: w.bracket.combos) and w.bracket.number == 4
    w.win.destroy()
    w = page.open_window(DW.curve_window)
    pump(app.root, 0.3)
    assert sum(w.chart.counts) == 31
    w.destroy()
    w = page.open_window(DW.TestHand)
    w._do(w.game.mulligan)()
    w._bottom(0)
    assert len(w.labels) == 6
    w._do(w.game.draw)()
    assert len(w.labels) == 7 and w.head.cget("text").startswith("Turn 1")
    w.win.destroy()
    pump(app.root, 0.3)


def test_two_part_names_are_imported(app):
    from mtg_scanner.decks import import_decklist

    class Sf:
        def collection(self, idents):
            assert idents == [{"name": "Fire"}, {"name": "Wear"}]
            return [card(1) | {"name": "Fire // Ice", "card_faces": [{"name": "Fire"}, {"name": "Ice"}]},
                    card(2) | {"name": "Wear // Tear", "card_faces": [{"name": "Wear"}, {"name": "Tear"}]}], []
    d = app.decks.create("D", "Modern")
    assert import_decklist(app.decks, Sf(), d, "1 Fire // Ice\n1 Wear/Tear") == (2, [])
