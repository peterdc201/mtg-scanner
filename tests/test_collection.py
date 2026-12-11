"""The collection database: binders, moving cards, price history, backups."""
from datetime import date, timedelta

import pytest

from mtg_scanner import backups
from mtg_scanner.collection import MAIN_BINDER, Collection


def card(i, name, usd="1.00", **kw):
    return {"id": f"00000000-0000-0000-0000-{i:012d}", "name": name, "set": "tst",
            "collector_number": str(i), "type_line": "Instant", "rarity": "common",
            "prices": {"usd": usd}, **kw}


@pytest.fixture
def col(tmp_path):
    c = Collection(tmp_path / "collection.db")
    yield c
    c.db.close()


def test_main_binder_exists(col):
    assert [(b["id"], b["name"]) for b in col.binders()] == [(MAIN_BINDER, "Main")]


def test_add_counts_copies(col):
    col.add(card(1, "Lightning Bolt"), quantity=3)
    col.add(card(1, "Lightning Bolt"), quantity=1)
    unique, total, value = col.totals()
    assert (unique, total) == (1, 4)
    assert value == pytest.approx(4.0)


def test_binders_move_rename_delete(col):
    trade = col.add_binder("Trade")
    row = col.add(card(1, "Sol Ring"), quantity=4)
    col.move(row, trade, quantity=1)
    by_binder = {r["binder"]: r["quantity"] for r in col.list()}
    assert by_binder == {"Main": 3, "Trade": 1}
    col.rename_binder(trade, "Trade box")
    assert "Trade box" in {b["name"] for b in col.binders()}
    col.delete_binder(trade)
    assert {r["binder"]: r["quantity"] for r in col.list()} == {"Main": 4}


def test_duplicate_binder_name_refused(col):
    col.add_binder("Trade")
    with pytest.raises(Exception):
        col.add_binder("Trade")


def test_add_many_is_all_or_nothing(col):
    col.add(card(1, "Opt"))
    with pytest.raises(Exception):
        col.add_many([(card(2, "Brainstorm"), False, 1, "NM", 1), ({"name": "broken"}, False, 1, "NM", 1)])
    assert col.totals()[1] == 1


def test_price_history(col):
    a = card(1, "A", usd="1.00")
    a["prices"]["usd_foil"] = "3.00"
    b = card(2, "B", usd="10.00")
    col.add(a, False, 2)
    col.add(a, True, 1)
    col.add(b, False, 1)
    day = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
    col.db.executemany("INSERT INTO price_history (scryfall_id, day, price_usd, price_usd_foil) VALUES (?,?,?,?)",
                       [(a["id"], day(10), 0.5, 2.0), (a["id"], day(5), 0.8, 2.5), (b["id"], day(5), 8.0, None)])
    col.db.commit()
    # day -10: 2 x 0.5 + 2.0 foil + B filled in with its first known price (8) = 11
    assert [round(v, 2) for _, v in col.value_history()] == [11.0, 12.1, 15.0]
    assert col.card_history(a["id"], True)[-1][1] == 3.0
    assert col.price_days() == 3
    assert col.value_history(since=day(6))[0][0] == day(5)

    class FakeScryfall:
        def collection(self, ids, patient=False):
            return [{**a, "prices": {"usd": "1.50"}}, b], []
    col.update_prices(FakeScryfall())
    assert col.card_history(a["id"], False)[-1][1] == 1.5
    col.forget_old_history(7)
    assert col.price_days() == 2


def test_daily_backup_keeps_a_week(col, tmp_path):
    col.add(card(1, "Sol Ring"), quantity=3)
    first = backups.daily(col.db, tmp_path, col.lock)
    assert first and backups.is_good(first)
    assert backups.daily(col.db, tmp_path, col.lock) is None          # once a day
    for i in range(10):
        (backups.folder(tmp_path) / f"collection-2020-01-{i + 10:02d}.db").write_bytes(first.read_bytes())
    first.unlink()
    backups.daily(col.db, tmp_path, col.lock)
    assert len(list(backups.folder(tmp_path).glob("collection-*.db"))) == backups.KEEP
    assert backups.newest_good(tmp_path).name == f"collection-{date.today().isoformat()}.db"


def test_damaged_collection_restored_from_backup(col, tmp_path):
    col.add(card(1, "Sol Ring"), quantity=3)
    backups.daily(col.db, tmp_path, col.lock)
    col.db.close()
    db = tmp_path / "collection.db"
    db.write_bytes(b"not a database" * 300)
    assert not backups.is_good(db)
    backups.restore(backups.newest_good(tmp_path), db)
    again = Collection(db)
    assert again.totals()[1] == 3
    assert len(list(tmp_path.glob("collection-damaged-*.db"))) == 1      # the damaged file is kept
    again.db.close()
