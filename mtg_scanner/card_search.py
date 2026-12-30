"""The card search: what's filled in on the Search tab, as a search Scryfall understands
(https://scryfall.com/docs/syntax)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .prices import Prices
from .tags import LOCAL_TAGS, TAGS

EXACTLY, INCLUDING, AT_MOST, FITS = "Exactly these", "These and others", "Only from these", "Fits this commander"
COLOUR_MODES = [AT_MOST, EXACTLY, INCLUDING, FITS]
_COLOUR_OP = {EXACTLY: "c=", INCLUDING: "c>=", AT_MOST: "c<=", FITS: "id<="}
ANY = "Any"
RARITIES = [ANY, "Common", "Uncommon", "Rare", "Mythic"]
FORMATS = [ANY, "Commander", "Standard", "Pioneer", "Modern", "Legacy", "Vintage", "Pauper"]
ROLES = [ANY, *sorted(t for t in TAGS if t not in LOCAL_TAGS)]
# shown -> (Scryfall's order, direction)
SORTS = {"Name": ("name", "asc"), "Most played": ("edhrec", "asc"), "Cheapest first": ("{market}", "asc"),
         "Dearest first": ("{market}", "desc"), "Cost": ("cmc", "asc"), "Newest first": ("released", "desc")}


class NotANumber(ValueError):
    """Something other than a number was typed where a number goes; str(e) is which box."""


@dataclass
class Filters:
    name: str = ""
    type: str = ""
    text: str = ""
    colours: str = ""                    # of WUBRG, or C for colourless
    colour_mode: str = AT_MOST
    cost_from: str = ""
    cost_to: str = ""
    price_from: str = ""                 # in the currency shown
    price_to: str = ""
    set: str = ""                        # its code or its name
    rarity: str = ANY
    format: str = ANY
    role: str = ANY


def _clean(text: str) -> str:
    """Typed text, without what would end the quotes around it."""
    return re.sub(r'["\\]', " ", text).strip()


def _words(key: str, text: str) -> list[str]:
    return [f'{key}:"{w}"' for w in _clean(text).split()]


def number(text: str, what: str) -> float | None:
    text = text.strip().replace(",", ".")
    if not text:
        return None
    if not re.fullmatch(r"\d{1,7}(\.\d{1,4})?", text):
        raise NotANumber(what)
    return float(text)


def set_code(text: str, sets: dict[str, dict]) -> str:
    """The code of a set typed by code or (part of its) name: the newest that fits; as typed if none does."""
    t = text.strip().lower()
    if not t or t in sets:
        return t
    fits = [s for s in sets.values() if t in (s.get("name") or "").lower()]
    exact = [s for s in fits if s["name"].lower() == t]
    # (the main set, not its tokens, promos or art cards)
    main = [s for s in fits if s.get("set_type") not in ("token", "promo", "memorabilia", "minigame", "alchemy")]
    best = max(exact or main or fits, key=lambda s: s.get("released_at") or "", default=None)
    return best["code"] if best else re.sub(r"[^a-z0-9]", "", t)


def query(f: Filters, prices: Prices, sets: dict[str, dict] | None = None) -> str:
    """The search, or "" when nothing is filled in."""
    q = [*_words("name", f.name), *_words("t", f.type)]
    if _clean(f.text):
        q.append(f'o:"{_clean(f.text)}"')
    colours = [c for c in "WUBRG" if c in f.colours]
    if colours:
        q.append(_COLOUR_OP.get(f.colour_mode, "c<=") + "".join(colours).lower())
    elif "C" in f.colours:
        q.append("id=c" if f.colour_mode == FITS else "c=c")
    for op, text in ((">=", f.cost_from), ("<=", f.cost_to)):
        n = number(text, "Cost")
        if n is not None:
            q.append(f"mv{op}{n:g}")
    for op, text in ((">=", f.price_from), ("<=", f.price_to)):
        n = number(text, "Price")
        if n is not None:
            q.append(f"{prices.market.key}{op}{to_market(n, prices):.2f}")
    if f.set.strip():
        q.append(f"s:{set_code(f.set, sets or {})}")
    if f.rarity != ANY:
        q.append(f"r:{f.rarity.lower()}")
    if f.format != ANY:
        q.append(f"f:{f.format.lower()}")
    if f.role in TAGS:
        q.append(f"otag:{TAGS[f.role]}")
    if not q:
        return ""
    return " ".join(q + ["game:mtgo" if prices.market.key == "tix" else "game:paper"])


def to_market(value: float, prices: Prices) -> float:
    """An amount in the currency shown -> in the market's own."""
    if prices.shown_currency == prices.market.currency:
        return value
    return value / (prices.rate() or 1.0)


def order(sort: str, prices: Prices) -> tuple[str, str]:
    key, direction = SORTS.get(sort, SORTS["Name"])
    return key.format(market=prices.market.key), direction
