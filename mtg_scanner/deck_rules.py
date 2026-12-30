"""Checks on a deck: is it allowed in its format, which Commander bracket is it, and how does it
draw (mana curve, opening hands).

The facts come from Scryfall (which formats allow a card, the official Game Changers list, cards
that take extra turns or deny lands) and are kept on this PC for a week. Combos come from
Commander Spellbook (commanderspellbook.com), only when you ask for them.

The bracket rules are those of Wizards' update of 14 December 2026:

  1 Exhibition, 2 Battlecruiser   no Game Changers, no mass land denial, no two-card combos, no
                                  plan to take more than one extra turn
  3 Clash                         up to 3 Game Changers, none of them permanent fast mana; the rest as above
  4 High-Power                    up to 6 Game Changers, up to 3 of them permanent fast mana; no mass land denial
  5 Unlimited                     no limits
"""
from __future__ import annotations

import math
import random
import re
import time
from collections import Counter
from dataclasses import dataclass, field

import requests

SPELLBOOK = "https://backend.commanderspellbook.com"
SPELLBOOK_SITE = "https://commanderspellbook.com"
FACTS_MAX_AGE = 7 * 24 * 3600
BRACKETS = {1: "Exhibition", 2: "Battlecruiser", 3: "Clash", 4: "High-Power", 5: "Unlimited"}
RULES_DATE = "December 2026"
# The "permanent fast mana" part of the Game Changers list (Scryfall marks Game Changers, not this part).
FAST_MANA = {n.lower() for n in (
    "Ancient Tomb", "Chrome Mox", "Gaea's Cradle", "Gemstone Caverns", "Grim Monolith", "Lion's Eye Diamond",
    "Mana Vault", "Mishra's Workshop", "Mox Amber", "Mox Diamond", "Mox Opal", "Serra's Sanctum")}
_NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
_ANY_NUMBER = re.compile(r"a deck can have any number of cards named", re.I)
_UP_TO = re.compile(r"a deck can have up to (\w+) cards named", re.I)


class CheckFailed(Exception):
    """The check couldn't be done (said in plain words)."""


def front(name: str) -> str:
    return name.split(" // ")[0]


# ------------------------------------------------------------------ facts about the cards
def facts_for(collection, scryfall, names: list[str]) -> dict[str, dict]:
    """{name in lower case: facts} from this PC, or from Scryfall when missing or a week old. If
    Scryfall can't be reached, older ones will do."""
    names = list(dict.fromkeys(names))
    kept = collection.card_facts(names)
    old = [n for n in names if n.lower() not in kept or kept[n.lower()]["at"] < time.time() - FACTS_MAX_AGE
           or "mana" not in kept[n.lower()]]     # (kept by a version that didn't note it)
    if old:
        try:
            found, _ = scryfall.collection([{"name": front(n)} for n in old])
            tagged = {k: scryfall.names_where(f"otag:{tag}") for k, tag in
                      (("land_denial", "mass-land-denial"), ("extra_turn", "extra-turn"))}
        except (requests.RequestException, RuntimeError, ValueError, OSError) as e:
            if any(n.lower() not in kept for n in old):
                raise CheckFailed("Couldn't reach Scryfall to look up the deck's cards. "
                                  "Check your internet connection and try again.") from e
        else:
            by_front = {front(c["name"]).lower(): c for c in found}
            fresh = {}
            for n in old:
                c = by_front.get(front(n).lower())
                if c is None:
                    continue                      # (no such card any more: it stays unknown)
                faces = c.get("card_faces") or []
                fresh[n.lower()] = {
                    "legalities": c.get("legalities") or {}, "game_changer": bool(c.get("game_changer")),
                    "identity": "".join(c.get("color_identity") or []), "type": c.get("type_line") or "",
                    "text": c.get("oracle_text") or "\n".join(f.get("oracle_text") or "" for f in faces),
                    "mana": "".join(c.get("produced_mana") or []),
                    "keywords": [k.lower() for k in c.get("keywords") or []],
                    **{k: c["name"].lower() in t for k, t in tagged.items()}}
            collection.save_card_facts(fresh)
            kept.update(collection.card_facts(list(fresh)))
    return kept


# ------------------------------------------------------------------ the format
@dataclass
class Problem:
    text: str
    cards: list[str] = field(default_factory=list)
    serious: bool = True                  # False: worth a look, but not against the rules


