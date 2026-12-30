"""Deck checks: the format, the Commander bracket (rules of December 2026), combos from a pretend
Commander Spellbook, the mana curve and practice hands."""
import random
from types import SimpleNamespace

import pytest
import requests

from mtg_scanner import deck_rules as R
from mtg_scanner.collection import Collection


def line(name, n=1, board="main", type_line="Creature", cmc=2, cost="{1}{G}"):
    return SimpleNamespace(name=name, quantity=n, board=board,
                           row={"type_line": type_line, "cmc": cmc, "mana_cost": cost})


def fact(type_="Creature", identity="G", text="", legal="legal", keywords=(), **kw):
    return {"legalities": {f: legal for f in ("commander", "modern", "vintage")}, "game_changer": False,
            "identity": identity, "type": type_, "text": text, "keywords": list(keywords), "land_denial": False,
            "extra_turn": False, "at": 0, **kw}


LEAD = fact("Legendary Creature — Elf")
FOREST = fact("Basic Land — Forest")


def commander_deck(*extra, leaders=("Boss",)):
    lines = [line(n, board="commander") for n in leaders] + [line(n) if isinstance(n, str) else n for n in extra]
    have = sum(l.quantity for l in lines if l.board != "side")
    return lines + [line("Forest", 100 - have, type_line="Basic Land — Forest", cmc=0, cost="")]


def said(fmt, lines, facts):
    return {p.text: p.cards for p in R.check_format(fmt, lines, {"boss": LEAD, "forest": FOREST, **facts})}


# ------------------------------------------------------------------ format
def test_a_good_commander_deck_has_nothing_wrong():
    assert said("Commander", commander_deck("Elf"), {"elf": fact()}) == {}


def test_commander_rules():
    lines = commander_deck(line("Elf", 2), "Bolt", "Old", "New", line("Rat", 9))
    out = said("Commander", lines, {"elf": fact(), "bolt": fact(identity="R"), "old": fact(legal="banned"),
                                    "new": fact(legal="not_legal"),
                                    "rat": fact(text="A deck can have any number of cards named Rat.")})
    text = " ".join(out)
    assert "Banned" in text and "Not allowed" in text and "Too many copies" in text and "colours" in text
    assert ["Elf (2)"] in out.values() and ["Bolt"] in out.values() and ["Old"] in out.values()
    out = said("Commander", commander_deck("Elf", "Nine", "Mystery", leaders=())[:-1], {"elf": fact()})
    assert any("exactly 100" in t for t in out) and any("No commander" in t for t in out)
    assert ["Nine", "Mystery"] in out.values()               # (unknown cards are said, not judged)
    assert any("Can't be a commander" in t for t in said(
        "Commander", commander_deck(leaders=("Elf",)), {"elf": fact()}))


def test_two_commanders():
    partner = fact("Legendary Creature", keywords=["partner"])
    hero = fact("Legendary Creature", text="Choose a Background (You can have a Background as a second commander.)",
                keywords=["choose a background"])
    past = fact("Legendary Enchantment — Background")
    for a, b, good in ((partner, partner, True), (hero, past, True), (past, hero, True), (LEAD, partner, False),
                       (LEAD, LEAD, False)):
        out = said("Commander", commander_deck(leaders=("A", "B")), {"a": a, "b": b})
        assert (out == {}) is good, (a, b, out)


def test_sixty_card_rules():
    lines = [line("Elf", 4), line("Elf", 1, "side"), line("Forest", 50, type_line="Basic Land"),
             line("Nazgul", 9), line("Bird", 16, "side")]
    out = said("Modern", lines, {"elf": fact(), "nazgul": fact(text="A deck can have up to nine cards named Nazgul."),
                                 "bird": fact(text="A deck can have any number of cards named Bird.")})
    assert ["Elf (5)"] in out.values()                       # main and side together; nine Nazgul are fine
    assert any("At most 15" in t for t in out) and not any("At least 60" in t for t in out)
    out = said("Vintage", [line("Lotus", 2), line("Forest", 58)], {"lotus": fact(legal="restricted")})
    assert ["Lotus (2)"] in out.values()
    assert said("Casual", [line("Old", 9), line("Forest", 60)], {"old": fact(legal="banned")}) == {}


