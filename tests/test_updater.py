"""The updater: GitHub key, checking, downloading (code or ready-made program), swapping in."""
import hashlib
import io
import os
import stat
import sys
import zipfile

import pytest

from mtg_scanner import updater

OLD, NEW = "a" * 40, "b" * 40
KEY = "github_pat_" + "x" * 40
PROGRAM = b"MZ" + b"\x00" * 5000 + b"new program"


def zipball(evil=False):
    buf, top = io.BytesIO(), f"peterdc201-mtg-scanner-{NEW}/"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(top, "")
        z.writestr(top + "run_scanner.py", "print('new')\n")
        z.writestr(top + "requirements.txt", "requests\n")
        z.writestr(top + "mtg_scanner/__main__.py", "print('main')\n")
        z.writestr(top + "mtg_scanner/build_info.py", 'COMMIT = "$Format:%H$"\n')
        if evil:
            z.writestr(top + "../../escape.txt", "bad")
            z.writestr("/abs.txt", "bad")
            link = zipfile.ZipInfo(top + "link")
            link.external_attr = 0o120777 << 16
            z.writestr(link, "/etc/passwd")
    return buf.getvalue()


@pytest.fixture
def github(server, monkeypatch):
    state = {"release": True, "checksum": hashlib.sha256(PROGRAM).hexdigest(), "evil": False, "program": PROGRAM}

    def authed(fn):
        def handler(body, h):
            if h.headers.get("Authorization") != f"Bearer {KEY}":
                return 401, {"message": "Bad credentials"}
            return fn(body, h)
        return handler

    def release(body, h):
        if not state["release"]:
            return 404, {"message": "Not Found"}
        return 200, {"tag_name": "build-" + NEW[:12], "published_at": "2026-12-11T10:00:00Z",
                     "body": f"Commit: {NEW}\nChange: Faster scanning: with a note",
                     "assets": [{"id": 7, "name": "MTG-Card-Scanner.exe"},
                                {"id": 8, "name": "MTG-Card-Scanner.exe.sha256"}]}

    def asset(n):
        def handler(body, h):
            assert h.headers.get("Accept") == "application/octet-stream"
            if n == 7:
                return 200, state["program"]
            return 200, f"{state['checksum']}  MTG-Card-Scanner.exe\n".encode()
        return handler

    repo = f"/repos/{updater.REPO}"
    s = server({
        ("GET", f"{repo}/commits/main"): authed(lambda b, h: (200, {
            "sha": NEW, "commit": {"message": "Add export\n\nmore", "committer": {"date": "2026-12-09T13:36:28Z"}}})),
        ("GET", f"{repo}/compare/{OLD}...{NEW}"): authed(lambda b, h: (200, {
            "commits": [{"commit": {"message": "First change"}}, {"commit": {"message": "Add export\n\nx"}}]})),
        ("GET", f"{repo}/zipball/{NEW}"): authed(lambda b, h: (200, zipball(state["evil"]))),
        ("GET", f"{repo}/releases/latest"): authed(release),
        ("GET", f"{repo}/releases/assets/7"): authed(asset(7)),
        ("GET", f"{repo}/releases/assets/8"): authed(asset(8)),
    })
    monkeypatch.setattr(updater, "API", s.url)
    return state


def test_key_storage(tmp_path):
    assert updater.valid_key(KEY) and updater.valid_key("ghp_" + "A1" * 18)
    assert not updater.valid_key("hello") and not updater.valid_key(KEY + " x")
    with pytest.raises(updater.UpdateError):
        updater.save_key(tmp_path, "nope")
    updater.save_key(tmp_path, "  " + KEY + "\n")
    assert updater.load_key(tmp_path) == KEY
    assert KEY.encode() not in (tmp_path / "github_key.dat").read_bytes()
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(tmp_path / "github_key.dat").st_mode) == 0o600
    (tmp_path / "github_key.dat").write_bytes(b"garbage")
    assert updater.load_key(tmp_path) == ""
    updater.forget_key(tmp_path)
    assert not (tmp_path / "github_key.dat").exists()


def test_check_for_news(github):
    latest = updater.latest(KEY)
    assert (latest.sha, latest.message, latest.date) == (NEW, "Add export", "2026-12-09")
    assert updater.changes_since(KEY, OLD, NEW) == ["Add export", "First change"]
    assert updater.changes_since(KEY, "", NEW) == []


