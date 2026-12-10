"""Rebuild the icon files from logo.svg and small.svg (run after changing the logo).

Needs Node with Playwright (for drawing the SVGs) and Pillow:
    python assets/logo/make_icons.py
Writes assets/icon.ico, assets/icon.png, assets/logo/logo-512.png and mtg_scanner/app_icon.py
(the icon built into the app itself, so the window and taskbar show it in every kind of build).
"""
import base64
import json
import subprocess  # nosec B404 - runs the local render script
import tempfile
import textwrap
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FULL = [512, 256, 128, 64, 48]      # detailed logo
SMALL = [32, 24, 16]                # simplified logo: stays readable when tiny

with tempfile.TemporaryDirectory() as tmp:
    jobs = [["logo.svg", s, f"{tmp}/{s}.png"] for s in FULL] + [["small.svg", s, f"{tmp}/{s}.png"] for s in SMALL]
    subprocess.run(["node", "render.js", json.dumps(jobs)], cwd=HERE, check=True)  # nosec B603 B607
    img = {s: Image.open(f"{tmp}/{s}.png").convert("RGBA") for s in FULL + SMALL}
    img[512].save(HERE / "logo-512.png")
    img[256].save(ROOT / "assets" / "icon.png")
    ico_sizes = [256, 128, 64, 48, 32, 24, 16]
    img[256].save(ROOT / "assets" / "icon.ico", format="ICO", sizes=[(s, s) for s in ico_sizes],
                  append_images=[img[s] for s in ico_sizes[1:]])

data = base64.b64encode((ROOT / "assets" / "icon.ico").read_bytes()).decode("ascii")
body = "\n".join(f'    "{line}"' for line in textwrap.wrap(data, 96))
(ROOT / "mtg_scanner" / "app_icon.py").write_text(
    '"""The app\'s icon (assets/icon.ico), built in. Made by assets/logo/make_icons.py: don\'t edit."""\n'
    f"ICO_BASE64 = (\n{body}\n)\n", encoding="ascii")
print("icons written")
