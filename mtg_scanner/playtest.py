"""Playing a deck on your own: turns, lands, spells, tapping, counters and tokens.

It keeps the cards where you put them and doesn't enforce the rules: what's allowed is up to you,
as at a real table.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field

from .deck_rules import Goldfish, front, is_land

HAND, TABLE, GRAVEYARD, EXILE, COMMAND, LIBRARY = "hand", "table", "graveyard", "exile", "command", "library"
ZONES = (HAND, TABLE, GRAVEYARD, EXILE, COMMAND, LIBRARY)
UNDO = 100
BOTTOM = -1


@dataclass(eq=False)
class Piece:
    """One card (or token) in the game."""
    id: int
    name: str
    row: dict
    commander: bool = False
    token: bool = False
    tapped: bool = False
    counters: int = 0

    @property
    def land(self) -> bool:
        return not self.token and is_land(self)

    @property
    def stays(self) -> bool:
        """Goes onto the table when played (instants and sorceries go to the graveyard)."""
        kind = front(self.row.get("type_line") or "")
        return self.token or not ("Instant" in kind or "Sorcery" in kind)


@dataclass
class State:
    zones: dict[str, list[Piece]] = field(default_factory=lambda: {z: [] for z in ZONES})
    turn: int = 0
    life: int = 20
    lands_played: int = 0
    casts: dict[str, int] = field(default_factory=dict)   # how often each commander was cast


class Game(Goldfish):
    """A practice game. Opening hands and mulligans work as in Goldfish."""

    def __init__(self, lines, commander: bool = False, rng: random.Random | None = None):
        self.commander_game = commander
        self._next = 0
        self._pieces = [(l, l.board == "commander") for l in lines if l.board != "side" for _ in range(l.quantity)]
        super().__init__(lines, rng)

    def _new(self, name: str, row: dict, **kw) -> Piece:
        self._next += 1
        return Piece(self._next, name, row, **kw)

    def _deal(self) -> None:
        cards = [self._new(l.name, l.row, commander=c) for l, c in self._pieces]
        self.state = State(life=40 if self.commander_game else 20)
        self.zones[COMMAND] = [p for p in cards if p.commander]
        library = [p for p in cards if not p.commander]
        self.rng.shuffle(library)
        self.zones[HAND], self.zones[LIBRARY] = library[:7], library[7:]
        self.past: list[State] = []

    # (the names Goldfish's own rules use)
    @property
    def zones(self) -> dict[str, list[Piece]]:
        return self.state.zones

    @property
    def hand(self) -> list[Piece]:
        return self.zones[HAND]

    @property
    def library(self) -> list[Piece]:
        return self.zones[LIBRARY]

    @property
    def turn(self) -> int:
        return self.state.turn

    # ---------------------------------------------------------------- undo
    def _remember(self) -> None:
        s = self.state
        pieces = {z: [copy.copy(p) for p in cards] for z, cards in s.zones.items()}
        self.past.append(State(pieces, s.turn, s.life, s.lands_played, dict(s.casts)))
        del self.past[:-UNDO]

    def undo(self) -> bool:
        if not self.past:
            return False
        self.state = self.past.pop()
        return True

    # ------------------------------------------------------------- playing
    def find(self, piece_id: int) -> tuple[str, Piece] | None:
        return next(((z, p) for z, cards in self.zones.items() for p in cards if p.id == piece_id), None)

    def bottom(self, i: int) -> None:
        self._remember()
        super().bottom(i)

    def next_turn(self) -> None:
        """Untap everything and draw."""
        if self.to_bottom:
            return
        self._remember()
        self.state.turn += 1
        self.state.lands_played = 0
        for p in self.zones[TABLE]:
            p.tapped = False
        self._take()

    def _take(self) -> None:
        if self.library:
            self.hand.append(self.library.pop(0))

    def draw(self) -> None:
        """An extra card (from a spell)."""
        if self.library and not self.to_bottom:
            self._remember()
            self._take()

    def play(self, piece_id: int) -> str | None:
        """Play or cast a card from anywhere: where it went."""
        at = self.find(piece_id)
        if at is None or at[0] == TABLE or self.to_bottom:
            return None
        self._remember()
        zone, p = at
        if zone == COMMAND:
            self.state.casts[p.name] = self.state.casts.get(p.name, 0) + 1
        if p.land:
            self.state.lands_played += 1
        to = TABLE if p.stays else GRAVEYARD
        self._put(zone, p, to)
        return to

    def move(self, piece_id: int, to: str, place: int = 0) -> None:
        """Put a card somewhere else. Into the library: on top, or place=BOTTOM."""
        at = self.find(piece_id)
        if at is not None and (at[0] != to or to == LIBRARY):
            self._remember()
            self._put(at[0], at[1], to, place)

    def _put(self, zone: str, p: Piece, to: str, place: int = 0) -> None:
        self.zones[zone].remove(p)
        p.tapped, p.counters = False, 0
        if p.token and to != TABLE:
            return                                   # (a token that leaves the table is gone)
        if to == LIBRARY and place != BOTTOM:
            self.library.insert(0, p)
        else:
            self.zones[to].append(p)

    def tax(self, p: Piece) -> int:
        """What casting this commander costs extra by now."""
        return 2 * self.state.casts.get(p.name, 0)

    def tap(self, piece_id: int) -> None:
        at = self.find(piece_id)
        if at and at[0] == TABLE:
            self._remember()
            at[1].tapped = not at[1].tapped

    def count(self, piece_id: int, delta: int) -> None:
        at = self.find(piece_id)
        if at and at[0] == TABLE and at[1].counters + delta >= 0:
            self._remember()
            at[1].counters += delta

    def add_token(self, name: str, n: int = 1) -> None:
        self._remember()
        for _ in range(max(1, min(n, 50))):
            self.zones[TABLE].append(self._new(name.strip()[:40], {"type_line": "Token"}, token=True))

    def change_life(self, delta: int) -> None:
        self._remember()
        self.state.life += delta

    def shuffle(self) -> None:
        self._remember()
        self.rng.shuffle(self.library)

    @property
    def lands(self) -> tuple[int, int]:
        """(untapped lands on the table, all of them)"""
        lands = [p for p in self.zones[TABLE] if p.land]
        return sum(not p.tapped for p in lands), len(lands)
