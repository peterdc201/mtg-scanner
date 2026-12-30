"""Scan history: the last KEEP cards scanned, each with a small photo of what the camera saw and
what it was read as, so a wrong read can be looked at (and put right) afterwards."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import cv2

KEEP = 300
PHOTO_H = 280                 # pixels high (about 20 kB a photo)


@dataclass
class Scan:
    id: str
    at: float
    card: dict
    how: str                  # e.g. "picture · high confidence"
    photo: str                # file name in the history folder ("" = none)


class ScanHistory:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.index = self.folder / "history.jsonl"
        self._lock = threading.Lock()
        self._n = 0
        self.entries: list[Scan] = self._load()

    def _load(self) -> list[Scan]:
        out = []
        try:
            lines = self.index.read_text(encoding="utf-8").splitlines()
        except OSError:
            return out
        for line in lines:
            try:
                d = json.loads(line)
                if isinstance(d, dict) and isinstance(d.get("card"), dict):
                    out.append(Scan(str(d["id"]), float(d["at"]), d["card"], str(d.get("how", "")),
                                    str(d.get("photo", ""))))
            except (ValueError, KeyError, TypeError):
                continue                       # (a damaged line: the rest still count)
        for s in out:
            if Path(s.photo).name != s.photo:
                s.photo = ""                   # (only ever a file in this folder)
        if len(lines) > KEEP:                  # tidied at every start: a session is rarely long enough
            self.entries = out
            try:
                self._trim()
            except OSError:
                pass                           # nosec B110 - tried again next start
        return out[-KEEP:]

    def add(self, photo, card: dict, how: str = "") -> Scan | None:
        """Note a scanned card. photo: the camera's picture of it (BGR), or None."""
        with self._lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                self._n += 1
                sid = f"{int(time.time() * 1000)}-{self._n}"
                name = ""
                if photo is not None and getattr(photo, "size", 0):
                    h, w = photo.shape[:2]
                    small = cv2.resize(photo, (max(1, round(w * PHOTO_H / h)), PHOTO_H), interpolation=cv2.INTER_AREA)
                    ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 82])
                    if ok:
                        name = f"{sid}.jpg"
                        (self.folder / name).write_bytes(jpg.tobytes())
                scan = Scan(sid, time.time(), card, how, name)
                with open(self.index, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"id": sid, "at": scan.at, "card": card, "how": how, "photo": name}) + "\n")
                self.entries.append(scan)
                if len(self.entries) > KEEP + 50:          # (tidied now and then, not on every scan)
                    self._trim()
                return scan
            except (OSError, ValueError, cv2.error):
                return None                                # history is a help: never stop a scan

    def _trim(self) -> None:
        gone, self.entries = self.entries[:-KEEP], self.entries[-KEEP:]
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps({"id": s.id, "at": s.at, "card": s.card, "how": s.how, "photo": s.photo})
                               + "\n" for s in self.entries), encoding="utf-8")
        tmp.replace(self.index)
        for s in gone:
            if s.photo:
                (self.folder / s.photo).unlink(missing_ok=True)

    def get(self, sid: str) -> Scan | None:
        return next((s for s in self.entries if s.id == sid), None)

    def photo_path(self, scan: Scan) -> Path | None:
        p = self.folder / scan.photo if scan.photo else None
        return p if p is not None and p.exists() else None

    def clear(self) -> None:
        with self._lock:
            for s in self.entries:
                if s.photo:
                    (self.folder / s.photo).unlink(missing_ok=True)
            self.entries = []
            self.index.unlink(missing_ok=True)