# ------------------------------------------------------------------ bracket
def bracket(**facts):
    names = {k.replace("_", " "): v for k, v in facts.items()}
    return R.bracket_by_cards([line(n) for n in names], {n.lower(): f for n, f in names.items()})


def changers(n):
    return {f"Card_{i}": fact(game_changer=True) for i in range(n)}


@pytest.mark.parametrize("n, number", [(0, 1), (1, 3), (3, 3), (4, 4), (6, 4), (7, 5)])
def test_game_changers(n, number):
    assert bracket(**changers(n)).number == number


def test_fast_mana_denial_and_extra_turns():
    fast = ["Mana Vault", "Chrome Mox", "Mox Opal", "Ancient Tomb"]
    f = {n.lower(): fact(game_changer=True) for n in fast}
    assert R.bracket_by_cards([line(fast[0])], f).number == 4
    assert R.bracket_by_cards([line(n) for n in fast], f).number == 5
    assert bracket(Boom=fact(land_denial=True)).number == 5
    assert bracket(Time=fact(extra_turn=True)).number == 1
    assert bracket(Time=fact(extra_turn=True), Walk=fact(extra_turn=True)).number == 4
    assert R.bracket_by_cards([line("Boom", board="side")], {"boom": fact(land_denial=True)}).number == 1


VARIANT = {"id": "12-34", "uses": [{"card": {"name": "A"}, "quantity": 1}, {"card": {"name": "B"}, "quantity": 1}],
           "requires": [], "produces": [{"feature": {"name": "Infinite mana"}}]}


def spellbook(server, reasons, status=200):
    return server({
        ("POST", "/find-my-combos"): lambda body, h: (status, {"results": {"included": [VARIANT], "almostIncluded": []}}),
        ("POST", "/estimate-bracket"): lambda body, h: (200, {"bracket": 4, "reasons": reasons})})


def test_combos(server):
    s = spellbook(server, [
        {"rule": "two_card_combo", "notAllowed": [1, 2, 3], "judgementCall": [], "cards": [], "variants": ["12-34"]},
        {"rule": "game_changers", "notAllowed": [1, 2], "judgementCall": [], "cards": ["A"], "variants": []}])
    lines = [line("Boss", board="commander"), line("A"), line("B"), line("Secret plan", board="side")]
    combos, reasons = R.spellbook_combos(lines, s.url)
    assert [c.cards for c in combos] == [["A", "B"]] and combos[0].url.endswith("/combo/12-34/")
    assert [(r.at_least, r.cards) for r in reasons] == [(4, ["A + B"])]      # (single cards: checked ourselves)
    b = R.with_combos(bracket(**changers(1)), combos, reasons)
    assert b.number == 4 and len(b.reasons) == 2
    sent = s.requests[0]
    assert sent[2] == {"commanders": [{"card": "Boss", "quantity": 1}],
                       "main": [{"card": "A", "quantity": 1}, {"card": "B", "quantity": 1}]}
    assert "@" not in str(sent[3].get("User-Agent"))


def test_a_judgement_call_doesnt_raise_the_bracket(server):
    s = spellbook(server, [{"rule": "contextual_two_card_combo", "notAllowed": [], "judgementCall": [1, 2, 3],
                            "cards": [], "variants": ["12-34"]}])
    combos, reasons = R.spellbook_combos([line("A"), line("B")], s.url)
    assert R.with_combos(R.Bracket(1, []), combos, reasons).number == 1 and reasons[0].maybe == 4


