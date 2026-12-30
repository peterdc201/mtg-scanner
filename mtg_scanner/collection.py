"""SQLite-backed card collection, organised into binders."""
from __future__ import annotations

import contextlib
import functools
import json
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .alerts import Alert
from .undo import UndoLog
from .prices import Prices
from .scryfall import back_image_url, card_text, image_url

SCHEMA = """
CREATE TABLE IF NOT EXISTS binders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    binder_id INTEGER NOT NULL DEFAULT 1 REFERENCES binders(id),
    scryfall_id TEXT NOT NULL,
    name TEXT NOT NULL,
    set_code TEXT,
    set_name TEXT,
    collector_number TEXT,
    rarity TEXT,
    lang TEXT,
    foil INTEGER NOT NULL DEFAULT 0,
    condition TEXT NOT NULL DEFAULT 'NM',
    quantity INTEGER NOT NULL DEFAULT 1,
    mana_cost TEXT,
    type_line TEXT,
    oracle_text TEXT,
    keywords TEXT,
    colors TEXT,
    cmc REAL,
    price_usd REAL,
    price_usd_foil REAL,
    price_eur REAL,
    price_eur_foil REAL,
    price_tix REAL,
    image_url TEXT,
    back_image_url TEXT,                   -- '' = no different back, NULL = not known yet
    scryfall_url TEXT,
    added_at TEXT,
    updated_at TEXT,
    UNIQUE (scryfall_id, foil, condition, lang, binder_id)
);
CREATE INDEX IF NOT EXISTS cards_name ON cards (name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS decks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT 'Commander',
    built INTEGER NOT NULL DEFAULT 1,      -- 1 = assembled: its cards are reserved from the collection
    notes TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS deck_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    board TEXT NOT NULL DEFAULT 'main',    -- commander / main / side
    quantity INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    scryfall_id TEXT,
    set_code TEXT,
    set_name TEXT,
    collector_number TEXT,
    rarity TEXT,
    mana_cost TEXT,
    type_line TEXT,
    oracle_text TEXT,
    keywords TEXT,
    colors TEXT,
    cmc REAL,
    price_usd REAL,
    price_eur REAL,
    price_tix REAL,
    image_url TEXT,
    back_image_url TEXT,
    scryfall_url TEXT,
    UNIQUE (deck_id, name, board)
);
CREATE INDEX IF NOT EXISTS deck_cards_name ON deck_cards (name COLLATE NOCASE);

-- Lists of cards you don't (have to) own: the wishlist and others.
CREATE TABLE IF NOT EXISTS lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS list_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id INTEGER NOT NULL REFERENCES lists(id),
    quantity INTEGER NOT NULL DEFAULT 1,
    foil INTEGER NOT NULL DEFAULT 0,
    scryfall_id TEXT NOT NULL,
    name TEXT NOT NULL,
    set_code TEXT,
    set_name TEXT,
    collector_number TEXT,
    rarity TEXT,
    lang TEXT,
    mana_cost TEXT,
    type_line TEXT,
    oracle_text TEXT,
    keywords TEXT,
    colors TEXT,
    cmc REAL,
    price_usd REAL,
    price_usd_foil REAL,
    price_eur REAL,
    price_eur_foil REAL,
    price_tix REAL,
    image_url TEXT,
    back_image_url TEXT,
    scryfall_url TEXT,
    added_at TEXT,
    UNIQUE (list_id, scryfall_id, foil, lang)
);

-- Scryfall oracle tags ("Ramp", "Removal" ...) by card name, filled in the background.
CREATE TABLE IF NOT EXISTS card_tags (
    name TEXT NOT NULL COLLATE NOCASE,
    tag TEXT NOT NULL,
    PRIMARY KEY (name, tag)
);
-- One row per card per day that we saw its prices (market currencies, like the cards table).
CREATE TABLE IF NOT EXISTS price_history (
    scryfall_id TEXT NOT NULL,
    day TEXT NOT NULL,                     -- YYYY-MM-DD
    price_usd REAL,
    price_usd_foil REAL,
    price_eur REAL,
    price_eur_foil REAL,
    price_tix REAL,
    PRIMARY KEY (scryfall_id, day)
);
-- What deck checks need to know about a card (legal formats, Game Changer ...), from Scryfall.
CREATE TABLE IF NOT EXISTS card_facts (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    at REAL NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scryfall_id TEXT NOT NULL,
    name TEXT NOT NULL,
    set_code TEXT,
    collector_number TEXT,
    foil INTEGER NOT NULL DEFAULT 0,
    direction TEXT NOT NULL,               -- above / below
    amount REAL NOT NULL,
    currency TEXT NOT NULL,
    market TEXT NOT NULL,
    last_price REAL,
    hit INTEGER NOT NULL DEFAULT 0,
    seen INTEGER NOT NULL DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS tagged_names (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    tagged_at TEXT
);
"""

