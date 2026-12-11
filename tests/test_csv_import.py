"""Reading collection files from other apps, and finding the cards on Scryfall (pretend)."""
import pytest

from mtg_scanner import csv_import as C
from mtg_scanner.collection import Collection

ID1 = "11111111-1111-1111-1111-111111111111"
CARDS = {
    ("lea", "161"): {"id": ID1, "name": "Lightning Bolt", "set": "lea", "collector_number": "161", "lang": "en",
                     "prices": {"usd": "500"}},
    ("m11", "149"): {"id": "22222222-2222-2222-2222-222222222222", "name": "Lightning Bolt", "set": "m11",
                     "collector_number": "149", "lang": "en", "prices": {"usd": "2"}},
    ("neo", "266"): {"id": "33333333-3333-3333-3333-333333333333", "name": "Boseiju, Who Endures", "set": "neo",
                     "collector_number": "266", "lang": "en", "prices": {"usd": "20"}},
    ("znr", "90"): {"id": "44444444-4444-4444-4444-444444444444",
                    "name": "Agadeem's Awakening // Agadeem, the Undercrypt", "set": "znr", "collector_number": "90",
                    "lang": "en", "card_faces": [{"name": "Agadeem's Awakening"}, {"name": "Agadeem, the Undercrypt"}],
                    "prices": {"usd": "5"}},
}
CARDS["fr"] = {**CARDS[("neo", "266")], "id": "55555555-5555-5555-5555-555555555555", "lang": "fr",
               "prices": {"usd": None}}      # a French printing Scryfall has no price for


class FakeScryfall:
    calls = 0

    def _json(self, path):
        return {"data": [{"name": "Magic 2011", "code": "m11"}, {"name": "Kamigawa: Neon Dynasty", "code": "neo"}]}

    def collection(self, ids, patient=False):
        FakeScryfall.calls += 1
        assert len(ids) <= 75
        out = []
        for i in ids:
            for c in CARDS.values():
                if ("id" in i and i["id"] == c["id"]) or \
                   ("collector_number" in i and (i["set"], i["collector_number"]) == (c["set"], c["collector_number"])) or \
                   ("name" in i and C._name_ok(c, i["name"].lower()) and ("set" not in i or i["set"] == c["set"])):
                    out.append(c)
                    break
        return out, []

    def by_set_number(self, s, n, lang=None):
        c = next(c for c in CARDS.values() if c["set"] == s and c["lang"] == "en")
        if not lang:
            return c
        return {**c, "id": "55555555-5555-5555-5555-555555555555", "lang": lang, "prices": {"usd": None}}


