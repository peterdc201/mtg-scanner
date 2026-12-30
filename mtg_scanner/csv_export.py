"""Export the collection as a CSV that another app imports: each app's own columns, names and
wording, as in that app's own exports (header names, set codes in upper or lower case, its
words for conditions, finishes and languages). Plain UTF-8 with LF line ends, as they write them.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

from .deckbox_sets import DECKBOX_SETS

# this app's conditions (the US scale: NM LP MP HP DMG) in each app's words
_US = {"NM": "Near Mint", "LP": "Lightly Played", "MP": "Moderately Played", "HP": "Heavily Played",
       "DMG": "Damaged"}
# the European (Cardmarket) scale, 7 steps: LP = Excellent, MP = Good, HP = Played
_EU_MANABOX = {"NM": "near_mint", "LP": "excellent", "MP": "good", "HP": "played", "DMG": "poor"}
_EU_DRAGONSHIELD = {"NM": "NearMint", "LP": "Excellent", "MP": "Good", "HP": "Played", "DMG": "Poor"}
_MOXFIELD = {"NM": "Near Mint", "LP": "Good (Lightly Played)", "MP": "Played", "HP": "Heavily Played",
             "DMG": "Damaged"}
_DECKBOX = {**_MOXFIELD, "DMG": "Poor"}
_ARCHIDEKT = {"NM": "NM", "LP": "LP", "MP": "MP", "HP": "HP", "DMG": "D"}
_TOPDECKED = {"NM": "near mint", "LP": "slightly played", "MP": "moderately played", "HP": "heavily played",
              "DMG": "damaged"}

# Scryfall's language codes in words
_WORDS = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese",
          "ja": "Japanese", "ko": "Korean", "ru": "Russian", "zhs": "Chinese", "zht": "Traditional Chinese",
          "he": "Hebrew", "la": "Latin", "grc": "Ancient Greek", "ar": "Arabic", "sa": "Sanskrit", "ph": "Phyrexian"}
_DS_WORDS = {**_WORDS, "zhs": "Simplified Chinese"}
_ARCHIDEKT_LANG = {"en": "EN", "es": "ES", "fr": "FR", "de": "DE", "it": "IT", "pt": "PT", "ja": "JP", "ko": "KR",
                   "ru": "RU", "zhs": "CS", "zht": "CT"}
_MANABOX_LANG = {"zhs": "zh_CN", "zht": "zh_TW"}


_HARMLESS = re.compile(r"[+-]\d+ [A-Za-z][A-Za-z' ,-]*")     # the card "+2 Mace": not a formula


def _safe(value):
    """Stop spreadsheet apps treating a cell as a formula (CSV injection). (A real card's name must
    stay as it is, or the other app can't find the card.)"""
    if isinstance(value, str) and _HARMLESS.fullmatch(value):
        return value
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _front(name: str) -> str:
    return name.split(" // ")[0]


def _two_faced(r) -> bool:
    """A card with a back picture (transform, modal): some apps want only its front name."""
    try:
        return bool(r["back_image_url"])
    except (IndexError, KeyError):
        return False


def _day(r) -> str:
    return str(r["added_at"] or "")[:10]


def _modified(r) -> str:
    try:
        return datetime.fromisoformat(str(r["updated_at"] or r["added_at"])).strftime("%Y-%m-%d %H:%M:%S.%f")
    except (TypeError, ValueError):
        return ""


def _price(r, currency: str) -> str:
    p = r["unit_price"]
    return f"{p:.2f}" if currency and p is not None else ""


def _lang(r) -> str:
    return r["lang"] or "en"


def _set(r) -> str:
    return r["set_code"] or ""


def _num(r) -> str:
    return r["collector_number"] or ""


def _manabox(r, cur):
    return [_safe(r["binder"]), "binder", _safe(r["name"]), _set(r).upper(), _safe(r["set_name"] or ""), _num(r),
            "foil" if r["foil"] else "normal", (r["rarity"] or "").lower(), r["quantity"], "", r["scryfall_id"],
            _price(r, cur), "false", "false", _EU_MANABOX.get(r["condition"], "near_mint"),
            _MANABOX_LANG.get(_lang(r), _lang(r)), cur if _price(r, cur) else ""]


def _moxfield(r, cur):
    return [r["quantity"], 0, _safe(r["name"]), _set(r).lower(), _MOXFIELD.get(r["condition"], "Near Mint"),
            _WORDS.get(_lang(r), "English"), "foil" if r["foil"] else "", "", _modified(r), _num(r), "False", "False",
            ""]                       # (purchase price: what was paid, which isn't known)


def _deckbox(r, cur):
    code = _set(r).lower()
    return [r["quantity"], 0, _safe(r["name"]), _safe(DECKBOX_SETS.get(code, r["set_name"] or "")), code, _num(r),
            _DECKBOX.get(r["condition"], "Near Mint"), _WORDS.get(_lang(r), "English"), "foil" if r["foil"] else "",
            "", "", "", "", "", "", "", "", "", "", "", "", "", "", r["scryfall_id"]]


def _tcgplayer(r, cur):
    return [r["quantity"], _safe(r["name"]), _safe(_front(r["name"])), _safe(r["set_name"] or ""), _num(r),
            _set(r).upper(), "Foil" if r["foil"] else "Normal", _US.get(r["condition"], "Near Mint"),
            _WORDS.get(_lang(r), "English"), (r["rarity"] or "").capitalize(), "", ""]


def _dragonshield(r, cur):
    name = _front(r["name"]) if _two_faced(r) else r["name"]        # (split and adventure cards: both names)
    return [_safe(r["binder"]), r["quantity"], 0, _safe(name), _set(r).upper(), _safe(r["set_name"] or ""), _num(r),
            _EU_DRAGONSHIELD.get(r["condition"], "NearMint"), "Foil" if r["foil"] else "Normal",
            _DS_WORDS.get(_lang(r), "English"), "0.00", _day(r), "", "", ""]


def _archidekt(r, cur):
    return [r["quantity"], _safe(r["name"]), "Foil" if r["foil"] else "Normal",
            _ARCHIDEKT.get(r["condition"], "NM"), _day(r), _ARCHIDEKT_LANG.get(_lang(r), "EN"), "",
            _safe(r["binder"]), _safe(r["set_name"] or ""), _set(r).lower(), "", r["scryfall_id"], _num(r)]


def _goldfish(r, cur):
    return [_safe(_front(r["name"])), _set(r).upper(), _safe(r["set_name"] or ""), r["quantity"],
            "foil" if r["foil"] else "regular", "", _num(r), r["scryfall_id"]]


def _topdecked(r, cur):
    return [r["quantity"], _safe(r["name"]), _set(r).lower(), _safe(r["set_name"] or ""), _num(r),
            "foil" if r["foil"] else "nonfoil", "", (r["rarity"] or "").lower(), r["scryfall_id"], "", "",
            _lang(r), "", "", "false", _TOPDECKED.get(r["condition"], "near mint"), "", ""]


class Format:
    def __init__(self, name, header, row, note="", quote_all=False, first_line=None):
        self.name, self.header, self.row, self.note = name, header, row, note
        self.quote_all, self.first_line = quote_all, first_line


FORMATS = [
    Format("ManaBox", ["Binder Name", "Binder Type", "Name", "Set code", "Set name", "Collector number", "Foil",
                       "Rarity", "Quantity", "ManaBox ID", "Scryfall ID", "Purchase price", "Misprint", "Altered",
                       "Condition", "Language", "Purchase price currency"], _manabox,
           "Also read by most other apps."),
    Format("Moxfield", ["Count", "Tradelist Count", "Name", "Edition", "Condition", "Language", "Foil", "Tags",
                        "Last Modified", "Collector Number", "Alter", "Proxy", "Purchase Price"], _moxfield,
           "Collection → Import → CSV.", quote_all=True),
    Format("Archidekt", ["Quantity", "Name", "Finish", "Condition", "Date Added", "Language", "Purchase Price",
                         "Tags", "Edition Name", "Edition Code", "Multiverse Id", "Scryfall ID", "Collector Number"],
           _archidekt, "Binders come in as tags."),
    Format("Deckbox", ["Count", "Tradelist Count", "Name", "Edition", "Edition Code", "Card Number", "Condition",
                       "Language", "Foil", "Signed", "Artist Proof", "Altered Art", "Misprint", "Promo", "Textless",
                       "Printing Id", "Printing Note", "Tags", "My Price", "Cost", "Rarity", "Price", "TcgPlayer ID",
                       "Scryfall ID"], _deckbox, "Sets under Deckbox's own names."),
    Format("TCGplayer", ["Quantity", "Name", "Simple Name", "Set", "Card Number", "Set Code", "Printing", "Condition",
                         "Language", "Rarity", "Product ID", "SKU"], _tcgplayer),
    Format("Dragon Shield", ["Folder Name", "Quantity", "Trade Quantity", "Card Name", "Set Code", "Set Name",
                             "Card Number", "Condition", "Printing", "Language", "Price Bought", "Date Bought", "LOW",
                             "MID", "MARKET"], _dragonshield, "Binders come in as folders.", first_line="sep=,"),
    Format("MTGGoldfish", ["Card", "Set ID", "Set Name", "Quantity", "Foil", "Variation", "Collector Number",
                           "Scryfall ID"], _goldfish, "No condition or language (MTGGoldfish keeps neither)."),
    Format("TopDecked", ["QUANTITY", "NAME", "SETCODE", "SETNAME", "COLLECTOR NUMBER", "FINISH", "PRICE", "RARITY",
                         "ID", "ACQUIRED DATE", "ACQUIRED PRICE", "LANG", "PRICE SALE", "SIGNING", "ALTERATION",
                         "CONDITION", "NOTES", "TAGS"], _topdecked),
]
BY_NAME = {f.name: f for f in FORMATS}

# what the CSV import calls a file -> the format to offer first when exporting
FROM_IMPORT = {"ManaBox": "ManaBox", "Moxfield": "Moxfield", "Deckbox": "Deckbox", "Moxfield or Deckbox": "Moxfield",
               "Dragon Shield": "Dragon Shield", "TCGplayer": "TCGplayer", "Archidekt": "Archidekt",
               "MTGGoldfish": "MTGGoldfish", "TopDecked": "TopDecked"}


def write(path: Path, rows, fmt: str = "ManaBox", currency: str = "") -> int:
    """Write the rows (Collection.list()) in an app's format. currency: "USD" / "EUR" for the
    prices that go in (other apps don't take MTGO tix). Returns the number of cards."""
    f = BY_NAME[fmt]
    currency = currency.upper() if currency.upper() in ("USD", "EUR") else ""
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as out:
        if f.first_line:
            out.write(f'"{f.first_line}"\n')
        w = csv.writer(out, lineterminator="\n", quoting=csv.QUOTE_ALL if f.quote_all else csv.QUOTE_MINIMAL)
        w.writerow(f.header)
        for r in rows:
            w.writerow(f.row(r, currency))
            n += r["quantity"]
    return n
