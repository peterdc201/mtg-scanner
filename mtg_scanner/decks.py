"""Decks built from the collection.

A deck lists cards by name. Any printing you own counts towards it. A deck marked
"built" reserves its cards: those copies stop counting as free for other decks.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from .collection import Collection, _now, card_fields, locked

FORMATS = ["Commander", "Standard", "Pioneer", "Modern", "Legacy", "Vintage", "Pauper", "Casual"]
BOARDS = ("commander", "main", "side")
BOARD_LABEL = {"commander": "Commander", "main": "Main deck", "side": "Sideboard"}
_DECK_FIELDS = ("name", "scryfall_id", "set_code", "set_name", "collector_number", "rarity",
                "mana_cost", "type_line", "oracle_text", "keywords", "colors", "cmc", "price_usd", "price_eur", "price_tix",
                "image_url", "back_image_url", "scryfall_url")


def deck_size_target(fmt: str) -> int:
    return 100 if fmt == "Commander" else 60


def is_basic_land(type_line: str | None) -> bool:
    t = type_line or ""
    return "Basic" in t and "Land" in t


@dataclass
class DeckLine:
    """One card in a deck, with how many of it you have available."""
    id: int
    board: str
    quantity: int
    name: str
    row: dict
    owned: int           # copies in the collection, any binder or printing
    used_elsewhere: int  # copies reserved by other built decks
    have: int            # copies available for this deck
    status: str          # have / in_use / partial / missing / basic

    @property
    def missing(self) -> int:
        return 0 if self.status == "basic" else self.quantity - self.have


@dataclass
class DeckSummary:
    main: int
    side: int
    target: int
    needed: int      # non-basic cards in the deck
    have: int
    missing: int
    missing_cost: float

    @property
    def owned_pct(self) -> int:
        return 100 if not self.needed else round(100 * self.have / self.needed)


class Decks:
    def __init__(self, collection: Collection):
        self.c = collection
        self.db = collection.db
        self.lock = collection.lock

    # ---------------------------------------------------------------- decks
    @locked
    def list(self) -> list[sqlite3.Row]:
        return self.db.execute(
            """SELECT d.*, COALESCE(SUM(CASE WHEN dc.board != 'side' THEN dc.quantity END), 0) AS main_count
               FROM decks d LEFT JOIN deck_cards dc ON dc.deck_id = d.id
               GROUP BY d.id ORDER BY d.updated_at DESC""").fetchall()

    @locked
    def get(self, deck_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM decks WHERE id=?", (deck_id,)).fetchone()

    @locked
    def create(self, name: str, fmt: str = "Commander", built: bool = True) -> int:
        now = _now()
        cur = self.db.execute("INSERT INTO decks (name, format, built, created_at, updated_at) "
                              "VALUES (?,?,?,?,?)", (name.strip(), fmt, int(built), now, now))
        self.db.commit()
        return cur.lastrowid

    @locked
    def update(self, deck_id: int, **fields) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("name", "format", "built", "notes")}
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        self.db.execute(f"UPDATE decks SET {sets}, updated_at=? WHERE id=?",  # nosec B608 - keys are whitelisted
                        (*allowed.values(), _now(), deck_id))
        self.db.commit()

    @locked
    def delete(self, deck_id: int) -> None:
        self.db.execute("DELETE FROM deck_cards WHERE deck_id=?", (deck_id,))
        self.db.execute("DELETE FROM decks WHERE id=?", (deck_id,))
        self.db.commit()

    def _touch(self, deck_id: int) -> None:
        self.db.execute("UPDATE decks SET updated_at=? WHERE id=?", (_now(), deck_id))

    # ---------------------------------------------------------------- cards
    @locked
    def add_fields(self, deck_id: int, fields: dict, quantity: int = 1, board: str = "main",
                   commit: bool = True) -> None:
        """Add a card given stored fields (from card_fields() or a collection row)."""
        row = self.db.execute("SELECT id FROM deck_cards WHERE deck_id=? AND name=? COLLATE NOCASE AND board=?",
                              (deck_id, fields["name"], board)).fetchone()
        if row:
            self.db.execute("UPDATE deck_cards SET quantity = quantity + ? WHERE id=?", (quantity, row["id"]))
        else:
            vals = {k: fields.get(k) for k in _DECK_FIELDS}
            vals.update(deck_id=deck_id, board=board, quantity=quantity)
            self.db.execute(f"INSERT INTO deck_cards ({', '.join(vals)}) "  # nosec B608 - our own column names
                            f"VALUES ({', '.join('?' * len(vals))})", tuple(vals.values()))
        self._touch(deck_id)
        if commit:
            self.db.commit()

    def add_card(self, deck_id: int, card: dict, quantity: int = 1, board: str = "main") -> None:
        """Add a card given a Scryfall card object."""
        self.add_fields(deck_id, card_fields(card), quantity, board)

    @locked
    def add_cards(self, deck_id: int, cards: list[tuple[dict, int, str]]) -> None:
        """Add many cards in one go: [(Scryfall card, quantity, board)]. All of them, or none."""
        try:
            for card, quantity, board in cards:
                self.add_fields(deck_id, card_fields(card), quantity, board, commit=False)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    @locked
    def owned_row(self, name: str) -> sqlite3.Row | None:
        """The copy of this card you'd use: the cheapest printing you own in the chosen market."""
        col = self.c.prices.market.col    # (fixed column names)
        return self.db.execute(f"SELECT * FROM cards WHERE name=? COLLATE NOCASE "  # nosec B608
                               f"ORDER BY {col} IS NULL, {col} LIMIT 1", (name,)).fetchone()

    @locked
    def add_from_collection(self, deck_id: int, name: str, quantity: int = 1, board: str = "main") -> bool:
        row = self.owned_row(name)
        if not row:
            return False
        self.add_fields(deck_id, dict(row), quantity, board)
        return True

    @locked
    def change_quantity(self, line_id: int, delta: int) -> None:
        self.db.execute("UPDATE deck_cards SET quantity = quantity + ? WHERE id=?", (delta, line_id))
        self.db.execute("DELETE FROM deck_cards WHERE id=? AND quantity <= 0", (line_id,))
        self.db.commit()

    @locked
    def set_board(self, line_id: int, board: str) -> None:
        line = self.db.execute("SELECT * FROM deck_cards WHERE id=?", (line_id,)).fetchone()
        if not line or line["board"] == board:
            return
        other = self.db.execute("SELECT id FROM deck_cards WHERE deck_id=? AND name=? AND board=?",
                                (line["deck_id"], line["name"], board)).fetchone()
        if other:  # merge into the existing line on that board
            self.db.execute("UPDATE deck_cards SET quantity = quantity + ? WHERE id=?",
                            (line["quantity"], other["id"]))
            self.db.execute("DELETE FROM deck_cards WHERE id=?", (line_id,))
        else:
            self.db.execute("UPDATE deck_cards SET board=? WHERE id=?", (board, line_id))
        self.db.commit()

    @locked
    def remove(self, line_id: int) -> None:
        self.db.execute("DELETE FROM deck_cards WHERE id=?", (line_id,))
        self.db.commit()

    # --------------------------------------------------------- availability
    @locked
    def lines(self, deck_id: int) -> list[DeckLine]:
        rows = self.db.execute(
            """SELECT dc.*,
                 (SELECT COALESCE(SUM(c.quantity), 0) FROM cards c
                   WHERE c.name = dc.name COLLATE NOCASE) AS owned,
                 (SELECT COALESCE(SUM(x.quantity), 0) FROM deck_cards x JOIN decks d ON d.id = x.deck_id
                   WHERE d.built = 1 AND x.deck_id != dc.deck_id AND x.name = dc.name COLLATE NOCASE) AS elsewhere
               FROM deck_cards dc WHERE dc.deck_id = ?
               ORDER BY CASE dc.board WHEN 'commander' THEN 0 WHEN 'main' THEN 1 ELSE 2 END,
                        dc.cmc, dc.name COLLATE NOCASE""", (deck_id,)).fetchall()
        out, used_here = [], {}
        for r in rows:
            key = r["name"].lower()
            earlier = used_here.get(key, 0)          # same card on another board of this deck
            used_here[key] = earlier + r["quantity"]
            available = max(0, r["owned"] - r["elsewhere"] - earlier)
            have = min(r["quantity"], available)
            if is_basic_land(r["type_line"]):
                status = "basic"
            elif have >= r["quantity"]:
                status = "have"
            elif r["owned"] - earlier >= r["quantity"]:
                status = "in_use"       # you own enough, but other built decks hold them
            elif r["owned"] > 0:
                status = "partial"
            else:
                status = "missing"
            out.append(DeckLine(r["id"], r["board"], r["quantity"], r["name"], dict(r),
                                r["owned"], r["elsewhere"], have, status))
        return out

    def summary(self, deck_id: int, lines: list[DeckLine] | None = None) -> DeckSummary:
        deck = self.get(deck_id)
        lines = self.lines(deck_id) if lines is None else lines
        main = sum(l.quantity for l in lines if l.board != "side")
        side = sum(l.quantity for l in lines if l.board == "side")
        real = [l for l in lines if l.status != "basic"]
        needed = sum(l.quantity for l in real)
        have = sum(l.have for l in real)
        cost = sum(l.missing * (self.c.prices.row_price(l.row, foil=False) or 0) for l in real)
        return DeckSummary(main, side, deck_size_target(deck["format"]), needed, have, needed - have, cost)

    @locked
    def collection_names(self, search: str, deck_id: int | None, limit: int = 300,
                         tag: str | None = None) -> list[dict]:
        """Cards in the collection grouped by name, with how many are free for this deck."""
        q = f"%{search}%"
        rows = self.db.execute(
            """SELECT c.name, SUM(c.quantity) AS owned, MAX(c.type_line) AS type_line,
                      MAX(c.mana_cost) AS mana_cost, MAX(c.image_url) AS image_url,
                      MAX(c.back_image_url) AS back_image_url, MAX(c.scryfall_id) AS scryfall_id,
                      MAX(c.oracle_text) AS oracle_text, MIN(c.price_usd) AS price_usd,
                      MIN(c.price_eur) AS price_eur, MIN(c.price_tix) AS price_tix,
                      MAX(c.keywords) AS keywords,
                      MAX(c.set_code) AS set_code, MAX(c.set_name) AS set_name, MAX(c.rarity) AS rarity,
                      MAX(c.collector_number) AS collector_number, MAX(c.scryfall_url) AS scryfall_url,
                      (SELECT COALESCE(SUM(x.quantity), 0) FROM deck_cards x JOIN decks d ON d.id = x.deck_id
                        WHERE d.built = 1 AND x.deck_id != ? AND x.name = c.name COLLATE NOCASE) AS elsewhere,
                      (SELECT COALESCE(SUM(y.quantity), 0) FROM deck_cards y
                        WHERE y.deck_id = ? AND y.name = c.name COLLATE NOCASE) AS in_deck
               FROM cards c
               WHERE (c.name LIKE ? OR c.type_line LIKE ? OR c.keywords LIKE ?)
                 AND (? IS NULL OR c.name IN (SELECT name FROM card_tags WHERE tag = ?))
               GROUP BY c.name COLLATE NOCASE
               ORDER BY c.name COLLATE NOCASE LIMIT ?""",
            (deck_id or -1, deck_id or -1, q, q, q, tag, tag, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["free"] = max(0, r["owned"] - r["elsewhere"] - r["in_deck"])
            out.append(d)
        return out

    @locked
    def tag_counts(self, deck_id: int) -> list[tuple[str, int]]:
        """How many cards in the deck (not counting the sideboard) have each tag."""
        rows = self.db.execute(
            """SELECT t.tag, SUM(dc.quantity) AS n FROM deck_cards dc
               JOIN card_tags t ON t.name = dc.name COLLATE NOCASE
               WHERE dc.deck_id = ? AND dc.board != 'side'
               GROUP BY t.tag ORDER BY n DESC, t.tag""", (deck_id,)).fetchall()
        return [(r[0], r[1]) for r in rows]

    @locked
    def owned_counts(self, names: list[str]) -> dict[str, int]:
        if not names:
            return {}
        marks = ",".join("?" * len(names))
        rows = self.db.execute(f"SELECT LOWER(name) AS n, SUM(quantity) AS q FROM cards "  # nosec B608 - placeholders only
                               f"WHERE LOWER(name) IN ({marks}) GROUP BY LOWER(name)",
                               [n.lower() for n in names]).fetchall()
        return {r["n"]: r["q"] for r in rows}

    # ------------------------------------------------------- import/export
    def export_text(self, deck_id: int) -> str:
        """Decklist in the plain format Moxfield, Archidekt, MTGO and Arena import."""
        parts = []
        lines = self.lines(deck_id)
        for board, header in (("commander", "Commander"), ("main", "Deck"), ("side", "Sideboard")):
            chunk = [f"{l.quantity} {l.name}" for l in lines if l.board == board]
            if chunk:
                parts.append(header + "\n" + "\n".join(chunk))
        return "\n\n".join(parts) + "\n"

    def missing_text(self, deck_id: int) -> tuple[str, float]:
        """Shopping list of the cards you still need for this deck."""
        need: dict[str, list] = {}
        for l in self.lines(deck_id):
            if l.missing > 0:
                n = need.setdefault(l.name, [0, self.c.prices.row_price(l.row, foil=False) or 0])
                n[0] += l.missing
        total = sum(q * p for q, p in need.values())
        text = "\n".join(f"{q} {name}" for name, (q, _) in sorted(need.items()))
        return text, total


# --------------------------------------------------------------- parsing
_HEADERS = {"commander": "commander", "commanders": "commander", "deck": "main", "main": "main",
            "mainboard": "main", "main deck": "main", "sideboard": "side", "side": "side",
            "companion": "side", "maybeboard": None, "maybe": None, "considering": None}
_LINE_RE = re.compile(
    r"^(?:SB:\s*)?(?:(\d+)\s*[xX]?\s+)?"           # quantity, e.g. "4 " or "4x "
    r"(.+?)"                                        # card name
    r"(?:\s+\(([A-Za-z0-9]{2,6})\)"                 # optional (SET)
    r"(?:\s+([A-Za-z0-9★\-]{1,10}))?)?"             # optional collector number
    r"(?:\s+\*[A-Za-z]+\*)*\s*$")                   # optional *F* / *E* markers


_MOXFIELD_RE = re.compile(r"(?:https?://)?(?:www\.)?moxfield\.com/decks/([A-Za-z0-9_-]{6,40})(?![A-Za-z0-9_-])")


def moxfield_deck_url(text: str) -> str | None:
    """The deck page a Moxfield link points to (cleaned up), or None if there's no Moxfield deck link."""
    m = _MOXFIELD_RE.search(text or "")
    return f"https://moxfield.com/decks/{m.group(1)}" if m else None


_QTY_LINE = re.compile(r"^(?:SB:\s*)?\d+\s*[xX]?\s+\S")


def looks_like_decklist(text: str) -> bool:
    """True for a copied decklist (nearly every card line starts with a count), not any old text."""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith(("//", "#"))
             and ln.rstrip(":").strip().lower() not in _HEADERS]
    counted = sum(1 for ln in lines if _QTY_LINE.match(ln))
    return counted >= 1 and counted >= 0.9 * len(lines)


def parse_decklist(text: str) -> list[dict]:
    """Parse a pasted decklist. Returns [{qty, name, set, number, board}]."""
    entries, board, saw_header = [], "main", False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            # Old MTGO style: a blank line separates main deck from sideboard.
            if not saw_header and entries and board == "main":
                board = "side"
            continue
        if line.startswith(("//", "#", "http://", "https://", "www.")):
            continue
        key = line.rstrip(":").strip().lower()
        if key in _HEADERS:
            board, saw_header = _HEADERS[key], True
            continue
        if board is None:  # maybeboard: skip
            continue
        m = _LINE_RE.match(line)
        if not m:
            continue
        qty, name, set_code, number = m.groups()
        entries.append({"qty": int(qty or 1), "name": name.strip(), "set": set_code,
                        "number": number, "board": "side" if line.startswith("SB:") else board})
    return entries


def _front(name: str) -> str:
    """"Fire // Ice" (or "Fire/Ice") -> "Fire": Scryfall looks up two-part cards by their first name."""
    return re.split(r"\s*//?\s*", name)[0] or name


def import_decklist(decks: Decks, scryfall, deck_id: int, text: str) -> tuple[int, list[str]]:
    """Add a pasted decklist to a deck. Returns (cards added, names not found)."""
    cards, missing = look_up_decklist(scryfall, text)
    decks.add_cards(deck_id, cards)
    return sum(qty for _, qty, _ in cards), missing


def look_up_decklist(scryfall, text: str) -> tuple[list[tuple[dict, int, str]], list[str]]:
    """The cards of a pasted list: [(Scryfall card, quantity, board)], and the names not found."""
    entries = parse_decklist(text)
    idents = []
    for e in entries:
        if e["set"] and e["number"]:
            idents.append({"set": e["set"].lower(), "collector_number": e["number"]})
        elif e["set"]:
            idents.append({"name": _front(e["name"]), "set": e["set"].lower()})
        else:
            idents.append({"name": _front(e["name"])})
    found, _ = scryfall.collection(idents)

    by_name, by_print = {}, {}
    for card in found:
        names = [card["name"]] + [f["name"] for f in card.get("card_faces") or []]
        for n in names:
            by_name.setdefault(n.lower(), card)
        by_print[(card.get("set", ""), card.get("collector_number", ""))] = card

    cards, missing = [], []
    for e in entries:
        card = None
        if e["set"] and e["number"]:
            card = by_print.get((e["set"].lower(), e["number"]))
        card = card or by_name.get(e["name"].lower()) or by_name.get(_front(e["name"]).lower())
        if card:
            cards.append((card, e["qty"], e["board"]))
        else:
            missing.append(e["name"])
    return cards, missing