@pytest.mark.parametrize("key,word", [("github_pat_" + "y" * 40, "refused"), ("", "key")])
def test_check_explains_problems(github, key, word):
    with pytest.raises(updater.UpdateError, match=word):
        updater.latest(key)


def test_offline_explained(monkeypatch):
    monkeypatch.setattr(updater, "API", "http://127.0.0.1:9")
    with pytest.raises(updater.UpdateError, match="internet"):
        updater.latest(KEY)


def test_packaged_windows_program_uses_the_release(github, monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "wants_program", lambda: True)
    latest = updater.latest(KEY)
    assert latest.sha == NEW and latest.program_asset == 7 and latest.checksum_asset == 8
    assert latest.message == "Faster scanning: with a note" and latest.date == "2026-12-11"
    steps = []
    program = updater.download_program(KEY, latest, tmp_path, lambda m, f: steps.append(f))
    assert program.read_bytes() == PROGRAM and steps[-1] == 1.0
    assert not list((tmp_path / "update").glob("*.part"))
    updater.tidy(tmp_path)
    assert not program.exists()


def test_release_with_wrong_fingerprint_is_refused(github, monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "wants_program", lambda: True)
    github["checksum"] = "0" * 64
    with pytest.raises(updater.UpdateError, match="fingerprint"):
        updater.download_program(KEY, updater.latest(KEY), tmp_path, lambda m, f: None)
    assert not list((tmp_path / "update").iterdir())          # nothing half-downloaded left behind


def test_release_that_isnt_a_program_is_refused(github, monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "wants_program", lambda: True)
    github["program"] = b"<html>not a program</html>"
    github["checksum"] = hashlib.sha256(github["program"]).hexdigest()
    with pytest.raises(updater.UpdateError, match="Windows program"):
        updater.download_program(KEY, updater.latest(KEY), tmp_path, lambda m, f: None)


def test_no_release_yet_falls_back_to_the_code(github, monkeypatch):
    monkeypatch.setattr(updater, "wants_program", lambda: True)
    github["release"] = False
    latest = updater.latest(KEY)
    assert latest.sha == NEW and latest.program_asset == 0


def test_download_code_safely(github, tmp_path):
    src = updater.download(KEY, NEW, tmp_path, lambda m, f: None)
    assert (src / "run_scanner.py").read_text() == "print('new')\n"
    assert f'COMMIT = "{NEW}"' in (src / "mtg_scanner" / "build_info.py").read_text()
    github["evil"] = True
    src = updater.download(KEY, NEW, tmp_path, lambda m, f: None)
    assert not (tmp_path / "escape.txt").exists() and not (src / "link").exists()
    with pytest.raises(updater.UpdateError):
        updater.download(KEY, "../../x", tmp_path, lambda m, f: None)


def test_install_from_code(github, tmp_path, monkeypatch):
    src = updater.download(KEY, NEW, tmp_path, lambda m, f: None)
    app = tmp_path / "app"
    (app / "mtg_scanner").mkdir(parents=True)
    (app / "mine.txt").write_text("keep")
    monkeypatch.setattr(updater, "source_root", lambda: app)
    cmd = updater.install(src, tmp_path)
    assert (app / "run_scanner.py").read_text() == "print('new')\n" and (app / "mine.txt").read_text() == "keep"
    assert cmd[1:3] == ["-m", "mtg_scanner"]
    (app / ".git").mkdir()
    with pytest.raises(updater.UpdateError, match="git pull"):
        updater.install(src, tmp_path)


def test_install_packaged_program(tmp_path, monkeypatch):
    exe = tmp_path / "prog" / "MTG Card Scanner.exe"
    exe.parent.mkdir()
    exe.write_text("old program")
    new = tmp_path / "new.exe"
    new.write_text("new program")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    cmd = updater.install(new, tmp_path)
    assert exe.read_text() == "new program" and cmd[0] == str(exe)
    assert (exe.parent / "MTG Card Scanner.old.exe").read_text() == "old program"
    updater.tidy(tmp_path)
    assert not (exe.parent / "MTG Card Scanner.old.exe").exists()
