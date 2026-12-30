"""Land helper: does the deck have enough lands of each colour, and which basics would fix it?

Worked out, not looked up: for each spell, the chance of having its colours in play on the turn it
could first be cast, given that you've drawn enough lands for it. A colour has enough sources when
that chance is GOAL or more, on average over the spells that need it (going by the hardest one alone
would call nearly every three-colour deck short). No mulligans are counted, so the real chances are a
little better.
"""
from __future__ import annotations

import functools
import math
import re
from dataclasses import dataclass, field

from .deck_rules import front, is_land

GOAL = 0.90
CHEAP = 2                       # mana rocks and creatures up to this cost count (for half)
BASICS = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest"}
COLOURS = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green"}
_TAPS_FOR_MANA = re.compile(r"\{T\}[^.\n]*:[^.\n]*\badd\b", re.I)
_SEARCHES = re.compile(r"search your library for ([^.]*)", re.I)


@functools.lru_cache(maxsize=20_000)
def chance(deck: int, lands: int, sources: int, pips: int, turn: int, extra: int = 0) -> float:
    """The chance of at least `pips` of the `sources` among your lands on this turn, in the games
    where you've drawn at least `turn` lands. Cards seen: 7, plus one a turn (extra=-1 when you
    don't draw on the first one)."""
    seen = min(deck, 7 + turn + extra)
    sources = min(sources, lands)
    good = total = 0
    for n in range(turn, min(seen, lands) + 1):
        ways = math.comb(lands, n) * math.comb(deck - lands, seen - n) if seen - n <= deck - lands else 0
        if not ways:
            continue
        enough = sum(math.comb(sources, k) * math.comb(lands - sources, n - k)
                     for k in range(pips, min(n, sources) + 1) if n - k <= lands - sources)
        good += ways * enough / math.comb(lands, n)
        total += ways
    return good / total if total else 0.0


def chance_of_lands_by(deck: int, lands: int, want: int, seen: int) -> float:
    """The chance of at least `want` lands among the first `seen` cards."""
    seen = min(seen, deck)
    return sum(math.comb(lands, k) * math.comb(deck - lands, seen - k)
               for k in range(want, min(seen, lands) + 1) if seen - k <= deck - lands) / math.comb(deck, seen)


# --------------------------------------------------------------- the cards
def basic_types(type_line: str) -> set[str]:
    return {c for c, name in BASICS.items() if name in (type_line or "")}


def pips(cost: str, colours: set[str]) -> dict[str, int]:
    """Mana a spell needs of each colour. Costs you can pay another way don't count: {2/W}, {W/P},
    and {W/U} in a deck with both."""
    out: dict[str, int] = {}
    for symbol in re.findall(r"\{([^}]+)\}", front(cost or "")):
        parts = symbol.split("/")
        ways = [c for c in parts if c in colours]
        if len(ways) == 1 and all(p in BASICS for p in parts):
            out[ways[0]] = out.get(ways[0], 0) + 1
    return out


def makes(type_line: str, text: str, mana: str, basics_in_deck: set[str]) -> set[str]:
    """The colours a land makes, or can find (fetch lands: of the basic types the deck has)."""
    out = {c for c in mana if c in BASICS} | basic_types(type_line)
    if not out:
        for what in _SEARCHES.findall(text or ""):
            named = {c for c, name in BASICS.items() if name in what}
            out |= (named or (set(BASICS) if "basic land" in what.lower() else set())) & basics_in_deck
    return out


@dataclass
class Ask:
    """What one spell needs of a colour."""
    name: str
    pips: int
    turn: int
    copies: int


@dataclass
class Colour:
    code: str
    deck: int
    all_lands: int
    extra: int
    lands: int = 0                       # lands that make it
    others: int = 0                      # cheap mana rocks and creatures that make it
    asks: list[Ask] = field(default_factory=list)

    @property
    def have(self) -> float:
        return self.lands + self.others / 2

    def on_time(self, ask: Ask, sources: float | None = None) -> float:
        s = int(self.have if sources is None else sources)
        return chance(self.deck, self.all_lands, min(s, self.all_lands), ask.pips, ask.turn, self.extra)

    def average(self, sources: float | None = None) -> float:
        n = sum(a.copies for a in self.asks)
        return sum(a.copies * self.on_time(a, sources) for a in self.asks) / n if n else 1.0

    @property
    def need(self) -> int:
        """The sources with which its spells are castable on time often enough."""
        return next((s for s in range(self.all_lands + 1) if self.average(s) >= GOAL), self.all_lands)

    @property
    def short(self) -> int:
        return max(0, self.need - int(self.have))

    def hardest(self, n: int = 3) -> list[tuple[str, float]]:
        worst = sorted((self.on_time(a), a.name) for a in self.asks)
        return [(name, c) for c, name in worst[:n] if c < GOAL]


@dataclass
class ManaBase:
    deck: int                            # cards you draw from
    lands: int
    colours: list[Colour]
    basics: dict[str, int]               # basic lands now
    better: dict[str, int]               # basics shared out better (the same number of them)
    on_time: float                       # the chance of a fourth land on turn four
    unknown: list[str]                   # cards nothing is known about

    @property
    def short(self) -> list[Colour]:
        return [c for c in self.colours if c.short]


