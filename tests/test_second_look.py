"""Bugs found by reading the code again: each of these went wrong before."""
import json
import sqlite3
import threading
import time

import numpy as np
import pytest
import test_app
from conftest import pump
from test_app import CARD

from mtg_scanner import backups, csv_export, csv_import, history, scryfall, tab_collection
from mtg_scanner import gui as G
from mtg_scanner.collection import Collection
from mtg_scanner.recognize import CardReading
from mtg_scanner.tab_decks import _file_name

app = test_app.app


def card(n, name, **kw):
    return dict(CARD, id=f"{n:08d}-1111-2222-3333-444444444444", name=name, collector_number=str(n), **kw)


READ = CardReading(name="x", confidence="high", notes="picture")


# ------------------------------------------------------ the card just scanned stays on screen
def test_a_scan_isnt_replaced_by_the_picked_history_entry(app):
    app._note_scan(card(1, "Old"), READ)
    app.view.set(G.HISTORY_VIEW)
    app._show_view()
    app.history_table.select(app.history.entries[-1].id)
    pump(app.root, 0.3)
    assert app.current_card["name"] == "Old"                # (picking one still shows it)
    app._note_scan(card(2, "New"), READ)
    app.show_card(card(2, "New"), READ)
    pump(app.root, 0.4)
    assert app.current_card["name"] == "New"
    app.history_table.select(app.history.entries[0].id)     # and it can still be picked after that
    pump(app.root, 0.3)
    assert app.current_card["name"] == "Old"


def test_a_scan_isnt_replaced_by_the_picked_list_entry(app):
    e = app.scan_list.add(card(3, "Listed"))
    app.refresh_list()
    app.list_table.select(e.id)
    pump(app.root, 0.3)
    assert app.current_entry == e.id
    app.show_card(card(2, "New"), READ)
    app.data_changed(retag=False)                           # (tagging or prices finished)
    pump(app.root, 0.4)
    assert app.current_card["name"] == "New" and app.current_entry is None
    app._list_bump(1)                                       # the picked entry is still the one changed
    assert app.scan_list.get(e.id).quantity == 2


def test_a_late_printing_doesnt_change_the_next_card(app):
    first, second = app.scan_list.add(card(1, "First")), app.scan_list.add(card(2, "Second"))
    app.refresh_list()
    app.list_table.select(first.id)
    pump(app.root, 0.3)
    asked = (app.current_card, app.current_entry)
    app.list_table.select(second.id)
    pump(app.root, 0.3)
    app._use_printing(card(9, "First"), *asked)
    assert [e.card["collector_number"] for e in app.scan_list.entries] == ["9", "2"]
    app.show_card(card(5, "Third"))
    app._use_printing(card(8, "Other"), card(7, "Other"), None)
    assert app.current_card["name"] == "Third"


def test_set_buttons_arent_doubled(app, monkeypatch):
    c = card(1, "Bolt", prints_search_uri="https://api.scryfall.com/x")
    monkeypatch.setattr(app.scryfall, "prints_of", lambda _: [c, card(2, "Bolt", set="2xm")])
    app._show_sets(c)
    app._show_sets(c)
    pump(app.root, 0.6)
    assert [w.cget("text") for w in app.sets_row.winfo_children()] == ["Set", "M10", "2XM"]


def test_you_have_counts_the_card_just_added(app):
    app.show_card(card(1, "Bolt"))
    app.add_current()
    assert app.have_label.cget("text").startswith("You have 1")


def test_other_tabs_are_refreshed_when_opened(app):
    app.collection.add(card(1, "Bolt"))
    app.data_changed(retag=False)
    table = app.pages["Collection"].table.tree
    app.show_tab("Collection")
    assert len(table.get_children()) == 1
    app.collection.add(card(2, "Sol Ring"))
    app.data_changed(retag=False)                           # (it's showing: straight away)
    assert len(table.get_children()) == 2


# ------------------------------------------------------------------------- undo, saving
def test_add_all_is_one_step_to_undo(app):
    for i in range(3):
        app.scan_list.add(card(i, f"Card {i}"))
    app.add_all()
    assert app.collection.totals()[1] == 3 and not len(app.scan_list)
    app.collection.undo_last()
    assert app.collection.totals()[1] == 0


def test_a_change_that_fails_halfway_isnt_kept(tmp_path):
    col = Collection(tmp_path / "c.db")
    a, b = col.add(card(1, "A")), col.add(card(2, "B"))
    with pytest.raises(RuntimeError):
        with col.step("removing 2 cards"):
            col.delete(a)
            raise RuntimeError("power cut")
    assert {r["name"] for r in col.list()} == {"A", "B"} and col.undo.count() == 2
    col.set_quantity(b, 5)                                  # and later changes are noted as usual
    assert col.undo_last() == "the quantity of B" and col.get(b)["quantity"] == 1
    other = sqlite3.connect(tmp_path / "c.db")              # (each step is saved to the file)
    assert other.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 2
    other.close()
    col.db.close()


