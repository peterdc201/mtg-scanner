"""Import a collection from another app's CSV export.

Understands ManaBox, Moxfield, Deckbox, Dragon Shield, TCGplayer, Archidekt, Delver Lens style
exports and this app's own, plus most hand-made sheets with a name column. Columns are found
by their header names, so their order doesn't matter.

Cards are looked up on Scryfall by the most exact thing the file has: Scryfall ID, then set +
collector number, then name + set, then name only.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from .deckbox_sets import DECKBOX_SETS
from .scryfall import LANGUAGE_CODES, has_prices as _has_prices, with_english_prices

MAX_BYTES = 25 * 1024 * 1024
MAX_ROWS = 100_000

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SET = re.compile(r"^[A-Za-z0-9]{2,6}$")
_NUMBER = re.compile(r"^[A-Za-z0-9★\-]{1,10}$")

# header (lower-case, letters and digits only) -> field. First match in this order wins.
COLUMNS = {
    "qty": ["quantity", "count", "qty", "amount", "havecount", "totalqty", "anzahl", "menge", "quantite", "cantidad", "quantita"],
    "name": ["simplename", "name", "cardname", "card", "productname", "cardtitle", "nom", "nombre", "nome", "kartenname"],
    "set": ["setcode", "editioncode", "edition", "setid", "set", "expansioncode", "expansion"],
    "set_name": ["setname", "editionname", "expansionname"],
    "number": ["collectornumber", "cardnumber", "number", "collectorsnumber", "collector", "no", "nummer", "numero", "nr"],
    "scryfall_id": ["scryfallid", "scryfalluuid", "scryfallcardid"],
    "foil": ["foil", "printing", "finish", "isfoil", "foiled"],
    "condition": ["condition", "cond"],
    "lang": ["language", "lang", "languagecode"],
    "binder": ["bindername", "foldername", "binder", "folder", "list", "location"],
    "binder_type": ["bindertype", "foldertype"],
}

LANGS = LANGUAGE_CODES


@dataclass
class Row:
    qty: int
    name: str = ""
    set_code: str = ""
    set_name: str = ""
    number: str = ""
    scryfall_id: str = ""
    foil: bool = False
    condition: str = "NM"
    lang: str = "en"
    binder: str = ""
    line: int = 0


@dataclass
class ParsedFile:
    kind: str                          # e.g. "ManaBox"
    rows: list[Row]
    skipped: int = 0                   # rows without a card, or wish lists
    skipped_lists: int = 0
    binders: list[str] = field(default_factory=list)

    @property
    def cards(self) -> int:
        return sum(r.qty for r in self.rows)


class ImportError_(Exception):
    """Something the user can read: why the file can't be imported."""


def _key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (header or "").lower())


def _kind(keys: set[str]) -> str:
    if "manaboxid" in keys:
        return "ManaBox"
    if "tradelistcount" in keys and "edition" in keys:
        if keys & {"lastmodified", "alter", "proxy"}:
            return "Moxfield"
        if keys & {"cardnumber", "myprice", "signed", "editioncode", "textless"}:
            return "Deckbox"
        return "Moxfield or Deckbox"
    if "foldername" in keys:
        return "Dragon Shield"
    if "simplename" in keys or ("productid" in keys and "sku" in keys):
        return "TCGplayer"
    if "editioncode" in keys and "finish" in keys:
        return "Archidekt"
    if "setid" in keys and "card" in keys:
        return "MTGGoldfish"
    if "acquireddate" in keys or "acquiredprice" in keys:
        return "TopDecked"
    if "scryfallid" in keys:
        return "Scryfall-based"
    return "CSV"


def condition_code(text: str, kind: str = "") -> str:
    """Turn any app's condition into NM / LP / MP / HP / DMG."""
    t = _key(text)
    if not t:
        return "NM"
    if t in ("m", "mint", "nm", "nearmint", "nmm", "nearmintmint"):
        return "NM"
    if t in ("lp", "lightlyplayed", "goodlightlyplayed", "ex", "excellent", "sp", "slightlyplayed"):
        return "LP"
    if t in ("mp", "moderatelyplayed", "good", "gd", "lightplayed"):    # Cardmarket "light played" = TCG MP
        return "MP"
    if t == "played":            # Cardmarket's Played is heavily played; Deckbox's is moderately
        return "HP" if kind in ("ManaBox", "Dragon Shield") else "MP"
    if t in ("hp", "heavilyplayed", "pl"):
        return "HP"
    if t in ("dmg", "d", "damaged", "poor", "po"):
        return "DMG"
    return "NM"