CONDITIONS = ["NM", "LP", "MP", "HP", "DMG"]
MAIN_BINDER = 1

# Columns of the very first version of the app (used when upgrading an old collection).
_OLD_COLS = ("scryfall_id, name, set_code, set_name, collector_number, rarity, lang, foil, "
             "condition, mana_cost, type_line, oracle_text, colors, cmc, price_usd, "
             "price_usd_foil, price_eur, image_url, scryfall_url, added_at, updated_at")
# Columns copied when a card moves between binders.
_CARD_COLS = _OLD_COLS + ", keywords, back_image_url, price_eur_foil, price_tix"


def _price(card: dict, key: str) -> float | None:
    v = (card.get("prices") or {}).get(key)
    return float(v) if v else None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def card_fields(card: dict) -> dict:
    """The fields we store about a card, taken from a Scryfall card object."""
    colors = card.get("colors")
    if colors is None and card.get("card_faces"):
        colors = sorted({c for f in card["card_faces"] for c in f.get("colors", [])})
    mana = card.get("mana_cost") or " // ".join(
        f.get("mana_cost", "") for f in card.get("card_faces") or [] if f.get("mana_cost"))
    return {
        "scryfall_id": card["id"], "name": card["name"],
        "set_code": (card.get("set") or "").upper(), "set_name": card.get("set_name"),
        "collector_number": card.get("collector_number"), "rarity": card.get("rarity"),
        "mana_cost": mana, "type_line": card.get("type_line"), "oracle_text": card_text(card),
        "keywords": ", ".join(card.get("keywords") or []),
        "colors": "".join(colors or []), "cmc": card.get("cmc"),
        "price_usd": _price(card, "usd"), "price_usd_foil": _price(card, "usd_foil"),
        "price_eur": _price(card, "eur"), "price_eur_foil": _price(card, "eur_foil"),
        "price_tix": _price(card, "tix"), "image_url": image_url(card),
        "back_image_url": back_image_url(card), "scryfall_url": card.get("scryfall_uri"),
    }


def row_to_card(row) -> dict:
    """Turn a stored row back into a Scryfall-shaped dict, for display."""
    r = dict(row)
    money = lambda k: f"{r[k]:.2f}" if r.get(k) else None
    return {
        "id": r.get("scryfall_id"), "name": r.get("name"), "mana_cost": r.get("mana_cost"),
        "type_line": r.get("type_line"), "oracle_text": r.get("oracle_text"),
        "keywords": [k for k in (r.get("keywords") or "").split(", ") if k],
        "set": (r.get("set_code") or "").lower(), "set_name": r.get("set_name") or "",
        "collector_number": r.get("collector_number"), "rarity": r.get("rarity") or "", "lang": r.get("lang") or "en",
        "prices": {"usd": money("price_usd"), "usd_foil": money("price_usd_foil"),
                   "eur": money("price_eur"), "eur_foil": money("price_eur_foil"), "tix": money("price_tix")},
        "image_uris": {"normal": r.get("image_url")} if r.get("image_url") else {},
        "back_image_url": r.get("back_image_url"),   # None = not known yet (older rows)
        "scryfall_uri": r.get("scryfall_url"),
        "stored": True,
    }


def locked(fn):
    """Run a method while holding the shared database lock."""
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with self.lock:
            return fn(self, *a, **kw)
    return wrapper


