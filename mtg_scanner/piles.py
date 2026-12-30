"""Sorting helper: which pile does a scanned card go on?"""
from __future__ import annotations

OFF, PRICE, COLOUR, KIND, RARITY, SET, LETTER = ("Off", "Price", "Colour", "Card type", "Rarity", "Set", "First letter")
RULES = [OFF, PRICE, COLOUR, KIND, RARITY, SET, LETTER]
_COLOURS = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green"}
_KINDS = ("Land", "Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment")
NEEDS_PRINTING = {PRICE, RARITY, SET}        # (known only once the set is)


def pile_for(card: dict, rule: str, price: float | None = None, limit: float = 1.0, money=str) -> str:
    """The pile's name, e.g. "Over $2.00", "Blue", "Creature", "M11"; "" when sorting is off.
    price: the card's (foil or not), in the currency shown, like limit; money: how to write limit."""
    faces = card.get("card_faces") or [{}]
    kind = (card.get("type_line") or faces[0].get("type_line") or "").split(" // ")[0]
    if rule == PRICE:
        if price is None:
            return "No price"
        return f"{money(limit)} or more" if price >= limit else f"Under {money(limit)}"
    if rule == COLOUR:
        if "Land" in kind:
            return "Land"
        colours = card.get("colors")
        if colours is None:
            colours = faces[0].get("colors") or []
        return _COLOURS.get(colours[0], "Colourless") if len(colours) == 1 else "Multicolour" if colours else "Colourless"
    if rule == KIND:
        return next((k for k in _KINDS if k in kind), "Other")
    if rule == RARITY:
        return (card.get("rarity") or "Unknown").capitalize()
    if rule == SET:
        return (card.get("set") or "?").upper()
    if rule == LETTER:
        return next((ch.upper() for ch in card.get("name", "") if ch.isalnum()), "?")
    return ""
