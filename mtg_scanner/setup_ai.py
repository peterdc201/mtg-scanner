"""One-click setup of the local AI: install Ollama, start it, download the vision model.

Nothing here runs unless the user presses "Set up local AI". Windows gets a fully automatic
install (the official installer is downloaded from ollama.com, its digital signature is
checked, then it is run). On macOS and Linux the download page is opened instead, and the
rest (waiting for Ollama, downloading the model) is automatic again.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 - only runs the Ollama installer/binary, fixed arguments
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import requests

from .identify import DEFAULT_LOCAL_MODEL, LIGHT_LOCAL_MODEL, VISION_FAMILIES

DOWNLOAD_PAGE = "https://ollama.com/download"
WINDOWS_INSTALLER = "https://ollama.com/download/OllamaSetup.exe"
# ollama.com redirects the download to its GitHub release
DOWNLOAD_HOSTS = {"ollama.com", "github.com", "objects.githubusercontent.com",
                  "release-assets.githubusercontent.com"}
MAX_INSTALLER_BYTES = 3 * 1024**3
SIGNER = "Ollama"          # the Windows installer must carry a valid signature from Ollama

# Models offered in the setup window: (label, model, approx download in GB)
MODELS = [
    ("Best accuracy · 6 GB", DEFAULT_LOCAL_MODEL, 6.1),
    ("Faster · lighter PCs · 3 GB", LIGHT_LOCAL_MODEL, 3.3),
]
NEW_FAMILY = "qwen3-vl"
OLD_FAMILIES = ("qwen2.5vl",)    # earlier default models, offered for removal after an upgrade
MIN_OLLAMA = (0, 12, 7)          # first Ollama version that can run Qwen3-VL

Progress = Callable[[str, float | None], None]   # (message, fraction 0..1 or None)


class SetupError(Exception):
    pass


class Cancelled(SetupError):
    pass


# ---------------------------------------------------------------------------
# Ollama status
# ---------------------------------------------------------------------------
def is_local_url(url: str) -> bool:
    return (urlparse(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


def installed_models(url: str) -> list[str] | None:
    """Names of models Ollama has, or None if Ollama isn't answering."""
    try:
        r = requests.get(f"{url.rstrip('/')}/api/tags", timeout=3)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
    except Exception:
        return None


def ollama_version(url: str, tries: int = 1) -> tuple[int, ...] | None:
    """Ollama's version, e.g. (0, 12, 7), or None if it can't be read (asked up to `tries` times:
    a busy PC can keep Ollama from answering at once)."""
    for attempt in range(tries):
        try:
            text = requests.get(f"{url.rstrip('/')}/api/version", timeout=5).json().get("version", "")
        except Exception:
            if attempt + 1 < tries:
                time.sleep(1)
            continue
        parts = []
        for piece in str(text).split("-")[0].split("."):
            if not piece.isdigit():
                break
            parts.append(int(piece))
        return tuple(parts) or None
    return None


def old_models(models: list[str]) -> list[str]:
    """Installed models from an earlier default that the new one replaces."""
    return [m for m in models if m.split(":")[0] in OLD_FAMILIES]


def delete_model(url: str, model: str) -> None:
    """Remove a model from Ollama to free its disk space."""
    r = requests.delete(f"{url.rstrip('/')}/api/delete", json={"model": model}, timeout=30)
    if r.status_code not in (200, 404):
        raise SetupError(f"Ollama couldn't remove {model}: {r.text[:200]}")


def has_vision_model(models: list[str]) -> bool:
    return any(m.split(":")[0] in VISION_FAMILIES for m in models)


def find_ollama() -> Path | None:
    """Where Ollama is installed on this computer, if it is."""
    candidates = []
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Programs" / "Ollama"
        candidates += [base / "ollama app.exe", base / "ollama.exe"]
    elif sys.platform == "darwin":
        candidates += [Path("/Applications/Ollama.app"), Path.home() / "Applications" / "Ollama.app"]
    found = shutil.which("ollama")
    if found:
        candidates.append(Path(found))
    return next((p for p in candidates if p.exists()), None)


def start_ollama(path: Path) -> subprocess.Popen | None:
    """Start an installed Ollama in the background."""
    if sys.platform == "darwin" and path.suffix == ".app":
        subprocess.Popen(["open", "-a", str(path)])  # nosec B603 B607 - fixed command
        return None
    if path.name.lower() == "ollama app.exe":
        return subprocess.Popen([str(path)], close_fds=True)  # nosec B603 - Ollama's own tray app
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen([str(path), "serve"], stdout=subprocess.DEVNULL,  # nosec B603
                            stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)


