import argparse
import sys
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

from . import backups, crashlog, window_icon


def _chosen_backup_folder(data_dir: Path) -> str | None:
    try:
        import json
        v = json.loads((data_dir / "settings.json").read_text(encoding="utf-8")).get("backup_folder")
        return v if isinstance(v, str) and v else None
    except (OSError, ValueError, AttributeError):
        return None


def check_collection(data_dir: Path, root) -> bool:
    """Before starting: if the collection file is damaged, offer the newest good backup.
    Returns False if the app shouldn't start."""
    db = data_dir / "collection.db"
    if not db.exists() or backups.is_good(db):
        return True
    good = backups.newest_good(data_dir, _chosen_backup_folder(data_dir))
    if good is not None:
        day = good.stem.replace("collection-", "")
        if messagebox.askyesno(
                "Collection file damaged",
                "Your collection file is damaged and can't be opened.\n\n"
                f"Put back the automatic backup from {day}? Cards added after that day would need "
                "adding again.\n\nThe damaged file is kept (renamed), not deleted.", parent=root):
            backups.restore(good, db)
            return True
    if messagebox.askyesno(
            "Collection file damaged",
            "Your collection file is damaged and can't be opened"
            + (", and there's no good backup to put back." if good is None else ".")
            + "\n\nStart with an empty collection? The damaged file is kept (renamed) in\n"
            f"{data_dir}\nso it isn't lost.", parent=root):
        backups.set_aside(db)
        return True
    return False


def self_test(report: Path) -> int:
    """Used by the GitHub build: check the packaged program has everything it needs, then quit."""
    import tempfile
    import traceback
    try:
        import cv2
        import numpy

        from . import camera, csv_import, gui, identify, prices, recognize, scryfall, updater
        assert all((csv_import, gui, identify, prices, recognize, scryfall, updater))   # all loaded
        from .collection import Collection
        with tempfile.TemporaryDirectory() as tmp:
            col = Collection(Path(tmp) / "collection.db")
            col.add({"id": "a", "name": "Test", "set": "tst", "collector_number": "1", "prices": {"usd": "1"}})
            assert col.totals()[1] == 1
            backups.daily(col.db, Path(tmp), col.lock)
            col.db.close()
        assert camera.find_card(numpy.zeros((480, 640, 3), numpy.uint8)) is None
        from . import copies
        assert copies.read_shortcut(Path(tempfile.gettempdir()) / "missing.lnk") == ("", "")
        root = ctk.CTk()
        window_icon.apply(root, Path(tempfile.gettempdir()))
        root.update()
        root.destroy()
        report.write_text(f"ok opencv {cv2.__version__} numpy {numpy.__version__}\n", encoding="utf-8")
        return 0
    except Exception:
        report.write_text(traceback.format_exc(), encoding="utf-8")
        return 1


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
    parser.add_argument("--self-test", type=Path, metavar="REPORT", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.self_test:
        sys.exit(self_test(args.self_test))
    args.data.mkdir(parents=True, exist_ok=True)

    ctk.set_appearance_mode("dark")
    window_icon.set_app_id()
    crashlog.install(args.data)
    root = ctk.CTk()
    crashlog.install(args.data, root)
    window_icon.apply(root, args.data)
    try:
        if not check_collection(args.data, root):
            root.destroy()
            return
        from .gui import App
        App(root, args.data, camera_index=args.camera, reader_pref=args.reader,
            model=args.model, ollama_url=args.ollama_url)
    except Exception:
        # without this the window would just never appear (there's no console to show the error)
        crashlog.write("start", *sys.exc_info())
        messagebox.showerror("MTG Card Scanner couldn't start",
                             f"{sys.exc_info()[1]}\n\nDetails were saved in:\n{crashlog.log_path()}",
                             parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
