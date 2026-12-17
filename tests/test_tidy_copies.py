"""mtg_scanner/copies.py: after installing or updating, other copies of the app and their
shortcuts are removed, and nothing else (the collection, loose downloads, other programs).
Everything happens on a pretend PC in a temporary folder: never this PC's real copies or lists."""
import shutil
import struct
import subprocess
import sys

import pytest
import test_app
from conftest import pump

from mtg_scanner import copies

app = test_app.app                    # the app fixture, shared with test_app.py
APP = "MTG Card Scanner"


def write_shortcut(path, target, arguments=""):
    """A Windows shortcut (.lnk) as Windows writes them [MS-SHLLINK]: where the program is, and its arguments."""
    target = str(target)
    base_a, base_w = target.encode("cp1252", "replace") + b"\0", target.encode("utf-16-le") + b"\0\0"
    volume = struct.pack("<4I", 0x10, 3, 0, 0x10) + b"\0"
    offset = 0x24 + len(volume)
    info = struct.pack("<9I", 0, 0x24, 1, 0x24, offset, 0, offset + len(base_a),
                       offset + len(base_a) + 1, offset + len(base_a) + 1 + len(base_w))
    info += volume + base_a + b"\0" + base_w + b"\0\0"
    info = struct.pack("<I", len(info)) + info[4:]
    flags = 0x02 | 0x80 | (0x20 if arguments else 0)
    header = struct.pack("<I16sII24sIIIHHII", 0x4C, bytes.fromhex("0114020000000000c000000000000046"),
                         flags, 0x20, b"\0" * 24, 0, 0, 1, 0, 0, 0, 0)
    data = header + info
    if arguments:
        data += struct.pack("<H", len(arguments)) + arguments.encode("utf-16-le")
    make(path, data + b"\0\0\0\0")
    return path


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
    for link, (target, args) in links.items():
        write_shortcut(link, target, args)
    p["links"] = links
    return p


def pretend_pc(pc, registry=None):
    return copies.PC(home=pc["home"], desktops=[pc["desktop"], pc["onedrive"]], start_menus=[pc["start"]],
                     local_appdata=pc["local"], registry=registry, running=lambda folder: None)


def tidy(pc, dry_run=False, registry=None):
    return copies.tidy(pc["keep"], pretend_pc(pc, registry), dry_run=dry_run)


def count(done, what):
    return sum(line.startswith(what) for line in done)


def test_shortcuts_are_read(tmp_path):
    link = write_shortcut(tmp_path / "a.lnk", r"C:\Users\Me\Apps\MTG Card Scanner.exe")
    assert copies.read_shortcut(link) == (r"C:\Users\Me\Apps\MTG Card Scanner.exe", "")
    link = write_shortcut(tmp_path / "b.lnk", r"C:\x\env\Scripts\pythonw.exe", r'"C:\x\app\run_scanner.py"')
    target, args = copies.read_shortcut(link)
    assert copies._install_of(target, args) == r"C:\x"
    for junk in (b"", b"not a shortcut", b"L\0\0\0" + b"\xff" * 200):
        (tmp_path / "junk.lnk").write_bytes(junk)
        assert copies.read_shortcut(tmp_path / "junk.lnk") == ("", "")


@pytest.mark.skipif(sys.platform != "win32" or not shutil.which("powershell"), reason="needs Windows")
def test_a_shortcut_windows_made_is_read(tmp_path):
    # (only the test asks Windows to make one; the app itself just reads the file)
    link, target = tmp_path / "w.lnk", tmp_path / "Folder" / f"{APP}.exe"
    make(target)
    script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{link}'); "
              f"$s.TargetPath = '{target}'; $s.Arguments = '--hello'; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, timeout=60)
    got, args = copies.read_shortcut(link)
    assert got.lower() == str(target).lower() and args == "--hello"


def test_other_copies_and_their_shortcuts_go(pc):
    done = tidy(pc)
    # other installs of the app: gone
    assert not pc["second"].exists() and not pc["code"].exists()
    # the kept copy, the collection, and things that aren't clearly an install: all still there
    assert (pc["keep"] / f"{APP}.exe").exists()
    assert (pc["collection"] / "collection.db").read_bytes() == b"cards"
    assert (pc["dist"] / f"{APP}.exe").exists() and (pc["downloads"] / "MTG-Card-Scanner.exe").exists()
    assert (pc["downloads"] / "holiday.jpg").exists() and (pc["home"] / "Notes" / "notes.txt").exists()
    # shortcuts: one per folder to the kept copy stays; ones to anything else of the app go
    left = sorted(p.relative_to(pc["home"]).as_posix() for p in pc["home"].rglob("*.lnk"))
    assert left == sorted([f"Desktop/{APP}.lnk", "Desktop/Notepad.lnk", f"OneDrive/Desktop/{APP}.lnk",
                           f"Start Menu/Programs/{APP}.lnk"])
    assert any(line.startswith("Left alone") and str(pc["dist"]) in line for line in done)
    assert count(done, "Removed old copy") == 2 and count(done, "Removed shortcut") == 7