def _is_foil(text: str) -> bool:
    t = _key(text)
    return t in ("foil", "etched", "etchedfoil", "true", "yes", "y", "1", "x", "foiled", "f")


def _qty(text: str) -> int:
    try:
        n = int(float((text or "1").strip() or 1))
    except ValueError:
        return 0
    return n if 0 < n <= 100_000 else 0


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_csv(path: Path) -> ParsedFile:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ImportError_("That file is too big for a collection export (over 25 MB).")
    text = _decode(path.read_bytes())
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if len(rows) > MAX_ROWS:
        raise ImportError_(f"That file has more than {MAX_ROWS:,} rows.")
    # the header is the first of the top rows that has a card-name column
    head_at, cols = None, {}
    for i, row in enumerate(rows[:10]):
        keys = [_key(h) for h in row]
        found = {}
        for fld, names in COLUMNS.items():
            for n in names:
                if n in keys:
                    found[fld] = keys.index(n)
                    break
        if "name" in found or "scryfall_id" in found:
            head_at, cols = i, found
            break
    if head_at is None:
        raise ImportError_("Couldn't find a card name column. The first row should have headings such as "
                           "Name, Quantity, Set code.")
    kind = _kind({_key(h) for h in rows[head_at]})

    def get(row, fld):
        i = cols.get(fld)
        text = row[i].strip() if i is not None and i < len(row) else ""
        # ("'+2 Mace": the ' is only there to keep spreadsheets from reading it as a formula)
        return text[1:] if re.match(r"'[+-]\d", text) else text

    out, skipped, lists, binders = [], 0, 0, []
    for n, row in enumerate(rows[head_at + 1:], start=head_at + 2):
        if not any(c.strip() for c in row):
            continue
        if get(row, "binder_type").lower() in ("list", "wishlist", "wish list"):
            lists += 1
            continue
        name, sid = get(row, "name"), get(row, "scryfall_id").lower()
        qty = _qty(get(row, "qty")) if "qty" in cols else 1
        if not qty or not (name or _UUID.match(sid)):
            skipped += 1
            continue
        set_code, set_name = get(row, "set"), get(row, "set_name")
        if set_code and not _SET.match(set_code):       # a set's name in the set column (Deckbox, TCGplayer)
            set_name, set_code = set_name or set_code, ""
        number = get(row, "number").lstrip("#")
        lang_raw = _key(get(row, "lang"))
        r = Row(qty=qty, name=name[:200], set_code=set_code.lower(), set_name=set_name[:100],
                number=number if _NUMBER.match(number) else "", scryfall_id=sid if _UUID.match(sid) else "",
                foil=_is_foil(get(row, "foil")), condition=condition_code(get(row, "condition"), kind),
                lang=LANGS.get(lang_raw, "en"), binder=get(row, "binder")[:60], line=n)
        if r.binder and r.binder not in binders:
            binders.append(r.binder)
        out.append(r)
    return ParsedFile(kind, out, skipped, lists, binders)


# ------------------------------------------------------------------ lookup
def _names(card: dict) -> set[str]:
    names = {card.get("name", "").lower()}
    names.update(f.get("name", "").lower() for f in card.get("card_faces") or [])
    return names


def _name_ok(card: dict, name: str) -> bool:
    """Does the file's name fit this card? (either face of a double-faced card counts)"""
    return name in _names(card) or card.get("name", "").lower().startswith(name + " //")


