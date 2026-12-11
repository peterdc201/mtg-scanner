"""Starting up: a damaged collection file is offered its backup; errors land in error.log."""
import sys

from mtg_scanner import __main__ as M
from mtg_scanner import backups, crashlog
from mtg_scanner.collection import Collection


def test_damaged_collection_offers_the_backup(tmp_path, monkeypatch):
    col = Collection(tmp_path / "collection.db")
    col.add({"id": "a", "name": "Sol Ring", "set": "c21", "collector_number": "1", "prices": {"usd": "1"}},
            quantity=3)
    backups.daily(col.db, tmp_path, col.lock)
    col.db.close()
    db = tmp_path / "collection.db"
    db.write_bytes(b"garbage" * 500)
    asked = []
    monkeypatch.setattr(M.messagebox, "askyesno", lambda title, msg, **k: (asked.append(msg), False)[1])
    assert M.check_collection(tmp_path, None) is False                    # said no twice: don't start
    assert len(asked) == 2 and "backup" in asked[0] and db.read_bytes().startswith(b"garbage")
    monkeypatch.setattr(M.messagebox, "askyesno", lambda *a, **k: True)
    assert M.check_collection(tmp_path, None) is True
    again = Collection(db)
    assert again.totals()[1] == 3
    again.db.close()


def test_good_or_missing_collection_starts_straight_away(tmp_path, monkeypatch):
    monkeypatch.setattr(M.messagebox, "askyesno", lambda *a, **k: 1 / 0)    # must not ask
    assert M.check_collection(tmp_path, None) is True
    Collection(tmp_path / "collection.db").db.close()
    assert M.check_collection(tmp_path, None) is True


def test_error_log_is_kept_short(tmp_path, monkeypatch):
    monkeypatch.setattr(crashlog, "MAX_BYTES", 2000)
    crashlog.install(tmp_path)
    for i in range(30):
        try:
            raise ValueError(f"problem {i}")
        except ValueError:
            crashlog.write("test", *sys.exc_info())
    assert (tmp_path / "error.log").stat().st_size < 4000
    assert (tmp_path / "error.old.log").exists()
