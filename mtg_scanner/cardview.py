"""Card preview: image, mana cost, type, set, rarity, prices and rules text."""
from __future__ import annotations

import math
import re
import threading

import customtkinter as ctk
from PIL import Image, ImageEnhance

from . import theme as T
from .prices import MARKETS, Prices
from .scryfall import LANGUAGE_NAMES, card_faces_with_images, card_text, image_url

FLIP_FRAMES = 9       # frames for each half of the turn (about a third of a second in all)
FLIP_FRAME_MS = 16


def flip_faces(card: dict) -> list[dict]:
    """Front and back of a card that has a different picture on its back, as
    [{name, type_line, mana_cost, url}, ...]; empty when there is only one picture."""
    faces = card_faces_with_images(card)
    if faces:
        return [{"name": f.get("name", ""), "type_line": f.get("type_line", ""),
                 "mana_cost": f.get("mana_cost", ""), "url": f["image_uris"]["normal"]} for f in faces[:2]]
    back, front = card.get("back_image_url"), image_url(card)
    if not back or not front:
        return []
    if "/front/" in front:          # the matching back of this exact printing
        back = front.replace("/front/", "/back/")
    names = (card.get("name") or "").split(" // ")
    types = (card.get("type_line") or "").split(" // ")
    costs = (card.get("mana_cost") or "").split(" // ")
    part = lambda xs, i: xs[i].strip() if i < len(xs) else ""
    return [{"name": part(names, i), "type_line": part(types, i), "mana_cost": part(costs, i), "url": u}
            for i, u in enumerate((front, back))]


