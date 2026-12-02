"""Картинка-карточка статистики (/статс) в стиле тёмной панели со звёздочками."""
from __future__ import annotations

import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_PATH = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Montserrat.ttf"

WIDTH, HEIGHT = 1280, 560
BG = (22, 22, 26)
PANEL = (38, 38, 44)
WHITE = (255, 255, 255)
MUTED = (150, 150, 162)
BLUE = (79, 91, 255)
PURPLE = (147, 112, 255)
STAR = (255, 236, 176)


@dataclass
class StatsCard:
    name: str
    role: str
    messages: int
    last_activity: str
    nickname: str
    invited_by: str
    avatar: bytes | None = None


@lru_cache(maxsize=32)
def _font(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONT_PATH), size)
    try:
        font.set_variation_by_axes([weight])  # вариативный шрифт: ось насыщенности
    except (OSError, ValueError):
        pass
    return font


def _fit(draw: ImageDraw.ImageDraw, text: str, max_width: int, size: int, weight: int) -> tuple[str, ImageFont.FreeTypeFont]:
    """Уменьшает шрифт (до 60%), затем обрезает текст с «…», чтобы влез по ширине."""
    for s in range(size, int(size * 0.6) - 1, -2):
        font = _font(s, weight)
        if draw.textlength(text, font=font) <= max_width:
            return text, font
    font = _font(int(size * 0.6), weight)
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…", font


def _star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color=STAR) -> None:
    """Четырёхлучевая «искорка»."""
    k = r * 0.28
    points = [(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
              (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)]
    draw.polygon(points, fill=color)


def _sparkles(img: Image.Image) -> None:
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    spots = [(40, 70, 14), (300, 40, 10), (420, 150, 12), (395, 108, 8), (880, 150, 16),
             (830, 120, 9), (1210, 60, 14), (1262, 542, 11), (1180, 112, 8), (18, 542, 9),
             (346, 545, 8), (300, 180, 7), (934, 545, 8)]
    for x, y, r in spots:
        gd.ellipse((x - r * 1.6, y - r * 1.6, x + r * 1.6, y + r * 1.6), fill=STAR + (70,))
    glow = glow.filter(ImageFilter.GaussianBlur(9))
    img.alpha_composite(glow)
    d = ImageDraw.Draw(img)
    for x, y, r in spots:
        _star(d, x, y, r)


def _icon(draw: ImageDraw.ImageDraw, kind: str, x: int, y: int, s: int = 56) -> None:
    """Простые линейные иконки в квадрате s×s с левым верхним углом (x, y)."""
    w = 4
    if kind == "messages":
        draw.ellipse((x + 2, y + 2, x + s - 2, y + s - 10), outline=WHITE, width=w)
        draw.polygon([(x + 12, y + s - 16), (x + 8, y + s - 2), (x + 24, y + s - 12)], fill=WHITE)
        for i in range(3):
            cx = x + 17 + i * 11
            draw.ellipse((cx - 3, y + s / 2 - 7, cx + 3, y + s / 2 - 1), fill=WHITE)
    elif kind == "calendar":
        draw.rounded_rectangle((x + 4, y + 8, x + s - 4, y + s - 2), radius=8, outline=WHITE, width=w)
        draw.line((x + 4, y + 22, x + s - 4, y + 22), fill=WHITE, width=w)
        draw.line((x + 17, y + 2, x + 17, y + 14), fill=WHITE, width=w)
        draw.line((x + s - 17, y + 2, x + s - 17, y + 14), fill=WHITE, width=w)
        for row in range(2):
            for col in range(3):
                cx, cy = x + 17 + col * 11, y + 32 + row * 10
                draw.rectangle((cx - 3, cy - 3, cx + 3, cy + 3), fill=WHITE)
    elif kind == "nick":
        draw.ellipse((x + 2, y + 2, x + s - 2, y + s - 2), outline=WHITE, width=w)
        font = _font(30, 700)
        draw.text((x + s / 2, y + s / 2 + 1), "@", font=font, fill=WHITE, anchor="mm")
    elif kind == "inviter":
        draw.ellipse((x + 17, y + 4, x + s - 17, y + 26), outline=WHITE, width=w)
        draw.arc((x + 6, y + 28, x + s - 6, y + s + 22), start=180, end=360, fill=WHITE, width=w)
        draw.line((x + 6, y + s - 3, x + s - 6, y + s - 3), fill=WHITE, width=w)


def _side_panel(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], items: list[tuple[str, str, str]]) -> None:
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(box, radius=28, fill=PANEL)
    step = (y1 - y0) / len(items)
    for i, (kind, label, value) in enumerate(items):
        cy = int(y0 + step * i + step / 2)
        ix = x0 + 26
        _icon(draw, kind, ix, cy - 28)
        tx = ix + 74
        max_w = x1 - tx - 20
        lbl, lf = _fit(draw, label, max_w, 22, 500)
        draw.text((tx, cy - 6), lbl, font=lf, fill=MUTED, anchor="ls")
        val, vf = _fit(draw, value, max_w, 32, 700)
        draw.text((tx, cy + 30), val, font=vf, fill=WHITE, anchor="ls")


