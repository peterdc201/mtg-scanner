"""Which market's prices to show, and in which currency.

Scryfall reports three markets for every printing: TCGplayer (US dollars),
Cardmarket (euros) and Cardhoarder (Magic Online, in tix). We store all of them
and show the one you pick. Dollars and euros can be shown in another currency
using the European Central Bank's daily reference rates.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import requests

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
RATE_RE = re.compile(r"currency=['\"]([A-Z]{3})['\"]\s+rate=['\"]([0-9.]+)['\"]")
TIX = "tix"


@dataclass(frozen=True)
class Market:
    label: str        # shown in the menu
    short: str        # shown on price chips
    currency: str     # USD / EUR / tix
    col: str          # our database column (non-foil)
    foil_col: str     # our database column (foil); "" when the market has none
    key: str          # key in Scryfall's "prices"
    foil_key: str


MARKETS = [
    Market("TCGplayer (USD)", "TCGplayer", "USD", "price_usd", "price_usd_foil", "usd", "usd_foil"),
    Market("Cardmarket (EUR)", "Cardmarket", "EUR", "price_eur", "price_eur_foil", "eur", "eur_foil"),
    Market("Cardhoarder (MTGO, tix)", "Cardhoarder", TIX, "price_tix", "", "tix", ""),
]
BY_LABEL = {m.label: m for m in MARKETS}

# Currencies offered for display. (prefix, suffix, decimals)
CURRENCIES = {
    "USD": ("$", "", 2), "EUR": ("€", "", 2), "GBP": ("£", "", 2), "CAD": ("CA$", "", 2),
    "AUD": ("A$", "", 2), "NZD": ("NZ$", "", 2), "CHF": ("CHF ", "", 2), "JPY": ("¥", "", 0),
    "DKK": ("", " kr", 2), "SEK": ("", " kr", 2), "NOK": ("", " kr", 2), "PLN": ("", " zł", 2),
    "CZK": ("", " Kč", 0), "HUF": ("", " Ft", 0), "BRL": ("R$", "", 2), "MXN": ("MX$", "", 2),
}


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class Prices:
    """The chosen market and currency, plus exchange rates (per 1 EUR)."""

    def __init__(self, market: str = MARKETS[0].label, currency: str | None = None,
                 rates_file: Path | None = None):
        self.market = BY_LABEL.get(market, MARKETS[0])
        self.currency = currency if currency in CURRENCIES else self.market.currency
        self.rates_file = rates_file
        self.rates: dict[str, float] = {"EUR": 1.0}
        self.rates_date = ""
        self.listeners: list = []
        self._load_rates()

    # ------------------------------------------------------------ choosing
    def set_market(self, label: str) -> None:
        self.market = BY_LABEL.get(label, self.market)
        self._changed()

    def set_currency(self, code: str) -> None:
        if code in CURRENCIES:
            self.currency = code
            self._changed()

    def _changed(self) -> None:
        for fn in list(self.listeners):
            fn()

    @property
    def shown_currency(self) -> str:
        """The currency prices are actually shown in."""
        if self.market.currency == TIX:
            return TIX
        if self.currency != self.market.currency and self.rate() is None:
            return self.market.currency     # no exchange rate yet: show the market's own
        return self.currency

    @property
    def code(self) -> str:
        """Short column heading, e.g. USD, EUR, DKK, TIX."""
        return self.shown_currency.upper()

    # -------------------------------------------------------------- values
    def rate(self) -> float | None:
        """Multiply a market price by this to get the shown currency."""
        src, dst = self.market.currency, self.currency
        if src == TIX or src == dst:
            return 1.0
        a, b = self.rates.get(src), self.rates.get(dst)
        return b / a if a and b else None

    def convert(self, value: float | None) -> float | None:
        if value is None:
            return None
        if self.shown_currency == self.market.currency:
            return value
        return value * (self.rate() or 1.0)

    def row_price(self, row, foil: bool | None = None) -> float | None:
        """Market price of a stored card (dict or sqlite Row), foil price for foils."""
        r = dict(row)
        if foil is None:
            foil = bool(r.get("foil"))
        base = _num(r.get(self.market.col))
        if foil and self.market.foil_col:
            return _num(r.get(self.market.foil_col)) or base
        return base

    def card_prices(self, card: dict) -> tuple[float | None, float | None]:
        """(normal, foil) market prices of a Scryfall card."""
        p = card.get("prices") or {}
        return _num(p.get(self.market.key)), _num(p.get(self.market.foil_key)) if self.market.foil_key else None

    def price_in(self, card: dict, foil: bool, market: str, currency: str) -> float | None:
        """A Scryfall card's price in one market (by label), in one currency, whatever is chosen now."""
        m = BY_LABEL.get(market)
        if m is None:
            return None
        p = card.get("prices") or {}
        value = (_num(p.get(m.foil_key)) if foil and m.foil_key else None) or _num(p.get(m.key))
        if value is None or currency == m.currency:
            return value
        a, b = self.rates.get(m.currency), self.rates.get(currency)
        return value * b / a if a and b else None

    def sql_unit_price(self, alias: str = "c") -> str:
        """SQL for one copy's price in the chosen market (fixed column names only)."""
        m, a = self.market, (alias + "." if alias else "")
        if not m.foil_col:
            return f"{a}{m.col}"
        return f"CASE WHEN {a}foil=1 THEN COALESCE({a}{m.foil_col}, {a}{m.col}) ELSE {a}{m.col} END"

    # ---------------------------------------------------------- formatting
    def money(self, market_value: float | None, dash: str = "—") -> str:
        """Format a price given in the market's currency, converted for display."""
        if market_value is None:
            return dash
        return self.format(self.convert(market_value), self.shown_currency)

    def number(self, market_value: float | None, dash: str = "—") -> str:
        """Just the number, for table cells (the column heading names the currency)."""
        if market_value is None:
            return dash
        cur = self.shown_currency
        if cur == TIX:
            return f"{market_value:,.2f}"
        prefix, suffix, _ = CURRENCIES.get(cur, ("", "", 2))
        text = self.format(self.convert(market_value), cur)
        return text[len(prefix):len(text) - len(suffix)]

    @staticmethod
    def format(value: float, currency: str) -> str:
        if currency == TIX:
            return f"{value:,.2f} tix"
        prefix, suffix, dec = CURRENCIES.get(currency, ("", " " + currency, 2))
        text = f"{value:,.{dec}f}"
        if suffix:   # European style for kr, zł ...: 1.234,56 kr
            text = text.replace(",", " ").replace(".", ",").replace(" ", ".")
        return f"{prefix}{text}{suffix}"

    # ------------------------------------------------------- exchange rates
    def _load_rates(self) -> None:
        try:
            data = json.loads(self.rates_file.read_text()) if self.rates_file else {}
        except (OSError, ValueError):
            data = {}
        rates = data.get("rates") if isinstance(data, dict) else None
        if isinstance(rates, dict):
            clean = {k: float(v) for k, v in rates.items()
                     if isinstance(k, str) and len(k) == 3 and isinstance(v, (int, float)) and v > 0}
            if clean:
                self.rates = {"EUR": 1.0, **clean}
                self.rates_date = str(data.get("date", ""))[:10]

    def rates_fresh(self) -> bool:
        return self.rates_date == date.today().isoformat() and len(self.rates) > 1

    def update_rates(self, session: requests.Session | None = None, url: str = ECB_URL) -> bool:
        """Fetch today's ECB reference rates. Returns True if we have rates afterwards."""
        try:
            resp = (session or requests).get(url, timeout=15)
            resp.raise_for_status()
            text = resp.text[:200_000]
        except requests.RequestException:
            return len(self.rates) > 1
        rates = {c: float(v) for c, v in RATE_RE.findall(text) if float(v) > 0}
        if not rates:
            return len(self.rates) > 1
        self.rates = {"EUR": 1.0, **rates}
        self.rates_date = date.today().isoformat()
        if self.rates_file:
            try:
                self.rates_file.write_text(json.dumps({"date": self.rates_date, "rates": rates}))
            except OSError:
                pass   # nosec B110 - only a cache; we fetch again next start
        return True

    def update_rates_async(self, done=None) -> None:
        def work():
            ok = self.update_rates()
            if done:
                done(ok)
        threading.Thread(target=work, daemon=True).start()