def undoable(label):
    """A method whose changes are one step to undo. label: text, or fn(self, *args) giving it."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **kw):
            with self.lock:
                with self.undo.step(label(self, *a, **kw) if callable(label) else label):
                    return fn(self, *a, **kw)
        return wrapper
    return deco


def _row_name(self, row_id, *a, **kw) -> str:
    r = self.db.execute("SELECT name FROM cards WHERE id=?", (row_id,)).fetchone()
    return r["name"] if r else "a card"


class Collection:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # The UI thread and background jobs (price updates, imports) share one connection.
        self.lock = threading.RLock()
        self.prices = Prices()            # the app replaces this with the user's choice
        self._migrate()
        self.undo = UndoLog(self.db)

    @contextlib.contextmanager
    def step(self, label: str):
        """Changes made inside are one step to undo (e.g. moving several cards at once)."""
        with self.lock, self.undo.step(label):
            yield

    @locked
    def undo_last(self) -> str | None:
        """Undo the last step; returns what it was (None: nothing to undo, or it couldn't be)."""
        return self.undo.undo()

    @locked
    def can_undo(self) -> str | None:
        return self.undo.last()

    def _migrate(self) -> None:
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(cards)")]
        if cols and "binder_id" not in cols:
            # Collections from before binders existed: move every card into "Main".
            self.db.executescript("ALTER TABLE cards RENAME TO cards_old;")
            self.db.executescript(SCHEMA)
            self.db.execute(f"INSERT INTO cards (binder_id, quantity, {_OLD_COLS}) "  # nosec B608 - fixed column list
                            f"SELECT 1, quantity, {_OLD_COLS} FROM cards_old")
            self.db.execute("DROP TABLE cards_old")
        self.db.executescript(SCHEMA)
        for table in ("cards", "deck_cards"):
            have = [r[1] for r in self.db.execute(f"PRAGMA table_info({table})")]
            added = {"keywords": "TEXT", "back_image_url": "TEXT",       # tagging, card flipping
                     "price_eur": "REAL", "price_eur_foil": "REAL", "price_tix": "REAL"}   # price markets
            for col, kind in added.items():
                if col not in have and not (table == "deck_cards" and col == "price_eur_foil"):
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
        self._seed_history()
        if not self.db.execute("SELECT 1 FROM binders WHERE id=?", (MAIN_BINDER,)).fetchone():
            self.db.execute("INSERT INTO binders (id, name, created_at) VALUES (?, 'Main', ?)",
                            (MAIN_BINDER, _now()))
        self.db.commit()

    @locked
    def set_back_image(self, scryfall_id: str, url: str) -> None:
        """Remember a card's back picture ("" = it has none) for rows stored before we kept it."""
        for table in ("cards", "deck_cards", "list_cards"):
            self.db.execute(f"UPDATE {table} SET back_image_url=? "  # nosec B608 - fixed table names
                            "WHERE scryfall_id=? AND back_image_url IS NULL", (url, scryfall_id))
        self.db.commit()

    # ------------------------------------------------------------- binders
    @locked
    def binders(self) -> list[sqlite3.Row]:
        return self.db.execute(
            """SELECT b.id, b.name, COALESCE(SUM(c.quantity), 0) AS cards
               FROM binders b LEFT JOIN cards c ON c.binder_id = b.id
               GROUP BY b.id ORDER BY b.id = 1 DESC, b.name COLLATE NOCASE""").fetchall()

    # (the methods marked @undoable don't commit: the step does, once, when it's finished)
    @undoable(lambda self, name: f"the new binder {name.strip()}")
    def add_binder(self, name: str) -> int:
        cur = self.db.execute("INSERT INTO binders (name, created_at) VALUES (?, ?)", (name.strip(), _now()))
        return cur.lastrowid

    @undoable("renaming the binder")
    def rename_binder(self, binder_id: int, name: str) -> None:
        self.db.execute("UPDATE binders SET name=? WHERE id=?", (name.strip(), binder_id))

    @undoable("deleting the binder")
    def delete_binder(self, binder_id: int) -> None:
        """Delete a binder; its cards go back into Main."""
        if binder_id == MAIN_BINDER:
            raise ValueError("The Main binder can't be deleted.")
        for r in self.db.execute("SELECT id, quantity FROM cards WHERE binder_id=?", (binder_id,)).fetchall():
            self.move(r["id"], MAIN_BINDER, r["quantity"])
        self.db.execute("DELETE FROM binders WHERE id=?", (binder_id,))

    # --------------------------------------------------------------- cards
    @undoable(lambda self, card, *a, **k: f"adding {card.get('name', 'a card')}")
    def add(self, card: dict, foil: bool = False, quantity: int = 1,
            condition: str = "NM", binder_id: int = MAIN_BINDER) -> int:
        return self._add(card, foil, quantity, condition, binder_id)

    @undoable(lambda self, items: "adding cards" if not hasattr(items, "__len__") else
              f"adding {items[0][0].get('name', 'a card')}" if len(items) == 1 else f"adding {len(items)} cards")
    def add_many(self, items) -> None:
        """Add many cards in one go: [(card, foil, quantity, condition, binder_id)]."""
        for card, foil, quantity, condition, binder_id in items:
            self._add(card, foil, quantity, condition, binder_id)

    def _add(self, card: dict, foil: bool, quantity: int, condition: str, binder_id: int) -> int:
        now = _now()
        lang = card.get("lang", "en")
        row = self.db.execute(
            "SELECT id FROM cards WHERE scryfall_id=? AND foil=? AND condition=? AND lang=? AND binder_id=?",
            (card["id"], int(foil), condition, lang, binder_id)).fetchone()
        if row:
            self.db.execute("UPDATE cards SET quantity = quantity + ?, updated_at=? WHERE id=?",
                            (quantity, now, row["id"]))
            return row["id"]
        f = card_fields(card)
        f.update(binder_id=binder_id, lang=lang, foil=int(foil), condition=condition,
                 quantity=quantity, added_at=now, updated_at=now)
        cur = self.db.execute(
            f"INSERT INTO cards ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})",  # nosec B608 - keys are our own column names
            tuple(f.values()))
        self._remember_prices(card, only_new=True)
        return cur.lastrowid

    @undoable(lambda self, row_id, *a, **k: f"moving {_row_name(self, row_id)}")
    def move(self, row_id: int, binder_id: int, quantity: int | None = None) -> None:
        """Move some or all copies of a collection row into another binder."""
        src = self.db.execute("SELECT * FROM cards WHERE id=?", (row_id,)).fetchone()
        if not src or src["binder_id"] == binder_id:
            return
        qty = min(quantity or src["quantity"], src["quantity"])
        dst = self.db.execute(
            "SELECT id FROM cards WHERE scryfall_id=? AND foil=? AND condition=? AND lang=? AND binder_id=?",
            (src["scryfall_id"], src["foil"], src["condition"], src["lang"], binder_id)).fetchone()
        if dst:
            self.db.execute("UPDATE cards SET quantity = quantity + ?, updated_at=? WHERE id=?",
                            (qty, _now(), dst["id"]))
        else:
            self.db.execute(f"INSERT INTO cards (binder_id, quantity, {_CARD_COLS}) "  # nosec B608 - fixed column list
                            f"SELECT ?, ?, {_CARD_COLS} FROM cards WHERE id=?", (binder_id, qty, row_id))
        self.db.execute("UPDATE cards SET quantity = quantity - ? WHERE id=?", (qty, row_id))
        self.db.execute("DELETE FROM cards WHERE id=? AND quantity <= 0", (row_id,))

    @undoable(lambda self, row_id, delta: f"{'adding' if delta > 0 else 'removing'} {_row_name(self, row_id)}")
    def change_quantity(self, row_id: int, delta: int) -> None:
        self.db.execute("UPDATE cards SET quantity = quantity + ?, updated_at=? WHERE id=?",
                        (delta, _now(), row_id))
        self.db.execute("DELETE FROM cards WHERE id=? AND quantity <= 0", (row_id,))

    @undoable(lambda self, row_id, q: f"the quantity of {_row_name(self, row_id)}")
    def set_quantity(self, row_id: int, quantity: int) -> None:
        """Set how many copies a row holds; 0 or less removes it."""
        if quantity <= 0:
            self.db.execute("DELETE FROM cards WHERE id=?", (row_id,))
        else:
            self.db.execute("UPDATE cards SET quantity=?, updated_at=? WHERE id=?", (quantity, _now(), row_id))

    @undoable(lambda self, row_id, c: f"the condition of {_row_name(self, row_id)}")
    def set_condition(self, row_id: int, condition: str) -> None:
        self.db.execute("UPDATE cards SET condition=? WHERE id=?", (condition, row_id))

    @undoable(lambda self, row_id: f"removing {_row_name(self, row_id)}")
    def delete(self, row_id: int) -> None:
        self.db.execute("DELETE FROM cards WHERE id=?", (row_id,))

    @undoable("taking a card out")
    def take_out(self, scryfall_id: str, foil: bool, condition: str, quantity: int) -> int:
        """Take copies of a printing out of the collection: this condition first, then any other, the
        biggest pile first. Returns how many weren't there."""
        rows = self.db.execute("SELECT id, quantity FROM cards WHERE scryfall_id=? AND foil=? "
                               "ORDER BY condition != ?, quantity DESC", (scryfall_id, int(foil), condition)).fetchall()
        for r in rows:
            n = min(quantity, r["quantity"])
            if n > 0:
                self.change_quantity(r["id"], -n)
                quantity -= n
        return quantity

    @locked
    def owned_numbers(self) -> list[tuple[str, str, str]]:
        """[(set code, set name, collector number)] of the different cards you own."""
        return [tuple(r) for r in self.db.execute(
            "SELECT DISTINCT set_code, set_name, collector_number FROM cards "
            "WHERE set_code IS NOT NULL AND collector_number IS NOT NULL").fetchall()]

    # -------------------------------------------------------- deck checks
    @locked
    def card_facts(self, names: list[str]) -> dict[str, dict]:
        out = {}
        for n in names:
            r = self.db.execute("SELECT at, data FROM card_facts WHERE name=?", (n,)).fetchone()
            try:
                if r:
                    out[n.lower()] = {**json.loads(r["data"]), "at": r["at"]}
            except (ValueError, TypeError):
                continue                       # (damaged: looked up again)
        return out

    @locked
    def save_card_facts(self, facts: dict[str, dict]) -> None:
        self.db.executemany("INSERT OR REPLACE INTO card_facts (name, at, data) VALUES (?, ?, ?)",
                            [(n, time.time(), json.dumps(f)) for n, f in facts.items()])
        self.db.commit()

    # ------------------------------------------------------- price alerts
    @locked
    def add_alert(self, card: dict, foil: bool, direction: str, amount: float, currency: str, market: str) -> int:
        cur = self.db.execute(
            "INSERT INTO price_alerts (scryfall_id, name, set_code, collector_number, foil, direction, amount, "
            "currency, market, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (card["id"], card["name"], (card.get("set") or "").upper(), card.get("collector_number"), int(foil),
             direction, amount, currency, market, _now()))
        self.db.commit()
        return cur.lastrowid

    @locked
    def alerts(self) -> list[Alert]:
        return [Alert(r["id"], r["scryfall_id"], r["name"], r["set_code"] or "", r["collector_number"] or "",
                      bool(r["foil"]), r["direction"], r["amount"], r["currency"], r["market"], r["last_price"],
                      bool(r["hit"]), bool(r["seen"]))
                for r in self.db.execute("SELECT * FROM price_alerts ORDER BY hit DESC, name COLLATE NOCASE, id")]

    @locked
    def alert_checked(self, alert_id: int, price: float, hit: bool, seen: bool) -> None:
        self.db.execute("UPDATE price_alerts SET last_price=?, hit=?, seen=? WHERE id=?",
                        (price, int(hit), int(seen), alert_id))
        self.db.commit()

    @locked
    def alerts_seen(self) -> None:
        self.db.execute("UPDATE price_alerts SET seen=1")
        self.db.commit()

    @locked
    def delete_alert(self, alert_id: int) -> None:
        self.db.execute("DELETE FROM price_alerts WHERE id=?", (alert_id,))
        self.db.commit()

    @locked
    def owned(self, name: str, scryfall_id: str = "") -> tuple[list[tuple[str, int]], int]:
        """How many of a card you have, any printing: ([(binder, copies)], copies of this printing)."""
        rows = self.db.execute(
            """SELECT b.name AS binder, SUM(c.quantity) AS q, SUM(CASE WHEN c.scryfall_id=? THEN c.quantity END) AS same
               FROM cards c JOIN binders b ON b.id = c.binder_id
               WHERE c.name = ? COLLATE NOCASE GROUP BY b.id ORDER BY q DESC, b.name""",
            (scryfall_id, name)).fetchall()
        return [(r["binder"], r["q"]) for r in rows], sum(r["same"] or 0 for r in rows)

    @locked
    def get(self, row_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM cards WHERE id=?", (row_id,)).fetchone()

    @locked
    def list(self, search: str = "", sort: str = "name", binder_id: int | None = None,
             tag: str | None = None, limit: int = -1) -> list[sqlite3.Row]:
        sorts = {
            "name": "c.name COLLATE NOCASE",
            "set": "c.set_code, CAST(c.collector_number AS INTEGER)",
            "value": "unit_price DESC",
            "added": "c.updated_at DESC",
            "color": "c.colors, c.name COLLATE NOCASE",
            "type": "c.type_line, c.name COLLATE NOCASE",
        }
        q = f"%{search}%"
        where = ("(c.name LIKE ? OR c.set_code LIKE ? OR c.set_name LIKE ? OR c.type_line LIKE ? "
                 "OR c.keywords LIKE ? OR c.name IN (SELECT name FROM card_tags WHERE tag LIKE ?))")
        args: list = [q, q, q, q, q, q]
        if binder_id is not None:
            where += " AND c.binder_id = ?"
            args.append(binder_id)
        if tag:
            where += " AND c.name IN (SELECT name FROM card_tags WHERE tag = ?)"
            args.append(tag)
        return self.db.execute(
            f"""SELECT c.*, b.name AS binder,
                       {self.prices.sql_unit_price("c")} AS unit_price,
                       (SELECT COALESCE(SUM(dc.quantity), 0) FROM deck_cards dc
                          JOIN decks d ON d.id = dc.deck_id
                         WHERE d.built = 1 AND dc.name = c.name COLLATE NOCASE) AS in_decks
                FROM cards c JOIN binders b ON b.id = c.binder_id
                WHERE {where}
                ORDER BY {sorts.get(sort, sorts['name'])} LIMIT ?""",  # nosec B608 - WHERE/ORDER BY built from fixed strings
            [*args, limit]).fetchall()

    @locked
    def totals(self, binder_id: int | None = None) -> tuple[int, int, float]:
        where, args = ("WHERE binder_id = ?", (binder_id,)) if binder_id is not None else ("", ())
        row = self.db.execute(
            f"""SELECT COUNT(DISTINCT name) AS uniq, COALESCE(SUM(quantity),0) AS total,
                      COALESCE(SUM(quantity * COALESCE({self.prices.sql_unit_price("")}, 0)), 0) AS value
               FROM cards {where}""", args).fetchone()  # nosec B608 - fixed WHERE clause and column names
        return row["uniq"], row["total"], row["value"]

    # ---------------------------------------------------------------- tags
    @locked
    def tags_for(self, name: str) -> list[str]:
        return [r[0] for r in self.db.execute(
            "SELECT tag FROM card_tags WHERE name = ? ORDER BY tag", (name,)).fetchall()]

    @locked
    def tag_counts(self, binder_id: int | None = None) -> list[tuple[str, int]]:
        """Tags used in the collection, with how many different cards have each."""
        where, args = ("WHERE c.binder_id = ?", (binder_id,)) if binder_id is not None else ("", ())
        rows = self.db.execute(
            f"""SELECT t.tag, COUNT(DISTINCT c.name) FROM card_tags t
                JOIN cards c ON c.name = t.name COLLATE NOCASE {where}
                GROUP BY t.tag ORDER BY t.tag""", args).fetchall()  # nosec B608 - fixed WHERE clause
        return [(r[0], r[1]) for r in rows]

    @locked
    def untagged_names(self) -> list[str]:
        return [r[0] for r in self.db.execute(
            """SELECT DISTINCT name FROM (SELECT name FROM cards UNION SELECT name FROM deck_cards
                                     UNION SELECT name FROM list_cards)
               WHERE name NOT IN (SELECT name FROM tagged_names) ORDER BY name""").fetchall()]

    @locked
    def save_tags(self, tags_by_name: dict[str, set[str]]) -> None:
        now = _now()
        for name, tags in tags_by_name.items():
            self.db.execute("DELETE FROM card_tags WHERE name = ?", (name,))
            self.db.executemany("INSERT OR IGNORE INTO card_tags (name, tag) VALUES (?, ?)",
                                [(name, t) for t in tags])
            self.db.execute("INSERT OR REPLACE INTO tagged_names (name, tagged_at) VALUES (?, ?)", (name, now))
        self.db.commit()

    @locked
    def forget_tags(self) -> None:
        """Re-check every card's tags next time the tagger runs."""
        self.db.execute("DELETE FROM tagged_names")
        self.db.commit()

    @locked
    def missing_keywords(self) -> list[str]:
        return [r[0] for r in self.db.execute(
            """SELECT DISTINCT scryfall_id FROM (SELECT scryfall_id, keywords FROM cards
               UNION ALL SELECT scryfall_id, keywords FROM deck_cards)
               WHERE keywords IS NULL AND scryfall_id IS NOT NULL""").fetchall()]

    @locked
    def save_keywords(self, cards: list[dict]) -> None:
        for card in cards:
            kw = ", ".join(card.get("keywords") or [])
            for table in ("cards", "deck_cards"):
                self.db.execute(f"UPDATE {table} SET keywords=? WHERE scryfall_id=?", (kw, card["id"]))  # nosec B608 - fixed table names
        self.db.commit()

    @locked
    def oracle_texts(self, names: list[str]) -> dict[str, str]:
        out = {}
        for n in names:
            r = self.db.execute("SELECT oracle_text FROM cards WHERE name = ? COLLATE NOCASE AND oracle_text IS NOT NULL "
                                "UNION ALL SELECT oracle_text FROM deck_cards WHERE name = ? COLLATE NOCASE "
                                "AND oracle_text IS NOT NULL LIMIT 1", (n, n)).fetchone()
            out[n] = (r[0] if r else "") or ""
        return out

    @locked
    def reserved_total(self) -> int:
        """Copies of owned cards that built decks are using."""
        rows = self.db.execute(
            """SELECT SUM(dc.quantity) AS used,
                      (SELECT COALESCE(SUM(quantity), 0) FROM cards c WHERE c.name = dc.name COLLATE NOCASE) AS owned
               FROM deck_cards dc JOIN decks d ON d.id = dc.deck_id
               WHERE d.built = 1 GROUP BY dc.name COLLATE NOCASE""").fetchall()
        return sum(min(r["used"], r["owned"]) for r in rows)

    def update_prices(self, scryfall, progress=None) -> int:
        """Refresh prices for every card (collection, decks and lists) from Scryfall."""
        with self.lock:
            ids = [r[0] for r in self.db.execute(
                "SELECT scryfall_id FROM cards UNION SELECT scryfall_id FROM deck_cards "
                "WHERE scryfall_id IS NOT NULL UNION SELECT scryfall_id FROM list_cards").fetchall()]
        n = 0
        for i in range(0, len(ids), 75):  # 75 cards per request
            found, _ = scryfall.collection([{"id": x} for x in ids[i:i + 75]], patient=True)
            with self.lock:
                for card in found:
                    usd, foil, eur = _price(card, "usd"), _price(card, "usd_foil"), _price(card, "eur")
                    eur_foil, tix = _price(card, "eur_foil"), _price(card, "tix")
                    for table in ("cards", "list_cards"):
                        self.db.execute(f"UPDATE {table} SET price_usd=?, price_usd_foil=?, "  # nosec B608 - fixed names
                                        "price_eur=?, price_eur_foil=?, price_tix=? WHERE scryfall_id=?",
                                        (usd, foil, eur, eur_foil, tix, card["id"]))
                    self.db.execute("UPDATE deck_cards SET price_usd=?, price_eur=?, price_tix=? WHERE scryfall_id=?",
                                    (usd, eur, tix, card["id"]))
                    self._remember_prices(card)
                    n += 1
                self.db.commit()
            if progress:
                progress(min(i + 75, len(ids)), len(ids))
        return n

    # ------------------------------------------------------- price history
    def _remember_prices(self, card: dict, only_new: bool = False) -> None:
        """Note today's prices of a Scryfall card (caller holds the lock and commits)."""
        vals = tuple(_price(card, k) for k in ("usd", "usd_foil", "eur", "eur_foil", "tix"))
        if not card.get("id") or all(v is None for v in vals):
            return
        verb = "INSERT OR IGNORE" if only_new else "INSERT OR REPLACE"
        self.db.execute(f"{verb} INTO price_history (scryfall_id, day, price_usd, price_usd_foil, "  # nosec B608 - fixed verb
                        "price_eur, price_eur_foil, price_tix) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (card["id"], date.today().isoformat(), *vals))

    def _seed_history(self) -> None:
        """First run with price history: start it from the prices we already have."""
        if self.db.execute("SELECT 1 FROM price_history LIMIT 1").fetchone():
            return
        self.db.execute(
            """INSERT OR IGNORE INTO price_history (scryfall_id, day, price_usd, price_usd_foil,
                                                    price_eur, price_eur_foil, price_tix)
               SELECT scryfall_id, ?, MAX(price_usd), MAX(price_usd_foil), MAX(price_eur),
                      MAX(price_eur_foil), MAX(price_tix)
               FROM cards GROUP BY scryfall_id""", (date.today().isoformat(),))

    @locked
    def price_days(self) -> int:
        """How many days of price history there are."""
        return self.db.execute("SELECT COUNT(DISTINCT day) FROM price_history").fetchone()[0]

    @locked
    def card_history(self, scryfall_id: str, foil: bool, since: str = "") -> list[tuple[str, float]]:
        """[(day, price)] of one card in the chosen market's currency (not converted)."""
        rows = self.db.execute("SELECT * FROM price_history WHERE scryfall_id=? AND day>=? ORDER BY day",
                               (scryfall_id, since)).fetchall()
        out = []
        for r in rows:
            p = self.prices.row_price(r, foil)
            if p is not None:
                out.append((r["day"], p))
        return out

    @locked
    def price_changes(self, days: int = 7) -> dict[tuple[str, bool], tuple[float, float, float]]:
        """{(scryfall_id, foil): (price then, price now, % change)} for the cards held, in the chosen
        market: now = the latest known price, then = the latest one at least `days` ago. Cards
        without a price from that long ago have none yet (the history starts when prices are saved)."""
        cut = (date.today() - timedelta(days=days)).isoformat()
        latest_sql = """SELECT ph.* FROM price_history ph JOIN (
                            SELECT scryfall_id, MAX(day) AS d FROM price_history {where} GROUP BY scryfall_id) m
                        ON ph.scryfall_id = m.scryfall_id AND ph.day = m.d
                        WHERE ph.scryfall_id IN (SELECT scryfall_id FROM cards)"""
        then = {r["scryfall_id"]: r for r in self.db.execute(latest_sql.format(where="WHERE day <= ?"), (cut,))}
        if not then:
            return {}
        now = {r["scryfall_id"]: r for r in self.db.execute(latest_sql.format(where=""))}
        out = {}
        for r in self.db.execute("SELECT DISTINCT scryfall_id, foil FROM cards"):
            sid, foil = r["scryfall_id"], bool(r["foil"])
            if sid in then and sid in now and now[sid]["day"] > then[sid]["day"]:
                a, b = self.prices.row_price(then[sid], foil), self.prices.row_price(now[sid], foil)
                if a and b is not None:
                    out[(sid, foil)] = (a, b, (b - a) / a * 100)
        return out

    @locked
    def value_history(self, binder_id: int | None = None, since: str = "") -> list[tuple[str, float]]:
        """[(day, value)] of the cards you have now, at each day's prices (market currency).

        Only price changes move the line, not adding or removing cards. A card's price carries on
        from its last known day; before its first known day, its first price is used.
        """
        where, args = ("WHERE binder_id = ?", (binder_id,)) if binder_id is not None else ("", ())
        held: dict[tuple[str, bool], int] = {}
        for r in self.db.execute(f"SELECT scryfall_id, foil, SUM(quantity) AS q FROM cards {where} "  # nosec B608 - fixed WHERE
                                 "GROUP BY scryfall_id, foil", args):
            held[(r["scryfall_id"], bool(r["foil"]))] = r["q"]
        if not held:
            return []
        ids = sorted({k[0] for k in held})
        hist: dict[str, list[tuple[str, sqlite3.Row]]] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.db.execute(f"SELECT * FROM price_history WHERE scryfall_id IN ({','.join('?' * len(chunk))}) "  # nosec B608 - placeholders only
                                     "ORDER BY day", chunk):
                hist.setdefault(r["scryfall_id"], []).append((r["day"], r))
        days = sorted({d for rows in hist.values() for d, _ in rows if d >= since})
        if not days:
            return []
        total = {d: 0.0 for d in days}
        for (sid, foil), qty in held.items():
            rows = [(d, self.prices.row_price(r, foil)) for d, r in hist.get(sid, [])]
            rows = [(d, p) for d, p in rows if p is not None]
            if not rows:
                continue
            j, price = 0, rows[0][1]
            for d in days:
                while j < len(rows) and rows[j][0] <= d:
                    price = rows[j][1]
                    j += 1
                total[d] += qty * price
        return [(d, total[d]) for d in days]

    @locked
    def forget_old_history(self, keep_days: int = 3 * 365) -> None:
        cut = (date.today() - timedelta(days=keep_days)).isoformat()
        self.db.execute("DELETE FROM price_history WHERE day < ?", (cut,))
        self.db.commit()

    def export_csv(self, path: Path, binder_id: int | None = None, fmt: str = "ManaBox") -> int:
        """Export in another app's CSV layout (csv_export.FORMATS; ManaBox's is read by most).
        Returns the number of cards written."""
        from . import csv_export
        rows = self.list(sort="set", binder_id=binder_id)
        return csv_export.write(path, rows, fmt, self.prices.market.currency)
