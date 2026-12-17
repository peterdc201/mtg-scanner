"""Other copies of the app on this PC: after an update, the new version removes them and their
shortcuts (installer/tidy_copies.ps1, the same script Setup runs). Windows only, and only for a copy
installed by Setup: a program run from anywhere else (a download, a build folder) never removes the
installed one."""
from __future__ import annotations

import os
import subprocess  # nosec B404 - runs Windows PowerShell with the app's own script
import sys
from pathlib import Path

from . import updater


def script() -> Path:
    base = Path(getattr(sys, "_MEIPASS", "")) if updater.is_frozen() else updater.source_root()
    return base / "installer" / "tidy_copies.ps1"


def install_dir() -> Path | None:
    """Where Setup installed this copy, or None if it wasn't installed by Setup."""
    if updater.is_frozen():
        here = Path(sys.executable).resolve().parent
    else:
        root = updater.source_root()
        here = root.parent if root.name == "app" else root
    return here if (here / "Uninstall.exe").is_file() else None


def available() -> bool:
    """Whether this copy tidies up after itself: a Windows copy installed by Setup."""
    return sys.platform == "win32" and install_dir() is not None and script().is_file()


def remove_others(timeout: float = 180) -> list[str]:
    """Remove the other copies. Returns what was done, one line each ([] when nothing was to do)."""
    keep, ps1 = install_dir(), script()
    if sys.platform != "win32" or keep is None or not ps1.is_file():
        return []
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / \
        "powershell.exe"
    try:
        r = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-File", str(ps1), "-Keep", str(keep)],
                           capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # nosec B603
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in r.stdout.splitlines()
            if line.strip().startswith(("Removed", "Couldn't"))]