def _avatar(img: Image.Image, data: bytes | None, cx: int, cy: int, r: int, initials: str) -> None:
    size = r * 2
    face = None
    if data:
        try:
            face = Image.open(io.BytesIO(data)).convert("RGB")
            side = min(face.size)
            left, top = (face.width - side) // 2, (face.height - side) // 2
            face = face.crop((left, top, left + side, top + side)).resize((size * 2, size * 2), Image.LANCZOS)
        except Exception:  # битая картинка — рисуем инициалы
            face = None
    if face is None:
        face = Image.new("RGB", (size * 2, size * 2), (58, 58, 70))
        d = ImageDraw.Draw(face)
        d.text((size, size), initials, font=_font(int(size * 0.8), 700), fill=WHITE, anchor="mm")
    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 2 - 1, size * 2 - 1), fill=255)
    face = face.resize((size, size), Image.LANCZOS)
    mask = mask.resize((size, size), Image.LANCZOS)
    img.paste(face, (cx - r, cy - r), mask)


def render_stats_card(card: StatsCard) -> bytes:
    img = Image.new("RGBA", (WIDTH, HEIGHT), BG + (255,))
    _sparkles(img)
    draw = ImageDraw.Draw(img)

    draw.text((WIDTH / 2, 62), "СТАТИСТИКА", font=_font(58, 800), fill=WHITE, anchor="mm")

    _side_panel(draw, (36, 140, 336, 520), [
        ("messages", "Сообщений", str(card.messages)),
        ("calendar", "Посл. активность", card.last_activity),
    ])
    _side_panel(draw, (944, 140, 1244, 520), [
        ("nick", "Никнейм", card.nickname),
        ("inviter", "Кто пригласил", card.invited_by),
    ])

    # Центральная панель: аватар в кольце, имя, роль.
    draw.rounded_rectangle((362, 300, 918, 520), radius=28, fill=PANEL)
    cx, cy, r = WIDTH // 2, 228, 96
    draw.ellipse((cx - r - 16, cy - r - 16, cx + r + 16, cy + r + 16), fill=BG)
    draw.arc((cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12), start=0, end=360, fill=(52, 52, 62), width=8)
    draw.arc((cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12), start=-90, end=200, fill=BLUE, width=8)
    initials = "".join(part[:1] for part in card.name.split()[:2]).upper() or "?"
    _avatar(img, card.avatar, cx, cy, r, initials)
    draw = ImageDraw.Draw(img)

    name, nf = _fit(draw, card.name, 500, 38, 700)
    draw.text((cx, 380), name, font=nf, fill=WHITE, anchor="mm")

    role, rf = _fit(draw, card.role, 360, 28, 700)
    tw = draw.textlength(role, font=rf)
    bw = max(200, int(tw) + 60)
    draw.rounded_rectangle((cx - bw // 2, 425, cx + bw // 2, 475), radius=16, outline=PURPLE, width=4, fill=(30, 26, 44))
    draw.text((cx, 451), role, font=rf, fill=WHITE, anchor="mm")
    draw.rounded_rectangle((cx - 170, 506, cx + 170, 514), radius=4, fill=BLUE)

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()

