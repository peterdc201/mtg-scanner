#!/usr/bin/env bash
# Builds a standalone program in ./dist (macOS or Linux).
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .build-env
source .build-env/bin/activate
pip install --upgrade pip
pip install -r requirements.txt -c constraints.txt pyinstaller || pip install -r requirements.txt pyinstaller   # older Python: take versions that fit
python -m PyInstaller --noconfirm --clean --onefile --windowed \
  --name "MTG Card Scanner" --icon assets/icon.png \
  --collect-data customtkinter run_scanner.py
echo "Done! Your program is in: $(pwd)/dist/"
