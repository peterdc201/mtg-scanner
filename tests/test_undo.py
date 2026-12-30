"""Undo: the last 20 changes to the collection, one at a time, and nothing else (prices that
were updated since stay updated)."""
from mtg_scanner.collection import MAIN_BINDER, Collection
from mtg_scanner.undo import STEPS


def card(n, name, usd="1.00"):
    return {"id": f"{n:08d}-1111-2222-3333-444444444444", "name": name, "set": "m11", "set_name": "Magic 2011",
            "collector_number": str(n), "lang": "en", "rarity": "common", "type_line": "Instant",
            "prices": {"usd": usd}}


def state(col):
    return sorted((r["name"], r["binder"], r["quantity"], r["condition"]) for r in col.list())


def test_undo_each_kind_of_change(tmp_path):
    col = Collection(tmp_path / "c.db")
    bolt, sol = card(1, "Lightning Bolt"), card(2, "Sol Ring")
    history = [state(col)]
    steps = [
        lambda: col.add(bolt, quantity=2),
        lambda: col.add(bolt),                                    # one more of the same row
        lambda: col.add_many([(sol, False, 1, "NM", MAIN_BINDER), (bolt, True, 1, "LP", MAIN_BINDER)]),
        lambda: col.add_binder("Trade"),
        lambda: col.move(col.list()[0]["id"], [b["id"] for b in col.binders() if b["name"] == "Trade"][0], 1),
        lambda: col.set_condition(col.list()[-1]["id"], "HP"),
        lambda: col.set_quantity(col.list()[0]["id"], 7),
        lambda: col.delete(col.list()[-1]["id"]),
        lambda: col.delete_binder([b["id"] for b in col.binders() if b["name"] == "Trade"][0]),
    ]
    for do in steps:
        do()
        history.append((state(col), [b["name"] for b in col.binders()]))
    assert col.undo.count() == len(steps)
    assert col.can_undo() == "deleting the binder"
    for i in range(len(steps), 0, -1):
        assert col.undo_last() is not None
        want = history[i - 1]
        got = state(col) if i == 1 else (state(col), [b["name"] for b in col.binders()])
        assert got == want, f"undoing step {i}"
    assert col.undo_last() is None and col.can_undo() is None
    col.db.close()


def test_prices_updated_since_are_kept(tmp_path):
    col = Collection(tmp_path / "c.db")
    row = col.add(card(1, "Lightning Bolt"))
    col.change_quantity(row, 2)
    col.db.execute("UPDATE cards SET price_usd=9.99 WHERE id=?", (row,))     # (as a price update does)
    col.db.commit()
    assert col.undo.count() == 2                                            # (not a step)
    assert col.undo_last() == "adding Lightning Bolt"
    r = col.get(row)
    assert r["quantity"] == 1 and r["price_usd"] == 9.99
    col.db.close()


def test_only_the_last_steps_are_kept(tmp_path):
    col = Collection(tmp_path / "c.db")
    row = col.add(card(1, "Lightning Bolt"))
    for _ in range(STEPS + 5):
        col.change_quantity(row, 1)
    assert col.undo.count() == STEPS
    while col.undo_last():
        pass
    assert col.get(row)["quantity"] == 1 + 5                               # the oldest ones can't be undone
    col.db.close()


def test_one_step_for_many_changes_and_none_for_nothing(tmp_path):
    col = Collection(tmp_path / "c.db")
    rows = [col.add(card(i, f"Card {i}")) for i in range(1, 5)]
    trade = col.add_binder("Trade")
    n = col.undo.count()
    with col.step("moving 4 cards"):
        for r in rows:
            col.move(r, trade)
    assert col.undo.count() == n + 1 and col.can_undo() == "moving 4 cards"
    col.move(rows[0], trade)                     # (already there: nothing changes, no step)
    assert col.undo.count() == n + 1
    col.undo_last()
    assert {r["binder"] for r in col.list()} == {"Main"}
    col.db.close()


def test_the_notes_are_not_kept_in_the_file(tmp_path):
    col = Collection(tmp_path / "c.db")
    col.add(card(1, "Lightning Bolt"))
    col.db.close()
    col = Collection(tmp_path / "c.db")          # opened again: a fresh start, the file as it was
    assert col.can_undo() is None and len(col.list()) == 1
    names = {r[0] for r in col.db.execute("SELECT name FROM main.sqlite_master")}
    assert not any(n.startswith("undo") for n in names)
    col.db.close()
