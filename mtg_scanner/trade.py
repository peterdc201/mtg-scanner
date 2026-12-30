"""Trade helper: two lists of scanned cards, yours and the other person's, and the difference."""
from __future__ import annotations

from pathlib import Path

from .scan_list import ScanList

MINE, THEIRS = "Your cards", "Their cards"
SIDES = (MINE, THEIRS)


class Trade:
    def __init__(self, folder: Path):
        self.sides = {MINE: ScanList(Path(folder) / "trade_yours.json"),
                      THEIRS: ScanList(Path(folder) / "trade_theirs.json")}

    def __len__(self) -> int:
        return sum(len(s) for s in self.sides.values())

    def value(self, side: str, price_of) -> tuple[float, int]:
        """(total, copies without a price). price_of(entry) gives one copy's price or None."""
        total, unknown = 0.0, 0
        for e in self.sides[side].entries:
            p = price_of(e)
            if p is None:
                unknown += e.quantity
            else:
                total += p * e.quantity
        return total, unknown

    def finish(self, collection, binder_id: int) -> list[str]:
        """The trade is done: your cards leave the collection, theirs go into the binder, as one
        step to undo. Returns your cards that weren't in the collection ("2x Sol Ring")."""
        not_found = []
        with collection.step("the trade"):
            for e in self.sides[MINE].entries:
                left = collection.take_out(e.card.get("id", ""), e.foil, e.condition, e.quantity)
                if left:
                    not_found.append(f"{left}× {e.name}{' (foil)' if e.foil else ''}")
            theirs = [(e.card, e.foil, e.quantity, e.condition, binder_id) for e in self.sides[THEIRS].entries]
            if theirs:
                collection.add_many(theirs)
        self.clear()
        return not_found

    def clear(self) -> None:
        for s in self.sides.values():
            s.clear()
