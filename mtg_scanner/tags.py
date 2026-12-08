"""Tag cards by what they do, using Scryfall's community "Tagger" oracle tags.

Scryfall doesn't include these tags in card data: the only way to read them is to
search (e.g. otag:ramp). So for each tag we ask "which of these ~40 card names
have it?", and remember the answers. Each card name is only checked once.

Every tag below was checked against Scryfall (December 2026).
"""
from __future__ import annotations

import re
import threading
import time

from .scryfall import name_batches

# Label shown in the app -> Scryfall oracle tag
TAGS: dict[str, str] = {
    "Ramp": "ramp",
    "Mana rock": "mana-rock",
    "Mana dork": "mana-dork",
    "Removal": "removal",
    "Board wipe": "board-wipe",
    "Counterspell": "counterspell",
    "Card draw": "draw",
    "Card advantage": "card-advantage",
    "Tutor": "tutor",
    "Recursion": "recursion",
    "Reanimate": "reanimate",
    "Lifegain": "lifegain",
    "Burn": "burn",
    "Discard": "discard",
    "Mill": "mill",
    "Self-mill": "self-mill",
    "Sac outlet": "sacrifice-outlet",
    "Protection": "protection",
    "Graveyard hate": "graveyard-hate",
    "Evasion": "evasion",
    "Anthem": "anthem",
    "Flicker": "flicker",
    "Copy": "copy",
    "Combat trick": "combat-trick",
    "Extra turn": "extra-turn",
    "Landfall": "landfall",
    "Lands matter": "lands-matter",
    "Tax": "tax",
}
# Worked out from the rules text, because Scryfall has no tag for it.
LOCAL_TAGS = {
    "Makes tokens": re.compile(r"\bcreates?\b[^.]*\btokens?\b", re.IGNORECASE),
}
ALL_TAGS = sorted([*TAGS, *LOCAL_TAGS])

# Leave room for scanning: the tagger waits this long between its own searches.
PAUSE = 0.8


class Tagger:
    def __init__(self, collection, scryfall):
        self.col = collection
        self.scryfall = scryfall
        self._lock = threading.Lock()
        self.running = False

    def pending(self) -> int:
        return len(self.col.untagged_names())

    def run(self, progress=None, stop: threading.Event | None = None) -> int:
        """Tag every card name not tagged yet. Returns how many names were tagged."""
        if not self._lock.acquire(blocking=False):
            return 0          # already running
        self.running = True
        try:
            return self._run(progress, stop)
        finally:
            self.running = False
            self._lock.release()

    def _run(self, progress, stop) -> int:
        # Keywords come with normal card data: fill in any that are missing first.
        ids = self.col.missing_keywords()
        for i in range(0, len(ids), 75):
            found, _ = self.scryfall.collection([{"id": x} for x in ids[i:i + 75]], patient=True)
            self.col.save_keywords(found)

        names = self.col.untagged_names()
        batches = name_batches(names)
        steps, step, done = len(batches) * len(TAGS), 0, 0
        for batch in batches:
            found: dict[str, set[str]] = {n: set() for n in batch}
            lower = {n.lower(): n for n in batch}
            for label, slug in TAGS.items():
                if stop and stop.is_set():
                    return done
                for hit in self.scryfall.names_with_tag(slug, batch, patient=True):
                    if hit in lower:
                        found[lower[hit]].add(label)
                step += 1
                if progress:
                    progress(step, steps)
                if stop is not None:
                    if stop.wait(PAUSE):
                        return done
                else:
                    time.sleep(PAUSE)
            texts = self.col.oracle_texts(batch)
            for n in batch:
                for label, rx in LOCAL_TAGS.items():
                    if rx.search(texts.get(n, "")):
                        found[n].add(label)
            self.col.save_tags(found)   # saved per batch, so progress survives closing the app
            done += len(batch)
        return done
