"""Setup's install script (installer/install.ps1) against a pretend GitHub: it installs the
ready-made program and checks its fingerprint, with no GitHub key."""
import hashlib
import os
import shutil
import subprocess

import pytest
from conftest import ROOT

PROGRAM = b"MZ" + os.urandom(20000)
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not POWERSHELL, reason="needs PowerShell")


@pytest.fixture
def github(server):
    state = {"checksum": hashlib.sha256(PROGRAM).hexdigest(), "release": True, "sent_a_key": False}
    repo = "/repos/peterdc201/mtg-scanner"

    def authed(fn):                          # (the repository is public: no key is sent)
        def handler(body, h):
            if h.headers.get("Authorization"):
                state["sent_a_key"] = True
            if state.get("private"):
                return 404, {"message": "Not Found"}
            return fn(body, h)
        return handler

    def release(body, h):
        if not state["release"]:
            return 404, {"message": "Not Found"}
        return 200, {"tag_name": "build-abc", "body": f"Commit: {'c' * 40}\nChange: New things",
                     "assets": [{"id": 7, "name": "MTG-Card-Scanner.exe", "size": len(PROGRAM)},
                                {"id": 8, "name": "MTG-Card-Scanner.exe.sha256", "size": 90}]}

    def asset(n):
        def handler(body, h):                       # like GitHub: send the download on to a file server
            h.send_response(302)
            h.send_header("Location", f"{state['url']}/files/{n}?signature=xyz")
            h.send_header("Content-Length", "0")
            h.end_headers()
            return 302, None
        return handler

    def file_server(body, h):
        if h.headers.get("Authorization"):
            state["sent_a_key"] = True
        if h.path.startswith("/files/7"):
            return 200, PROGRAM
        return 200, f"{state['checksum']}  MTG-Card-Scanner.exe\n".encode()

    s = server({("GET", f"{repo}/releases/latest"): authed(release),
                ("GET", f"{repo}/releases/assets/7"): authed(asset(7)),
                ("GET", f"{repo}/releases/assets/8"): authed(asset(8)),
                ("GET", "/files/7?signature=xyz"): file_server,
                ("GET", "/files/8?signature=xyz"): file_server})
    state["url"] = s.url
    return state


def run_setup(tmp_path, api):
    install = tmp_path / "Programs" / "MTG Card Scanner"
    install.mkdir(parents=True)
    (install / "app").mkdir()                      # left over from an install that ran from the code
    (tmp_path / ".mtg_scanner").mkdir()
    (tmp_path / ".mtg_scanner" / "github_key.dat").write_text("dpapi:old")   # from when it was private
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(ROOT / "installer" / "install.ps1"), "-InstallDir", str(install),
                        "-Api", api, "-KeepOtherCopies"],   # (never the real copies on this PC)
                       capture_output=True, text=True, timeout=120, env=env)
    return r, install


def test_installs_the_ready_made_program(github, tmp_path):
    r, install = run_setup(tmp_path, github["url"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert (install / "MTG Card Scanner.exe").read_bytes() == PROGRAM
    assert not (install / "app").exists() and not (install / "download").exists()
    assert not github["sent_a_key"]
    assert not (tmp_path / ".mtg_scanner" / "github_key.dat").exists()    # the old key is removed


def test_wrong_fingerprint_installs_nothing(github, tmp_path):
    github["checksum"] = "0" * 64
    r, install = run_setup(tmp_path, github["url"])
    assert r.returncode == 1
    assert "fingerprint" in (install / "install-error.txt").read_text()
    assert not (install / "MTG Card Scanner.exe").exists()


def test_private_repository_explained(github, tmp_path):
    github["private"] = True
    r, install = run_setup(tmp_path, github["url"])
    assert r.returncode == 1 and "private" in (install / "install-error.txt").read_text()


def test_no_release_falls_back_to_the_code(github, tmp_path):
    github["release"] = False
    r, install = run_setup(tmp_path, github["url"])
    log = (install / "install-log.txt").read_text(encoding="utf-8")
    assert "from its code instead" in log
    # it really went on to the code (which this pretend GitHub doesn't have), rather than stopping there
    assert r.returncode == 1 and not (install / "MTG Card Scanner.exe").exists()
