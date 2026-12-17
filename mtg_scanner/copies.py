"""Other copies of the app on this PC: after it's installed or updated, the app removes them and their
shortcuts, so one copy is left. Done here in the app, in plain Python (no scripts run in the
background), once per version.

What counts as another copy, found by what it is rather than by its name:
 - shortcuts (Desktop, OneDrive's Desktop, Start menu) that start MTG Card Scanner from somewhere
   else, start a copy that's gone, or repeat another shortcut in the same folder (one shortcut to
   this copy stays in each folder);
 - install folders of the app elsewhere (from those shortcuts, Windows' "Installed apps" list and
   the usual install place). A folder is only removed when it's clearly an install of this app: it
   holds the program (or the app's code in an "app" folder) and is named "MTG Card Scanner..." or has
   the app's uninstaller in it. A copy that's running is closed first;
 - their entries in "Installed apps".
Never touched: the collection (.mtg_scanner), a program lying loose in a folder like Downloads (only
its shortcuts go), and anything that isn't clearly a copy of the app.

Only a copy installed by Setup tidies up: a program run from anywhere else (a download, a build
folder) never removes the installed one.
"""
from __future__ import annotations

import ntpath
import os
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import updater

APP = "MTG Card Scanner"
PROGRAMS = (f"{APP}.exe", "MTG-Card-Scanner.exe", f"{APP}.old.exe")
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
SETTINGS_KEY = rf"Software\{APP}"


# ---------------------------------------------------------------- shortcut files
def read_shortcut(path: Path) -> tuple[str, str]:
    """(target, arguments) of a Windows shortcut (.lnk), read straight from the file (the format is
    Microsoft's "Shell Link" [MS-SHLLINK]). ("", "") if it can't be read."""
    try:
        data = Path(path).read_bytes()
        if len(data) < 76 or struct.unpack_from("<I", data, 0)[0] != 0x4C:
            return "", ""
        flags = struct.unpack_from("<I", data, 20)[0]
        unicode = bool(flags & 0x80)
        pos = 76
        if flags & 0x01:                                   # a list of shell items: skipped
            pos += 2 + struct.unpack_from("<H", data, pos)[0]
        target = ""
        if flags & 0x02:                                   # where the target is
            info = pos
            size, header, info_flags, _, base, _, suffix = struct.unpack_from("<7I", data, info)
            if header >= 0x24:
                base_u, suffix_u = struct.unpack_from("<2I", data, info + 28)
                if info_flags & 0x01 and base_u:
                    target = _wide(data, info + base_u) + (_wide(data, info + suffix_u) if suffix_u else "")
            if not target and info_flags & 0x01 and base:
                target = _narrow(data, info + base) + _narrow(data, info + suffix)
            pos += size
        strings = []
        for bit in (0x04, 0x08, 0x10, 0x20):               # name, relative path, working folder, arguments
            if flags & bit:
                count = struct.unpack_from("<H", data, pos)[0]
                pos += 2
                n = count * 2 if unicode else count
                raw = data[pos:pos + n]
                strings.append(raw.decode("utf-16-le" if unicode else "mbcs" if os.name == "nt" else "cp1252",
                                          errors="replace"))
                pos += n
            else:
                strings.append("")
        _, relative, _, arguments = strings
        if not target and relative:
            target = ntpath.normpath(ntpath.join(str(Path(path).parent), relative))
        return os.path.expandvars(target), arguments
    except (OSError, struct.error, ValueError):
        return "", ""


def _narrow(data: bytes, at: int) -> str:
    end = data.index(b"\0", at)
    return data[at:end].decode("mbcs" if os.name == "nt" else "cp1252", errors="replace")


def _wide(data: bytes, at: int) -> str:
    end = at
    while end + 2 <= len(data) and data[end:end + 2] != b"\0\0":
        end += 2
    return data[at:end].decode("utf-16-le", errors="replace")