def copies_allowed(name: str, facts: dict, fmt: str) -> float:
    if "basic" in facts.get("type", "").lower() and "land" in facts.get("type", "").lower():
        return math.inf
    if _ANY_NUMBER.search(facts.get("text", "")):
        return math.inf
    m = _UP_TO.search(facts.get("text", ""))
    if m:
        return _NUMBERS.get(m.group(1).lower(), 4)
    if (facts.get("legalities") or {}).get(fmt.lower()) == "restricted":
        return 1
    return 1 if fmt == "Commander" else 4


def _can_lead(f: dict) -> bool:
    kind, text = f["type"].lower(), f["text"].lower()
    kind = kind.split(" // ")[0]
    if "can be your commander" in text or "background" in kind:
        return True
    return "legendary" in kind and any(k in kind for k in ("creature", "vehicle", "spacecraft"))


def _can_pair(a: dict, b: dict) -> bool:
    def has(f, what):
        return any(what in k for k in f["keywords"]) or what in f["text"].lower()
    if has(a, "choose a background") and "background" in b["type"].lower():
        return True
    if has(a, "doctor's companion") and "doctor" in b["type"].lower():
        return True
    return any(has(a, w) and has(b, w) for w in ("partner", "friends forever"))


def check_format(fmt: str, lines, facts: dict[str, dict]) -> list[Problem]:
    """What's wrong with the deck in this format; [] = nothing."""
    out: list[Problem] = []
    main = sum(l.quantity for l in lines if l.board != "side")
    side = sum(l.quantity for l in lines if l.board == "side")
    leaders = [l for l in lines if l.board == "commander"]
    if fmt == "Commander":
        if main != 100:
            out.append(Problem(f"A Commander deck has exactly 100 cards with its commander. This one has {main}."))
        n = sum(l.quantity for l in leaders)
        if n == 0:
            out.append(Problem("No commander picked. Select the card and press Commander."))
        elif n > 2:
            out.append(Problem("Too many commanders.", [l.name for l in leaders]))
        if side:
            out.append(Problem(f"Commander has no sideboard; these {side} cards aren't counted.", serious=False))
    else:
        if main < 60:
            out.append(Problem(f"At least 60 cards in the main deck. This one has {main}."))
        if side > 15:
            out.append(Problem(f"At most 15 cards in the sideboard. This one has {side}."))
    unknown = [l.name for l in lines if l.name.lower() not in facts]
    if unknown:
        out.append(Problem("Scryfall doesn't know these cards, so they weren't checked.", unknown, serious=False))
    counts: Counter = Counter()
    # (Commander has no sideboard: what's parked there isn't part of the deck)
    for l in lines:
        if not (fmt == "Commander" and l.board == "side"):
            counts[l.name] += l.quantity
    known = {n: facts[n.lower()] for n in counts if n.lower() in facts}
    if fmt != "Casual":
        said = {n: (f["legalities"] or {}).get(fmt.lower(), "not_legal") for n, f in known.items()}
        banned = [n for n, s in said.items() if s == "banned"]
        not_in = [n for n, s in said.items() if s == "not_legal"]
        if banned:
            out.append(Problem(f"Banned in {fmt}.", banned))
        if not_in:
            out.append(Problem(f"Not allowed in {fmt} (never printed for it, or not out yet).", not_in))
        limits = {n: copies_allowed(n, f, fmt) for n, f in known.items()}
        many = [f"{n} ({counts[n]})" for n in known if counts[n] > limits[n]]
        if many:
            out.append(Problem("Too many copies. " + ("One of each card, except basic lands." if fmt == "Commander"
                                                      else "At most 4 of each card, except basic lands"
                                                      + (" (restricted cards: 1)." if fmt == "Vintage" else ".")), many))
    if fmt == "Commander" and leaders:
        lead = [facts[l.name.lower()] for l in leaders if l.name.lower() in facts]
        wrong = [l.name for l in leaders if l.name.lower() in facts and not _can_lead(facts[l.name.lower()])]
        if wrong:
            out.append(Problem("Can't be a commander (it has to be a legendary creature, or say so).", wrong))
        if len(leaders) == 2 and len(lead) == 2 and not wrong and \
                not (_can_pair(*lead) or _can_pair(lead[1], lead[0])):
            out.append(Problem("These two can't be commanders together (they don't have partner or the like).",
                               [l.name for l in leaders]))
        if len(lead) == len(leaders):
            colours = set("".join(f["identity"] for f in lead))
            off = [n for n, f in known.items() if set(f["identity"]) - colours]
            if off:
                out.append(Problem("Outside your commander's colours.", off))
    return out


