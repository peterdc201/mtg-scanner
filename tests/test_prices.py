"""Price markets and currency conversion (with a pretend ECB rates feed)."""
import json

from conftest import DATA

from mtg_scanner.prices import MARKETS, Prices


def test_currencies(server, tmp_path):
    feed = server({("GET", "/ecb.xml"): lambda body, h: (200, (DATA / "ecb.xml").read_bytes())})
    rates = tmp_path / "rates.json"
    p = Prices("Cardmarket (EUR)", "DKK", rates_file=rates)
    assert p.code == "EUR" and p.money(2.5) == "€2.50"           # no rates yet: shown in euros
    assert p.update_rates(url=feed.url + "/ecb.xml") and abs(p.rates["DKK"] - 7.46) < 1e-9
    assert p.money(1000) == "7.460,00 kr"
    p.set_currency("USD")
    assert p.money(10) == "$10.50"
    p.set_market("TCGplayer (USD)")
    p.set_currency("JPY")
    assert p.money(10.5) == "¥1,601"
    p.set_market("Cardhoarder (MTGO, tix)")
    assert p.money(3) == "3.00 tix" and p.code == "TIX"
    assert json.loads(rates.read_text())["rates"]["DKK"] == 7.46
    assert Prices("Cardmarket (EUR)", "DKK", rates_file=rates).code == "DKK"     # cached for next start


def test_bad_rates_files_and_offline(tmp_path):
    rates = tmp_path / "rates.json"
    rates.write_text('{"rates": {"DKK": "lots", "X": 5, "SEK": -1}}')
    assert Prices("Cardmarket (EUR)", "DKK", rates_file=rates).rates == {"EUR": 1.0}
    rates.write_text("not json")
    assert Prices(rates_file=rates).rates == {"EUR": 1.0}
    assert Prices(rates_file=None).update_rates(url="http://127.0.0.1:9/x") is False


def test_row_prices_and_fallbacks():
    row = {"foil": 1, "price_usd": 1.0, "price_usd_foil": 3.0, "price_eur": 0.8, "price_eur_foil": None,
           "price_tix": 0.02}
    assert Prices("Cardmarket (EUR)").row_price(row) == 0.8          # no foil price: normal price
    t = Prices("TCGplayer (USD)")
    assert t.row_price(row) == 3.0 and t.row_price(row, foil=False) == 1.0
    assert Prices("Bogus").market is MARKETS[0]
    assert Prices("Cardmarket (EUR)", "XXX").currency == "EUR"
