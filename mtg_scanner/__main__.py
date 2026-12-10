import argparse
import customtkinter as ctk
from pathlib import Path

from . import window_icon
from .gui import App


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan Magic cards with a webcam.")
    parser.add_argument("--camera", type=int, default=None,
                        help="webcam number to start with (0, 1, 2 …); normally pick it in the app")
    parser.add_argument("--reader", choices=["local", "ocr", "claude"], default="local",
                        help="local: vision model on this PC via Ollama (default); "
                             "ocr: Tesseract; claude: send photos to Anthropic's API")
    parser.add_argument("--model", help="model name, e.g. qwen3-vl:8b-instruct (local) or claude-opus-5-5")
    parser.add_argument("--ollama-url", default="http://localhost:11434",
                        help="where Ollama is running (default: this PC)")
    parser.add_argument("--data", type=Path, default=Path.home() / ".mtg_scanner",
                        help="folder for the collection database and image cache")
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)

    ctk.set_appearance_mode("dark")
    window_icon.set_app_id()
    root = ctk.CTk()
    window_icon.apply(root, args.data)
    App(root, args.data, camera_index=args.camera, reader_pref=args.reader,
        model=args.model, ollama_url=args.ollama_url)
    root.mainloop()


if __name__ == "__main__":
    main()