class CardView(ctk.CTkFrame):
    def __init__(self, master, scryfall, image_size=(250, 348), compact=False, empty_text="No card selected",
                 tags_for=None, remember_back=None, prices: Prices | None = None):
        super().__init__(master, fg_color="transparent")
        self.scryfall = scryfall
        self.price_choice = prices or Prices()
        self.tags_for = tags_for          # callable: card name -> list of tag labels
        self.remember_back = remember_back  # callable(scryfall_id, back url or "") for stored cards
        self._faces: list[dict] = []      # front and back, for cards with a different back
        self._side = 0                    # face showing: 0 front, 1 back
        self._pics: dict[int, Image.Image] = {}
        self._frames = None               # animation in progress
        self.image_size = image_size
        self.compact = compact
        self.card: dict | None = None
        self._token = 0
        self._img = None
        wrap = image_size[0] + 20

        self.image = ctk.CTkLabel(self, text=empty_text, text_color=T.MUTED, font=T.F(12),
                                  width=image_size[0], height=image_size[1], fg_color=T.SURFACE, corner_radius=T.RADIUS + 2)
        self.image.pack()
        self.flip_btn = ctk.CTkButton(self.image, text="Flip", width=56, height=26, corner_radius=T.RADIUS,
                                      font=T.F(12), fg_color="#1d1e21", hover_color=T.SELECTED_HOVER,
                                      border_width=0, text_color=T.TEXT,
                                      command=self.flip)

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=(12, 0))
        self.name = ctk.CTkLabel(row, text="", font=T.F(15 if compact else 18, "bold"), text_color=T.TEXT,
                                 anchor="w", justify="left", wraplength=wrap - 90)
        self.name.pack(side="left")
        self.mana = ctk.CTkFrame(row, fg_color="transparent", width=1, height=1)
        self.mana.pack(side="right")

        self.type = ctk.CTkLabel(self, text="", font=T.F(12 if compact else 13), text_color=T.MUTED,
                                 anchor="w", justify="left", wraplength=wrap)
        self.type.pack(fill="x")
        set_row = ctk.CTkFrame(self, fg_color="transparent")
        set_row.pack(fill="x", pady=(2, 0))
        self.set = ctk.CTkLabel(set_row, text="", font=T.F(11 if compact else 12), text_color=T.MUTED, anchor="w")
        self.set.pack(side="left")
        self.rarity = ctk.CTkLabel(set_row, text="", font=T.F(11 if compact else 12), fg_color="transparent",
                                   text_color=T.MUTED, height=18)
        self.rarity.pack(side="right")

        self.prices = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        self.prices.pack(fill="x", pady=(8, 0))
        self.other_prices = ctk.CTkLabel(self, text="", font=T.F(11), text_color=T.MUTED, anchor="w",
                                         justify="left", wraplength=wrap)
        if not compact:
            self.other_prices.pack(fill="x", pady=(4, 0))
        self.chips = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        self.chips.pack(fill="x", pady=(6, 0))
        self._wrap = wrap

        self.oracle = None
        if not compact:
            self.oracle = ctk.CTkTextbox(self, height=60, fg_color=T.SURFACE, text_color=T.TEXT, font=T.F(12),
                                         corner_radius=T.RADIUS, wrap="word", border_width=0)
            self.oracle.pack(fill="both", expand=True, pady=(10, 0))
            self.oracle.configure(state="disabled")
        self.note = ctk.CTkLabel(self, text="", font=T.F(11), text_color=T.MUTED, anchor="w",
                                 justify="left", wraplength=wrap)
        # (packed before the rules text, so when room is short the rules text gives way, not the note)
        self.note.pack(side="bottom", fill="x", pady=(4, 0), **({"before": self.oracle} if self.oracle else {}))

    def set_roomy(self, roomy: bool) -> None:
        """In a small window, leave out the card's text box and the other markets' prices."""
        if self.compact or self.oracle is None or roomy == bool(self.oracle.winfo_manager()):
            return
        if roomy:
            self.other_prices.pack(fill="x", pady=(4, 0), after=self.prices)
            self.oracle.pack(fill="both", expand=True, pady=(10, 0), after=self.note)
        else:
            self.other_prices.pack_forget()
            self.oracle.pack_forget()

    def set_image_size(self, size: tuple[int, int]) -> None:
        """Show the card picture at another size (the window got smaller or bigger)."""
        self.image_size = size
        self.image.configure(width=size[0], height=size[1])
        if self.card is not None and not self._frames:
            self.show(self.card, self.note.cget("text"))

    # ------------------------------------------------------------------
    def show(self, card: dict, note: str = "") -> None:
        self.card = card
        self._token += 1
        self._side, self._pics, self._frames = 0, {}, None
        self._faces = flip_faces(card)
        self._show_flip_button()
        self._load_image(image_url(card), self._token)
        self._show_face_text()
        if (card.get("stored") and card.get("back_image_url") is None and card.get("id")
                and " // " in (card.get("type_line") or "")):
            self._look_up_back(card, self._token)   # stored before we kept back pictures
        set_text = f"{card.get('set_name') or ''} · {(card.get('set') or '').upper()} #{card.get('collector_number') or ''}"
        if card.get("lang", "en") != "en":
            set_text += f" · {LANGUAGE_NAMES.get(card['lang'], card['lang'])}"
        self.set.configure(text=set_text if card.get("set") else "")
        rarity = card.get("rarity") or ""
        self.rarity.configure(text=rarity.capitalize(), text_color=T.RARITY.get(rarity, T.MUTED))

        self.refresh_prices()

        self.show_tags(card)
        if self.oracle is not None:
            self.oracle.configure(state="normal")
            self.oracle.delete("1.0", "end")
            self.oracle.insert("1.0", card_text(card) or "")
            self.oracle.configure(state="disabled")
        self.note.configure(text=note)

    def refresh_prices(self) -> None:
        """Price chips for the chosen market, and a line with the other markets for comparison."""
        for w in self.prices.winfo_children():
            w.destroy()
        self.other_prices.configure(text="")
        if not self.card:
            return
        pc = self.price_choice
        normal, foil = pc.card_prices(self.card)
        chips = [(pc.market.short, normal)]
        if pc.market.foil_key:
            chips.append(("Foil", foil))
        for label, val in chips:
            if self.compact and val is None:
                continue
            ctk.CTkLabel(self.prices, text=label, font=T.F(12), text_color=T.MUTED).pack(side="left", padx=(0, 5))
            ctk.CTkLabel(self.prices, text=pc.money(val), font=T.F(13, "bold"),
                         text_color=T.TEXT if val is not None else T.MUTED).pack(side="left", padx=(0, 16))
        others = []
        for m in MARKETS:
            if m is pc.market:
                continue
            p = (self.card.get("prices") or {}).get(m.key)
            try:
                others.append(f"{m.label.split(' (')[0]} {Prices.format(float(p), m.currency)}")
            except (TypeError, ValueError):
                pass
        self.other_prices.configure(text="Also: " + "  ·  ".join(others) if others else "")

    def _show_face_text(self) -> None:
        """Name, mana cost and type of the face that is showing."""
        card = self.card or {}
        names = (card.get("name") or "").split(" // ")
        if self._faces:
            face, other = self._faces[self._side], self._faces[1 - self._side]
            name, cost, type_line = face["name"], face["mana_cost"], face["type_line"]
            extra = f"\n{'Front' if self._side else 'Back'}: {other['name']}" if other["name"] else ""
        else:
            name = names[0]
            cost = card.get("mana_cost") or ((card.get("card_faces") or [{}])[0].get("mana_cost") or "")
            type_line = (card.get("type_line") or "").split(" // ")[0]
            extra = f"\nBack: {names[1]}" if len(names) > 1 else ""
        self.name.configure(text=name)
        for w in self.mana.winfo_children():
            w.destroy()
        for sym in re.findall(r"\{([^}]+)\}", cost)[:8]:
            bg, fg = T.MANA.get(sym, ("#cfc9c0", "#111"))
            ctk.CTkLabel(self.mana, text=sym, width=20, height=20, corner_radius=10,
                         fg_color=bg, text_color=fg, font=T.F(10, "bold")).pack(side="left", padx=1)
        self.type.configure(text=type_line + extra)

    # ------------------------------------------------------------ flipping
    def _show_flip_button(self) -> None:
        if len(self._faces) >= 2:
            self.flip_btn.configure(text="⟲  Flip", state="normal")
            self.flip_btn.place(relx=0.5, rely=1.0, y=-6, anchor="s")   # over the artist line, not the name
            self.flip_btn.lift()
        else:
            self.flip_btn.place_forget()

    def _look_up_back(self, card: dict, token: int) -> None:
        """Find out whether a card stored by an older version has a different back."""
        def work():
            try:
                fresh = self.scryfall.by_id(card["id"])
            except Exception:
                return
            if not fresh:
                return
            faces = flip_faces(fresh)
            back = faces[1]["url"] if faces else ""
            if self.remember_back:
                try:
                    self.remember_back(card["id"], back)
                except Exception:  # nosec B110 - only a cache: we simply look it up again next time
                    pass
            T.from_thread(lambda: self._got_back(token, back))
        threading.Thread(target=work, daemon=True).start()

    def _got_back(self, token: int, back: str) -> None:
        if token != self._token or not back or not self.card:
            return
        self.card["back_image_url"] = back
        self._faces = flip_faces(self.card)
        self._show_flip_button()
        self._show_face_text()

    def flip(self) -> None:
        """Turn the card over, with a short animation."""
        if len(self._faces) < 2 or self._frames is not None or 0 not in self._pics and 1 not in self._pics:
            return
        other, token = 1 - self._side, self._token
        if other in self._pics:
            self._start_flip(other)
            return
        self.flip_btn.configure(text="…", state="disabled")
        url = self._faces[other]["url"]

        def work():
            try:
                p = self.scryfall.cached_image(url) or self.scryfall.image_path_for_url(url)
            except Exception:
                p = None
            T.from_thread(lambda: self._back_loaded(p, other, token))
        threading.Thread(target=work, daemon=True).start()

    def _back_loaded(self, path, side: int, token: int) -> None:
        if token != self._token:
            return
        self.flip_btn.configure(text="⟲  Flip", state="normal")
        pic = self._picture(path)
        if pic is None:
            self.note.configure(text="Could not load the back of this card.")
            return
        self._pics[side] = pic
        self._start_flip(side)

    def _start_flip(self, side: int) -> None:
        self._frames = flip_frames(self._pics[self._side], self._pics[side])
        self._flip_step(side, 0, self._token)

    def _flip_step(self, side: int, i: int, token: int) -> None:
        if token != self._token:
            self._frames = None
            return
        if i == FLIP_FRAMES:          # halfway: edge on, now showing the other face
            self._side = side
            self._show_face_text()
        if i >= len(self._frames):
            self._frames = None
            self._show_pic(self._pics[side])
            return
        self._put(self._frames[i])
        self.after(FLIP_FRAME_MS, lambda: self._flip_step(side, i + 1, token))

    def show_tags(self, card: dict | None = None) -> None:
        """Function tags (purple) and keywords (grey) as small chips, wrapped onto rows."""
        card = card or self.card
        for w in self.chips.winfo_children():
            w.destroy()
        if not card:
            return
        tags = self.tags_for(card.get("name", "")) if self.tags_for else []
        kws = card.get("keywords") or []
        if isinstance(kws, str):
            kws = [k for k in kws.split(", ") if k]
        items = [(t, T.ACCENT_SOFT, T.ACCENT_TINT) for t in tags] + \
                [(k, T.SURFACE, T.MUTED) for k in kws if k not in tags]
        row, used = None, 0
        for text, bg, fg in items[:12]:
            w = len(text) * 7 + 22
            if row is None or used + w > self._wrap:
                row = ctk.CTkFrame(self.chips, fg_color="transparent")
                row.pack(fill="x", pady=2)
                used = 0
            ctk.CTkLabel(row, text=f" {text} ", font=T.F(11, "bold"), fg_color=bg, text_color=fg,
                         corner_radius=T.RADIUS - 2, height=22).pack(side="left", padx=(0, 5))
            used += w + 5

    def clear(self, text="No card selected") -> None:
        self.card = None
        self._token += 1
        self._no_image(text=text)
        self._faces, self._pics, self._frames, self._side = [], {}, None, 0
        self.flip_btn.place_forget()
        for lbl in (self.name, self.type, self.set, self.note):
            lbl.configure(text="")
        self.rarity.configure(text="", fg_color="transparent")
        self.other_prices.configure(text="")
        for frame in (self.mana, self.prices, self.chips):
            for w in frame.winfo_children():
                w.destroy()
        if self.oracle is not None:
            self.oracle.configure(state="normal")
            self.oracle.delete("1.0", "end")
            self.oracle.configure(state="disabled")

    # ------------------------------------------------------------------
    def _load_image(self, url, token) -> None:
        path = self.scryfall.cached_image(url)
        if path:
            self._set_image(path, token)
            return
        self._no_image(text="Loading…")
        if not url:
            self.image.configure(text="No image")
            return

        def work():
            try:
                p = self.scryfall.image_path_for_url(url)
            except Exception:
                p = None
            T.from_thread(lambda: self._set_image(p, token) if p else
                       (token == self._token and self.image.configure(text="Image unavailable")))
        threading.Thread(target=work, daemon=True).start()

    def _picture(self, path) -> Image.Image | None:
        try:
            img = Image.open(path).convert("RGB")
        except Exception:
            return None
        img.thumbnail(self.image_size)
        return T.rounded(img, 12 if not self.compact else 9)

    def _show_pic(self, img: Image.Image) -> None:
        self._put(img)

    def _put(self, img: Image.Image) -> None:
        # Keep the old picture alive until the label has switched: customtkinter deletes
        # a picture as soon as nothing refers to it, even while it is still on screen.
        old, self._img = self._img, ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
        self.image.configure(image=self._img, text="", fg_color="transparent")
        del old

    def _no_image(self, text: str) -> None:
        self.image._label.configure(image="")   # image=None alone leaves the old picture in place
        self.image.configure(image=None, text=text, fg_color=T.SURFACE)
        self._img = None

    def _set_image(self, path, token) -> None:
        if token != self._token:   # a newer card was shown meanwhile
            return
        img = self._picture(path)
        if img is None:
            self.image.configure(text="Image unavailable")
            return
        self._pics[0] = img
        self._show_pic(img)


