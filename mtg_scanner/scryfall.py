"""Small Scryfall API client with rate limiting and an on-disk image cache.

API docs: https://scryfall.com/docs/api
Scryfall asks for a User-Agent, an Accept header and at most ~10 requests/second.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import quote, urlparse

import requests

API = "https://api.scryfall.com"
HEADERS = {"User-Agent": "MTGCardScanner/1.0", "Accept": "application/json;q=0.9,*/*;q=0.8"}

# Only ever talk to Scryfall's own hosts, even when following URLs found in responses.
API_HOSTS = {"api.scryfall.com"}
IMAGE_HOSTS = {"cards.scryfall.io", "c1.scryfall.com", "c2.scryfall.com", "img.scryfall.com"}
WEB_HOSTS = {"scryfall.com", "www.scryfall.com"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# What a set code / collector number can look like (e.g. "MKM", "PLST", "123", "45a", "★7").
SET_CODE_RE = re.compile(r"^[A-Za-z0-9]{2,6}$")
NUMBER_RE = re.compile(r"^[A-Za-z0-9★†\-]{1,10}$")
LANG_RE = re.compile(r"^[a-z]{2,3}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def is_allowed_url(url: str | None, hosts: set[str]) -> bool:
    try:
        u = urlparse(url or "")
    except ValueError:
        return False
    return u.scheme == "https" and u.hostname in hosts


class ScryfallError(Exception):
    pass


class RateLimited(ScryfallError):
    pass


# Scryfall allows ~10 requests/second in general, but only ~2/second for searches
# and card lookups (checked: faster bursts get HTTP 429 "slow down").
SLOW_PATHS = ("/cards/search", "/cards/named", "/cards/random", "/cards/collection", "/cards/autocomplete")
SLOW_INTERVAL = 0.55
# Scryfall cuts search queries off at about 1000 characters.
MAX_QUERY_CHARS = 900


PRINTS_MAX_AGE = 3 * 24 * 3600         # printing lists are asked again after this (prices move)
PRINTS_KEPT = 5000                     # printing lists kept on the PC (about 20 kB each)


class PrintingsKept:
    """Printing lists from Scryfall, kept on this PC (they rarely change, and are needed again and
    again: to choose a scanned card's printing, and for the set buttons)."""

    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._puts = 0
        try:
            self.db = self._open(path)
        except sqlite3.OperationalError:         # (in use, or can't be opened: do without this time)
            self.db = self._open(":memory:")
        except sqlite3.DatabaseError:            # damaged: it's only a copy, start again
            try:
                Path(path).unlink(missing_ok=True)
                self.db = self._open(path)
            except (OSError, sqlite3.Error):
                self.db = self._open(":memory:")

    @staticmethod
    def _open(path) -> sqlite3.Connection:
        db = sqlite3.connect(str(path), check_same_thread=False)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS prints (url TEXT PRIMARY KEY, at REAL, data BLOB)")
            db.execute("SELECT COUNT(*) FROM prints").fetchone()
        except sqlite3.Error:
            db.close()                           # (Windows can't delete a file that's still open)
            raise
        return db

    def get(self, url: str) -> tuple[float, list[dict]] | None:
        with self._lock:
            try:
                row = self.db.execute("SELECT at, data FROM prints WHERE url=?", (url,)).fetchone()
                return (row[0], json.loads(zlib.decompress(row[1]))) if row else None
            except (sqlite3.Error, zlib.error, ValueError):
                return None

    def put(self, url: str, data: list[dict]) -> None:
        with self._lock:
            try:
                self.db.execute("INSERT OR REPLACE INTO prints VALUES (?, ?, ?)",
                                (url, time.time(), zlib.compress(json.dumps(data).encode(), 6)))
                if self._puts % 100 == 0:        # (tidied now and then, not every time)
                    self.db.execute("DELETE FROM prints WHERE url NOT IN "
                                    "(SELECT url FROM prints ORDER BY at DESC LIMIT ?)", (PRINTS_KEPT,))
                self._puts += 1
                self.db.commit()
            except sqlite3.Error:
                pass                             # (only a copy: it's asked again next time)


class Scryfall:
    def __init__(self, cache_dir: Path, min_interval: float = 0.1):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval
        self._last = 0.0
        self._last_slow = 0.0
        self._lock = threading.Lock()
        self.printings = PrintingsKept(self.cache_dir / "printings.db")

    # -- low level -------------------------------------------------------
    def _request(self, method: str, url: str, patient: bool = False, **kw) -> requests.Response:
        """Send a request, keeping to Scryfall's rate limits.

        patient=True (background jobs): if Scryfall still says "slow down", wait and retry.
        Otherwise a RateLimited error is raised so the UI can say so straight away.
        """
        u = urlparse(url)
        if u.hostname not in API_HOSTS:   # images come from a CDN with no rate limit
            return self.session.request(method, url, timeout=20, **kw)
        slow = u.path.startswith(SLOW_PATHS)
        for attempt in range(3):
            with self._lock:
                now = time.monotonic()
                ready = max(self._last + self.min_interval, (self._last_slow + SLOW_INTERVAL) if slow else 0)
                if ready > now:
                    time.sleep(ready - now)
                self._last = time.monotonic()
                if slow:
                    self._last_slow = self._last
            resp = self.session.request(method, url, timeout=30, **kw)
            if resp.status_code != 429:
                return resp
            if not patient or attempt == 2:
                raise RateLimited("Scryfall asked us to slow down. Try again in a minute.")
            try:
                delay = float(resp.headers.get("Retry-After", 60))
            except ValueError:
                delay = 60
            time.sleep(min(max(delay, 5), 120))
        raise RateLimited("Scryfall asked us to slow down. Try again in a minute.")

    def _get(self, url: str, params: dict | None = None, patient: bool = False) -> requests.Response:
        return self._request("GET", url, patient, params=params)

    def _post(self, path: str, body: dict, patient: bool = False) -> requests.Response:
        return self._request("POST", API + path, patient, json=body)

    def _json(self, path: str, params: dict | None = None, patient: bool = False) -> dict | None:
        resp = self._get(API + path, params, patient)
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            try:
                detail = resp.json().get("details", resp.text)
            except ValueError:
                detail = resp.text
            raise ScryfallError(f"Scryfall {resp.status_code}: {detail}")
        return resp.json()

    # -- lookups ---------------------------------------------------------
    def by_set_number(self, set_code: str, number: str, lang: str | None = None) -> dict | None:
        set_code, number = set_code.strip(), number.strip()
        # These values can come from an imported file: never put anything unexpected into the
        # request path.
        if not SET_CODE_RE.match(set_code) or not NUMBER_RE.match(number):
            return None
        number = number.lstrip("0") or "0"
        path = f"/cards/{quote(set_code.lower(), safe='')}/{quote(number, safe='')}"
        if lang and lang != "en" and LANG_RE.match(lang):
            card = self._json(f"{path}/{lang}")
            if card:
                return card
        return self._json(path)

    def by_id(self, scryfall_id: str) -> dict | None:
        if not UUID_RE.match(scryfall_id or ""):
            return None
        return self._json(f"/cards/{scryfall_id}")

    def named(self, name: str, set_code: str | None = None) -> dict | None:
        params = {"fuzzy": name[:200]}
        if set_code and SET_CODE_RE.match(set_code.strip()):
            params["set"] = set_code.lower()
            card = self._json("/cards/named", params)
            if card:
                return card
            params.pop("set")
        return self._json("/cards/named", params)

    def search(self, query: str, unique: str = "prints", order: str = "released") -> list[dict]:
        data = self._json("/cards/search", {"q": query[:MAX_QUERY_CHARS], "unique": unique, "order": order})
        return data.get("data", []) if data else []

    def search_page(self, query: str, unique: str = "cards", order: str = "name", direction: str = "auto",
                    page: int = 1) -> tuple[list[dict], int, bool]:
        """One page (up to 175 cards) of a search: (cards, how many there are in all, more to come?)."""
        data = self._json("/cards/search", {"q": query[:MAX_QUERY_CHARS], "unique": unique, "order": order,
                                            "dir": direction, "page": page})
        if not data:
            return [], 0, False
        return data.get("data", []), int(data.get("total_cards") or 0), bool(data.get("has_more"))

    def prints_of(self, card: dict) -> list[dict]:
        """Every printing of a card. Kept on this PC for a few days (prices move): asked again
        after that, and when Scryfall can't be reached, the printings kept earlier are used."""
        url = card.get("prints_search_uri")
        if not is_allowed_url(url, API_HOSTS):
            return [card]
        kept = self.printings.get(url)
        if kept is not None and kept[0] >= time.time() - PRINTS_MAX_AGE:
            return kept[1]
        try:
            resp = self._get(url)
            data = (resp.json().get("data") if resp.status_code == 200 else None) or None
        except (requests.RequestException, RateLimited, ValueError):
            if kept is not None:
                return kept[1]
            raise
        if data is None:
            return kept[1] if kept is not None else [card]
        self.printings.put(url, data)
        return data

    def collection(self, identifiers: list[dict], patient: bool = False) -> tuple[list[dict], list[dict]]:
        """Look up many cards at once (75 per request). Returns (found, not_found)."""
        found, missing = [], []
        for i in range(0, len(identifiers), 75):
            resp = self._post("/cards/collection", {"identifiers": identifiers[i:i + 75]}, patient)
            if resp.status_code != 200:
                raise ScryfallError(f"Scryfall {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            found += data.get("data", [])
            missing += data.get("not_found", [])
        return found, missing

    def names_with_tag(self, tag: str, names: list[str], patient: bool = True) -> set[str]:
        """Which of these card names carry Scryfall oracle tag `tag`? (lower-case names)

        `names` must fit in one query: use name_batches() to split a long list.
        """
        q = f"otag:{tag} (" + " or ".join(f'!"{n}"' for n in names) + ")"
        out, url, params = set(), API + "/cards/search", {"q": q, "unique": "cards"}
        while url:
            resp = self._get(url, params, patient)
            if resp.status_code == 404:      # none of them have this tag
                break
            if resp.status_code != 200:
                raise ScryfallError(f"Scryfall {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            out.update(c["name"].lower() for c in data.get("data", []))
            url, params = (data.get("next_page"), None) if data.get("has_more") else (None, None)
            if url and not is_allowed_url(url, API_HOSTS):
                break
        return out

    def _all_pages(self, params: dict, patient: bool = False) -> list[dict]:
        """Every card a search finds, all pages."""
        out, url = [], API + "/cards/search"
        while url and is_allowed_url(url, API_HOSTS):
            resp = self._get(url, params, patient)
            if resp.status_code == 404:          # nothing found
                break
            if resp.status_code != 200:
                raise ScryfallError(f"Scryfall {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            out += data.get("data", [])
            url, params = (data.get("next_page"), None) if data.get("has_more") else (None, None)
        return out

    def _kept(self, key: str, max_age: float, fetch) -> list:
        """What fetch() gives, kept on this PC; when it can't be reached, what was kept earlier."""
        kept = self.printings.get(key)
        if kept is not None and kept[0] >= time.time() - max_age:
            return kept[1]
        try:
            data = fetch()
        except (requests.RequestException, ScryfallError, ValueError):
            if kept is not None:
                return kept[1]
            raise
        self.printings.put(key, data)
        return data

    def names_where(self, query: str) -> set[str]:
        """The names (lower case) of every card a search finds. Kept for a week."""
        return set(self._kept("names:" + query, 7 * 24 * 3600, lambda: [
            c["name"].lower() for c in self._all_pages({"q": query, "unique": "cards"})]))

    def sets(self) -> dict[str, dict]:
        """{set code: Scryfall's set}. Kept for a day."""
        def fetch():
            data = self._json("/sets") or {}
            return [{k: s.get(k) for k in ("code", "name", "card_count", "printed_size", "released_at", "set_type",
                                           "digital")} for s in data.get("data", [])]
        return {s["code"]: s for s in self._kept("sets", 24 * 3600, fetch)}

    def set_cards(self, code: str) -> list[dict]:
        """Every card of a set, by number. Kept for a day (prices move)."""
        if not SET_CODE_RE.match(code):
            return []
        keep = ("id", "name", "set", "set_name", "collector_number", "rarity", "prices", "image_uris", "card_faces",
                "type_line", "mana_cost", "oracle_text", "scryfall_uri", "finishes", "lang")
        return self._kept("set:" + code.lower(), 24 * 3600, lambda: [
            {k: c[k] for k in keep if k in c}
            for c in self._all_pages({"q": f"set:{code.lower()}", "unique": "prints", "order": "set"})])

    def autocomplete(self, text: str) -> list[str]:
        data = self._json("/cards/autocomplete", {"q": text})
        return data.get("data", []) if data else []

    # -- images ----------------------------------------------------------
    def image_path(self, card: dict, size: str = "normal") -> Path | None:
        return self.image_path_for_url(image_url(card, size))

    def cached_image(self, url: str | None) -> Path | None:
        """The cached file for an image URL, without downloading anything."""
        if not url:
            return None
        path = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".jpg")
        return path if path.exists() else None

    def image_path_for_url(self, url: str | None) -> Path | None:
        if not url or not is_allowed_url(url, IMAGE_HOSTS):
            return None
        path = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".jpg")
        if not path.exists():
            resp = self._get(url)
            if resp.status_code != 200:
                return None
            if not resp.headers.get("Content-Type", "").startswith("image/"):
                return None
            if len(resp.content) > MAX_IMAGE_BYTES:
                return None
            # write then rename: no half-written cache files (one temp name per thread: downloads run in parallel)
            tmp = path.with_suffix(f".{threading.get_ident()}.part")
            tmp.write_bytes(resp.content)
            tmp.replace(path)
        return path


def name_batches(names: list[str], budget: int = MAX_QUERY_CHARS) -> list[list[str]]:
    """Split names into groups whose  !"name" or ...  query stays under the length limit."""
    batches, cur, size = [], [], 40
    for n in names:
        if '"' in n:      # can't be quoted in a search; very rare
            continue
        cost = len(n) + 8
        if cur and size + cost > budget:
            batches.append(cur)
            cur, size = [], 40
        cur.append(n)
        size += cost
    if cur:
        batches.append(cur)
    return batches


def image_url(card: dict, size: str = "normal") -> str | None:
    if "image_uris" in card:
        return card["image_uris"].get(size)
    faces = card.get("card_faces") or []
    if faces and "image_uris" in faces[0]:  # double-faced cards
        return faces[0]["image_uris"].get(size)
    return None


def card_faces_with_images(card: dict, size: str = "normal") -> list[dict]:
    """The faces of a card that has its own picture on the back (transform, modal
    double-faced, reversible, battles ...). Empty for one-sided cards, and for split,
    adventure and flip cards, which print both halves on the front."""
    faces = [f for f in card.get("card_faces") or [] if (f.get("image_uris") or {}).get(size)]
    return faces if len(faces) >= 2 and "image_uris" not in card else []


def back_image_url(card: dict, size: str = "normal") -> str:
    """URL of the back picture, or "" when the card has no different back."""
    faces = card_faces_with_images(card, size)
    return faces[1]["image_uris"][size] if faces else ""


def card_text(card: dict) -> str:
    """Oracle text including both faces for split / double-faced cards."""
    if card.get("oracle_text"):
        return card["oracle_text"]
    faces = card.get("card_faces") or []
    return "\n//\n".join(f"{f.get('name')}: {f.get('oracle_text', '')}" for f in faces)


def has_prices(card: dict) -> bool:
    prices = card.get("prices") or {}
    return any(prices.get(k) for k in ("usd", "usd_foil", "usd_etched", "eur", "eur_foil", "tix"))


def with_english_prices(card: dict, english: dict) -> dict:
    """Scryfall often has no prices for other languages: use the English printing's then."""
    if has_prices(card):
        return card
    return {**card, "prices": dict(english.get("prices") or {})}


# Ways apps and people write a card's language -> Scryfall's language code.
LANGUAGE_CODES = {"en": "en", "english": "en", "de": "de", "german": "de", "deutsch": "de", "fr": "fr", "french": "fr",
         "it": "it", "italian": "it", "es": "es", "spanish": "es", "sp": "es", "pt": "pt", "portuguese": "pt",
         "ja": "ja", "jp": "ja", "japanese": "ja", "ko": "ko", "kr": "ko", "korean": "ko", "ru": "ru",
         "russian": "ru", "zhs": "zhs", "zhcn": "zhs", "cs": "zhs", "chinesesimplified": "zhs",
         "simplifiedchinese": "zhs", "chinese": "zhs", "zht": "zht", "zhtw": "zht", "ct": "zht",
         "chinesetraditional": "zht", "traditionalchinese": "zht", "ph": "ph", "phyrexian": "ph",
         "he": "he", "hebrew": "he", "la": "la", "latin": "la", "grc": "grc", "ar": "ar", "arabic": "ar",
         "sa": "sa", "sanskrit": "sa", "ancientgreek": "grc"}
LANGUAGE_NAMES = {"en": "English", "de": "German", "fr": "French", "it": "Italian", "es": "Spanish",
                  "pt": "Portuguese", "ja": "Japanese", "ko": "Korean", "ru": "Russian",
                  "zhs": "Simplified Chinese", "zht": "Traditional Chinese", "ph": "Phyrexian", "he": "Hebrew",
                  "la": "Latin", "grc": "Ancient Greek", "ar": "Arabic", "sa": "Sanskrit"}