# ------------------------------------------------------------------ the bracket
@dataclass
class Reason:
    text: str
    at_least: int                        # the lowest bracket this allows
    cards: list[str] = field(default_factory=list)
    maybe: int = 0                       # a matter of judgement: some tables would say at least this


@dataclass
class Bracket:
    number: int
    reasons: list[Reason]
    combos: list["Combo"] | None = None   # None: not looked up


@dataclass
class Combo:
    id: str
    cards: list[str]
    gives: list[str]
    needs: list[str] = field(default_factory=list)        # e.g. "a creature with power 3 or more"

    @property
    def url(self) -> str:
        return f"{SPELLBOOK_SITE}/combo/{self.id}/"


def bracket_by_cards(lines, facts: dict[str, dict]) -> Bracket:
    """The lowest bracket whose limits the deck's cards respect (combos aside)."""
    deck = [l.name for l in lines if l.board != "side" and l.name.lower() in facts]
    f = {n: facts[n.lower()] for n in deck}
    changers = [n for n in deck if f[n]["game_changer"]]
    fast = [n for n in changers if front(n).lower() in FAST_MANA]
    out: list[Reason] = []
    if changers:
        n = len(changers)
        allowed = 3 if n <= 3 else 4 if n <= 6 else 5
        limit = {3: "bracket 3 allows up to 3", 4: "bracket 4 allows up to 6", 5: "more than the 6 of bracket 4"}
        out.append(Reason(f"{n} Game Changer{'s' if n > 1 else ''}: {limit[allowed]}.", allowed, changers))
    if fast:
        out.append(Reason("Permanent fast mana: " + ("not allowed below bracket 4, which allows up to 3."
                          if len(fast) <= 3 else "more than the 3 bracket 4 allows."), 4 if len(fast) <= 3 else 5, fast))
    denial = [n for n in deck if f[n].get("land_denial")]
    if denial:
        out.append(Reason("Mass land denial: only allowed in bracket 5.", 5, denial))
    turns = [n for n in deck if f[n].get("extra_turn")]
    if len(turns) > 1:
        out.append(Reason("More than one extra-turn card: brackets 1 to 3 ask you not to plan on more than one "
                          "extra turn.", 4, turns))
    return Bracket(max([1] + [r.at_least for r in out]), out)


_COMBO_RULES = {
    "two_card_combo": "Two-card combo: not allowed below bracket 4.",
    "contextual_two_card_combo": "Two cards that nearly combo: talk about it with your table in brackets 1 to 3.",
    "win_from_hand": "Can win straight from the hand.",
    "contextual_win_from_hand": "Can sometimes win straight from the hand.",
    "win_from_one_permanent": "One permanent is enough to win.",
    "infinite_extra_turns": "Infinite extra turns.",
    "lock": "Locks the other players out of the game.",
    "skip_turns": "Makes the others skip their turns.",
    "control_all_opponents": "Takes control of all the other players.",
    "control_some_opponents": "Takes control of other players.",
    "three_card_combo_with_commander": "Three-card combo with your commander.",
    "three_card_combo_with_library_card": "Three-card combo with a card that finds itself.",
}


