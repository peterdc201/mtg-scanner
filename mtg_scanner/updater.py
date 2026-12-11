"""Update the app from its GitHub repository: check, download, swap the new version in.

The packaged Windows program downloads the ready-made program GitHub built and tested (a
"release", see .github/workflows/build.yml) and checks its fingerprint. Only when there's no
such release does it fall back to downloading the code and building the program itself.

The repository is private, so every request carries a read-only GitHub key that the user
pastes in once. The key is kept in the data folder (encrypted with Windows' own per-user
protection on Windows) and is only ever sent to api.github.com.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import subprocess  # nosec B404 - runs the user's own Python to build the update
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import build_info

REPO = "peterdc201/mtg-scanner"
BRANCH = "main"
API = "https://api.github.com"
NEW_KEY_URL = "https://github.com/settings/personal-access-tokens/new"
APP_NAME = "MTG Card Scanner"
MAX_ZIP_BYTES = 60 * 1024 * 1024
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
TIMEOUT = 20
PROGRAM_ASSET = "MTG-Card-Scanner.exe"            # the file each GitHub release carries
MAX_PROGRAM_BYTES = 800 * 1024 * 1024

_SHA = re.compile(r"[0-9a-f]{40}")
_KEY = re.compile(r"(github_pat_|ghp_)[A-Za-z0-9_]{20,250}")

Progress = Callable[[str, float | None], None]     # (what's happening, 0..1 or None)


class UpdateError(Exception):
    """Something the user can read: why checking or updating didn't work."""


@dataclass
class Latest:
    sha: str
    message: str          # first line of the newest change
    date: str             # ISO date of the newest change
    program_asset: int = 0     # GitHub's id for the ready-made program, when there is one
    checksum_asset: int = 0    # ... and for its SHA-256 fingerprint


# ------------------------------------------------------------------ version
def installed_commit() -> str:
    """The commit this copy was built from, or "" if it's not known (e.g. built from a hand-made zip)."""
    sha = (build_info.COMMIT or "").strip().lower()
    return sha if _SHA.fullmatch(sha) else ""


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def source_root() -> Path:
    return Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------- key
def valid_key(key: str) -> bool:
    return bool(_KEY.fullmatch(key.strip()))


def _key_file(data_dir: Path) -> Path:
    return Path(data_dir) / "github_key.dat"


def save_key(data_dir: Path, key: str) -> None:
    key = key.strip()
    if not valid_key(key):
        raise UpdateError("That doesn't look like a GitHub key. It should start with github_pat_ or ghp_.")
    raw = key.encode()
    data = b"plain:" + base64.b64encode(raw)
    if sys.platform == "win32":
        try:
            data = b"dpapi:" + base64.b64encode(_dpapi(raw, protect=True))
        except Exception:  # nosec B110 - keep it in the user's own folder unencrypted rather than lose it
            pass
    path = _key_file(data_dir)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    if sys.platform != "win32":
        os.chmod(tmp, 0o600)                    # only this user can read it
    tmp.replace(path)


def load_key(data_dir: Path) -> str:
    path = _key_file(data_dir)
    try:
        kind, _, body = path.read_bytes().partition(b":")
        raw = base64.b64decode(body)
        key = (_dpapi(raw, protect=False) if kind == b"dpapi" else raw).decode()
    except Exception:   # missing, damaged, or from another Windows user: ask for it again
        return ""
    return key if valid_key(key) else ""


def forget_key(data_dir: Path) -> None:
    _key_file(data_dir).unlink(missing_ok=True)


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Encrypt/decrypt with Windows DPAPI: only this Windows user on this PC can decrypt it."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in, blob_out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
        raise ValueError("Windows couldn't unlock the saved key")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


# ---------------------------------------------------------------------- GitHub
def _get(key: str, path: str, accept: str = "application/vnd.github+json", missing_ok: bool = False,
         **kw) -> requests.Response | None:
    if not key:
        raise UpdateError("Add your GitHub key first.")
    headers = {"Authorization": f"Bearer {key}", "Accept": accept,
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "mtg-scanner-updater"}
    try:
        # (a file download is passed on to GitHub's file server, without the key: requests drops it)
        r = requests.get(API + path, headers=headers, timeout=TIMEOUT, **kw)
    except requests.RequestException:
        raise UpdateError("Couldn't reach GitHub. Check your internet connection.") from None
    if r.status_code == 404 and missing_ok:
        return None
    if r.status_code == 401:
        raise UpdateError("GitHub refused the key. It may have expired or been mistyped: add a new one.")
    if r.status_code in (403, 404):
        if r.headers.get("x-ratelimit-remaining") == "0":
            raise UpdateError("GitHub says too many checks for now. Try again in an hour.")
        raise UpdateError(f"The key can't see {REPO}. When you make it, choose that repository and "
                          "give it Contents: Read-only.")
    if r.status_code != 200:
        raise UpdateError(f"GitHub answered with an error ({r.status_code}). Try again later.")
    return r


