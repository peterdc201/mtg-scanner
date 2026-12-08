"""Putting it together: recognise a card from a photo using its picture and, if needed, the AI.

1. Picture first: the photo's fingerprint picks likely cards from the visual index, and
   point matching checks them. A clear winner is accepted straight away: no text needs
   to be readable, and it's much faster than the AI.
2. Otherwise the AI reads the card. Its answer (and every printing of that card) joins
   the candidates, and point matching decides:
   - it confirms the AI and picks the right printing (art and frame differ between sets),
   - or overrules a misread when the picture clearly matches a different card,
   - or, if the picture can't tell, the AI's answer is used as before.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .identify import CardReading
from .visual import PointMatcher, VisualIndex, card_pictures, enhance

SURE_POINTS = 25         # this many matching points, well clear of the runner-up = sure
CLEAR_RATIO = 1.8        # ... "well clear" means this many times the runner-up's points
MIN_POINTS = 12          # fewer than this: the picture says nothing useful


class NotRecognised(Exception):
    pass


@dataclass
class Match:
    points: int
    key: str
    scryfall_id: str
    name: str
    normal_url: str


@dataclass
class Result:
    card: dict
    reading: CardReading
    method: str          # "picture", "picture + AI", "AI"
    points: int


def _face_names(card: dict) -> set[str]:
    names = {card["name"].lower()}
    names.update(f["name"].lower() for f in card.get("card_faces") or [])
    return names


class Recognizer:
    def __init__(self, scryfall, index: VisualIndex | None):
        self.scryfall = scryfall
        self.index = index
        self.points = PointMatcher()

    # -------------------------------------------------------------- helpers
    def _reference(self, key: str, url: str):
        path = self.scryfall.image_path_for_url(url)
        if not path:
            return None
        img = cv2.imread(str(path))
        return None if img is None else self.points.features(img, key)

    def _rank(self, photo, pool: dict[str, tuple[str, str, str]]) -> list[Match]:
        """Point-match the photo against every candidate picture. pool: key -> (id, name, normal url)."""
        out = []
        for key, (sid, name, url) in pool.items():
            ref = self._reference(key, url)
            if ref is None:
                continue
            n = max(self.points.inliers(photo[0], ref), self.points.inliers(photo[1], ref))
            out.append(Match(n, key, sid, name, url))
        return sorted(out, key=lambda m: -m.points)

    @staticmethod
    def _runner_up(ranked: list[Match], best: Match) -> int:
        """Points of the best candidate that is a different card (other printings don't count)."""
        return next((m.points for m in ranked[1:] if m.name.lower() != best.name.lower()), 0)

    def _sure(self, ranked: list[Match]) -> bool:
        if not ranked or ranked[0].points < SURE_POINTS:
            return False
        return ranked[0].points >= CLEAR_RATIO * max(self._runner_up(ranked, ranked[0]), 1)

    def _remember(self, card: dict, match: Match | None) -> None:
        """Add a confirmed card's picture to the index so it's recognised instantly next time."""
        if self.index is None or match is None:
            return
        try:
            if not self.index.has([match.key]):
                path = self.scryfall.image_path_for_url(match.normal_url)
                img = cv2.imread(str(path)) if path else None
                if img is not None:
                    face = int(match.key.rsplit(":", 1)[1])
                    self.index.add_picture(card, face, img, match.normal_url.replace("/normal/", "/small/", 1))
        except Exception:  # nosec B110 - only a speed-up for next time
            pass

    @staticmethod
    def _pictures(card: dict) -> dict[str, tuple[str, str, str]]:
        return {f"{card['id']}:{face}": (card["id"], name, url.replace("/small/", "/normal/", 1))
                for face, name, url in card_pictures(card)}

    # ----------------------------------------------------------------- main
    def identify(self, img: np.ndarray, reader=None) -> Result:
        img = enhance(img)
        photo = (self.points.features(img), self.points.features(cv2.rotate(img, cv2.ROTATE_180)))

        # 1. by picture alone
        pool: dict[str, tuple[str, str, str]] = {}
        if self.index is not None and self.index.count():
            for c in self.index.search(img, k=16):
                pool[c.key] = (c.scryfall_id, c.name, c.normal_url)
        ranked = self._rank(photo, pool) if pool else []
        if self._sure(ranked):
            best = ranked[0]
            card = self.scryfall.by_id(best.scryfall_id)
            if card:
                reading = CardReading(name=card["name"], set_code=card.get("set"),
                                      collector_number=card.get("collector_number"), confidence="high",
                                      notes=f"Matched by picture ({best.points} matching points)")
                return Result(card, reading, "picture", best.points)

        # 2. ask the AI, then let the picture confirm or overrule it
        reading = reader.read(img) if reader is not None else None
        ai_card = None
        if reading and (reading.name or (reading.set_code and reading.collector_number)):
            ai_card = self.scryfall.identify(reading.name, reading.set_code, reading.collector_number)
        if ai_card:
            for printing in self.scryfall.prints_of(ai_card)[:16]:
                pool.update(self._pictures(printing))
            pool.update(self._pictures(ai_card))
            ranked = self._rank(photo, pool)

        best = ranked[0] if ranked and ranked[0].points >= MIN_POINTS else None
        if ai_card:
            names = _face_names(ai_card)
            ai_best = next((m for m in ranked if m.name.lower() in names), None)
            other = next((m.points for m in ranked if m.name.lower() not in names), 0)
            if ai_best and ai_best.points >= MIN_POINTS and ai_best.points >= 1.3 * max(other, 1):
                # the picture agrees with the AI: use the printing that looks most alike
                card = ai_card if ai_best.scryfall_id == ai_card["id"] else \
                    (self.scryfall.by_id(ai_best.scryfall_id) or ai_card)
                sure = ai_best.points >= SURE_POINTS and ai_best.points >= CLEAR_RATIO * max(other, 1)
                reading.confidence = "high" if sure else "medium"
                reading.notes = f"Read by AI, confirmed by picture ({ai_best.points} matching points)"
                self._remember(card, ai_best)
                return Result(card, reading, "picture + AI", ai_best.points)
        if best and self._sure(ranked):
            # the AI misread (or read nothing), but the picture is clear
            card = self.scryfall.by_id(best.scryfall_id)
            if card:
                note = f"Matched by picture ({best.points} matching points)"
                if reading and reading.name:
                    note += f"; the AI read “{reading.name}”"
                reading = CardReading(name=card["name"], set_code=card.get("set"),
                                      collector_number=card.get("collector_number"), confidence="medium",
                                      foil=bool(reading and reading.foil), notes=note)
                return Result(card, reading, "picture", best.points)
        if ai_card and not ranked:
            return Result(ai_card, reading, "AI", 0)      # no pictures to compare: trust the AI as before
        if ai_card:
            # the picture couldn't confirm the AI's answer: never "high", and "low" if it looks like another card
            reading.confidence = "low" if best and best.name.lower() not in _face_names(ai_card) else \
                ("medium" if reading.confidence == "high" else reading.confidence)
            reading.notes = "Read by AI; the picture couldn't confirm it, so please check"
            return Result(ai_card, reading, "AI", best.points if best else 0)
        if best:
            card = self.scryfall.by_id(best.scryfall_id)
            if card:
                reading = CardReading(name=card["name"], set_code=card.get("set"),
                                      collector_number=card.get("collector_number"), confidence="low",
                                      notes=f"Best guess by picture ({best.points} matching points): please check")
                return Result(card, reading, "picture", best.points)
        raise NotRecognised("Couldn't recognise this card. Try more light, less glare, or hold it closer.")
