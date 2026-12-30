"""Price changes over the last week: worked out from the price history, shown in the collection,
sorted by, and flagged past a threshold."""
from datetime import date, timedelta

from conftest import pump
import test_app

from mtg_scanner import tab_collection as TC
from mtg_scanner.collection import Collection

app = test_app.app


def card(n, name, usd, foil_usd=None):
    return {"id": f"{n:08d}-1111-2222-3333-444444444444", "name": name, "set": "m11", "set_name": "Magic 2011",
            "collector_number": str(n), "lang": "en", "type_line": "Instant",
            "prices": {"usd": usd, "usd_foil": foil_usd}}


def history(col, n, days_ago, usd, foil=None):
    col.db.execute("INSERT OR REPLACE INTO price_history (scryfall_id, day, price_usd, price_usd_foil) VALUES (?,?,?,?)",
                   (card(n, "", "0")["id"], (date.today() - timedelta(days=days_ago)).isoformat(), usd, foil))
    col.db.commit()


def fill(col):
    col.add(card(1, "Riser", "15.00"))
    col.add(card(2, "Faller", "4.00"))
    col.add(card(3, "New in the history", "1.00"))
    col.add(card(4, "Foil riser", "1.00", "3.00"), foil=True)
    history(col, 1, 9, 10.0), history(col, 1, 8, 12.0), history(col, 1, 0, 15.0)   # 12 -> 15: +25%
    history(col, 2, 7, 8.0), history(col, 2, 0, 4.0)                                # -50%
    history(col, 3, 3, 1.0), history(col, 3, 0, 2.0)                                # not a week of history yet
    history(col, 4, 10, 1.0, 1.5), history(col, 4, 0, 1.0, 3.0)                     # foil price: +100%


def test_changes(tmp_path):
    col = Collection(tmp_path / "c.db")
    fill(col)
    ch = {k[0][:8]: round(v[2]) for k, v in col.price_changes(7).items()}
    assert ch == {"00000001": 25, "00000002": -50, "00000004": 100}
    col.db.close()


def test_shown_sorted_and_flagged(app):
    fill(app.collection)
    tab = app.pages["Collection"]
    app.show_tab("Collection")
    app.settings["price_flag"] = 30
    tab.sort.set(TC.RISING)
    tab.refresh()
    tree = tab.table.tree
    rows = [tree.item(i) for i in tree.get_children()]
    names = [r["values"][1] for r in rows]
    assert names[:3] == ["Foil riser", "Riser", "Faller"] and names[-1] == "New in the history"
    assert [r["values"][-1] for r in rows] == ["+100%", "+25%", "−50%", ""]
    tags = {r["values"][1]: r["tags"] for r in rows}
    assert "ok" in tags["Foil riser"] and "bad" in tags["Faller"]          # past 30%
    assert "ok" not in tags["Riser"]                                        # +25%: not past it
    tab.sort.set(TC.FALLING)
    tab.refresh()
    assert tree.item(tree.get_children()[0])["values"][1] == "Faller"
    assert "2 cards moved more than 30% this week (1 up, 1 down)" in tab.moves_note()
    pump(app.root, 0.1)