def flip_frames(front: Image.Image, back: Image.Image, n: int = FLIP_FRAMES) -> list[Image.Image]:
    """Frames of a card turning 180° around its upright axis: the front narrows to its
    edge while the near side swings forward, then the back opens out the same way."""
    w, h = max(front.width, back.width), max(front.height, back.height)
    frames = []
    for half, pic in ((0, front), (1, back)):
        pic = pic.resize((w, h)) if pic.size != (w, h) else pic
        for k in range(1, n + 1) if half == 0 else range(n - 1, -1, -1):
            angle = k / n * math.pi / 2                # 0 = flat, pi/2 = edge on
            width = max(2, round(w * math.cos(angle)))
            lift = h * 0.07 * math.sin(angle)          # the edge coming towards you looks taller
            near_right = half == 0
            src = pic.convert("RGBA")
            # QUAD corners in the source: upper-left, lower-left, lower-right, upper-right.
            if near_right:
                quad = (0, -lift, 0, h + lift, w, h, w, 0)
            else:
                quad = (0, 0, 0, h, w, h + lift, w, -lift)
            face = src.transform((width, h), Image.Transform.QUAD, quad, Image.Resampling.BILINEAR,
                                 fillcolor=(0, 0, 0, 0))
            face = ImageEnhance.Brightness(face).enhance(1 - 0.45 * math.sin(angle))
            out = Image.new("RGBA", (w, h), T.PANEL)
            out.alpha_composite(face, ((w - width) // 2, 0))
            frames.append(out.convert("RGB"))
    return frames
