"""Daily copies of the collection, and getting it back if the file is ever damaged.

A copy of collection.db is made once a day into the "backups" folder next to it; the last
KEEP copies are kept. If the app finds the collection damaged when it starts, it offers to put
back the newest copy that is still good.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import date
from pathlib import Path

KEEP = 7


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "backups"


def daily(db: sqlite3.Connection, data_dir: Path, lock=None) -> Path | None:
    """Copy the open collection to backups/collection-YYYY-MM-DD.db, once a day."""
    dest_dir = folder(data_dir)
    dest = dest_dir / f"collection-{date.today().isoformat()}.db"
    if dest.exists():
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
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
    for old in sorted(dest_dir.glob("collection-*.db"))[:-KEEP]:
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


def newest_good(data_dir: Path) -> Path | None:
    for path in sorted(folder(data_dir).glob("collection-*.db"), reverse=True):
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
