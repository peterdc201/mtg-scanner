"""installer/setup.nsi: Setup downloads the program with Windows' own tools and checks it, and runs no
scripts (no PowerShell), which antivirus programs find suspicious. (GitHub's Windows build also
installs the real program with Setup and checks it refuses one that doesn't match its fingerprint.)"""
import shutil
import subprocess

import pytest
from conftest import ROOT

NSI = ROOT / "installer" / "setup.nsi"


def code_lines():
    return [line.split(";")[0] for line in NSI.read_text(encoding="utf-8").splitlines()]


def test_setup_runs_no_scripts():
    lines = [line.strip().lower() for line in code_lines()]
    for word in ("powershell", "executionpolicy", "cmd.exe", "wscript", "mshta"):
        assert not any(word in line for line in lines), word
    # (.ps1 files only come up to delete those older versions of Setup left behind)
    assert all(line.startswith("delete ") for line in lines if ".ps1" in line)
    assert "$SYSDIR\\curl.exe" in NSI.read_text() and "$SYSDIR\\certutil.exe" in NSI.read_text()


def test_setup_checks_the_download_before_installing_it():
    code = "\n".join(code_lines())
    check = code.index("certutil.exe")
    assert code.index("FileReadByte") < code.index('Rename "$INSTDIR\\download')
    assert check < code.index('Rename "$INSTDIR\\download')


def test_the_old_scripts_are_gone():
    assert not (ROOT / "installer" / "install.ps1").exists()
    assert not (ROOT / "installer" / "tidy_copies.ps1").exists()


@pytest.mark.skipif(not shutil.which("makensis"), reason="needs NSIS (makensis)")
def test_setup_builds(tmp_path):
    out = tmp_path / "Setup.exe"
    stage = tmp_path / "src"
    shutil.copytree(ROOT / "assets", stage / "assets")
    r = subprocess.run(["makensis", "-V2", f"-DSRC={stage}", f"-DOUTFILE={out}", "-DVERSION=test", str(NSI)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert out.read_bytes()[:2] == b"MZ"
