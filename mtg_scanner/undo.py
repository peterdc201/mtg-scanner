"""Undo for the collection: the last STEPS things done to it, one at a time.

SQLite's own undo technique: temporary triggers note, for each change to the cards, binders and lists,
the SQL that reverses it. Only changes made inside a step are noted (adding, removing, moving,
quantities, conditions, binders, imports): not price updates or tagging, so undoing never puts
old prices back. The notes are temporary: they go when the app closes.
"""
from __future__ import annotations

import contextlib
import sqlite3

STEPS = 20
# what an undone change to a card puts back (not its prices or tags, which move on by themselves)
_CARD_STATE = ("binder_id", "quantity", "condition", "foil", "lang", "updated_at")


def _cols(db, table: str) -> list[str]:
    return [r[1] for r in db.execute(f"PRAGMA main.table_info({table})")]   # nosec B608 - our own table names


def _values(cols, ref: str) -> str:
    return " || ',' || ".join(f"quote({ref}.{c})" for c in cols)


class UndoLog:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.depth = 0
        db.executescript("""
            CREATE TEMP TABLE IF NOT EXISTS undo_state (step INTEGER, active INTEGER);
            CREATE TEMP TABLE IF NOT EXISTS undo_steps (step INTEGER PRIMARY KEY, label TEXT);
            CREATE TEMP TABLE IF NOT EXISTS undo_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, step INTEGER, sql TEXT);
        """)
        if not db.execute("SELECT 1 FROM undo_state").fetchone():
            db.execute("INSERT INTO undo_state VALUES (0, 0)")
        on = "WHEN (SELECT active FROM undo_state) = 1"
        note = "INSERT INTO undo_log (step, sql) VALUES ((SELECT step FROM undo_state), "
        for table, state in (("cards", _CARD_STATE), ("binders", ("name",)), ("lists", ("name",)),
                             ("list_cards", ("list_id", "quantity", "foil"))):
            cols = _cols(db, table)
            sets = " || ', ' || ".join(f"'{c}=' || quote(old.{c})" for c in state if c in cols)
            db.executescript(f"""
                CREATE TEMP TRIGGER IF NOT EXISTS undo_{table}_insert AFTER INSERT ON main.{table} {on}
                BEGIN {note} 'DELETE FROM main.{table} WHERE id=' || new.id); END;
                CREATE TEMP TRIGGER IF NOT EXISTS undo_{table}_delete AFTER DELETE ON main.{table} {on}
                BEGIN {note} 'INSERT INTO main.{table} ({", ".join(cols)}) VALUES (' || {_values(cols, "old")} || ')'); END;
                CREATE TEMP TRIGGER IF NOT EXISTS undo_{table}_update AFTER UPDATE ON main.{table} {on}
                BEGIN {note} 'UPDATE main.{table} SET ' || {sets} || ' WHERE id=' || old.id); END;
            """)   # nosec B608 - built from our own table and column names
        db.commit()

    @contextlib.contextmanager
    def step(self, label: str):
        """Everything done inside is one step to undo, saved in one go at the end; if something goes
        wrong halfway, none of it is kept. (Steps inside steps are part of the outer one.)"""
        if self.depth:
            self.depth += 1
            try:
                yield
            finally:
                self.depth -= 1
            return
        self.db.commit()                # (so that a rollback only takes back this step)
        n = (self.db.execute("SELECT MAX(step) FROM undo_steps").fetchone()[0] or 0) + 1
        self.db.execute("UPDATE undo_state SET step=?, active=1", (n,))
        self.db.execute("INSERT INTO undo_steps VALUES (?, ?)", (n, label))
        self.depth = 1
        try:
            yield
        except BaseException:
            self.depth = 0
            self.db.rollback()
            raise
        else:
            self.depth = 0
            self.db.execute("UPDATE undo_state SET active=0")
            if not self.db.execute("SELECT 1 FROM undo_log WHERE step=?", (n,)).fetchone():
                self.db.execute("DELETE FROM undo_steps WHERE step=?", (n,))      # nothing changed
            old = [r[0] for r in self.db.execute("SELECT step FROM undo_steps ORDER BY step DESC")][STEPS:]
            for s in old:
                self.db.execute("DELETE FROM undo_log WHERE step=?", (s,))
                self.db.execute("DELETE FROM undo_steps WHERE step=?", (s,))
            self.db.commit()

    def last(self) -> str | None:
        """What the next undo would undo."""
        row = self.db.execute("SELECT label FROM undo_steps ORDER BY step DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM undo_steps").fetchone()[0]

    def undo(self) -> str | None:
        """Undo the last step. Returns what was undone (None: nothing to undo)."""
        row = self.db.execute("SELECT step, label FROM undo_steps ORDER BY step DESC LIMIT 1").fetchone()
        if not row:
            return None
        step, label = row
        sqls = [r[0] for r in self.db.execute("SELECT sql FROM undo_log WHERE step=? ORDER BY seq DESC", (step,))]
        try:
            for sql in sqls:
                self.db.execute(sql)
        except sqlite3.Error:
            self.db.rollback()          # (changed since in a way that can't be undone: left as it is)
            label = None
        self.db.execute("DELETE FROM undo_log WHERE step=?", (step,))
        self.db.execute("DELETE FROM undo_steps WHERE step=?", (step,))
        self.db.commit()
        return label

    def forget(self) -> None:
        self.db.execute("DELETE FROM undo_log")
        self.db.execute("DELETE FROM undo_steps")
        self.db.commit()
