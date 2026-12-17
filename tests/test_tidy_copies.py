"""installer/tidy_copies.ps1: after installing or updating, other copies of the app and their
shortcuts are removed, and nothing else (the collection, loose downloads, other programs)."""
import json
import os
import shutil
import subprocess

import pytest
import test_app
from conftest import ROOT, pump

POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
needs_powershell = pytest.mark.skipif(not POWERSHELL, reason="needs PowerShell")
app = test_app.app                    # the app fixture, shared with test_app.py
APP = "MTG Card Scanner"
NOWHERE = r"HKCU:\Software\MTG Card Scanner tests\nothing here"


def make(path, content=b"MZ"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture
def pc(tmp_path):
    """A pretend PC with the app installed several times over."""
    home = tmp_path / "home"
    local = home / "AppData" / "Local"
    programs = local / "Programs"
    p = {
        "home": home, "local": local,
        "keep": programs / APP,
        "second": programs / f"{APP} (2)",                 # installed again into another folder
        "code": home / "Apps" / f"{APP} old",              # an old install that ran from the code
        "dist": home / "src" / "mtg-scanner" / "dist",     # a program someone built: not an install
        "downloads": home / "Downloads",
        "collection": home / ".mtg_scanner",
        "desktop": home / "Desktop", "onedrive": home / "OneDrive" / "Desktop",
        "start": home / "Start Menu" / "Programs",
    }
    make(p["keep"] / f"{APP}.exe")
    make(p["keep"] / "Uninstall.exe")
    make(p["second"] / f"{APP}.exe")
    make(p["second"] / "Uninstall.exe")
    make(p["code"] / "app" / "run_scanner.py", b"print()")
    make(p["code"] / "env" / "Scripts" / "pythonw.exe")
    make(p["code"] / "Uninstall.exe")
    make(p["dist"] / f"{APP}.exe")
    make(p["downloads"] / "MTG-Card-Scanner.exe")
    make(p["downloads"] / "holiday.jpg", b"photo")
    make(p["collection"] / "collection.db", b"cards")
    make(home / "Notes" / "notes.txt", b"mine")
    links = {
        p["desktop"] / f"{APP}.lnk": (p["keep"] / f"{APP}.exe", ""),
        p["desktop"] / f"{APP} (2).lnk": (p["keep"] / f"{APP}.exe", ""),          # a repeat
        p["desktop"] / f"{APP} - second.lnk": (p["second"] / f"{APP}.exe", ""),
        p["desktop"] / "Card scanner (old).lnk": (p["code"] / "env" / "Scripts" / "pythonw.exe",
                                                 f'"{p["code"] / "app" / "run_scanner.py"}"'),
        p["desktop"] / "Scanner I built.lnk": (p["dist"] / f"{APP}.exe", ""),
        p["desktop"] / "Downloaded scanner.lnk": (p["downloads"] / "MTG-Card-Scanner.exe", ""),
        p["desktop"] / f"{APP} 2025.lnk": (home / "Gone" / f"{APP}.exe", ""),     # its program is gone
        p["desktop"] / "Notepad.lnk": (home / "Notes" / "notes.txt", ""),        # nothing to do with the app
        p["onedrive"] / f"{APP}.lnk": (p["keep"] / f"{APP}.exe", ""),
        p["start"] / f"{APP}.lnk": (p["keep"] / f"{APP}.exe", ""),
        p["start"] / "Games" / f"{APP}.lnk": (p["second"] / f"{APP}.exe", ""),
    }
    for link in links:
        make(link, b"shortcut")
    p["links"] = links
    p["map"] = tmp_path / "links.json"
    p["map"].write_text(json.dumps({str(k): {"target": str(t), "args": a} for k, (t, a) in links.items()}))
    return p


def tidy(pc, *extra):
    env = dict(os.environ, HOME=str(pc["home"]), USERPROFILE=str(pc["home"]))
    r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(ROOT / "installer" / "tidy_copies.ps1"), "-Keep", str(pc["keep"]),
                        "-Desktops", f"{pc['desktop']}|{pc['onedrive']}", "-StartMenus", str(pc["start"]),
                        "-LocalAppData", str(pc["local"]), "-ShortcutMap", str(pc["map"]),
                        # (on Windows: never this PC's real Installed apps list)
                        "-UninstallKey", NOWHERE, "-SettingsKey", NOWHERE, *extra],
                       capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout


