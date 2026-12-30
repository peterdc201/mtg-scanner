"""Set completion: how much of each set you own, and what's missing."""
from __future__ import annotations

import re
from dataclasses import dataclass

SETS_URL = "https://api.scryfall.com/sets"


@dataclass
class SetProgress:
    code: str
    name: str
    owned: int            # different cards of the main set you own
    total: int            # cards in the main set (0: not known)
    extras: int           # other cards you own of it (showcase, extended art, promos ...)
    released: str = ""

    @property
    def percent(self) -> float:
        return 100 * self.owned / self.total if self.total else 0.0


def main_size(info: dict) -> int:
    """Cards in the main set: the number printed on the cards (…/269), or all of them."""
    return int(info.get("printed_size") or info.get("card_count") or 0)


def in_main_set(number: str, info: dict) -> bool:
    if not info.get("printed_size"):
        return True
    m = re.fullmatch(r"(\d+)", number or "")
    return bool(m) and 1 <= int(m.group(1)) <= int(info["printed_size"])


def progress(collection, sets: dict[str, dict]) -> list[SetProgress]:
    """Every set you own a card of, the most complete first. sets: {code: Scryfall's set}."""
    owned: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for code, name, number in collection.owned_numbers():
        owned.setdefault(code.lower(), set()).add(number)
        names[code.lower()] = name or code
    out = []
    for code, numbers in owned.items():
        info = sets.get(code) or {}
        main = {n for n in numbers if in_main_set(n, info)}
        out.append(SetProgress(code, info.get("name") or names[code], len(main), main_size(info),
                               len(numbers) - len(main), info.get("released_at") or ""))
    return sorted(out, key=lambda s: (-s.percent, -s.owned, s.name))


def missing(collection, scryfall, info: dict, everything: bool = False) -> list[dict]:
    """The set's cards you don't own (any condition, foil or not), in order of number."""
    have = {n for code, _, n in collection.owned_numbers() if code.lower() == info["code"]}
    return [c for c in scryfall.set_cards(info["code"])
            if c.get("collector_number") not in have
            and (everything or in_main_set(c.get("collector_number", ""), info))]


def shopping_list(cards: list[dict]) -> str:
    return "\n".join(f"1 {c['name'].split(' // ')[0]} ({c.get('set', '').upper()}) {c.get('collector_number', '')}"
                     for c in cards)
