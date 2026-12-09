#!/usr/bin/env bash
# Builds "MTG Card Scanner Setup.exe" (a Windows installer) from the current commit.
# Works on Linux or macOS with NSIS installed (Debian/Ubuntu: apt install nsis; macOS: brew install makensis).
# The app's code is taken from git (git archive), so it carries the commit for the updater.
set -euo pipefail
cd "$(dirname "$0")/.."
out="${1:-dist/MTG Card Scanner Setup.exe}"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
git archive HEAD | tar -x -C "$stage"
commit="$(git rev-parse --short HEAD)"
mkdir -p "$(dirname "$out")"
makensis -V2 -DSRC="$stage" -DOUTFILE="$(realpath -m "$out")" -DVERSION="$commit" installer/setup.nsi
echo "Done: $out (version $commit)"
