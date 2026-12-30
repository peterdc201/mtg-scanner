"""Putting it together: recognise a card from a photo using its picture and, if needed, the AI.

1. Picture first: the photo's fingerprint picks likely cards from the picture index (the
   database of every card downloaded from Scryfall), and point matching checks them against
   the cards' pictures kept on this PC, closest first, several at once. As soon as one stands
   out clearly, the rest aren't checked: that takes a fraction of a second, no text needs to be
   readable, and the card's details are fetched from Scryfall while the pictures are compared.
   If it's not quite clear, the closest few are checked against Scryfall's bigger pictures.
2. Otherwise the AI reads the card. Its answer (and every printing of that card) joins
   the candidates, and point matching decides:
   - it confirms the AI and picks the right printing (art and frame differ between sets),
   - or overrules a misread when the picture clearly matches a different card,
   - or, if the picture can't tell, the AI's answer is used as before.
"""
from __future__ import annotations

import copy
import os
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import numpy as np

from .identify import CardReading
from .scryfall import LANGUAGE_NAMES, language_code, with_english_prices
from .printing import MAX_PRINTINGS, PrintingChooser
from .visual import Candidate, PointMatcher, VisualIndex, card_pictures, enhance

SURE_POINTS = 25         # this many matching points, well clear of the runner-up = sure
CLEAR_RATIO = 1.8        # ... "well clear" means this many times the runner-up's points
MIN_POINTS = 12          # fewer than this: the picture says nothing useful
FOIL_SCORE = 0.04          # sheen score above this: looks like a foil (a hint: the card is checked, not auto-added)
FOREIGN_TEXT_SHARE = 0.10   # under this share of the matching points in the text box: other language?
SHORTLIST = 40           # cards the fingerprint picks, checked against their pictures on this PC
BATCH = 4                # ...this many at a time, closest first
STOP_POINTS = 60         # one this strong, well clear of the others checked: the rest aren't checked
FURTHER = 200            # if none of those matches at all, the next ones too (in SHORTLIST batches), up to this
CONFIRM = 6              # of those, the closest few checked against the big pictures if it isn't clear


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
        self.detect_foil = True      # off (Settings): Foil is never switched on by the scan itself
        # several pictures are compared at once (one core is left for the window and the camera)
        self._pool = ThreadPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 2) - 1)),
                                        thread_name_prefix="match")
        self._net = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fetch")
        self._ahead: dict[str, Future] = {}          # downloads started early, while the pictures are compared
        self._cards: OrderedDict[str, dict] = OrderedDict()   # cards looked up this session
        self.printing_chooser = PrintingChooser()
        self._downloads = ThreadPoolExecutor(max_workers=6, thread_name_prefix="pictures")
        self._same_art: OrderedDict[str, list] = OrderedDict()   # artwork -> its printings, this session
        # the printing you picked for a card, by name: when the photo can't tell its printings
        # apart, that one is taken (so the same card comes out the same every time)
        self.preferred: dict[str, str] = {}

    # ------------------------------------------------------------ Scryfall
    def _prefetch(self, candidate) -> None:
        """Start looking up the closest candidate (and its picture, for the foil check) right away:
        it's nearly always the card, and then nothing is left to wait for when the match is clear."""
        before, self._ahead = self._ahead, {}
        if candidate is None:
            return
        try:
            key = "card:" + candidate.scryfall_id
            if candidate.scryfall_id not in self._cards:
                # (one already on its way is kept: live recognition asks again with every frame)
                self._ahead[key] = before.get(key) or self._net.submit(self.scryfall.by_id, candidate.scryfall_id)
            key = "img:" + (candidate.normal_url or "")
            if self.detect_foil and hasattr(self.scryfall, "image_path_for_url") and candidate.normal_url:
                self._ahead[key] = before.get(key) or self._net.submit(self.scryfall.image_path_for_url,
                                                                      candidate.normal_url)
        except RuntimeError:                  # (shutting down)
            pass

    def _card(self, scryfall_id: str) -> dict | None:
        """The card's details from Scryfall (from the early lookup, or this session's, if there is one)."""
        if scryfall_id in self._cards:
            self._cards.move_to_end(scryfall_id)
            return copy.deepcopy(self._cards[scryfall_id])     # (whoever gets it may change it)
        card = None
        early = self._ahead.pop("card:" + scryfall_id, None)
        if early is not None:
            try:
                card = early.result(timeout=40)
            except Exception:
                card = None                   # asked again below (and that one may say why it failed)
        if card is None:
            card = self.scryfall.by_id(scryfall_id)
        if card:
            self._cards[scryfall_id] = copy.deepcopy(card)
            while len(self._cards) > 300:
                self._cards.popitem(last=False)
        return card

    def _picture_ready(self, url: str) -> None:
        """Wait for a picture whose download was started early (so it isn't downloaded twice)."""
        early = self._ahead.get("img:" + url)
        if early is not None:
            try:
                early.result(timeout=30)
            except Exception:  # nosec B110 - it's tried again by whoever needs it
                pass

    # -------------------------------------------------------------- helpers
    def _local(self, candidates) -> dict:
        """Features of the candidates' small pictures kept on this PC. Ones an older index doesn't
        have yet are downloaded (small: a few KB each) and kept."""
        out, missing = {}, []

        def kept(c):
            cached = self.points._cache.get("s:" + c.key)
            if cached is not None:
                return c, cached
            img = self.index.picture(c.key)
            return c, (None if img is None else self.points.features(img, "s:" + c.key, scale=2))
        for c, feats in self._pool.map(kept, candidates):
            if feats is None:
                missing.append(c)
            else:
                out[c.key] = feats
        if missing:
            session = getattr(self.scryfall, "session", None)

            def get(c):
                try:
                    from .scryfall import IMAGE_HOSTS, MAX_IMAGE_BYTES, is_allowed_url
                    if session is None or not is_allowed_url(c.image_url, IMAGE_HOSTS):
                        return c, None
                    r = session.get(c.image_url, timeout=15)
                    if r.status_code != 200 or len(r.content) > MAX_IMAGE_BYTES:
                        return c, None
                    return c, cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
                except Exception:
                    return c, None
            with ThreadPoolExecutor(max_workers=min(8, len(missing))) as pool:
                for c, img in pool.map(get, missing):
                    if img is not None:
                        self.index.add_picture_only(c.key, img)
                        kept = self.index.picture(c.key)
                        if kept is not None:
                            out[c.key] = self.points.features(kept, "s:" + c.key, scale=2)
        return out

    def _rank_local(self, photo, candidates, ways=(0, 1)) -> tuple[list[Match], int | None]:
        """Point-match the photo against the candidates' pictures kept on this PC, several at once.
        ways: which way up to try the photo (0 = as it is, 1 = upside down). Also says which way up
        the best one matched, if it matched well."""
        refs = self._local(candidates)

        def one(c):
            ref = refs.get(c.key)
            if ref is None:
                return None
            n = [self.points.inliers(photo[w], ref) for w in ways]
            i = int(np.argmax(n))
            return Match(n[i], c.key, c.scryfall_id, c.name, c.normal_url), ways[i]
        found = sorted((r for r in self._pool.map(one, candidates) if r), key=lambda r: -r[0].points)
        way = found[0][1] if found and found[0][0].points >= SURE_POINTS else None
        return [m for m, _ in found], way

    def _reference(self, key: str, url: str):
        path = self.scryfall.image_path_for_url(url)
        if not path:
            return None
        img = cv2.imread(str(path))
        return None if img is None else self.points.features(img, key)

    def _rank(self, photo, pool: dict[str, tuple[str, str, str]]) -> list[Match]:
        """Point-match the photo against every candidate picture. pool: key -> (id, name, normal url)."""
        self._fetch([url for _, _, url in pool.values()])
        out = []
        for key, (sid, name, url) in pool.items():
            ref = self._reference(key, url)
            if ref is None:
                continue
            n = max(self.points.inliers(photo[0], ref), self.points.inliers(photo[1], ref))
            out.append(Match(n, key, sid, name, url))
        return sorted(out, key=lambda m: -m.points)

    def _fetch(self, urls: list[str]) -> None:
        """Download the pictures that aren't cached yet, several at once instead of one after another."""
        cached = getattr(self.scryfall, "cached_image", None)
        todo = [u for u in dict.fromkeys(urls) if u and not (cached and cached(u))]
        if len(todo) < 2:
            return
        def get(url):
            try:
                self.scryfall.image_path_for_url(url)
            except Exception:  # nosec B110 - _reference tries again, and skips it if it still fails
                pass
        with ThreadPoolExecutor(max_workers=min(8, len(todo))) as pool:
            list(pool.map(get, todo))

    @staticmethod
    def _runner_up(ranked: list[Match], best: Match) -> int:
        """Points of the best candidate that is a different card (other printings don't count)."""
        return next((m.points for m in ranked[1:] if m.name.lower() != best.name.lower()), 0)

    def _clear(self, ranked: list[Match]) -> bool:
        """So clear that the other candidates needn't be checked."""
        return bool(ranked) and ranked[0].points >= STOP_POINTS and \
            ranked[0].points >= CLEAR_RATIO * max(self._runner_up(ranked, ranked[0]), 1)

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

    def _text_differs(self, photo, best: Match) -> bool:
        """Art matches but the rules text doesn't: probably printed in another language."""
        # (against the picture kept on this PC: nothing to download, and the threshold was set with those)
        ref = self._local([best]).get(best.key) if self.index is not None else None
        if ref is None:
            return False
        n, text = max(self.points.text_match(photo[0], ref), self.points.text_match(photo[1], ref))
        return n >= SURE_POINTS and text < FOREIGN_TEXT_SHARE * n

    def _in_language(self, card: dict, reading: CardReading) -> dict:
        """The same printing in the language the card is printed in, if Scryfall has it."""
        lang = language_code(reading.language) if reading else None
        reading.language = lang or (reading.language if reading else None)
        if not lang or lang == "en" or card.get("lang", "en") == lang:
            return card
        name = LANGUAGE_NAMES.get(lang, lang)
        try:
            alt = self.scryfall.by_set_number(card.get("set", ""), card.get("collector_number", ""), lang)
        except Exception:
            alt = None
        if alt and alt.get("lang") == lang:
            reading.notes = (reading.notes + f" · {name}").strip(" ·")
            return with_english_prices(alt, card)
        reading.notes = (reading.notes + f" · looks {name}, but Scryfall doesn't list this printing in "
                         f"{name}, so the English one is used").strip(" ·")
        return card

    def _foil(self, img, result: "Result", match: Match | None) -> Result:
        """Decide foil: Scryfall's list of finishes first, then the sheen in the picture (which also
        checks the AI's reading: a foil the picture can't see a sheen on is left off, with a note)."""
        card, reading = result.card, result.reading
        finishes = set(card.get("finishes") or [])
        if finishes and not finishes & {"foil", "etched"}:
            reading.foil = False                  # never made in foil
            return result
        if finishes and "nonfoil" not in finishes:
            reading.foil = True                   # only made in foil
            return result
        if not self.detect_foil:
            reading.foil = False                  # foil detection is off: you decide with the Foil switch
            return result
        if match is None:
            return result                         # no picture to check: the AI's word stands
        try:
            # compare with the printing's own picture: other languages are scanned with other colours
            if card.get("lang", "en") != "en":
                path = self.scryfall.image_path(card)
            else:
                self._picture_ready(match.normal_url)
                path = self.scryfall.image_path_for_url(match.normal_url)
            ref = cv2.imread(str(path)) if path else None
            score = self.points.foil_score(img, ref) if ref is not None else None
        except Exception:
            score = None
        if reading.foil:
            # the AI said foil: coloured or uneven light fools it too, so the picture has the last word
            if score is not None and score < FOIL_SCORE:
                reading.foil = False
                reading.notes = (reading.notes + " · the AI thought it might be a foil, but the picture shows "
                                 "no foil sheen: switch Foil on if it is one").strip(" ·")
            return result
        if score is not None and score >= FOIL_SCORE:
            reading.foil = True
            if reading.confidence == "high":
                reading.confidence = "medium"     # so it's checked rather than added straight away
            reading.notes = (reading.notes + " · looks shiny, so Foil is on: please check").strip(" ·")
        return result

    # ----------------------------------------------------------------- main
    def _photo(self, img):
        """The photo's distinctive points, as it is and upside down."""
        return tuple(self._pool.map(self.points.features, (img, cv2.rotate(img, cv2.ROTATE_180))))

    def _match_local(self, img, photo, limit: int = FURTHER, prefetch: bool = True):
        """The cards the fingerprint points to, checked against their pictures on this PC: closest
        first, a few at a time, until one is clear. Returns (ranked matches, candidates checked)."""
        further = self.index.search(img, k=limit)
        if prefetch:
            self._prefetch(further[0] if further else None)
        ranked: list[Match] = []
        checked, ways = 0, (0, 1)
        while checked < len(further) and not self._clear(ranked):
            if checked >= SHORTLIST and ranked and ranked[0].points >= MIN_POINTS:
                break
            # closest first, a few at a time; if none of the shortlist matches at all, the card's
            # fingerprint was further down the list (glare, a dark corner): the next ones too
            batch = further[checked:checked + (BATCH if checked < SHORTLIST else SHORTLIST)]
            checked += len(batch)
            found, way = self._rank_local(photo, batch, ways)
            ranked = sorted(ranked + found, key=lambda m: -m.points)
            if way is not None:
                ways = (way,)             # it's this way up: the rest needn't be tried both ways
        return ranked, further[:checked]

    def _printing(self, raw, photo, best: Match) -> tuple[Match, list]:
        """Of the card's printings in the picture index, the one in the photo, and the ones that
        share its art so closely that the photo can't tell them apart (see printing.py). raw: the
        straightened card as the camera saw it (enhancing it darkens small symbols unevenly, and the
        colour of a set symbol is what tells a rare from a mythic)."""
        if self.index is None:
            return best, []
        try:
            prints = self._printings_with_art(best)
            if len(prints) < 2:
                return best, []
            # the printings with this art: they all match the photo well (other art hardly at all)
            ranked, way = self._rank_local(photo, prints)
            if not ranked or ranked[0].points < MIN_POINTS:
                return best, []
            alike = [m for m in ranked if m.points >= MIN_POINTS][:MAX_PRINTINGS]
            info = {c.key: c for c in prints}
            pick = alike[0]
            close: list = []
            if len(alike) > 1:
                def picture(m):
                    for _ in range(2):
                        try:
                            path = self.scryfall.image_path_for_url(m.normal_url)
                            return m.key, (cv2.imread(str(path)) if path else None)
                        except Exception:  # nosec B112 - tried once more, then left out
                            continue
                    return m.key, None
                refs = {k: im for k, im in self._downloads.map(picture, alike) if im is not None}
                if len(refs) > 1:
                    upright = cv2.rotate(raw, cv2.ROTATE_180) if way == 1 else raw
                    chosen, close_keys = self.printing_chooser.choose(upright, refs, self._pool)
                    group = [chosen] + close_keys
                    mine = self.preferred.get(best.name.lower())
                    if close_keys and mine:
                        # can't tell them apart: the printing you picked for this card before
                        chosen = next((k for k in group if info[k].scryfall_id == mine), chosen)
                    pick = next(m for m in alike if m.key == chosen)
                    close = [info[k] for k in group if k != chosen]
            return Match(best.points, pick.key, pick.scryfall_id, pick.name, pick.normal_url), close
        except Exception:
            return best, []                   # (then the picture's own pick stands)

    def _printings_with_art(self, best: Match) -> list:
        """Every paper printing that has the matched card's very artwork. The picture index keeps
        one printing per artwork, so the rest are asked of Scryfall (once per artwork a session)."""
        card = self._card(best.scryfall_id)
        if not card:
            return []
        face = int(best.key.rsplit(":", 1)[1]) if ":" in best.key else 0

        def art(c):
            faces = c.get("card_faces") or []
            if not c.get("image_uris") and face < len(faces):
                c = faces[face]
            return c.get("illustration_id"), c.get("name"), (c.get("image_uris") or {}).get("small")
        ill, name, _ = art(card)
        if not ill:
            return []
        if ill in self._same_art:
            self._same_art.move_to_end(ill)
            return self._same_art[ill]
        out = []
        for p in self.scryfall.prints_of(card):
            p_ill, p_name, small = art(p)
            if p_ill == ill and small and "paper" in (p.get("games") or ["paper"]):
                out.append(Candidate(f"{p['id']}:{face}", p["id"], p_name or name, p.get("set", ""),
                                     p.get("collector_number", ""), small, 0.0))
        if out and all(c.scryfall_id != best.scryfall_id for c in out):
            # (a basic land has more printings than Scryfall lists at once: the matched one counts too)
            out.insert(0, Candidate(best.key, best.scryfall_id, best.name, card.get("set", ""),
                                    card.get("collector_number", ""),
                                    best.normal_url.replace("/normal/", "/small/", 1), 0.0))
        self._same_art[ill] = out
        while len(self._same_art) > 500:
            self._same_art.popitem(last=False)
        return out

    def _by_picture(self, img, photo, best: Match, reader, raw=None) -> Result | None:
        """The result for a card the picture is sure of (None if Scryfall doesn't know it)."""
        best, alike = self._printing(img if raw is None else raw, photo, best)
        card = self._card(best.scryfall_id)
        if not card:
            return None
        reading = CardReading(name=card["name"], set_code=card.get("set"),
                              collector_number=card.get("collector_number"), confidence="high",
                              notes=f"Matched by picture ({best.points} matching points)")
        if alike:
            # printings with the same art the photo can't tell apart: check the set
            reading.confidence = "medium"
            others = ", ".join(f"{c.set_code.upper()} #{c.number}" for c in alike[:4]) + \
                (" …" if len(alike) > 4 else "")
            reading.notes += f" · the set could also be {others}: check it (Choose printing)"
        if self._text_differs(photo, best):
            # the art matches but the text doesn't: ask the AI which language it is
            ai = reader.read(img) if reader is not None else None
            if ai and ai.language:
                reading.language, reading.foil = ai.language, ai.foil
                card = self._in_language(card, reading)
            elif reader is None:
                reading.notes += " · the text doesn't match the English card: it may be in another language"
        return self._foil(img, Result(card, reading, "picture", best.points), best)

    def quick(self, img: np.ndarray) -> tuple[Match, bool] | None:
        """Live recognition, on a frame straight from the camera: by picture only, against the
        pictures on this PC, so nothing waits for the internet or the AI (about 0.2 s). The card if
        the picture is sure of it, and whether it's so clear that one look is enough; else None."""
        if self.index is None or not self.index.count():
            return None
        img = enhance(img)
        ranked, _ = self._match_local(img, self._photo(img), limit=SHORTLIST, prefetch=False)
        if not self._sure(ranked):
            return None
        self._prefetch(ranked[0])           # its details are fetched while the next frame is checked
        return ranked[0], self._clear(ranked)

    def finish(self, img: np.ndarray, match: Match, reader=None) -> Result:
        """The full result for a card live recognition found (foil, language, details)."""
        clean = enhance(img)
        return self._by_picture(clean, self._photo(clean), match, reader, raw=img) or self.identify(img, reader)

    def identify(self, img: np.ndarray, reader=None) -> Result:
        raw, img = img, enhance(img)
        photo = self._photo(img)

        # 1. by picture alone: the cards the fingerprint points to, checked against their pictures on
        #    this PC; if that isn't clear, the closest few against Scryfall's big pictures
        pool: dict[str, tuple[str, str, str]] = {}
        ranked: list[Match] = []
        if self.index is not None and self.index.count():
            ranked, candidates = self._match_local(img, photo)
            if not self._sure(ranked):
                closest = [m.key for m in ranked[:CONFIRM]] or [c.key for c in candidates[:CONFIRM]]
                by_key = {c.key: c for c in candidates}
                pool = {k: (by_key[k].scryfall_id, by_key[k].name, by_key[k].normal_url) for k in closest}
                ranked = self._rank(photo, pool) or ranked
        if self._sure(ranked):
            result = self._by_picture(img, photo, ranked[0], reader, raw=raw)
            if result is not None:
                return result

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
                    (self._card(ai_best.scryfall_id) or ai_card)
                sure = ai_best.points >= SURE_POINTS and ai_best.points >= CLEAR_RATIO * max(other, 1)
                reading.confidence = "high" if sure else "medium"
                reading.notes = f"Read by AI, confirmed by picture ({ai_best.points} matching points)"
                self._remember(card, ai_best)
                return self._foil(img, Result(self._in_language(card, reading), reading, "picture + AI",
                                              ai_best.points), ai_best)
        if best and self._sure(ranked):
            # the AI misread (or read nothing), but the picture is clear
            card = self._card(best.scryfall_id)
            if card:
                note = f"Matched by picture ({best.points} matching points)"
                if reading and reading.name:
                    note += f"; the AI read “{reading.name}”"
                reading = CardReading(name=card["name"], set_code=card.get("set"),
                                      collector_number=card.get("collector_number"), confidence="medium",
                                      language=reading.language if reading else None,
                                      foil=bool(reading and reading.foil), notes=note)
                return self._foil(img, Result(self._in_language(card, reading), reading, "picture", best.points),
                                  best)
        if ai_card and not ranked:
            return self._foil(img, Result(self._in_language(ai_card, reading), reading, "AI", 0), None)   # no pictures
        if ai_card:
            # the picture couldn't confirm the AI's answer: never "high", and "low" if it looks like another card
            reading.confidence = "low" if best and best.name.lower() not in _face_names(ai_card) else \
                ("medium" if reading.confidence == "high" else reading.confidence)
            reading.notes = "Read by AI; the picture couldn't confirm it, so please check"
            return self._foil(img, Result(self._in_language(ai_card, reading), reading, "AI",
                                          best.points if best else 0), None)
        if best:
            card = self._card(best.scryfall_id)
            if card:
                reading = CardReading(name=card["name"], set_code=card.get("set"),
                                      collector_number=card.get("collector_number"), confidence="low",
                                      notes=f"Best guess by picture ({best.points} matching points): please check")
                return self._foil(img, Result(card, reading, "picture", best.points), best)
        raise NotRecognised(why_not(img, reader, reading, ai_card,
                                    searched_pictures=bool(self.index is not None and self.index.count())))


