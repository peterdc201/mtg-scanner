"""The Windows file details written into the program (installer/version_info.py). PyInstaller reads
the file by evaluating it with its own classes; stand-ins check it the same way here, and GitHub's
Windows build checks the finished program."""
import sys
from datetime import datetime, timezone

from conftest import ROOT

sys.path.insert(0, str(ROOT / "installer"))
from version_info import version_info  # noqa: E402


def read(text):
    def record(kind):
        return lambda *a, **k: (kind, a, k)
    names = ["VSVersionInfo", "FixedFileInfo", "StringFileInfo", "StringTable", "StringStruct", "VarFileInfo",
             "VarStruct"]
    return eval(text, {"__builtins__": {}}, {n: record(n) for n in names})  # nosec B307 - our own text


def test_file_details():
    info = read(version_info("8be85c08309b" + "0" * 28, 70123, datetime(2026, 12, 17, tzinfo=timezone.utc)))
    ffi = info[2]["ffi"][2]
    assert ffi["filevers"] == ffi["prodvers"] == (1, 26, 1217, 70123 % 65536)
    assert all(0 <= n <= 65535 for n in ffi["filevers"])
    strings = {s[1][0]: s[1][1] for s in info[2]["kids"][0][1][0][0][1][1]}
    assert strings["FileDescription"] == strings["ProductName"] == "MTG Card Scanner"
    assert strings["OriginalFilename"] == "MTG Card Scanner.exe"
    assert "GPL" in strings["LegalCopyright"] and strings["ProductVersion"].endswith("(8be85c0)")