def analyse(lines, facts: dict[str, dict], commander: bool) -> ManaBase:
    """facts: from deck_rules.facts_for (with "mana", the colours a card makes)."""
    lines = [l for l in lines if l.board != "side"]
    main = [l for l in lines if l.board == "main"]
    fact = lambda l: facts.get(l.name.lower()) or {}
    kind = lambda l: fact(l).get("type") or l.row.get("type_line") or ""
    deck = sum(l.quantity for l in main)
    land_lines = [l for l in main if is_land(l)]
    lands = sum(l.quantity for l in land_lines)
    in_deck = set().union(*(basic_types(kind(l)) for l in land_lines)) if land_lines else set()
    spells = [l for l in lines if not is_land(l)]
    used = {c for l in spells for s in re.findall(r"\{([^}]+)\}", front(l.row.get("mana_cost") or ""))
            for c in s.split("/") if c in BASICS}
    extra = 0 if commander else -1       # (in Commander everyone draws on their first turn)
    colours = {c: Colour(c, deck, lands, extra) for c in BASICS if c in used}
    basics = dict.fromkeys(BASICS, 0)
    for l in land_lines:
        f = fact(l)
        for c in makes(kind(l), f.get("text", ""), f.get("mana", ""), in_deck):
            if c in colours:
                colours[c].lands += l.quantity
        if is_plain_basic(kind(l)):
            basics[next(iter(basic_types(kind(l))))] += l.quantity
    for l in spells:
        f = fact(l)
        if l.board == "main" and float(l.row.get("cmc") or 0) <= CHEAP and _TAPS_FOR_MANA.search(f.get("text", "")):
            for c in f.get("mana", ""):
                if c in colours:
                    colours[c].others += l.quantity
    for l in spells:
        for c, n in pips(l.row.get("mana_cost") or "", set(colours)).items():
            colours[c].asks.append(Ask(front(l.name), n, max(1, n, int(float(l.row.get("cmc") or 0))), l.quantity))
    found = [c for c in colours.values() if c.asks]
    return ManaBase(deck, lands, found, basics, share_out(found, basics),
                    chance_of_lands_by(deck, lands, 4, 11 + extra) if deck else 0.0,
                    [l.name for l in lines if not fact(l) and not is_plain_basic(kind(l))])


def is_plain_basic(type_line: str) -> bool:
    return "Basic" in (type_line or "") and len(basic_types(type_line)) == 1


def share_out(colours: list[Colour], basics: dict[str, int]) -> dict[str, int]:
    """The same number of basic lands, shared out so that spells are castable on time as often as
    possible. Being far off counts for more than being a bit off (squared), so that a colour with only
    a few cards isn't given up on."""
    total = sum(basics.values())
    if not colours or not total:
        return dict(basics)
    by = {c.code: c for c in colours}
    fixed = {k: c.have - basics[k] for k, c in by.items()}
    value = lambda k, n: -sum(a.copies * (1 - by[k].on_time(a, fixed[k] + n)) ** 2 for a in by[k].asks)
    # at least one of every colour you had one of: fetch lands and the like look for them
    out = {k: int(bool(basics[k])) for k in by}
    while sum(out.values()) < total:
        k = max(out, key=lambda k: value(k, out[k] + 1) - value(k, out[k]))
        out[k] += 1
    better = True
    while better:                        # then swap one for another while that helps
        better = False
        for a in out:
            for b in out:
                if a != b and out[a] > int(bool(basics[a])) and \
                        value(a, out[a] - 1) + value(b, out[b] + 1) > value(a, out[a]) + value(b, out[b]) + 1e-9:
                    out[a], out[b], better = out[a] - 1, out[b] + 1, True
    return {**dict.fromkeys(BASICS, 0), **out}


# ------------------------------------------------------- lands you already own
@dataclass
class Idea:
    name: str
    free: int
    colours: str                         # the deck's colours it makes, in WUBRG order


def owned_lands(rows: list[dict], lines, facts: dict[str, dict], base: ManaBase, identity: set[str] | None,
                fmt: str) -> list[Idea]:
    """Lands from the collection that aren't in the deck and make at least two of its colours, or
    one it's short of. rows: Decks.collection_names(); identity: the commander's colours."""
    have = {l.name.lower() for l in lines}
    wants = {c.code for c in base.colours}
    short = {c.code for c in base.short}
    in_deck = {c for c, n in base.basics.items() if n}
    out = []
    for r in rows:
        f = facts.get(r["name"].lower())
        if not f or not r["free"] or r["name"].lower() in have or "Basic" in f["type"]:
            continue
        if f["legalities"].get(fmt.lower(), "legal") not in ("legal", "restricted"):
            continue
        if identity is not None and set(f["identity"]) - identity:
            continue
        good = makes(f["type"], f["text"], f.get("mana", ""), in_deck) & wants
        if len(good) >= 2 or good & short:
            out.append(Idea(r["name"], r["free"], "".join(c for c in BASICS if c in good)))
    return sorted(out, key=lambda i: (-len(set(i.colours) & short), -len(i.colours), i.name))