def spellbook_combos(lines, base: str = SPELLBOOK, session=None) -> tuple[list[Combo], list[Reason]]:
    """The combos the whole deck holds, and what they mean for its bracket, from Commander
    Spellbook. (Sends the deck's card names, nothing else.)"""
    def cards(board):
        return [{"card": l.name, "quantity": l.quantity} for l in lines
                if (l.board == "commander") == (board == "commander") and l.board != "side"]
    deck = {"commanders": cards("commander"), "main": cards("main")}

    def ask(path):
        r = (session or requests).post(base + path, json=deck, timeout=40, allow_redirects=False,
                                       headers={"User-Agent": "MTGCardScanner/1.0", "Accept": "application/json"})
        if r.status_code == 429:
            raise CheckFailed("Commander Spellbook is busy. Try again in a minute.")
        if r.status_code != 200:
            raise CheckFailed(f"Commander Spellbook couldn't check the deck (error {r.status_code}). Try again later.")
        return r.json()
    try:
        found = ask("/find-my-combos")
        judged = ask("/estimate-bracket")
        combos = [Combo(str(v["id"]), [u["card"]["name"] for u in v["uses"]],
                        [p["feature"]["name"] for p in v["produces"]],
                        [str((t.get("template") or {}).get("name", "another card")) for t in v.get("requires") or []])
                  for v in found["results"]["included"]]
        by_id = {c.id: c for c in combos}
        reasons = []
        for r in judged["reasons"]:
            if not r.get("variants"):
                continue                                  # (about single cards: checked from Scryfall already)
            no, maybe = r.get("notAllowed") or [], r.get("judgementCall") or []
            which = [" + ".join(by_id[i].cards) for i in r["variants"] if i in by_id]
            text = _COMBO_RULES.get(r["rule"], str(r["rule"]).replace("_", " ").capitalize() + ".")
            reasons.append(Reason(text, min(5, max(no, default=0) + 1), which, min(5, max(maybe, default=0) + 1)
                                  if maybe else 0))
    except requests.RequestException as e:
        raise CheckFailed("Couldn't reach Commander Spellbook. Check your internet connection and try again.") from e
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise CheckFailed("Commander Spellbook gave an answer the app doesn't understand. Try again later.") from e
    return sorted(combos, key=lambda c: (len(c.cards) + len(c.needs), c.cards)), reasons


def with_combos(b: Bracket, combos: list[Combo], reasons: list[Reason]) -> Bracket:
    every = b.reasons + reasons
    return Bracket(max([1] + [r.at_least for r in every]), every, combos)


# ------------------------------------------------------------------ how it draws
def is_land(line) -> bool:
    return "land" in front(line.row.get("type_line") or "").lower()


@dataclass
class Curve:
    counts: list[int]                    # cards costing 0, 1 ... 6, 7 or more
    average: float
    lands: int
    cards: int
    pips: dict[str, int]                 # coloured mana symbols in the costs


def mana_curve(lines) -> Curve:
    counts, total, spells, lands = [0] * 8, 0.0, 0, 0
    pips = dict.fromkeys("WUBRG", 0)
    for l in lines:
        if l.board == "side":
            continue
        if is_land(l):
            lands += l.quantity
            continue
        cost = float(l.row.get("cmc") or 0)
        counts[min(7, int(cost))] += l.quantity
        total += cost * l.quantity
        spells += l.quantity
        for symbol in re.findall(r"\{([^}]+)\}", front(l.row.get("mana_cost") or "")):
            for c in pips:
                if c in symbol.split("/"):
                    pips[c] += l.quantity
    return Curve(counts, total / spells if spells else 0.0, lands, spells + lands, pips)


def chance_of_lands(deck: int, lands: int, low: int, high: int, hand: int = 7) -> float:
    """The chance of low to high lands in an opening hand."""
    if deck < hand:
        return 0.0
    return sum(math.comb(lands, k) * math.comb(deck - lands, hand - k)
               for k in range(low, high + 1) if k <= lands and hand - k <= deck - lands) / math.comb(deck, hand)


class Goldfish:
    """Practice draws: a shuffled deck (without the commander), a hand of seven, and mulligans as
    they're played (seven new cards, then one to the bottom for each mulligan taken)."""

    def __init__(self, lines, rng: random.Random | None = None):
        self.rng = rng or random.Random()          # nosec B311 - shuffling cards, not a secret
        self.deck = [l for l in lines if l.board == "main" for _ in range(l.quantity)]
        self.mulligans = 0
        self.new_hand()

    def _deal(self) -> None:
        self.library = list(self.deck)
        self.rng.shuffle(self.library)
        self.hand, self.library = self.library[:7], self.library[7:]
        self.turn = 0

    def new_hand(self) -> None:
        self.mulligans = 0
        self._deal()

    def mulligan(self) -> None:
        if self.mulligans < 6:
            self.mulligans += 1
        self._deal()

    @property
    def to_bottom(self) -> int:
        """Cards still to put on the bottom after a mulligan."""
        return max(0, len(self.hand) - (7 - self.mulligans)) if self.turn == 0 else 0

    def bottom(self, i: int) -> None:
        if self.to_bottom and 0 <= i < len(self.hand):
            self.library.append(self.hand.pop(i))

    def draw(self) -> None:
        if self.library and not self.to_bottom:
            self.turn += 1
            self.hand.append(self.library.pop(0))


