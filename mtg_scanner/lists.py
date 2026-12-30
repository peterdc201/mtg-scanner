"""Lists of cards you want, or just want to remember: the wishlist and any others you make.
They're kept apart from the collection: nothing in them counts as owned."""
from __future__ import annotations

import sqlite3

from .collection import Collection, _now, card_fields, locked, undoable

WISHLIST = "Wishlist"


class Lists:
    def __init__(self, collection: Collection):
        self.c = collection
        self.db, self.lock, self.undo = collection.db, collection.lock, collection.undo

    # --------------------------------------------------------------- lists
    @locked
    def all(self) -> list[sqlite3.Row]:
        """Every list with its number of cards; there's always at least one, the wishlist."""
        sql = ("SELECT l.id, l.name, COALESCE(SUM(c.quantity), 0) AS cards FROM lists l "
               "LEFT JOIN list_cards c ON c.list_id = l.id GROUP BY l.id ORDER BY l.id")
        rows = self.db.execute(sql).fetchall()
        if not rows:
            self.db.execute("INSERT INTO lists (name, created_at) VALUES (?, ?)", (WISHLIST, _now()))
            self.db.commit()
            rows = self.db.execute(sql).fetchall()
        return rows

    def find(self, name: str) -> int | None:
        return next((r["id"] for r in self.all() if r["name"].lower() == name.strip().lower()), None)

    @undoable(lambda self, name: f"the new list {name.strip()}")
    def create(self, name: str) -> int:
        """Makes a list; one with this name already is used."""
        old = self.find(name)
        if old is not None:
            return old
        return self.db.execute("INSERT INTO lists (name, created_at) VALUES (?, ?)", (name.strip(), _now())).lastrowid

    @undoable("renaming the list")
    def rename(self, list_id: int, name: str) -> bool:
        """False: another list has that name."""
        if self.find(name) not in (None, list_id):
            return False
        self.db.execute("UPDATE lists SET name=? WHERE id=?", (name.strip(), list_id))
        return True

    @undoable("deleting the list")
    def delete(self, list_id: int) -> None:
        self.db.execute("DELETE FROM list_cards WHERE list_id=?", (list_id,))
        self.db.execute("DELETE FROM lists WHERE id=?", (list_id,))

    # --------------------------------------------------------------- cards
    @undoable(lambda self, list_id, cards: "adding cards to the list" if len(cards) != 1 else
              f"adding {cards[0][0].get('name', 'a card')} to the list")
    def add(self, list_id: int, cards: list[tuple[dict, int, bool]]) -> int:
        """Add [(Scryfall card, quantity, foil)]. Returns how many cards that were."""
        for card, quantity, foil in cards:
            lang = card.get("lang") or "en"
            row = self.db.execute("SELECT id FROM list_cards WHERE list_id=? AND scryfall_id=? AND foil=? AND lang=?",
                                  (list_id, card["id"], int(foil), lang)).fetchone()
            if row:
                self.db.execute("UPDATE list_cards SET quantity = quantity + ? WHERE id=?", (quantity, row["id"]))
                continue
            f = card_fields(card)
            f.update(list_id=list_id, quantity=quantity, foil=int(foil), lang=lang, added_at=_now())
            self.db.execute(f"INSERT INTO list_cards ({', '.join(f)}) "  # nosec B608 - our own column names
                            f"VALUES ({', '.join('?' * len(f))})", tuple(f.values()))
        return sum(q for _, q, _ in cards)

    @locked
    def cards(self, list_id: int) -> list[sqlite3.Row]:
        """The list's cards, with how many you own (any printing)."""
        return self.db.execute(
            """SELECT l.*, (SELECT COALESCE(SUM(c.quantity), 0) FROM cards c
                             WHERE c.name = l.name COLLATE NOCASE) AS owned
               FROM list_cards l WHERE l.list_id = ? ORDER BY l.name COLLATE NOCASE, l.id""", (list_id,)).fetchall()

    @locked
    def get(self, row_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM list_cards WHERE id=?", (row_id,)).fetchone()

    @undoable("changing the list")
    def change_quantity(self, row_ids: list[int], delta: int) -> None:
        for i in row_ids:
            self.db.execute("UPDATE list_cards SET quantity = quantity + ? WHERE id=?", (delta, i))
            self.db.execute("DELETE FROM list_cards WHERE id=? AND quantity <= 0", (i,))

    @undoable("changing the list")
    def toggle_foil(self, row_ids: list[int]) -> None:
        for i in row_ids:
            r = self.get(i)
            if r is None:
                continue
            twin = self.db.execute("SELECT id FROM list_cards WHERE list_id=? AND scryfall_id=? AND lang=? AND foil=?",
                                   (r["list_id"], r["scryfall_id"], r["lang"], 1 - r["foil"])).fetchone()
            if twin:
                self.db.execute("UPDATE list_cards SET quantity = quantity + ? WHERE id=?", (r["quantity"], twin["id"]))
                self.db.execute("DELETE FROM list_cards WHERE id=?", (i,))
            else:
                self.db.execute("UPDATE list_cards SET foil=? WHERE id=?", (1 - r["foil"], i))

    @undoable("removing cards from the list")
    def remove(self, row_ids: list[int]) -> None:
        for i in row_ids:
            self.db.execute("DELETE FROM list_cards WHERE id=?", (i,))

    @undoable("moving cards to the collection")
    def got(self, items: list[tuple[int, dict]], condition: str, binder_id: int) -> int:
        """You have them now: [(row, its card)] go from the list into the collection."""
        n = 0
        for row_id, card in items:
            r = self.get(row_id)
            if r is not None:
                self.c.add(card, bool(r["foil"]), r["quantity"], condition, binder_id)
                self.db.execute("DELETE FROM list_cards WHERE id=?", (row_id,))
                n += r["quantity"]
        return n

    def text(self, list_id: int) -> str:
        """The list as shops and other apps read it."""
        return "\n".join(f"{r['quantity']} {r['name'].split(' // ')[0]}" for r in self.cards(list_id))