def wants_program() -> bool:
    """Ready-made programs are built for Windows only."""
    return is_frozen() and sys.platform == "win32"


def latest_release(key: str) -> Latest | None:
    """The newest program GitHub built and tested, or None if there isn't one yet."""
    r = _get(key, f"/repos/{REPO}/releases/latest", missing_ok=True)
    if r is None:
        return None
    try:
        data = r.json()
        notes = dict(line.split(":", 1) for line in str(data.get("body") or "").splitlines() if ":" in line)
        sha = notes.get("Commit", "").strip().lower()
        assets = {a.get("name"): int(a.get("id")) for a in data.get("assets") or []}
    except (ValueError, TypeError, AttributeError):
        return None
    if not _SHA.fullmatch(sha) or PROGRAM_ASSET not in assets or PROGRAM_ASSET + ".sha256" not in assets:
        return None
    return Latest(sha, notes.get("Change", "").strip()[:200], str(data.get("published_at") or "")[:10],
                  assets[PROGRAM_ASSET], assets[PROGRAM_ASSET + ".sha256"])


def latest(key: str) -> Latest:
    if wants_program():
        release = latest_release(key)
        if release is not None:
            return release
    data = _get(key, f"/repos/{REPO}/commits/{BRANCH}").json()
    sha = str(data.get("sha", "")).lower()
    if not _SHA.fullmatch(sha):
        raise UpdateError("GitHub sent something unexpected. Try again later.")
    commit = data.get("commit") or {}
    return Latest(sha, _first_line(commit.get("message")),
                  str((commit.get("committer") or {}).get("date", ""))[:10])


def changes_since(key: str, old: str, new: str) -> list[str]:
    """Headlines of every change between the installed copy and the newest one (newest first)."""
    if not (_SHA.fullmatch(old) and _SHA.fullmatch(new)):
        return []
    try:
        data = _get(key, f"/repos/{REPO}/compare/{old}...{new}").json()
    except UpdateError:
        return []
    lines = [_first_line((c.get("commit") or {}).get("message")) for c in data.get("commits") or []]
    return [line for line in reversed(lines) if line][:50]


def _first_line(message) -> str:
    return str(message or "").strip().splitlines()[0][:200] if str(message or "").strip() else ""


# ---------------------------------------------------------------- download
def update_dir(data_dir: Path) -> Path:
    d = Path(data_dir) / "update"
    d.mkdir(parents=True, exist_ok=True)
    return d


def download(key: str, sha: str, data_dir: Path, progress: Progress) -> Path:
    """Download that version's code and unpack it. Returns the folder with run_scanner.py in it."""
    if not _SHA.fullmatch(sha):
        raise UpdateError("Unknown version.")
    work = update_dir(data_dir)
    zip_path = work / f"{sha[:12]}.zip"
    progress("Downloading the new version…", 0.0)
    r = _get(key, f"/repos/{REPO}/zipball/{sha}", stream=True)
    total = int(r.headers.get("content-length") or 0)
    got = 0
    with open(zip_path, "wb") as f:
        for chunk in r.iter_content(64 * 1024):
            got += len(chunk)
            if got > MAX_ZIP_BYTES:
                raise UpdateError("The download is far bigger than expected, so it was stopped.")
            f.write(chunk)
            if total:
                progress("Downloading the new version…", min(got / total, 1.0) * 0.1)
    dest = work / f"src-{sha[:12]}"
    if dest.exists():
        shutil.rmtree(dest)
    _unpack(zip_path, dest)
    zip_path.unlink(missing_ok=True)
    if not (dest / "run_scanner.py").is_file() or not (dest / "mtg_scanner" / "__main__.py").is_file():
        raise UpdateError("The download doesn't look like this app. Nothing was changed.")
    (dest / "mtg_scanner" / "build_info.py").write_text(
        f'"""Which version of the code this is (filled in when it is packed or updated)."""\n'
        f'COMMIT = "{sha}"\n', encoding="utf-8")
    return dest