def test_dry_run_changes_nothing(pc):
    before = {p: p.read_bytes() for p in pc["home"].rglob("*") if p.is_file()}
    done = tidy(pc, dry_run=True)
    assert {p: p.read_bytes() for p in pc["home"].rglob("*") if p.is_file()} == before
    assert count(done, "Removed old copy") == 2 and count(done, "Removed shortcut") == 7


def test_nothing_to_do_twice(pc):
    tidy(pc)
    assert not [line for line in tidy(pc) if line.startswith("Removed")]


def test_never_removes_a_folder_holding_the_kept_copy(pc):
    # a shortcut to a program sitting right in the Programs folder (which holds the kept copy)
    loose = make(pc["local"] / "Programs" / f"{APP}.exe")
    write_shortcut(pc["desktop"] / "Loose.lnk", loose)
    tidy(pc)
    assert (pc["keep"] / f"{APP}.exe").exists() and loose.exists()


def test_never_removes_the_collection_or_home(pc):
    # shortcuts pointing into the collection folder and the home folder itself
    make(pc["collection"] / f"{APP}.exe")
    make(pc["home"] / f"{APP}.exe")
    write_shortcut(pc["desktop"] / "a.lnk", pc["collection"] / f"{APP}.exe")
    write_shortcut(pc["desktop"] / "b.lnk", pc["home"] / f"{APP}.exe")
    tidy(pc)
    assert (pc["collection"] / "collection.db").exists() and (pc["home"] / "Notes" / "notes.txt").exists()


class FakeRegistry:
    """Just enough of winreg for the "Installed apps" list and Setup's own key."""
    HKEY_CURRENT_USER, KEY_ALL_ACCESS = "HKCU", 0

    def __init__(self, keys):
        self.keys = keys                      # {path: {value: data}}

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, parent, sub, *a):
        path = (parent.path + "\\" if isinstance(parent, self.Key) else "") + sub
        if not any(k == path or k.startswith(path + "\\") for k in self.keys):
            raise OSError("no such key")
        return self.Key(path)

    def EnumKey(self, key, i):
        subs = sorted({k[len(key.path) + 1:].split("\\")[0] for k in self.keys if k.startswith(key.path + "\\")})
        if i >= len(subs):
            raise OSError("no more")
        return subs[i]

    def QueryValueEx(self, key, name):
        try:
            return self.keys[key.path][name], 1
        except KeyError:
            raise OSError("no such value") from None

    def DeleteKey(self, key, sub):
        del self.keys[key.path + "\\" + sub]


def test_installed_apps_entries_of_other_copies_go(pc):
    u = copies.UNINSTALL_KEY
    reg = FakeRegistry({
        u + r"\MTGCardScanner": {"DisplayName": APP, "InstallLocation": str(pc["keep"])},
        u + r"\Old": {"DisplayName": f"{APP} (old)", "InstallLocation": str(pc["second"])},
        u + r"\Gone": {"DisplayName": APP, "InstallLocation": str(pc["home"] / "Gone")},
        u + r"\Paint": {"DisplayName": "Paint", "InstallLocation": str(pc["home"] / "Paint")},
        copies.SETTINGS_KEY: {"InstallDir": str(pc["keep"])},
    })
    done = tidy(pc, registry=reg)
    assert sorted(k.rsplit("\\", 1)[1] for k in reg.keys if k.startswith(u)) == ["MTGCardScanner", "Paint"]
    assert count(done, "Removed from Installed apps") == 2 and not pc["second"].exists()


# ------------------------------------------------------------------ in the app
def test_app_only_tidies_from_a_copy_setup_installed(tmp_path, monkeypatch):
    from mtg_scanner import updater
    exe = make(tmp_path / "Downloads" / f"{APP}.exe")
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(copies.sys, "executable", str(exe))
    assert copies.install_dir() is None and not copies.available()   # a downloaded program: never tidies
    assert copies.remove_others() == []
    make(tmp_path / "Downloads" / "Uninstall.exe")
    assert copies.install_dir() == exe.parent.resolve()       # installed by Setup


def test_after_an_update_the_app_tidies_once(app, monkeypatch):
    from mtg_scanner import updater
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
