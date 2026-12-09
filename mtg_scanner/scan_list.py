"""Cards scanned in "Keep scanning" mode, waiting to be checked and added.

The list is saved to a small file after every change, so it survives closing
the app (or a crash) until you add the cards to your collection or clear it.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_ENTRIES = 5000
CONFIDENCE = ("high", "medium", "low")

# The parts of a Scryfall card we need to show it and add it to the collection.
KEEP_KEYS = ("id", "oracle_id", "name", "printed_name", "lang", "layout", "set", "set_name", "collector_number",
             "rarity", "mana_cost", "type_line", "oracle_text", "keywords", "colors", "color_identity", "cmc",
             "power", "toughness", "loyalty", "prices", "image_uris", "card_faces", "scryfall_uri",
             "prints_search_uri", "released_at", "finishes")


def slim(card: dict) -> dict:
    return {k: card[k] for k in KEEP_KEYS if k in card}


@dataclass
class Entry:
    id: int
    card: dict
    quantity: int = 1
    foil: bool = False
    condition: str = "NM"
    confidence: str = "high"     # lowest confidence of the scans merged into this entry
    added_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def name(self) -> str:
        return self.card.get("name", "")

    @property
    def unsure(self) -> bool:
        return self.confidence != "high"

    def same_as(self, other: "Entry") -> bool:
        return (self.card.get("id"), self.foil, self.condition) == (other.card.get("id"), other.foil, other.condition)


class ScanList:
    def __init__(self, path: Path | None):
        self.path = path
        self.entries: list[Entry] = []
        self._next = 1
        self._load()

    # --------------------------------------------------------------- reading
    def __len__(self) -> int:
        return len(self.entries)

    @property
    def copies(self) -> int:
        return sum(e.quantity for e in self.entries)

    def get(self, entry_id: int) -> Entry | None:
        return next((e for e in self.entries if e.id == entry_id), None)

    # --------------------------------------------------------------- changing
    def add(self, card: dict, foil: bool = False, condition: str = "NM", confidence: str = "high",
            quantity: int = 1) -> Entry:
        """Add a scanned card. The same printing/foil/condition stacks onto one entry."""
        new = Entry(0, slim(card), max(1, quantity), bool(foil), condition,
                    confidence if confidence in CONFIDENCE else "low")
        for e in self.entries:
            if e.same_as(new):
                e.quantity += new.quantity
                e.confidence = _lowest(e.confidence, new.confidence)
                e.added_at = new.added_at
                self.entries.remove(e)
                self.entries.append(e)          # most recent at the end
                self.save()
                return e
        if len(self.entries) >= MAX_ENTRIES:
            raise ValueError("The scan list is full. Add these cards to your collection first.")
        new.id = self._next
        self._next += 1
        self.entries.append(new)
        self.save()
        return new

    def set_quantity(self, entry_id: int, quantity: int) -> None:
        e = self.get(entry_id)
        if e is None:
            return
        if quantity <= 0:
            self.entries.remove(e)
        else:
            e.quantity = quantity
        self.save()

    def bump(self, entry_id: int, delta: int) -> None:
        e = self.get(entry_id)
        if e:
            self.set_quantity(entry_id, e.quantity + delta)

    def remove(self, entry_id: int) -> None:
        self.set_quantity(entry_id, 0)

    def update(self, entry_id: int, card: dict | None = None, foil: bool | None = None) -> Entry | None:
        """Fix an entry: another card or printing, or foil on/off. Merges with an identical entry."""
        e = self.get(entry_id)
        if e is None:
            return None
        if card is not None:
            e.card = slim(card)
            e.confidence = "high"           # you checked it yourself
        if foil is not None:
            e.foil = bool(foil)
        twin = next((o for o in self.entries if o is not e and o.same_as(e)), None)
        if twin:
            twin.quantity += e.quantity
            twin.confidence = _lowest(twin.confidence, e.confidence) if card is None else twin.confidence
            self.entries.remove(e)
            e = twin
        self.save()
        return e

    def mark_checked(self, entry_id: int) -> None:
        e = self.get(entry_id)
        if e and e.unsure:
            e.confidence = "high"
            self.save()

    def clear(self) -> None:
        self.entries.clear()
        self.save()

    def add_all_to(self, collection, binder_id: int) -> int:
        """Put every card into the collection, then empty the list. Returns copies added."""
        n = 0
        for e in list(self.entries):
            collection.add(e.card, foil=e.foil, quantity=e.quantity, condition=e.condition, binder_id=binder_id)
            n += e.quantity
            self.entries.remove(e)
            self.save()                    # if something fails halfway, what's added is gone from the list
        return n

    # --------------------------------------------------------------- storage
    def save(self) -> None:
        if not self.path:
            return
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": 1, "entries": [asdict(e) for e in self.entries]}),
                           encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass   # nosec B110 - the list still works in memory; it just won't survive a restart

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in (data.get("entries") if isinstance(data, dict) else None) or []:
            e = _entry_from(raw)
            if e is not None and len(self.entries) < MAX_ENTRIES:
                e.id = self._next
                self._next += 1
                self.entries.append(e)


def _lowest(a: str, b: str) -> str:
    order = {c: i for i, c in enumerate(CONFIDENCE)}
    return a if order.get(a, 2) >= order.get(b, 2) else b


def _entry_from(raw) -> Entry | None:
    """Rebuild an entry from the saved file, ignoring anything that doesn't look right."""
    if not isinstance(raw, dict) or not isinstance(raw.get("card"), dict):
        return None
    card = slim(raw["card"])
    if not UUID_RE.match(str(card.get("id", ""))) or not isinstance(card.get("name"), str):
        return None
    try:
        qty = int(raw.get("quantity", 1))
    except (TypeError, ValueError):
        return None
    if not 1 <= qty <= 10000:
        return None
    cond = raw.get("condition") if raw.get("condition") in ("NM", "LP", "MP", "HP", "DMG") else "NM"
    conf = raw.get("confidence") if raw.get("confidence") in CONFIDENCE else "low"
    return Entry(0, card, qty, bool(raw.get("foil")), cond, conf, str(raw.get("added_at", ""))[:19])