def download_program(key: str, latest: Latest, data_dir: Path, progress: Progress) -> Path:
    """Download the ready-made program and check its fingerprint. Returns the new program file."""
    if not (latest.program_asset and latest.checksum_asset and _SHA.fullmatch(latest.sha)):
        raise UpdateError("There's no ready-made program for this version.")
    progress("Downloading the new version…", 0.0)
    r = _get(key, f"/repos/{REPO}/releases/assets/{latest.checksum_asset}", accept="application/octet-stream")
    expected = r.text.strip().split()[0].lower() if r.text.strip() else ""
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("The new version's fingerprint is missing. Nothing was changed.")
    work = update_dir(data_dir)
    part = work / f"program-{latest.sha[:12]}.part"
    r = _get(key, f"/repos/{REPO}/releases/assets/{latest.program_asset}", accept="application/octet-stream",
             stream=True)
    total = int(r.headers.get("content-length") or 0)
    digest, got = hashlib.sha256(), 0
    try:
        with open(part, "wb") as f:
            for chunk in r.iter_content(256 * 1024):
                got += len(chunk)
                if got > MAX_PROGRAM_BYTES:
                    raise UpdateError("The download is far bigger than expected, so it was stopped.")
                digest.update(chunk)
                f.write(chunk)
                if total:
                    progress(f"Downloading the new version… {got / 1e6:.0f} of {total / 1e6:.0f} MB",
                             min(got / total, 1.0) * 0.95)
    except requests.RequestException:
        part.unlink(missing_ok=True)
        raise UpdateError("The download was interrupted. Check your internet connection and try again.") \
            from None
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    if digest.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise UpdateError("The download doesn't match its fingerprint (it may have been damaged on the way). "
                          "Nothing was changed: try again.")
    with open(part, "rb") as f:
        is_program = f.read(2) == b"MZ"
    if not is_program:                      # (closed first: Windows can't delete an open file)
        part.unlink(missing_ok=True)
        raise UpdateError("The download isn't a Windows program. Nothing was changed.")
    program = part.with_suffix(".exe")
    program.unlink(missing_ok=True)
    part.replace(program)
    progress("Ready to restart.", 1.0)
    return program


def _unpack(zip_path: Path, dest: Path) -> None:
    """Unpack GitHub's zip (everything sits in one top folder) safely into dest."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise UpdateError("The download was damaged. Try again.") from None
    with zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
            raise UpdateError("The download is far bigger than expected, so it was stopped.")
        root = dest.resolve()
        for m in members:
            parts = m.filename.replace("\\", "/").split("/")[1:]       # drop GitHub's top folder
            if not parts or any(p in ("", ".", "..") for p in parts) or ":" in m.filename:
                continue
            if (m.external_attr >> 16) & 0o170000 == 0o120000:         # never unpack links
                continue
            target = (root / Path(*parts)).resolve()
            if root not in target.parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(m) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


# ---------------------------------------------------------------------- build
def _run(cmd: list[str], log, cwd: Path | None = None) -> None:
    flags = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW: no black boxes
    env = _clean_env()
    log.write(f"\n$ {' '.join(cmd)}\n")
    log.flush()
    done = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, env=env,  # nosec B603
                          creationflags=flags, check=False)
    if done.returncode != 0:
        raise UpdateError("Building the new version failed. The details are in "
                          f"{Path(log.name).name} in the update folder. Your current version still works.")


def _clean_env() -> dict[str, str]:
    """This program's environment minus what the packaged app sets for itself."""
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("PYTHON", "_MEIPASS", "_PYI_", "TCL_", "TK_"))}


