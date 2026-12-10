"""Read a card image and work out what card it is.

Three readers:
  * OllamaReader - a vision model running on this PC through Ollama. The photo never
    leaves the computer. Reads name, set code, collector number, language and foil.
    This is the default.
  * OcrReader    - lightweight offline fallback using Tesseract OCR on the title bar.
  * ClaudeReader - sends the photo to Anthropic's API. Only used when asked for
    with --reader claude.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from urllib.parse import urlparse

import cv2
import numpy as np


@dataclass
class CardReading:
    name: str | None
    set_code: str | None = None
    collector_number: str | None = None
    language: str | None = None
    foil: bool = False
    confidence: str = "low"
    notes: str = ""


# ---------------------------------------------------------------------------
# Claude vision
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """You identify Magic: The Gathering cards from webcam photos.
Read the card exactly as printed. Report:
- name: the English card name. If the card is printed in another language, give the
  English name if you know it, otherwise the printed name.
- set_code: the 3-5 character set code printed in the bottom-left info line
  (e.g. "MKM", "DSK"). Leave empty if you cannot read it; do not guess from the art.
- collector_number: the collector number from the bottom-left (e.g. "123" from
  "0123/271"), without leading zeros or the total. Empty if unreadable.
- language: two-letter language code of the printed text (en, de, fr, ja ...).
- foil: true only if the card clearly shows foil sheen or a foil star marker.
- confidence: high / medium / low for the name.
If the image does not show a Magic card, set name to an empty string."""

SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "set_code": {"type": "string"},
        "collector_number": {"type": "string"},
        "language": {"type": "string"},
        "foil": {"type": "boolean"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "notes": {"type": "string"},
    },
    "required": ["name", "set_code", "collector_number", "language", "foil", "confidence", "notes"],
    "additionalProperties": False,
}


class ClaudeReader:
    """Uses the Anthropic API. Credentials: `ant auth login` or ANTHROPIC_API_KEY."""

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "low"):
        import anthropic  # imported lazily so OCR-only users don't need it

        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model
        self.effort = effort

    def read(self, image_bgr: np.ndarray) -> CardReading:
        data = _jpeg_b64(image_bgr)
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM_PROMPT,
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image",
                     "source": {"type": "base64", "media_type": "image/jpeg", "data": data}},
                    {"type": "text", "text": "Identify this card."},
                ],
            }],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("The model declined to read this image.")
        if response.stop_reason == "max_tokens":
            raise RuntimeError("The model ran out of tokens before answering.")

        text = "".join(b.text for b in response.content if b.type == "text")
        return reading_from_json(text)


def reading_from_json(text: str) -> CardReading:
    out = json.loads(text)
    if not isinstance(out, dict):
        raise ValueError("reader did not return a JSON object")
    # plain short strings only: the AI's answer is treated as untrusted data
    s = lambda k: str(out.get(k) or "").strip()[:200] or None
    conf = s("confidence") or "low"
    return CardReading(
        name=s("name"), set_code=s("set_code"), collector_number=s("collector_number"),
        language=s("language"), foil=out.get("foil") is True or str(out.get("foil")).lower() == "true",
        confidence=conf if conf in ("high", "medium", "low") else "low",
        notes=s("notes") or "",
    )


def _jpeg_b64(image_bgr: np.ndarray) -> str:
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise RuntimeError("Could not encode image")
    return base64.standard_b64encode(buf.tobytes()).decode("ascii")


# ---------------------------------------------------------------------------
# Local vision model through Ollama (https://ollama.com)
# ---------------------------------------------------------------------------
DEFAULT_LOCAL_MODEL = "qwen3-vl:8b-instruct"   # Qwen3-VL: free, Apache-2.0, reads card text well
LIGHT_LOCAL_MODEL = "qwen3-vl:4b-instruct"     # about twice as fast, for PCs without a strong graphics card
KEEP_ALIVE = "30m"           # keep the model in memory between scans (Ollama's own default is 5 minutes)
AI_SIZE = (504, 704)         # picture size sent to the AI: about a third less to look at than the full
                             # 630 x 880 card, still big enough to read the set code and number
# The local AI's answer: the same as SCHEMA but without "notes", which the app writes itself.
# Every word the AI writes costs time, so it isn't asked for free text.
LOCAL_SCHEMA = {**SCHEMA, "properties": {k: v for k, v in SCHEMA["properties"].items() if k != "notes"},
                "required": [k for k in SCHEMA["required"] if k != "notes"]}
# Families of Ollama models that can see images, best first.
VISION_FAMILIES = ("qwen3-vl", "qwen2.5vl", "gemma3", "llama3.2-vision", "minicpm-v", "llava")


class OllamaReader:
    """Runs a vision model locally. Install Ollama, then: ollama pull qwen3-vl:8b-instruct"""

    def __init__(self, model: str | None = None, url: str = "http://localhost:11434"):
        import requests

        self.requests = requests
        self.url = url.rstrip("/")
        host = urlparse(self.url).hostname or ""
        self.is_local = host in ("localhost", "127.0.0.1", "::1")
        try:
            tags = requests.get(f"{self.url}/api/tags", timeout=3).json()
        except Exception as e:
            raise RuntimeError(f"Ollama isn't running at {self.url} ({type(e).__name__}). "
                               "Install it from ollama.com and start it.") from e
        installed = [m["name"] for m in tags.get("models", [])]
        self.model = self._pick_model(model, installed)

    @staticmethod
    def _pick_model(wanted: str | None, installed: list[str]) -> str:
        if wanted:
            for name in installed:
                if name == wanted or name.split(":")[0] == wanted:
                    return name
            raise RuntimeError(f"Model '{wanted}' isn't installed. Run: ollama pull {wanted}")
        for fam in VISION_FAMILIES:
            for name in installed:
                if name.split(":")[0] == fam:
                    return name
        raise RuntimeError("No vision model installed in Ollama. Run: "
                           f"ollama pull {DEFAULT_LOCAL_MODEL}")

    def warm_up(self) -> None:
        """Load the model into memory now, so the first scan doesn't wait for it (run in the background)."""
        try:
            self.requests.post(f"{self.url}/api/generate", timeout=300,
                               json={"model": self.model, "keep_alive": KEEP_ALIVE})
        except Exception:  # nosec B110 - only a head start; the first scan loads it otherwise
            pass

    def read(self, image_bgr: np.ndarray) -> CardReading:
        small = cv2.resize(image_bgr, AI_SIZE, interpolation=cv2.INTER_AREA) \
            if image_bgr.shape[1] > AI_SIZE[0] else image_bgr
        body = {
            "model": self.model,
            "stream": False,
            "keep_alive": KEEP_ALIVE,
            "format": LOCAL_SCHEMA,      # Ollama structured output: reply must match the schema
            "options": {"temperature": 0, "num_predict": 200},   # the answer is ~60 words; never ramble on
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Identify this card. Reply with JSON only.",
                 "images": [_jpeg_b64(small)]},
            ],
        }
        if self.model.startswith("qwen3"):
            body["think"] = False    # answer straight away: no hidden reasoning before the JSON
        resp = self.requests.post(f"{self.url}/api/chat", timeout=300, json=body)
        if resp.status_code != 200:
            raise RuntimeError(f"Ollama error {resp.status_code}: {resp.text[:200]}")
        return reading_from_json(resp.json()["message"]["content"])


