"""Show the app's logo on its windows and in the taskbar (instead of Python's or CustomTkinter's)."""
from __future__ import annotations

import base64
import io
import sys
from pathlib import Path

APP_ID = "MTGCardScanner.App"   # Windows groups the taskbar button by this, not by python.exe


def set_app_id() -> None:
    """Windows: give the app its own taskbar identity. Call before the first window opens."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # nosec B110 - only the taskbar picture; the app works without it
        pass


def apply(root, data_dir: Path) -> None:
    """Put the logo on the main window and on every window opened later."""
    from .app_icon import ICO_BASE64

    ico = base64.b64decode(ICO_BASE64)
    try:
        if sys.platform == "win32":
            path = data_dir / "icon.ico"
            if not path.is_file() or path.read_bytes() != ico:
                path.write_bytes(ico)
            root.iconbitmap(default=str(path))     # this window and all later ones
            import customtkinter as ctk

            # CustomTkinter puts its own icon on each new window after 200 ms: use ours instead
            def titlebar_icon(window, icon=str(path)):
                try:
                    window.iconbitmap(icon)
                except Exception:  # nosec B110 - the window was closed meanwhile
                    pass
            ctk.CTkToplevel._windows_set_titlebar_icon = titlebar_icon
        else:
            from PIL import Image, ImageTk

            pictures = []
            for size in (16, 32, 48, 128, 256):
                src = Image.open(io.BytesIO(ico))
                src.size = (size, size)            # pick that picture out of the .ico
                pictures.append(ImageTk.PhotoImage(src.convert("RGBA"), master=root))
            root.iconphoto(True, *pictures)        # True: later windows get it too
            root._app_icons = pictures             # keep them alive
    except Exception:  # nosec B110 - a missing icon never stops the app
        pass


def header_logo(size: int = 34):
    """The logo as a CTkImage for the app's header (sharp on high-DPI screens too)."""
    import customtkinter as ctk
    from PIL import Image

    from .app_icon import ICO_BASE64

    src = Image.open(io.BytesIO(base64.b64decode(ICO_BASE64)))
    src.size = (128, 128)
    return ctk.CTkImage(dark_image=src.convert("RGBA"), size=(size, size))