def find_python() -> list[str] | None:
    """A Python that can build the program: 3.12+ preferred (the tested versions of the app's parts
    need it), else 3.10 or 3.11 (then pip picks versions of the parts that fit)."""
    candidates = [["py", "-3"], ["python"], ["python3"]] if sys.platform == "win32" else [["python3"], ["python"]]
    if sys.platform == "win32":
        candidates = [["py", "-3.13"], ["py", "-3.12"]] + candidates
    if not is_frozen():
        candidates.insert(0, [sys.executable])
    flags = 0x08000000 if sys.platform == "win32" else 0
    fallback = None
    for cmd in candidates:
        if not shutil.which(cmd[0]):
            continue
        try:
            out = subprocess.run(cmd + ["-c", "import sys; print(sys.version_info[:2] >= (3, 12), "  # nosec B603
                                        "sys.version_info[:2] >= (3, 10))"],
                                 capture_output=True, text=True, timeout=30, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            continue
        if out.returncode != 0:
            continue
        new, ok = (out.stdout.split() + ["", ""])[:2]
        if new == "True":
            return cmd
        if ok == "True" and fallback is None:
            fallback = cmd
    return fallback


def build(src: Path, data_dir: Path, progress: Progress) -> Path:
    """Build the program from the downloaded code, the same way build_windows.bat does."""
    python = find_python()
    if python is None:
        raise UpdateError("Building the update needs Python from python.org (3.12 or newer is best). Install "
                          "it (tick \"Add python.exe to PATH\") and try again.")
    work = update_dir(data_dir)
    env_dir = work / "build-env"
    venv_python = env_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    with open(work / "update-log.txt", "w", encoding="utf-8", errors="replace") as log:
        if not venv_python.exists():
            progress("Setting up the build tools (first time only)…", 0.15)
            _run(python + ["-m", "venv", str(env_dir)], log)
        progress("Getting the parts the app needs…", 0.25)
        pip = [str(venv_python), "-m", "pip", "install", "--disable-pip-version-check", "-q",
               "-r", str(src / "requirements.txt"), "pyinstaller"]
        try:
            _run(pip + _constraints(src), log)
        except UpdateError:
            _run(pip, log)            # the tested versions don't fit this Python: take ones that do
        progress("Building the new version (a few minutes)…", 0.45)
        dist = work / f"dist-{src.name[4:]}"
        icon = src / "assets" / ("icon.ico" if sys.platform == "win32" else "icon.png")
        _run([str(venv_python), "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
              "--name", APP_NAME, "--icon", str(icon), "--collect-data", "customtkinter",
              "--distpath", str(dist), "--workpath", str(work / "build"), "--specpath", str(work / "build"),
              str(src / "run_scanner.py")], log, cwd=src)
    exe = dist / (APP_NAME + (".exe" if sys.platform == "win32" else ""))
    if not exe.is_file():
        raise UpdateError("The build finished but the new program is missing. Your current version still works.")
    progress("Ready to restart.", 1.0)
    return exe


def _constraints(src: Path) -> list[str]:
    c = src / "constraints.txt"
    return ["-c", str(c)] if c.is_file() else []


def prepare_source(src: Path, data_dir: Path, progress: Progress) -> Path:
    """Installed with Setup (running from the code): fetch any new parts the new version needs."""
    root = source_root()
    same = all((src / f).is_file() and (root / f).is_file() and (src / f).read_bytes() == (root / f).read_bytes()
               for f in ("requirements.txt", "constraints.txt"))
    if not same:
        progress("Getting the parts the new version needs…", 0.4)
        with open(update_dir(data_dir) / "update-log.txt", "w", encoding="utf-8", errors="replace") as log:
            pip = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                   "-r", str(src / "requirements.txt")]
            try:
                _run(pip + _constraints(src), log)
            except UpdateError:
                _run(pip, log)
    progress("Ready to restart.", 1.0)
    return src


# -------------------------------------------------------------------- install
def install(new: Path, data_dir: Path) -> list[str]:
    """Put the new version in place. Returns the command that starts it."""
    if is_frozen():
        current = Path(sys.executable)
        old = current.with_name(current.stem + ".old" + current.suffix)
        old.unlink(missing_ok=True)
        current.replace(old)              # Windows lets a running program be renamed, not overwritten
        try:
            shutil.copy2(new, current)
        except OSError:
            old.replace(current)
            raise UpdateError("Couldn't put the new version in place. Is the program's folder read-only?") \
                from None
        return [str(current)] + sys.argv[1:]
    # running from the code itself: copy the new files over it
    root = source_root()
    if (root / ".git").exists():
        raise UpdateError("This copy is a git checkout: update it with git pull instead.")
    for path in new.rglob("*"):
        if path.is_file():
            target = root / path.relative_to(new)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    return [sys.executable, "-m", "mtg_scanner"] + sys.argv[1:]


def start(cmd: list[str]) -> None:
    """Start the new version as a fresh program (not as a child of this packaged one)."""
    env = _clean_env()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    cwd = Path(cmd[0]).parent if is_frozen() else source_root()
    subprocess.Popen(cmd, close_fds=True, cwd=str(cwd), env=env)  # nosec B603


def tidy(data_dir: Path) -> None:
    """Remove what earlier updates left behind: the replaced program and old downloads."""
    if is_frozen():
        current = Path(sys.executable)
        try:
            current.with_name(current.stem + ".old" + current.suffix).unlink(missing_ok=True)
        except OSError:
            pass  # nosec B110 - still in use; next start tries again
    work = Path(data_dir) / "update"
    if work.is_dir():
        for d in work.iterdir():
            if d.is_dir() and d.name.startswith(("src-", "dist-")):
                shutil.rmtree(d, ignore_errors=True)
            elif d.is_file() and d.name.startswith("program-"):
                try:
                    d.unlink()
                except OSError:
                    pass  # nosec B110 - still in use; next start tries again