@needs_powershell
def test_other_copies_and_their_shortcuts_go(pc):
    out = tidy(pc)
    # other installs of the app: gone
    assert not pc["second"].exists() and not pc["code"].exists()
    # the kept copy, the collection, and things that aren't clearly an install: all still there
    assert (pc["keep"] / f"{APP}.exe").exists()
    assert (pc["collection"] / "collection.db").read_bytes() == b"cards"
    assert (pc["dist"] / f"{APP}.exe").exists() and (pc["downloads"] / "MTG-Card-Scanner.exe").exists()
    assert (pc["downloads"] / "holiday.jpg").exists() and (pc["home"] / "Notes" / "notes.txt").exists()
    # shortcuts: one per folder to the kept copy stays; ones to anything else of the app go
    left = sorted(str(p.relative_to(pc["home"])) for p in pc["home"].rglob("*.lnk"))
    assert left == sorted([f"Desktop/{APP}.lnk", "Desktop/Notepad.lnk", f"OneDrive/Desktop/{APP}.lnk",
                           f"Start Menu/Programs/{APP}.lnk"])
    assert "Left alone" in out and str(pc["dist"]) in out
    assert "Done: 2 old copies and 7 shortcuts removed." in out


@needs_powershell
def test_dry_run_changes_nothing(pc):
    def files():       # (PowerShell keeps its own cache in the home folder: not ours)
        return sorted(p for p in pc["home"].rglob("*")
                      if not any(part.startswith(".") and part != ".mtg_scanner" for part in p.parts))
    before = files()
    out = tidy(pc, "-DryRun")
    assert files() == before
    assert "Done: 2 old copies and 7 shortcuts removed." in out


@needs_powershell
def test_nothing_to_do_twice(pc):
    tidy(pc)
    assert "Done: 0 old copies and 0 shortcuts removed." in tidy(pc)


@needs_powershell
def test_never_removes_a_folder_holding_the_kept_copy(pc):
    # a shortcut to a program sitting right in the Programs folder (which holds the kept copy)
    loose = make(pc["local"] / "Programs" / f"{APP}.exe")
    link = make(pc["desktop"] / "Loose.lnk", b"shortcut")
    links = json.loads(pc["map"].read_text())
    links[str(link)] = {"target": str(loose), "args": ""}
    pc["map"].write_text(json.dumps(links))
    tidy(pc)
    assert (pc["keep"] / f"{APP}.exe").exists() and loose.exists()


# ------------------------------------------------------------------ in the app
def test_app_only_tidies_from_a_copy_setup_installed(tmp_path, monkeypatch):
    from mtg_scanner import copies, updater
    exe = make(tmp_path / "Downloads" / f"{APP}.exe")
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(copies.sys, "executable", str(exe))
    assert copies.install_dir() is None and not copies.available()   # a downloaded program: never tidies
    assert copies.remove_others() == []
    make(tmp_path / "Downloads" / "Uninstall.exe")
    assert copies.install_dir() == exe.parent.resolve()       # installed by Setup
    monkeypatch.setattr(copies.sys, "_MEIPASS", str(tmp_path / "unpacked"), raising=False)
    assert copies.script() == tmp_path / "unpacked" / "installer" / "tidy_copies.ps1"


def test_the_script_is_found_when_running_from_the_code():
    from mtg_scanner import copies
    assert copies.script().is_file()


def test_after_an_update_the_app_tidies_once(app, monkeypatch):
    from mtg_scanner import copies, updater
    calls = []
    monkeypatch.setattr(updater, "installed_commit", lambda: "c" * 40)
    monkeypatch.setattr(copies, "available", lambda: True)       # (as on Windows, installed by Setup)
    monkeypatch.setattr(copies, "remove_others", lambda: calls.append(1) or [
        "Removed old copy: C:/old", "Removed shortcut (another copy): C:/a.lnk", "Removed shortcut (a second one): C:/b.lnk"])
    app._remove_other_copies()
    pump(app.root, 2, until=lambda: app.settings.get("tidied_for"))
    assert calls == [1] and app.settings["tidied_for"] == "c" * 40
    assert "removed 1 other copy of the app and 2 extra shortcuts" in app.status_text.cget("text")
    app._remove_other_copies()                                # the same version again: nothing to do
    pump(app.root, 0.5)
    assert calls == [1]
