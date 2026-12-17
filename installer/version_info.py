"""Writes the Windows file details for the program (shown under Properties → Details): its name,
maker, version and licence. A program without them looks more suspicious to antivirus programs.

    python installer/version_info.py <commit> <build number> <output file>
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

APP = "MTG Card Scanner"


def version_info(commit: str, build: int, today: datetime | None = None) -> str:
    today = today or datetime.now(timezone.utc)
    numbers = (1, today.year - 2000, today.month * 100 + today.day, build % 65536)
    dotted = ".".join(map(str, numbers))
    strings = {
        "CompanyName": "MTG Card Scanner (open source, github.com/peterdc201/mtg-scanner)",
        "FileDescription": APP,
        "FileVersion": dotted,
        "InternalName": APP,
        "LegalCopyright": "Copyright (C) 2026 peterdc201. Free software under the GNU GPL v3.",
        "OriginalFilename": f"{APP}.exe",
        "ProductName": APP,
        "ProductVersion": f"{dotted} ({commit[:7]})" if commit else dotted,
        "Comments": "Scans Magic: The Gathering cards with a webcam. Not made or endorsed by Wizards of the Coast.",
    }
    table = ",\n          ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
          {table}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


if __name__ == "__main__":
    commit, build, out = sys.argv[1], int(sys.argv[2] or 0), sys.argv[3]
    with open(out, "w", encoding="utf-8") as f:
        f.write(version_info(commit, build))
    print(f"Version details written to {out}")