def resolve(parsed: ParsedFile, scryfall, progress=None) -> tuple[list[tuple[Row, dict]], list[Row]]:
    """Find each row's card on Scryfall. Returns ([(row, card)], rows not found)."""
    set_codes: dict[str, str] = {}
    if any(r.set_name and not r.set_code for r in parsed.rows):
        try:
            data = scryfall._json("/sets") or {}
            set_codes = {s["name"].lower(): s["code"] for s in data.get("data", [])}
        except Exception:  # nosec B110 - set names are only a help; names alone still work
            set_codes = {}
        # Deckbox's own names for some sets
        set_codes.update({name.lower(): code for code, name in DECKBOX_SETS.items()})

    def ident(r: Row):
        code = r.set_code or set_codes.get(r.set_name.lower(), "")
        if r.scryfall_id:
            return ("id", r.scryfall_id), {"id": r.scryfall_id}
        if code and r.number:
            return ("num", code, r.number.lower()), {"set": code, "collector_number": r.number}
        if code and r.name:
            return ("nameset", r.name.lower(), code), {"name": r.name, "set": code}
        return ("name", r.name.lower()), {"name": r.name}

    wanted: dict[tuple, dict] = {}
    for r in parsed.rows:
        key, body = ident(r)
        wanted.setdefault(key, body)
    keys = list(wanted)
    found: dict[tuple, dict] = {}
    for start in range(0, len(keys), 75):
        batch = keys[start:start + 75]
        cards, _missing = scryfall.collection([wanted[k] for k in batch], patient=True)
        by_id = {c["id"]: c for c in cards}
        by_num = {(c.get("set", ""), str(c.get("collector_number", "")).lower()): c for c in cards}
        for k in batch:
            card = None
            if k[0] == "id":
                card = by_id.get(k[1])
            elif k[0] == "num":
                card = by_num.get((k[1], k[2]))
            else:
                card = next((c for c in cards if _name_ok(c, k[1]) and (k[0] == "name" or c.get("set") == k[2])),
                            None)
            if card:
                found[k] = card
        if progress:
            progress(min(start + 75, len(keys)), len(keys))

    # name lookups that failed with a set: try the name alone (wrong or odd set codes)
    retry = [k for k in keys if k not in found and k[0] == "nameset"]
    if retry:
        cards, _ = scryfall.collection([{"name": wanted[k]["name"]} for k in retry], patient=True)
        for k in retry:
            card = next((c for c in cards if _name_ok(c, k[1])), None)
            if card:
                found[k] = card

    done, missing = [], []
    foreign: dict[tuple, dict | None] = {}
    for r in parsed.rows:
        key, _ = ident(r)
        card = found.get(key)
        if not card:
            missing.append(r)
            continue
        if card.get("lang", "en") != "en" and not _has_prices(card):
            # found straight away in another language (by its Scryfall ID): borrow the English prices
            ek = (card.get("set"), card.get("collector_number"), "en")
            if ek not in foreign:
                try:
                    foreign[ek] = scryfall.by_set_number(card["set"], card["collector_number"])
                except Exception:
                    foreign[ek] = None
            if foreign[ek]:
                card = with_english_prices(card, foreign[ek])
        elif r.lang != "en" and card.get("lang", "en") != r.lang:
            # the same printing in the file's language, when Scryfall has it
            fk = (card.get("set"), card.get("collector_number"), r.lang)
            if fk not in foreign:
                try:
                    foreign[fk] = scryfall.by_set_number(card["set"], card["collector_number"], r.lang)
                except Exception:
                    foreign[fk] = None
            alt = foreign[fk]
            if alt and alt.get("lang") == r.lang:
                card = with_english_prices(alt, card)
            else:
                card = {**card, "lang": r.lang}
        done.append((r, card))
    return done, missing


def import_into(collection, resolved: list[tuple[Row, dict]], binder_id: int | None) -> int:
    """Add the cards. binder_id None = use each row's binder from the file (made if needed)."""
    ids: dict[str, int] = {}
    if binder_id is None:
        existing = {b["name"].lower(): b["id"] for b in collection.binders()}
        for r, _ in resolved:
            name = r.binder or "Main"
            if name.lower() not in existing:
                existing[name.lower()] = collection.add_binder(name)
            ids[r.binder] = existing[name.lower()]
    items = [(card, r.foil, r.qty, r.condition, binder_id if binder_id is not None else ids[r.binder])
             for r, card in resolved]
    collection.add_many(items)
    return sum(r.qty for r, _ in resolved)