def test_spellbook_problems_are_said_plainly(server):
    for s, words in ((spellbook(server, [], status=429), "busy"), (spellbook(server, [], status=500), "error 500"),
                     (spellbook(server, None), "doesn't understand")):
        with pytest.raises(R.CheckFailed, match=words):
            R.spellbook_combos([line("A")], s.url)
    with pytest.raises(R.CheckFailed, match="internet"):
        R.spellbook_combos([line("A")])


# ------------------------------------------------------------------ facts
class Scryfall:
    def __init__(self):
        self.asked, self.down = [], False

    def collection(self, idents, patient=False):
        if self.down:
            raise requests.ConnectionError("offline")
        self.asked.append([i["name"] for i in idents])
        return [{"name": "Fire // Ice", "type_line": "Instant // Instant", "color_identity": ["R", "U"],
                 "legalities": {"commander": "legal"}, "card_faces": [{"oracle_text": "a"}, {"oracle_text": "b"}]}
                for i in idents if i["name"] == "Fire"], []

    def names_where(self, q):
        return {"fire // ice"} if "extra-turn" in q else set()


def test_facts_are_kept_and_refreshed(tmp_path, monkeypatch):
    col, sf = Collection(tmp_path / "c.db"), Scryfall()
    f = R.facts_for(col, sf, ["Fire // Ice"])["fire // ice"]
    assert sf.asked == [["Fire"]] and f["identity"] == "RU" and f["text"] == "a\nb" and f["extra_turn"]
    R.facts_for(col, sf, ["Fire // Ice"])
    assert len(sf.asked) == 1                                # (from this PC)
    now = R.time.time()
    monkeypatch.setattr(R.time, "time", lambda: now + 8 * 24 * 3600)
    sf.down = True
    assert "fire // ice" in R.facts_for(col, sf, ["Fire // Ice"])       # offline: the old ones will do
    with pytest.raises(R.CheckFailed, match="internet"):
        R.facts_for(col, sf, ["Fire // Ice", "Never seen"])


# ------------------------------------------------------------------ curve and hands
def test_curve():
    c = R.mana_curve([line("Elf", 4, cmc=1, cost="{G}"), line("Big", cmc=9, cost="{7}{G/U}{G}"),
                      line("Forest", 3, type_line="Basic Land — Forest", cmc=0, cost=""),
                      line("Spell // Land", type_line="Sorcery // Land", cmc=3, cost="{2}{B}"), line("Side", board="side")])
    assert c.counts == [0, 4, 0, 1, 0, 0, 0, 1] and c.lands == 3 and c.cards == 9
    assert c.average == pytest.approx(16 / 6) and c.pips == {"W": 0, "U": 1, "B": 1, "R": 0, "G": 6}
    assert R.mana_curve([]).average == 0


def test_chance_of_lands():
    assert R.chance_of_lands(60, 24, 0, 7) == pytest.approx(1)
    rng, deck = random.Random(1), [1] * 24 + [0] * 36
    seen = sum(2 <= sum(rng.sample(deck, 7)) <= 4 for _ in range(20000)) / 20000
    assert R.chance_of_lands(60, 24, 2, 4) == pytest.approx(seen, abs=0.015)
    assert R.chance_of_lands(5, 2, 2, 4) == 0 and R.chance_of_lands(60, 0, 2, 4) == 0


def test_practice_hands():
    g = R.Goldfish([line("Boss", board="commander"), line("Elf", 10), line("Side", 5, "side")], random.Random(2))
    assert len(g.hand) == 7 and len(g.library) == 3 and {l.name for l in g.hand} == {"Elf"}
    g.mulligan()
    g.mulligan()
    assert len(g.hand) == 7 and g.to_bottom == 2
    g.draw()
    assert len(g.hand) == 7                                  # first the cards to the bottom
    g.bottom(0)
    g.bottom(0)
    g.bottom(0)
    assert len(g.hand) == 5 and len(g.library) == 5 and g.to_bottom == 0
    for _ in range(9):
        g.draw()
    assert len(g.hand) == 10 and not g.library
    g.new_hand()
    assert g.mulligans == 0 and g.to_bottom == 0 and len(g.hand) == 7
