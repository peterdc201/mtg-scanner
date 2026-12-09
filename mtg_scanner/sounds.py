"""Short sounds while scanning, so you don't have to watch the screen.

  added  - a card went into the collection / scan list (two rising notes)
  found  - a card was recognised and is waiting for you to add it (one note)
  check  - recognised, but the scanner isn't sure: have a look (two falling notes)
  error  - not recognised (a low buzz)

The tones are made here (no sound files to ship) and written once to the data folder.
"""
from __future__ import annotations

import io
import math
import shutil
import struct
import subprocess  # nosec B404 - plays our own generated .wav files with the system's player
import sys
import wave
from pathlib import Path

RATE = 22050
# (frequency Hz, seconds) per note; 0 Hz = a short pause
SOUNDS = {
    "added": [(880, 0.07), (0, 0.025), (1320, 0.11)],
    "found": [(1046, 0.09)],
    "check": [(784, 0.1), (0, 0.03), (587, 0.14)],
    "error": [(196, 0.22)],
}
VOLUME = 0.32


def tone_wav(notes: list[tuple[float, float]], volume: float = VOLUME) -> bytes:
    """A small mono 16-bit .wav with soft starts and ends (no clicks)."""
    frames = bytearray()
    for freq, secs in notes:
        n = int(RATE * secs)
        fade = max(1, int(RATE * 0.012))
        for i in range(n):
            if freq <= 0:
                sample = 0.0
            else:
                env = min(1.0, i / fade, (n - i) / fade)
                wave_ = math.sin(2 * math.pi * freq * i / RATE)
                if freq < 300:            # the buzz: add a little edge so it's heard on laptop speakers
                    wave_ = 0.7 * wave_ + 0.3 * math.copysign(1.0, wave_)
                sample = volume * env * wave_
            frames += struct.pack("<h", int(sample * 32767))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class Sounds:
    def __init__(self, data_dir: Path, enabled: bool = True, bell=None):
        self.enabled = enabled
        self.bell = bell                      # fallback when the system has no player (tk's bell)
        self.dir = Path(data_dir) / "sounds"
        self.files: dict[str, Path] = {}
        self.player = self._find_player()
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            for name, notes in SOUNDS.items():
                path = self.dir / f"{name}.wav"
                data = tone_wav(notes)
                if not path.exists() or path.read_bytes() != data:
                    path.write_bytes(data)
                self.files[name] = path
        except OSError:
            self.files = {}

    @staticmethod
    def _find_player() -> list[str] | None:
        if sys.platform == "win32":
            return ["winsound"]
        for cmd in (["afplay"], ["paplay"], ["aplay", "-q"]):
            if shutil.which(cmd[0]):
                return cmd
        return None

    def play(self, name: str) -> None:
        if not self.enabled or name not in SOUNDS:
            return
        path = self.files.get(name)
        try:
            if path and self.player == ["winsound"]:
                import winsound
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                return
            if path and self.player:
                subprocess.Popen(self.player + [str(path)], stdout=subprocess.DEVNULL,  # nosec B603
                                 stderr=subprocess.DEVNULL)
                return
        except Exception:  # nosec B110 - a sound that can't play must never get in the way of scanning
            pass
        if self.bell and name in ("check", "error"):
            try:
                self.bell()
            except Exception:  # nosec B110 - same
                pass