# ---------------------------------------------------------------------- the PC
@dataclass
class PC:
    """The places looked at. The defaults are this user's; the tests use a pretend PC."""
    home: Path
    desktops: list[Path]
    start_menus: list[Path]
    local_appdata: Path
    registry: object | None = None       # winreg, or None to leave Windows' lists alone
    running: object | None = None        # what closes running copies (see _close_running)
    extra_protected: list[Path] = field(default_factory=list)

    @classmethod
    def this_one(cls) -> PC:
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        desktops = [home / "Desktop"] + sorted(p / "Desktop" for p in home.glob("OneDrive*"))
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                desktops.insert(0, Path(os.path.expandvars(winreg.QueryValueEx(k, "Desktop")[0])))
        except (ImportError, OSError):
            winreg = None
        appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return cls(home, desktops, [appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"], local,
                   registry=winreg, running=_close_running,
                   extra_protected=[Path(os.environ[v]) for v in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot",
                                                                 "TEMP", "APPDATA") if os.environ.get(v)])


def _norm(p) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(p))).rstrip("\\/")
    except (TypeError, ValueError):
        return ""


def _inside(path, folder) -> bool:
    p, f = _norm(path), _norm(folder)
    return bool(p and f) and (p == f or p.startswith(f + os.sep))


def _install_of(target: str, arguments: str) -> str:
    """The install folder a shortcut starts the app from, or "" if it doesn't start the app."""
    leaf = ntpath.basename(target)
    if leaf.lower() in (p.lower() for p in PROGRAMS):
        return ntpath.dirname(target)
    m = re.search(r'"?([^"]*[\\/]app[\\/]run_scanner\.py)"?', arguments or "")
    if leaf.lower() in ("python.exe", "pythonw.exe") and m:
        return ntpath.dirname(ntpath.dirname(m.group(1)))
    return ""


def _exists(p: str) -> bool:
    return bool(p) and os.path.exists(p.replace("\\", os.sep) if os.sep == "/" else p)


def _local(p: str) -> str:
    return p.replace("\\", os.sep) if os.sep == "/" else p