# ---------------------------------------------------------------------------
# Offline OCR fallback
# ---------------------------------------------------------------------------
class OcrReader:
    """Reads the title bar with Tesseract. Needs the tesseract program installed."""

    def __init__(self):
        import pytesseract

        self.tess = pytesseract
        self.tess.get_tesseract_version()  # raises if tesseract isn't installed

    def read(self, card_bgr: np.ndarray) -> CardReading:
        h, w = card_bgr.shape[:2]
        # Title bar on a normal frame is roughly the top 4-10% of the card,
        # left of the mana cost.
        title = card_bgr[int(h * 0.035): int(h * 0.10), int(w * 0.06): int(w * 0.75)]
        gray = cv2.cvtColor(title, cv2.COLOR_BGR2GRAY)
        gray = cv2.resize(gray, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
        best = ""
        for img in (gray, 255 - gray):  # handle light and dark title bars
            _, th = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            text = self.tess.image_to_string(th, config="--psm 7").strip()
            text = "".join(ch for ch in text if ch.isalnum() or ch in " ,'-").strip()
            if len(text) > len(best):
                best = text
        return CardReading(name=best or None, confidence="low", notes="OCR")


def make_reader(prefer: str = "local", model: str | None = None,
                ollama_url: str = "http://localhost:11434"):
    """Return (reader, description).

    Falls back from the local model to OCR, never the other way round, and never to
    Claude: photos only go to Anthropic when --reader claude is chosen explicitly.
    """
    order = {"local": ["local", "ocr"], "ocr": ["ocr"], "claude": ["claude"]}[prefer]
    errors = []
    for kind in order:
        try:
            if kind == "local":
                r = OllamaReader(model, ollama_url)
                where = "Local AI" if r.is_local else "Network AI"
                return r, f"{where} · {r.model}"
            if kind == "ocr":
                return OcrReader(), "Local OCR"
            return ClaudeReader(**({"model": model} if model else {})), "Claude (cloud)"
        except Exception as e:  # missing package, Ollama not running, no tesseract ...
            errors.append(f"{kind}: {e}")
    raise RuntimeError("No card reader available:\n" + "\n".join(errors))
