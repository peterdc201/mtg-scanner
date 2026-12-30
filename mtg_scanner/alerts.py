"""Price alerts: "tell me when this card goes above (or below) this price".

Checked after the daily price update. An alert goes off once, when the price crosses the line; it
goes off again only after the price has been back on the other side.
"""
from __future__ import annotations

from dataclasses import dataclass

ABOVE, BELOW = "above", "below"


@dataclass
class Alert:
    id: int
    scryfall_id: str
    name: str
    set_code: str
    number: str
    foil: bool
    direction: str
    amount: float
    currency: str            # what the amount is in
    market: str              # which market's price is watched (its label in the Prices menu)
    price: float | None      # the last price seen, in `currency`
    hit: bool                # the price is past the line
    seen: bool               # you've looked at it since it went off


def crossed(a: Alert, price: float) -> bool:
    return price >= a.amount if a.direction == ABOVE else price <= a.amount


def check(collection, scryfall) -> list[Alert]:
    """Look up the watched cards' prices. Returns the alerts that just went off."""
    alerts = collection.alerts()
    if not alerts:
        return []
    found, _ = scryfall.collection([{"id": i} for i in dict.fromkeys(a.scryfall_id for a in alerts)], patient=True)
    by_id = {c["id"]: c for c in found}
    fired = []
    for a in alerts:
        card = by_id.get(a.scryfall_id)
        price = collection.prices.price_in(card, a.foil, a.market, a.currency) if card else None
        if price is None:
            continue                          # (no price today: it stays as it is)
        now = crossed(a, price)
        just = now and not a.hit
        collection.alert_checked(a.id, price, now, seen=a.seen if now and a.hit else not now)
        if just:
            a.price, a.hit, a.seen = price, True, False
            fired.append(a)
    return fired