def tidy(keep: Path, pc: PC, dry_run: bool = False) -> list[str]:
    """Remove the other copies of the app, keeping the one in `keep`. One line per thing done."""
    done: list[str] = []
    keep_s = _norm(keep)
    protected = {_norm(p) for p in [pc.home, pc.home / ".mtg_scanner", pc.home / "Downloads", pc.home / "Documents",
                                    pc.home / "AppData", pc.local_appdata, pc.local_appdata / "Programs",
                                    *pc.desktops, *pc.start_menus, *pc.extra_protected]}

    # shortcuts
    installs: list[str] = []
    links: list[dict] = []
    folders = [(d, False) for d in pc.desktops] + [(d, True) for d in pc.start_menus]
    seen: set[str] = set()
    for folder, deep in folders:
        if not folder.is_dir() or _norm(folder) in seen:
            continue
        seen.add(_norm(folder))
        for f in sorted(folder.rglob("*.lnk") if deep else folder.glob("*.lnk")):
            target, arguments = read_shortcut(f)
            install = _install_of(target, arguments)
            named = f.stem.lower().startswith(APP.lower())
            works = _exists(target)
            if not install and not (named and target and not works):
                continue
            links.append({"path": f, "folder": _norm(f.parent), "name": f.name, "install": install, "works": works})
            if install and _norm(_local(install)) != keep_s:
                installs.append(_local(install))
    by_folder: dict[str, list[dict]] = {}
    for link in links:
        by_folder.setdefault(link["folder"], []).append(link)
    for group in by_folder.values():
        keepers = sorted((link for link in group if link["works"] and _norm(_local(link["install"])) == keep_s),
                         key=lambda link: (link["name"] != f"{APP}.lnk", link["name"]))
        stay = keepers[0]["path"] if keepers else None
        for link in group:
            if link["path"] == stay:
                continue
            why = "its program is gone" if not link["works"] else \
                "another copy" if _norm(_local(link["install"])) != keep_s else "a second one"
            if not dry_run:
                try:
                    link["path"].unlink()
                except OSError:
                    continue
            done.append(f"Removed shortcut ({why}): {link['path']}")

    # other installs, from Windows' lists and the usual place
    entries: list[tuple[str, str]] = []
    reg = pc.registry
    if reg is not None:
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
                i = 0
                while True:
                    try:
                        name = reg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with reg.OpenKey(k, name) as sub:
                            shown = str(reg.QueryValueEx(sub, "DisplayName")[0])
                            try:
                                where = str(reg.QueryValueEx(sub, "InstallLocation")[0])
                            except OSError:
                                where = ""
                    except OSError:
                        continue
                    if shown.lower().startswith(APP.lower()):
                        entries.append((name, where))
                        if where:
                            installs.append(where)
        except OSError:
            pass
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, SETTINGS_KEY) as k:
                installs.append(str(reg.QueryValueEx(k, "InstallDir")[0]))
        except OSError:
            pass
    programs = pc.local_appdata / "Programs"
    if programs.is_dir():
        installs += [str(p) for p in programs.iterdir() if p.is_dir() and p.name.lower().startswith(APP.lower())]

    def is_install(d: str) -> bool:
        path = Path(d)
        if not d or not path.is_dir() or _inside(keep, d) or _inside(d, keep):
            return False
        if _norm(d) in protected or _inside(pc.home / ".mtg_scanner", d):
            return False
        has = any((path / p).is_file() for p in PROGRAMS) or (path / "app" / "run_scanner.py").is_file()
        ours = path.name.lower().startswith(APP.lower()) or (path / "Uninstall.exe").is_file()
        return has and ours

    gone: list[str] = []
    for d in dict.fromkeys(installs):                  # (in order, once each)
        if _norm(d) == keep_s or _norm(d) in {_norm(g) for g in gone}:
            continue
        if not is_install(d):
            if d and Path(d).is_dir() and not _inside(keep, d):
                done.append(f"Left alone (not clearly a copy of the app, or a folder that holds other things): {d}")
            continue
        if not dry_run:
            if pc.running is not None:
                pc.running(Path(d))
            shutil.rmtree(d, ignore_errors=True)
        if dry_run or not Path(d).exists():
            done.append(f"Removed old copy: {d}")
            gone.append(d)
        else:
            done.append(f"Couldn't fully remove (a file in it is in use): {d}")

    # "Installed apps" entries of copies that are gone (this copy's own entry stays)
    for name, where in entries:
        if where and _norm(where) == keep_s:
            continue
        if where and Path(where).exists() and _norm(where) not in {_norm(g) for g in gone}:
            continue
        if not dry_run:
            try:
                reg.DeleteKey(reg.OpenKey(reg.HKEY_CURRENT_USER, UNINSTALL_KEY, 0, reg.KEY_ALL_ACCESS), name)
            except OSError:
                continue
        done.append(f"Removed from Installed apps: {where or name}")
    return done


# ------------------------------------------------------------- running copies
def _close_running(folder: Path) -> None:
    """Close programs running from inside `folder` (Windows), so the folder can be removed."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    pids = (wintypes.DWORD * 4096)()
    got = wintypes.DWORD()
    if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(got)):
        return
    k32.OpenProcess.restype = wintypes.HANDLE
    for pid in pids[:got.value // ctypes.sizeof(wintypes.DWORD)]:
        if not pid or pid == os.getpid():
            continue
        h = k32.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, pid)   # query, terminate, wait
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) and _inside(buf.value, folder):
                k32.TerminateProcess(h, 1)
                k32.WaitForSingleObject(h, 5000)
        finally:
            k32.CloseHandle(h)


# ---------------------------------------------------------------------- the app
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
    return sys.platform == "win32" and install_dir() is not None


def remove_others() -> list[str]:
    """Remove the other copies of the app on this PC. Returns what was done, one line each."""
    keep = install_dir()
    if sys.platform != "win32" or keep is None:
        return []
    return [line for line in tidy(keep, PC.this_one()) if line.startswith(("Removed", "Couldn't"))]
