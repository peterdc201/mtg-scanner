"""Daily copies of the collection, and getting it back if the file is ever damaged.

A copy of collection.db is made once a day into the "backups" folder next to it; the last
KEEP copies are kept. If the app finds the collection damaged when it starts, it offers to put
back the newest copy that is still good.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import time
from datetime import date
from pathlib import Path

KEEP = 7


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "backups"


KEEP_ELSEWHERE = 14
ELSEWHERE = "MTG Card Scanner backups"      # the folder made in the folder you choose


def elsewhere(chosen: str | Path | None) -> Path | None:
    """The backups folder inside the folder you chose (a USB stick, OneDrive, Google Drive…)."""
    return Path(chosen) / ELSEWHERE if chosen else None


def _copy(db: sqlite3.Connection, dest: Path, lock=None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.unlink(missing_ok=True)                 # (left over from a copy that was cut short)
    out = sqlite3.connect(str(tmp))
    try:
        if lock is not None:
            with lock:
                db.backup(out)
        else:
            db.backup(out)
    finally:
        out.close()
    tmp.replace(dest)


def daily(db: sqlite3.Connection, data_dir: Path, lock=None) -> Path | None:
    """Copy the open collection to backups/collection-YYYY-MM-DD.db, once a day."""
    dest_dir = folder(data_dir)
    dest = dest_dir / f"collection-{date.today().isoformat()}.db"
    if dest.exists():
        return None
    _copy(db, dest, lock)
    for old in sorted(dest_dir.glob("collection-*.db"))[:-KEEP]:
        old.unlink(missing_ok=True)
    return dest


def to_folder(db: sqlite3.Connection, chosen: str | Path, lock=None, again: bool = False) -> Path | None:
    """Copy the collection into the folder you chose, once a day (again=True: now, even if today's
    copy is there). Raises OSError when the folder can't be reached (e.g. the USB stick is out)."""
    root = Path(chosen)
    if not root.is_dir():
        raise FileNotFoundError(f"{root} isn't there (unplugged, or not signed in?)")
    dest_dir = elsewhere(root)
    dest = dest_dir / f"collection-{date.today().isoformat()}.db"
    if dest.exists() and not again:
        return None
    # copied on this PC first (quick, and the collection is only held for that), then to the folder:
    # a slow USB stick or cloud drive never keeps the window waiting
    with tempfile.TemporaryDirectory(prefix="mtg-backup-") as here:
        local = Path(here) / dest.name
        try:
            _copy(db, local, lock)
        except sqlite3.Error as e:
            raise OSError(str(e)) from e
        dest_dir.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(".part")
        shutil.copyfile(local, part)
        part.replace(dest)
    for old in sorted(dest_dir.glob("collection-*.db"))[:-KEEP_ELSEWHERE]:
        old.unlink(missing_ok=True)
    return dest


def is_good(path: Path) -> bool:
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            ok = con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            return ok and con.execute("SELECT COUNT(*) FROM cards").fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


def newest_good(data_dir: Path, chosen: str | Path | None = None) -> Path | None:
    """The newest backup that's still good: on this PC, or in the folder you chose."""
    places = [folder(data_dir)] + ([elsewhere(chosen)] if chosen else [])
    found = []
    for place in places:
        try:
            found += list(place.glob("collection-*.db"))
        except OSError:
            continue
    for path in sorted(found, key=lambda p: p.name, reverse=True):
        if is_good(path):
            return path
    return None


def set_aside(db_path: Path) -> Path:
    """Keep the damaged file (renamed) rather than deleting it."""
    dest = db_path.with_name(f"collection-damaged-{time.strftime('%Y%m%d-%H%M%S')}.db")
    db_path.replace(dest)
    for extra in ("-wal", "-shm", "-journal"):
        side = db_path.with_name(db_path.name + extra)
        if side.exists():
            side.replace(dest.with_name(dest.name + extra))
    return dest


def restore(backup: Path, db_path: Path) -> None:
    set_aside(db_path)
    src = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    out = sqlite3.connect(str(db_path))
    try:
        src.backup(out)
    finally:
        src.close()
        out.close()
