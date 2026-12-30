"""Trade helper: two lists of scanned cards, yours and the other person's, and the difference.
Several trades can be open at once; each keeps its cards until it's finished or deleted."""
from __future__ import annotations

import json
from pathlib import Path

from .scan_list import ScanList

MINE, THEIRS = "Your cards", "Their cards"
SIDES = (MINE, THEIRS)


MAX_TRADES = 50


class Trade:
    def __init__(self, folder: Path, number: int = 1):
        n = "" if number == 1 else f"_{number}"       # (the first one's files are from before there were more)
        self.files = [Path(folder) / f"trade_{side}{n}.json" for side in ("yours", "theirs")]
        self.sides = {side: ScanList(f) for side, f in zip(SIDES, self.files)}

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


class Trades:
    """The open trades, by name. There's always at least one; `current` is the one showing."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "trades.json"
        self.names: dict[int, str] = {}
        self.number = 1
        self._load()
        self.current = Trade(self.folder, self.number)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        names = data.get("names") if isinstance(data, dict) else None
        for n, name in (names.items() if isinstance(names, dict) else ()):
            if n.isdecimal() and 1 <= int(n) < 1e6 and isinstance(name, str) and name.strip() \
                    and len(self.names) < MAX_TRADES:
                self.names[int(n)] = self._free(name.strip()[:40])
        if not self.names:
            self.names = {1: "Trade 1"}
        now = data.get("current") if isinstance(data, dict) else None
        self.number = now if isinstance(now, int) and now in self.names else next(iter(self.names))

    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"current": self.number, "names": self.names}), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass   # nosec B110 - the trades still work; only their names won't survive a restart

    def _free(self, name: str) -> str:
        """The name, with a number behind it if another trade has it."""
        out, n = name, 2
        while out in self.names.values():
            out, n = f"{name} ({n})", n + 1
        return out

    @property
    def name(self) -> str:
        return self.names[self.number]

    def switch(self, name: str) -> None:
        self.number = next((n for n, x in self.names.items() if x == name), self.number)
        self.current = Trade(self.folder, self.number)
        self._save()

    def new(self, name: str = "") -> bool:
        """Start another trade and show it. False: there are too many."""
        if len(self.names) >= MAX_TRADES:
            return False
        n = max(self.names) + 1
        self.names[n] = self._free(name.strip()[:40] or f"Trade {n}")
        self.number = n
        self.current = Trade(self.folder, n)
        self.current.clear()                          # (nothing left over from an older one)
        self._save()
        return True

    def rename(self, name: str) -> None:
        self.names[self.number] = ""
        self.names[self.number] = self._free(name.strip()[:40])
        self._save()

    def close(self) -> None:
        """The trade showing is finished or not wanted any more: the next one is shown."""
        self.current.clear()
        for f in self.current.files:
            f.unlink(missing_ok=True)
        del self.names[self.number]
        if not self.names:
            self.names = {1: "Trade 1"}
        self.number = max(self.names)
        self.current = Trade(self.folder, self.number)
        self._save()