def unload_models(url: str, timeout: float = 3) -> None:
    """Free the memory (RAM / graphics card) used by models Ollama has loaded."""
    base = url.rstrip("/")
    try:
        loaded = requests.get(f"{base}/api/ps", timeout=timeout).json().get("models", [])
        for m in loaded:
            requests.post(f"{base}/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=timeout)
    except Exception:  # nosec B110 - best effort while the app is closing
        pass


def _run_quietly(cmd: list[str]) -> None:
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,  # nosec B603
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # nosec B110 - best effort while the app is closing
        pass


def stop_ollama(url: str, started: subprocess.Popen | None = None) -> None:
    """Shut Ollama down completely (only ever for Ollama on this computer)."""
    if not is_local_url(url):
        return
    unload_models(url)
    if started is not None and started.poll() is None:
        started.terminate()
        try:
            started.wait(timeout=3)
        except subprocess.TimeoutExpired:
            started.kill()
    if sys.platform == "win32":
        # the tray app first (it would restart the server), then the server and its model runners
        _run_quietly(["taskkill", "/F", "/T", "/IM", "ollama app.exe"])
        _run_quietly(["taskkill", "/F", "/T", "/IM", "ollama.exe"])
    elif sys.platform == "darwin":
        _run_quietly(["osascript", "-e", 'quit app "Ollama"'])
        _run_quietly(["pkill", "-x", "-u", str(os.getuid()), "ollama"])
    else:
        # only your own Ollama; a system service (run as user "ollama") is left alone,
        # but its model was unloaded above so it isn't using memory
        _run_quietly(["pkill", "-x", "-u", str(os.getuid()), "ollama"])


def wait_for_server(url: str, stop: threading.Event, timeout: float, progress: Progress,
                    message: str) -> None:
    deadline = time.monotonic() + timeout
    while installed_models(url) is None:
        if stop.is_set():
            raise Cancelled("Cancelled")
        if time.monotonic() > deadline:
            raise SetupError("Ollama didn't start. Try starting it from the Start menu, then press Retry.")
        progress(message, None)
        stop.wait(2)


# ---------------------------------------------------------------------------
# Windows installer
# ---------------------------------------------------------------------------
def _check_host(url: str) -> None:
    p = urlparse(url)
    if p.scheme != "https" or p.hostname not in DOWNLOAD_HOSTS:
        raise SetupError(f"Refusing to download from an unexpected address: {p.hostname}")


def download_installer(dest_dir: Path, stop: threading.Event, progress: Progress) -> Path:
    dest = dest_dir / "OllamaSetup.exe"
    part = dest.with_suffix(".part")
    with requests.get(WINDOWS_INSTALLER, stream=True, timeout=30,
                      headers={"User-Agent": "MTGCardScanner/1.0"}) as r:
        for hop in [*r.history, r]:          # every redirect must stay on Ollama/GitHub
            _check_host(hop.url)
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        if total > MAX_INSTALLER_BYTES:
            raise SetupError("The Ollama download is unexpectedly large; not downloading it.")
        done = 0
        with open(part, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                if stop.is_set():
                    raise Cancelled("Cancelled")
                done += len(chunk)
                if done > MAX_INSTALLER_BYTES:
                    raise SetupError("The Ollama download is unexpectedly large; stopped.")
                f.write(chunk)
                mb = done / 1e6
                progress(f"Downloading Ollama… {mb:,.0f} MB" + (f" of {total / 1e6:,.0f} MB" if total else ""),
                         done / total if total else None)
    os.replace(part, dest)
    return dest


def verify_signature(path: Path) -> None:
    """Make sure the installer is really from Ollama (valid Authenticode signature)."""
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:MTG_OLLAMA_SETUP; "
              "Write-Output $s.Status; Write-Output $s.SignerCertificate.Subject")
    try:
        out = subprocess.run(  # nosec B603 B607 - fixed PowerShell command, path passed via env
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=60,
            env={**os.environ, "MTG_OLLAMA_SETUP": str(path)},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception as e:
        raise SetupError(f"Couldn't check the installer's signature ({e}).") from e
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    status, subject = (lines + ["", ""])[:2]
    if status != "Valid" or SIGNER.lower() not in subject.lower():
        raise SetupError("The downloaded installer isn't signed by Ollama, so it wasn't run. "
                         "You can install Ollama yourself from ollama.com/download.")


def run_installer(path: Path) -> subprocess.Popen:
    # Runs the normal installer window so you can see what it installs.
    return subprocess.Popen([str(path)])  # nosec B603 - signature-checked Ollama installer


# ---------------------------------------------------------------------------
# Model download
# ---------------------------------------------------------------------------
def pull_model(url: str, model: str, stop: threading.Event, progress: Progress) -> None:
    """Download a model through Ollama's API, reporting overall progress."""
    sizes: dict[str, tuple[int, int]] = {}
    with requests.post(f"{url.rstrip('/')}/api/pull", json={"model": model, "stream": True},
                       stream=True, timeout=(10, 600)) as r:
        if r.status_code != 200:
            if "newer version" in r.text:
                raise SetupError(f"{model} needs a newer Ollama. Update Ollama from ollama.com, then press Retry.")
            raise SetupError(f"Ollama couldn't download {model}: {r.text[:200]}")
        for line in r.iter_lines():
            if stop.is_set():
                raise Cancelled("Cancelled (the download resumes where it stopped next time)")
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("error"):
                raise SetupError(f"Ollama couldn't download {model}: {msg['error']}")
            status = msg.get("status", "")
            if msg.get("digest") and msg.get("total"):
                sizes[msg["digest"]] = (int(msg.get("completed") or 0), int(msg["total"]))
            if status == "success":
                progress("Model downloaded", 1.0)
                return
            if sizes:
                done = sum(c for c, _ in sizes.values())
                total = sum(t for _, t in sizes.values())
                progress(f"Downloading {model}… {done / 1e9:.1f} of {total / 1e9:.1f} GB", done / total)
            else:
                progress(f"{status.capitalize()}…", None)
    raise SetupError("The model download stopped unexpectedly. Press Retry to continue it.")


# ---------------------------------------------------------------------------
# The whole flow
# ---------------------------------------------------------------------------
def install_windows(url: str, stop: threading.Event, progress: Progress, what: str) -> None:
    """Download Ollama's signed installer, run it (installs or updates), then wait for Ollama."""
    with tempfile.TemporaryDirectory(prefix="mtg-ollama-") as tmp:
        setup = download_installer(Path(tmp), stop, progress)
        progress("Checking the installer's signature…", None)
        verify_signature(setup)
        progress(f"{what}: finish the installer window that opened…", None)
        proc = run_installer(setup)
        while proc.poll() is None:          # keep the file until the installer is done
            if stop.is_set():
                raise Cancelled("Cancelled")
            stop.wait(1)
    if installed_models(url) is None and (path := find_ollama()):
        start_ollama(path)
    wait_for_server(url, stop, 120, progress, "Waiting for Ollama to start…")


def run_setup(url: str, model: str, size_gb: float, stop: threading.Event, progress: Progress,
              open_page: Callable[[], None] | None = None) -> str:
    """Install/start Ollama if needed and download the model. Returns the model name."""
    progress("Checking for Ollama…", None)
    models = installed_models(url)
    if models is None:
        if not is_local_url(url):
            raise SetupError(f"Ollama at {url} isn't answering. Start it on that computer first.")
        path = find_ollama()
        if path:
            progress("Starting Ollama…", None)
            start_ollama(path)
            wait_for_server(url, stop, 60, progress, "Starting Ollama…")
        elif sys.platform == "win32":
            install_windows(url, stop, progress, "Installing Ollama")
        else:
            (open_page or (lambda: webbrowser.open(DOWNLOAD_PAGE)))()
            wait_for_server(url, stop, 30 * 60, progress,
                            "Install Ollama from the page that opened. This continues by itself once it's running…")
        models = installed_models(url) or []

    if model.startswith(NEW_FAMILY):
        version = ollama_version(url, tries=3)
        if version is not None and version < MIN_OLLAMA:
            need = ".".join(map(str, MIN_OLLAMA))
            have = ".".join(map(str, version))
            if not is_local_url(url):
                raise SetupError(f"The Ollama at {url} is version {have}; this model needs {need} or newer. "
                                 "Update Ollama on that computer first.")
            if sys.platform != "win32":
                (open_page or (lambda: webbrowser.open(DOWNLOAD_PAGE)))()
                raise SetupError(f"Your Ollama is version {have}; the new model needs {need} or newer. "
                                 "Install the latest Ollama from the page that opened, then press Retry.")
            install_windows(url, stop, progress, f"Updating Ollama ({have} → latest)")
            models = installed_models(url) or []
            version = ollama_version(url, tries=3)
            if version is not None and version < MIN_OLLAMA:
                raise SetupError("Ollama is still too old after updating. Close Ollama from the "
                                 "taskbar tray and press Retry.")

    if any(m == model or m == f"{model}:latest" for m in models):
        return model
    free = shutil.disk_usage(Path.home()).free / 1e9
    if is_local_url(url) and free < size_gb + 1:
        raise SetupError(f"Not enough free disk space: the model needs about {size_gb:.0f} GB, "
                         f"you have {free:.1f} GB free.")
    pull_model(url, model, stop, progress)
    return model