# ------------------------------------------------------------------------ files on the PC
def test_history_is_tidied_over_many_short_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "KEEP", 5)
    photo = np.full((88, 63, 3), 120, np.uint8)
    for _ in range(6):
        h = history.ScanHistory(tmp_path / "h")
        for i in range(3):
            assert h.add(photo, {"name": f"c{i}"})
    h = history.ScanHistory(tmp_path / "h")
    assert len(h.entries) == 5
    assert len((tmp_path / "h" / "history.jsonl").read_text().splitlines()) == 5
    assert len(list((tmp_path / "h").glob("*.jpg"))) == 5 and all(h.photo_path(s) for s in h.entries)


def test_printings_in_use_elsewhere_arent_deleted(tmp_path, monkeypatch):
    path = tmp_path / "printings.db"
    kept = scryfall.PrintingsKept(path)
    kept.put("u", [{"id": "1"}])
    real = scryfall.PrintingsKept._open

    def locked(p):
        if str(p) != ":memory:":
            raise sqlite3.OperationalError("database is locked")
        return real(p)
    monkeypatch.setattr(scryfall.PrintingsKept, "_open", staticmethod(locked))
    second = scryfall.PrintingsKept(path)
    second.put("v", [{"id": "2"}])
    assert second.get("v")[1] == [{"id": "2"}] and kept.get("u")[1] == [{"id": "1"}]
    kept.db.close()


def test_backup_to_a_slow_folder_doesnt_hold_the_collection(tmp_path, monkeypatch):
    col = Collection(tmp_path / "c.db")
    col.add(card(1, "A"))
    usb = tmp_path / "usb"
    usb.mkdir()
    free = []
    real = backups.shutil.copyfile

    def slow(src, dst):
        def grab():
            got = col.lock.acquire(timeout=1)
            free.append(got)
            if got:
                col.lock.release()
        t = threading.Thread(target=grab)
        t.start()
        t.join()
        return real(src, dst)
    monkeypatch.setattr(backups.shutil, "copyfile", slow)
    dest = backups.to_folder(col.db, usb, col.lock)
    assert free == [True] and backups.is_good(dest)
    assert not list(dest.parent.glob("*.part"))
    col.db.close()


def test_back_up_now_always_answers(app, monkeypatch):
    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(backups, "_copy", broken)
    said = []
    app.back_up_now(lambda ok, msg: said.append((ok, msg)))
    assert pump(app.root, 5, until=lambda: said)
    assert said[0][0] is False and "None" not in said[0][1] and "disk I/O error" in said[0][1]


def test_the_webcams_own_values_survive_a_restart():
    manual = {"My cam": {"exposure": -5.0, "_original": {"exposure": -6.0, "exposure_auto": True, "bad": [1]}}}
    got = G.clean_settings(json.loads(json.dumps({"camera_manual": manual})))
    assert got["camera_manual"] == {"My cam": {"exposure": -5.0,
                                               "_original": {"exposure": -6.0, "exposure_auto": True}}}


# ------------------------------------------------------------------------------ CSV files
def test_a_card_name_starting_with_a_plus(tmp_path):
    col = Collection(tmp_path / "c.db")
    col.add(card(1, "+2 Mace"))
    for fmt in csv_export.FORMATS:
        path = tmp_path / "out.csv"
        col.export_csv(path, fmt=fmt.name)
        text = path.read_text(encoding="utf-8")
        assert "+2 Mace" in text and "'+2 Mace" not in text, fmt.name
    (tmp_path / "old.csv").write_text("Name,Quantity\n'+2 Mace,1\nUrza's Saga,2\n", encoding="utf-8")
    assert [r.name for r in csv_import.read_csv(tmp_path / "old.csv").rows] == ["+2 Mace", "Urza's Saga"]
    col.db.close()


def test_cancel_stops_the_import(app, monkeypatch):
    app.show_tab("Collection")
    looked_up = threading.Event()

    def resolve(parsed, *a):
        looked_up.wait(10)
        return [(parsed.rows[0], card(1, "Bolt"))], []
    monkeypatch.setattr(csv_import, "resolve", resolve)
    row = csv_import.Row(qty=1, name="Bolt")
    win = tab_collection.ImportWindow(app.pages["Collection"], csv_import.ParsedFile("CSV", [row]), "x.csv")
    pump(app.root, 0.3)
    win.start()
    win.close_btn.invoke()
    looked_up.set()
    pump(app.root, 0.6)
    assert app.collection.totals()[1] == 0


def test_price_update_while_the_window_is_busy(app, monkeypatch):
    app.collection.add(card(1, "Bolt"))
    monkeypatch.setattr(app.scryfall, "collection", lambda ids, patient=False: (
        [card(1, "Bolt", prices={"usd": "9.00"})], []))
    app.pages["Collection"].update_prices(quiet=True)
    time.sleep(1.8)                                          # (the window doesn't answer for a while)
    assert pump(app.root, 5, until=lambda: "Updated 1 prices" in app.status_text.cget("text"))


def test_deck_names_as_file_names():
    assert _file_name("Esper / Control: v2?") == "Esper - Control- v2-"
    assert _file_name("...") == "deck"