def write(tmp_path, name, text, enc="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(enc))
    return p


def test_manabox(tmp_path):
    pf = C.read_csv(write(tmp_path, "mb.csv",
        "Binder Name,Binder Type,Name,Set code,Set name,Collector number,Foil,Rarity,Quantity,ManaBox ID,Scryfall ID,"
        "Purchase price,Misprint,Altered,Condition,Language,Purchase price currency\n"
        f"Trade,binder,Lightning Bolt,LEA,Limited Edition Alpha,161,normal,common,2,1,{ID1},1,false,false,played,en,USD\n"
        "Wants,list,Lightning Bolt,M11,Magic 2011,149,normal,common,4,2,,,false,false,near_mint,en,USD\n"
        "Main,binder,Boseiju,NEO,Kamigawa,266,foil,rare,1,3,,,false,false,near_mint,ja,USD\n"))
    assert pf.kind == "ManaBox"
    assert pf.skipped_lists == 1 and len(pf.rows) == 2            # wish lists are left out
    assert pf.rows[0].condition == "HP" and pf.rows[0].scryfall_id == ID1 and pf.rows[0].qty == 2
    assert pf.rows[1].foil and pf.rows[1].lang == "ja" and pf.rows[1].set_code == "neo"
    assert pf.binders == ["Trade", "Main"]


def test_moxfield_and_deckbox(tmp_path):
    pf = C.read_csv(write(tmp_path, "mox.csv",
        '"Count","Tradelist Count","Name","Edition","Condition","Language","Foil","Tags","Last Modified",'
        '"Collector Number","Alter","Proxy","Purchase Price"\n'
        '"3","0","Lightning Bolt","m11","Near Mint","English","","","2025-01-01","149","False","False",""\n'
        '"1","0","Agadeem\'s Awakening","znr","Lightly Played","German","foil","","2025-01-01","","False","False",""\n'))
    assert pf.kind == "Moxfield or Deckbox"
    assert pf.rows[0].number == "149" and pf.rows[0].qty == 3
    assert pf.rows[1].lang == "de" and pf.rows[1].foil and pf.rows[1].condition == "LP"
    pf = C.read_csv(write(tmp_path, "deckbox.csv",
        "Count,Tradelist Count,Name,Edition,Card Number,Condition,Language,Foil,Signed,Artist Proof,Altered Art,"
        "Misprint,Promo,Textless,My Price\n1,0,Lightning Bolt,Magic 2011,149,Played,English,,,,,,,,\n"))
    assert pf.rows[0].set_name == "Magic 2011" and pf.rows[0].set_code == "" and pf.rows[0].condition == "MP"


def test_dragon_shield_and_tcgplayer(tmp_path):
    pf = C.read_csv(write(tmp_path, "ds.csv",
        '"sep=,"\nFolder Name,Quantity,Trade Quantity,Card Name,Set Code,Set Name,Card Number,Condition,Printing,'
        'Language,Price Bought,Date Bought,LOW,MID,MARKET\n'
        "Deck box,2,0,Lightning Bolt,M11,Magic 2011,149,NearMint,Normal,English,0,2025-01-01,0,0,0\n"
        "Deck box,1,0,Boseiju; Who Endures,NEO,Kamigawa,266,Excellent,Foil,English,0,2025-01-01,0,0,0\n"))
    assert pf.kind == "Dragon Shield" and len(pf.rows) == 2
    assert pf.rows[1].foil and pf.rows[1].condition == "LP" and pf.rows[0].binder == "Deck box"
    pf = C.read_csv(write(tmp_path, "tcg.csv",
        "Quantity,Name,Simple Name,Set,Card Number,Set Code,Printing,Condition,Language,Rarity,Product ID,SKU\n"
        "1,Lightning Bolt,Lightning Bolt,Magic 2011,149,M11,Normal,Near Mint,English,C,1,2\n"))
    assert pf.kind == "TCGplayer" and pf.rows[0].set_code == "m11" and pf.rows[0].number == "149"


def test_semicolons_old_windows_text_and_bad_rows(tmp_path):
    pf = C.read_csv(write(tmp_path, "semi.csv",
                          "Anzahl;Name;Set;Nummer\nx;Bad;;\n0;Zero;;\n2;Lightning Bolt;m11;149\n;;;\n1;Café ‘Test’;;\n",
                          "cp1252"))
    assert len(pf.rows) == 2 and pf.skipped == 2 and pf.rows[1].name == "Café ‘Test’"


def test_file_without_names_refused(tmp_path):
    with pytest.raises(C.ImportError_):
        C.read_csv(write(tmp_path, "bad.csv", "a,b\n1,2\n"))


def test_resolve_import_and_round_trip(tmp_path):
    pf = C.read_csv(write(tmp_path, "all.csv",
        "Name,Set,Number,Quantity,Language,Foil,Binder\n"
        "Lightning Bolt,m11,149,2,en,,Box A\nLightning Bolt,m11,149,1,en,,Box A\n,,,,,,\n"
        "Agadeem's Awakening,xxx,,1,en,,\n\"Boseiju, Who Endures\",,,1,French,foil,Box B\nNonexistent Card,,,3,,,\n"))
    found, missing = C.resolve(pf, FakeScryfall())
    assert len(found) == 4 and [m.name for m in missing] == ["Nonexistent Card"]
    french = [c for r, c in found if r.lang == "fr"][0]
    assert french["lang"] == "fr" and french["prices"]["usd"] == "20"     # English price borrowed
    col = Collection(tmp_path / "c.db")
    assert C.import_into(col, found, None) == 5
    assert {"Box A", "Box B", "Main"} <= {b["name"] for b in col.binders()}
    out = tmp_path / "export.csv"
    col.export_csv(out, None)
    pf = C.read_csv(out)
    assert pf.kind == "ManaBox" and pf.cards == 5
    found, missing = C.resolve(pf, FakeScryfall())
    assert not missing
    col.db.close()


def test_big_files_are_looked_up_in_batches(tmp_path):
    pf = C.read_csv(write(tmp_path, "big.csv", "Name,Quantity\n" + "".join(f"Card {i},1\n" for i in range(200))))
    FakeScryfall.calls = 0
    found, missing = C.resolve(pf, FakeScryfall())
    assert FakeScryfall.calls == 3 and len(missing) == 200
