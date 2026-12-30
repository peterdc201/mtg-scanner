"""Exporting the collection for other apps: each in that app's own layout and words (as in real
exports from those apps), and each read back by this app's import with nothing lost that the
format keeps."""
import pytest

from mtg_scanner import csv_export as E
from mtg_scanner import csv_import as C
from mtg_scanner.collection import Collection


def card(n, name, set_code, number, lang="en", rarity="rare", back=None, set_name=None):
    c = {"id": f"{n:08d}-1111-2222-3333-444444444444", "name": name, "set": set_code,
         "set_name": set_name or f"Set {set_code.upper()}", "collector_number": number, "lang": lang,
         "rarity": rarity, "type_line": "Instant", "prices": {"usd": "1.25"}, "finishes": ["nonfoil", "foil"]}
    if back:
        c["card_faces"] = [{"name": name.split(" // ")[0], "image_uris": {"normal": "f"}},
                           {"name": name.split(" // ")[1], "image_uris": {"normal": back}}]
    return c


CARDS = [  # (card, foil, quantity, condition, binder)
    (card(1, "Lightning Bolt", "m11", "149"), False, 3, "NM", "Main"),
    (card(2, "Boseiju, Who Endures", "neo", "266", lang="ja"), True, 1, "LP", "Trade"),
    (card(3, "Fire // Ice", "mh2", "290", lang="zhs"), False, 2, "MP", "Main"),
    (card(4, "Delver of Secrets // Insectile Aberration", "isd", "51", back="b.jpg"), False, 1, "HP", "Trade"),
    (card(5, "Shivan Dragon", "lea", "174", lang="de"), True, 1, "DMG", "Main"),
    (card(6, "Sol Ring", "afc", "42", set_name="Forgotten Realms Commander"), False, 1, "NM", "Main"),
    (card(7, "=HYPERLINK(\"x\")", "m11", "1"), False, 1, "NM", "Main"),        # a name that looks like a formula
]
# what each format keeps (beyond quantity, set and collector number)
KEEPS = {"ManaBox": "foil cond lang binder", "Moxfield": "foil cond lang", "Archidekt": "foil cond lang",
         "Deckbox": "foil cond lang", "TCGplayer": "foil cond lang", "Dragon Shield": "foil cond lang binder",
         "MTGGoldfish": "foil", "TopDecked": "foil cond lang"}
KIND = {"ManaBox": "ManaBox", "Moxfield": "Moxfield", "Archidekt": "Archidekt", "Deckbox": "Deckbox",
        "TCGplayer": "TCGplayer", "Dragon Shield": "Dragon Shield", "MTGGoldfish": "MTGGoldfish",
        "TopDecked": "TopDecked"}


@pytest.fixture
def col(tmp_path):
    c = Collection(tmp_path / "c.db")
    binders = {"Main": 1, "Trade": c.add_binder("Trade")}
    for cd, foil, qty, cond, binder in CARDS:
        c.add(cd, foil=foil, quantity=qty, condition=cond, binder_id=binders[binder])
    yield c
    c.db.close()


def test_every_app_is_offered():
    assert set(KEEPS) == set(E.BY_NAME)
    assert set(E.FROM_IMPORT.values()) <= set(E.BY_NAME)


@pytest.mark.parametrize("fmt", list(KEEPS))
def test_read_back(col, tmp_path, fmt):
    out = tmp_path / f"{fmt}.csv"
    assert col.export_csv(out, None, fmt) == 10
    raw = out.read_bytes()
    import csv
    table = [r for r in csv.reader(out.read_text(encoding="utf-8").splitlines()) if r != ["sep=,"]]
    assert {len(r) for r in table} == {len(E.BY_NAME[fmt].header)}           # no column out of place
    assert b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf")        # LF, no byte-order mark
    pf = C.read_csv(out)
    assert pf.kind == KIND[fmt]
    assert E.FROM_IMPORT[pf.kind] == fmt                                    # offered first next time
    assert pf.cards == 10 and len(pf.rows) == len(CARDS)
    got = {(r.set_code or "", r.number): r for r in pf.rows}
    keeps = KEEPS[fmt].split()
    for cd, foil, qty, cond, binder in CARDS:
        r = got[(cd["set"], cd["collector_number"])]
        assert r.qty == qty
        if "foil" in keeps:
            assert r.foil == foil, (fmt, cd["name"])
        if "cond" in keeps:
            assert r.condition == cond, (fmt, cd["name"])
        if "lang" in keeps:
            assert r.lang == cd["lang"], (fmt, cd["name"])
        if "binder" in keeps:
            assert r.binder == binder, (fmt, cd["name"])
    assert not any(r.name.startswith("=") for r in pf.rows)                # no formulas in a spreadsheet


def lines(path):
    return path.read_text(encoding="utf-8").split("\n")


def test_each_apps_own_words(col, tmp_path):
    p = tmp_path / "x.csv"
    col.export_csv(p, None, "ManaBox")
    assert "Fire // Ice,MH2," in p.read_text() and ",near_mint,en," in p.read_text() and ",zh_CN," in p.read_text()
    col.export_csv(p, None, "Moxfield")
    t = p.read_text()
    assert lines(p)[0].startswith('"Count","Tradelist Count","Name","Edition"')       # all in quotes
    assert '"Good (Lightly Played)","Japanese","foil"' in t and '"neo"' in t and '"Damaged"' in t
    col.export_csv(p, None, "Deckbox")
    t = p.read_text()
    assert "Adventures in the Forgotten Realms Commander,afc," in t                # Deckbox's own set name
    assert ",Poor,German,foil," in t
    col.export_csv(p, None, "TCGplayer")
    t = p.read_text()
    assert "Fire // Ice,Fire,Set MH2,290,MH2,Normal,Moderately Played,Chinese,Rare" in t
    col.export_csv(p, None, "Dragon Shield")
    assert lines(p)[0] == '"sep=,"'
    t = p.read_text()
    assert ",Delver of Secrets,ISD," in t and ",Fire // Ice,MH2," in t                 # front name: two-faced only
    assert ",Played,Normal,English," in t and ",Excellent,Foil,Japanese," in t
    col.export_csv(p, None, "Archidekt")
    assert ",Foil,D," in p.read_text() and ",JP," in p.read_text() and ",CS," in p.read_text()
    col.export_csv(p, None, "MTGGoldfish")
    assert "Fire,MH2,Set MH2,2,regular," in p.read_text() and ",LEA,Set LEA,1,foil," in p.read_text()


def test_one_binder(col, tmp_path):
    p = tmp_path / "trade.csv"
    trade = next(b["id"] for b in col.binders() if b["name"] == "Trade")
    assert col.export_csv(p, trade, "Moxfield") == 2