# ------------------------------------------------------------ why it failed
DARK = 60          # average brightness (0-255) of the card below this: too dark to read
BLURRY = 18        # detail (variance of the Laplacian at 250x350) below this: too blurry


def picture_problems(img: np.ndarray) -> list[str]:
    """What's wrong with a card picture that a person could fix: "dark", "blurry"."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    m = int(gray.shape[1] * 0.06)                      # leave out the border
    gray = cv2.resize(gray[m:-m or None, m:-m or None], (250, 350), interpolation=cv2.INTER_AREA)
    if gray.mean() < DARK:
        return ["dark"]
    return ["blurry"] if cv2.Laplacian(gray, cv2.CV_64F).var() < BLURRY else []


def why_not(img, reader, reading, ai_card, searched_pictures: bool) -> str:
    """Explain, in plain words, why a card wasn't recognised and what to try."""
    reasons, problems = [], picture_problems(img)
    if "dark" in problems:
        reasons.append("the picture is too dark")
    elif "blurry" in problems:
        reasons.append("the picture is blurry")
    misread = False
    if reader is not None:
        if reading is None or not (reading.name or (reading.set_code and reading.collector_number)):
            reasons.append("the AI couldn't make out the card's name")
            misread = True
        elif not ai_card:
            reasons.append(f"the AI read “{reading.name}”, but Scryfall has no card called that")
            misread = True
    if searched_pictures:
        reasons.append("no picture in the picture index looks like it")
    if not reasons:
        reasons.append("nothing matched it")
    if "dark" in problems:
        tip = "Add more light, or turn on a lamp near the webcam."
    elif "blurry" in problems:
        tip = "Hold the card still and flat, about 20-30 cm from the webcam, or use Tune camera."
    elif misread:
        tip = "Make sure the card's name is in view and not hidden by glare: tilt it away from the lamp."
    else:
        tip = "Try more light, less glare, or hold it closer."
    return f"Couldn't recognise this card: {', and '.join(reasons)}. {tip}"

