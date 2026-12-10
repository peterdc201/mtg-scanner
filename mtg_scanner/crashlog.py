"""Keep the app running through unexpected errors, and write them to error.log.

The app is started without a console window, so an error message printed to the console would
be lost. Everything unexpected goes to ~/.mtg_scanner/error.log instead (kept small), where it
can be looked at or sent along with a bug report.
"""
from __future__ import annotations

import datetime
import sys
import threading
import traceback
from pathlib import Path

MAX_BYTES = 512 * 1024
_path: Path | None = None
_lock = threading.Lock()
_seen: dict[str, int] = {}      # the same error over and over is written a few times only


def log_path() -> Path | None:
    return _path


def write(where: str, exc_type, exc, tb) -> None:
    if _path is None:
        return
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    key = text[-400:]
    with _lock:
        _seen[key] = _seen.get(key, 0) + 1
        if _seen[key] > 3:
            return
        try:
            if _path.exists() and _path.stat().st_size > MAX_BYTES:
                _path.replace(_path.with_suffix(".old.log"))
            with open(_path, "a", encoding="utf-8") as f:
                f.write(f"--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S} · {where}\n{text}\n")
        except OSError:
            pass
    if sys.stderr is not None:          # running from a terminal: show it there too
        try:
            sys.stderr.write(text)
        except Exception:  # nosec B110 - a broken console must not cause a second error
            pass


def install(data_dir: Path, root=None) -> None:
    """Log errors from the window's event handlers, background threads and the program itself."""
    global _path
    _path = Path(data_dir) / "error.log"
    sys.excepthook = lambda t, e, tb: write("program", t, e, tb)
    threading.excepthook = lambda a: write(f"thread {a.thread.name if a.thread else '?'}",
                                           a.exc_type, a.exc_value, a.exc_traceback)
    if root is not None:
        # Tk would print the error and carry on; we also keep it in the log
        root.report_callback_exception = lambda t, e, tb: write("window", t, e, tb)
