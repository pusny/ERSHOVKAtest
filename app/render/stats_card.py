"""Картинка-карточка статистики (/статс) в стиле форума forum.ershovka.online:
тёмно-синий фон, панели с тонкой голубой рамкой и свечением, неоновые голубые акценты.
"""
from __future__ import annotations

import io
import logging
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_PATH = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Montserrat.ttf"

WIDTH, HEIGHT = 1280, 620

# Палитра форума
BG_LIGHT = (10, 15, 31)        # #0a0f1f
BG_DARK = (5, 8, 18)           # #050812
PANEL = (15, 20, 35)           # rgba(15,20,35,.95)
PANEL_BORDER = (25, 118, 210)  # #1976d2
TILE = (15, 25, 45)            # rgba(15,25,45,.85)
TILE_BORDER = (66, 165, 245)   # #42a5f5
ICON_BG = (18, 38, 70)
CYAN = (79, 195, 247)          # #4fc3f7 — заголовки
NEON = (0, 200, 255)           # #00c8ff
TEXT = (224, 230, 255)
MUTED = (128, 146, 186)
WHITE = (255, 255, 255)


@dataclass
class StatsCard:
    name: str
    role: str
    subtitle: str = ""                                               # например, @screen_name
    tiles: list[tuple[str, str, str]] = field(default_factory=list)  # (иконка, подпись, значение), до 6
    avatar: bytes | None = None


@lru_cache(maxsize=48)
def _font(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONT_PATH), size)
    try:
        font.set_variation_by_axes([weight])
    except (OSError, ValueError):
        pass
    return font


def _fit(draw: ImageDraw.ImageDraw, text: str, max_width: int, size: int, weight: int):
    for s in range(size, int(size * 0.6) - 1, -2):
        font = _font(s, weight)
        if draw.textlength(text, font=font) <= max_width:
            return text, font
    font = _font(int(size * 0.6), weight)
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…", font


def _mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _background() -> Image.Image:
    """Фон рисуется один раз и дальше копируется (это самая медленная часть)."""
    return _background_cached().copy()


@lru_cache(maxsize=1)
def _background_cached() -> Image.Image:
    """Радиальный градиент как на форуме + мягкие пятна света."""
    small = Image.new("RGB", (64, 32))
    px = small.load()
    for y in range(32):
        for x in range(64):
            d = min(1.0, ((x / 64) ** 2 + (y / 32) ** 2) ** 0.5 / 1.25)
            t = 0.0 if d < 0.2 else (d - 0.2) / 0.8
            px[x, y] = _mix(BG_LIGHT, BG_DARK, t)
    img = small.resize((WIDTH, HEIGHT), Image.BICUBIC).convert("RGBA")
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.ellipse((900, -220, 1500, 260), fill=PANEL_BORDER + (70,))
    g.ellipse((-260, 380, 320, 880), fill=NEON + (40,))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(120)))
    return img


def _glow(img: Image.Image, box, blur: int, draw) -> None:
    """Размытая подсветка только в области box (+запас), а не по всей картинке — в разы быстрее.

    draw(d, ox, oy) рисует фигуру на слое; ox, oy — сдвиг координат слоя относительно картинки.
    """
    pad = blur * 3 + 8
    x0, y0 = max(0, int(box[0]) - pad), max(0, int(box[1]) - pad)
    x1, y1 = min(img.width, int(box[2]) + pad), min(img.height, int(box[3]) + pad)
    if x1 <= x0 or y1 <= y0:
        return
    layer = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    draw(ImageDraw.Draw(layer), x0, y0)
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)), dest=(x0, y0))


def _shift(box, ox: int, oy: int):
    return (box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy)


def _glow_box(img: Image.Image, box, radius: int, color, strength: int = 60, blur: int = 10) -> None:
    _glow(img, box, blur, lambda d, ox, oy: d.rounded_rectangle(
        _shift(box, ox, oy), radius=radius, outline=color + (strength,), width=8))


def _panel(img: Image.Image, box, radius: int = 18, fill=PANEL, border=PANEL_BORDER, border_alpha: int = 110,
           glow: int = 45) -> None:
    _glow_box(img, box, radius, border, strength=glow)
    x0, y0, x1, y1 = (int(v) for v in box)
    layer = Image.new("RGBA", (x1 - x0 + 1, y1 - y0 + 1), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle((0, 0, x1 - x0, y1 - y0), radius=radius, fill=fill + (242,),
                                            outline=border + (border_alpha,), width=2)
    img.alpha_composite(layer, dest=(x0, y0))


def _glow_text(img: Image.Image, xy, text: str, font, fill, glow_color, anchor: str = "la", blur: int = 8) -> None:
    box = ImageDraw.Draw(img).textbbox(xy, text, font=font, anchor=anchor)
    _glow(img, box, blur, lambda d, ox, oy: d.text(
        (xy[0] - ox, xy[1] - oy), text, font=font, fill=glow_color + (200,), anchor=anchor))
    ImageDraw.Draw(img).text(xy, text, font=font, fill=fill, anchor=anchor)


def _icon(d: ImageDraw.ImageDraw, kind: str, x: int, y: int, s: int = 60) -> None:
    """Голубая иконка на тёмной плашке (квадрат s×s, левый верхний угол x, y)."""
    d.rounded_rectangle((x, y, x + s, y + s), radius=14, fill=ICON_BG, outline=TILE_BORDER, width=2)
    c = CYAN
    w = 3
    m = 15
    x0, y0, x1, y1 = x + m, y + m, x + s - m, y + s - m
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if kind == "messages":
        d.rounded_rectangle((x0, y0 + 1, x1, y1 - 6), radius=8, outline=c, width=w)
        d.polygon([(x0 + 6, y1 - 7), (x0 + 4, y1 + 1), (x0 + 14, y1 - 7)], fill=c)
        for i in range(3):
            px = x0 + 8 + i * 7
            d.ellipse((px - 2, cy - 5, px + 2, cy - 1), fill=c)
    elif kind == "rank":
        bw = (x1 - x0) / 3
        for i, h in enumerate((0.55, 1.0, 0.75)):
            bx = x0 + i * bw
            d.rectangle((bx + 1, y1 - (y1 - y0) * h, bx + bw - 1, y1), outline=c, width=w)
    elif kind == "calendar":
        d.rounded_rectangle((x0, y0 + 4, x1, y1), radius=5, outline=c, width=w)
        d.line((x0, y0 + 12, x1, y0 + 12), fill=c, width=w)
        d.line((x0 + 8, y0, x0 + 8, y0 + 7), fill=c, width=w)
        d.line((x1 - 8, y0, x1 - 8, y0 + 7), fill=c, width=w)
        for row in range(2):
            for col in range(3):
                px, py = x0 + 7 + col * 8, y0 + 18 + row * 7
                d.rectangle((px - 2, py - 2, px + 2, py + 2), fill=c)
    elif kind == "nick":
        d.ellipse((x0, y0, x1, y1), outline=c, width=w)
        d.text((cx, cy + 1), "@", font=_font(20, 700), fill=c, anchor="mm")
    elif kind == "warn":
        d.polygon([(cx, y0), (x1, y1), (x0, y1)], outline=c, width=w)
        d.line((cx, y0 + 9, cx, y1 - 9), fill=c, width=w)
        d.ellipse((cx - 2, y1 - 7, cx + 2, y1 - 3), fill=c)
    elif kind == "inviter":
        d.ellipse((cx - 9, y0, cx + 5, y0 + 14), outline=c, width=w)
        d.arc((x0 - 1, y0 + 17, x1 - 5, y1 + 14), start=180, end=360, fill=c, width=w)
        d.line((x1 - 1, y0 + 4, x1 - 1, y0 + 14), fill=c, width=w)
        d.line((x1 - 6, y0 + 9, x1 + 4, y0 + 9), fill=c, width=w)
    elif kind == "link":
        d.rounded_rectangle((x0, cy - 6, cx + 3, cy + 6), radius=6, outline=c, width=w)
        d.rounded_rectangle((cx - 3, cy - 6, x1, cy + 6), radius=6, outline=c, width=w)
    elif kind == "crown":
        d.polygon([(x0, y1 - 5), (x0, y0 + 5), (x0 + 8, y0 + 13), (cx, y0), (x1 - 8, y0 + 13), (x1, y0 + 5),
                   (x1, y1 - 5)], outline=c, width=w)
        d.line((x0, y1, x1, y1), fill=c, width=w)
    else:  # status — щит с галочкой
        d.polygon([(cx, y0), (x1, y0 + 6), (x1 - 3, y1 - 8), (cx, y1), (x0 + 3, y1 - 8), (x0, y0 + 6)],
                  outline=c, width=w)
        d.line((cx - 7, cy, cx - 1, cy + 6), fill=c, width=w)
        d.line((cx - 1, cy + 6, cx + 8, cy - 5), fill=c, width=w)


def _avatar(img: Image.Image, data: bytes | None, cx: int, cy: int, r: int, initials: str) -> None:
    size = r * 2
    face = None
    if data:
        try:
            face = Image.open(io.BytesIO(data)).convert("RGB")
            side = min(face.size)
            left, top = (face.width - side) // 2, (face.height - side) // 2
            face = face.crop((left, top, left + side, top + side))
        except Exception as exc:  # битая картинка — рисуем инициалы
            logging.getLogger(__name__).warning("Аватарка не открылась: %s (начало %r)", exc, data[:12])
            face = None
    if face is None:
        face = Image.new("RGB", (512, 512), ICON_BG)
        fd = ImageDraw.Draw(face)
        fd.ellipse((0, 0, 511, 511), fill=(20, 44, 82))
        fd.text((256, 262), initials, font=_font(200, 700), fill=CYAN, anchor="mm")
    hi = size * 3
    face = face.resize((hi, hi), Image.LANCZOS)
    mask = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, hi - 1, hi - 1), fill=255)
    face = face.resize((size, size), Image.LANCZOS)
    mask = mask.resize((size, size), Image.LANCZOS)
    img.paste(face, (cx - r, cy - r), mask)


def _ring(img: Image.Image, cx: int, cy: int, r: int) -> None:
    """Полное неоновое кольцо вокруг аватарки (градиент #1976d2 → #00c8ff) со свечением."""
    ring = (cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6)
    _glow(img, ring, 14, lambda d, ox, oy: d.ellipse(_shift(ring, ox, oy), outline=NEON + (150,), width=14))
    d = ImageDraw.Draw(img)
    steps = 90
    for i in range(steps):
        t = i / steps
        color = _mix(PANEL_BORDER, NEON, 0.5 - 0.5 * math.cos(t * 2 * math.pi))
        d.arc((cx - r, cy - r, cx + r, cy + r), start=-90 + 360 * t, end=-90 + 360 * (t + 1 / steps) + 1,
              fill=color, width=6)


def _role_badge(img: Image.Image, cx: int, cy: int, text: str) -> None:
    d = ImageDraw.Draw(img)
    role, font = _fit(d, text, 330, 26, 700)
    w = max(220, int(d.textlength(role, font=font)) + 64)
    h = 50
    box = (cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2)
    _glow(img, box, 12, lambda d2, ox, oy: d2.rounded_rectangle(
        _shift(box, ox, oy), radius=12, fill=TILE_BORDER + (120,)))
    grad = Image.new("RGB", (w, h))
    gd = ImageDraw.Draw(grad)
    for x in range(w):  # как кнопка на форуме: #1976d2 → #42a5f5
        gd.line((x, 0, x, h), fill=_mix(PANEL_BORDER, TILE_BORDER, x / max(1, w - 1)))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=12, fill=255)
    img.paste(grad, (box[0], box[1]), mask)
    ImageDraw.Draw(img).text((cx, cy + 1), role, font=font, fill=WHITE, anchor="mm")


def _tile(img: Image.Image, box, icon: str, label: str, value: str) -> None:
    _panel(img, box, radius=14, fill=TILE, border=TILE_BORDER, border_alpha=95, glow=35)
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    s = 60
    iy = int((y0 + y1) / 2 - s / 2)
    _icon(d, icon, x0 + 18, iy, s)
    tx = x0 + 18 + s + 18
    max_w = x1 - tx - 16
    lbl, lf = _fit(d, label, max_w, 20, 500)
    d.text((tx, iy + 22), lbl, font=lf, fill=MUTED, anchor="ls")
    val, vf = _fit(d, value, max_w, 28, 700)
    d.text((tx, iy + 56), val, font=vf, fill=TEXT, anchor="ls")


def render_stats_card(card: StatsCard) -> bytes:
    img = _background()

    # Шапка: логотип как на форуме и метка раздела
    _glow_text(img, (48, 62), "ЕРШОВКА ОНЛАЙН", _font(34, 800), WHITE, NEON, anchor="lm", blur=10)
    d = ImageDraw.Draw(img)
    tag = "СТАТИСТИКА УЧАСТНИКА"
    tf = _font(20, 700)
    tw = int(d.textlength(tag, font=tf))
    _panel(img, (WIDTH - 48 - tw - 44, 38, WIDTH - 48, 86), radius=10, fill=TILE, border=TILE_BORDER,
           border_alpha=120, glow=40)
    ImageDraw.Draw(img).text((WIDTH - 48 - 22 - tw / 2, 63), tag, font=tf, fill=CYAN, anchor="mm")
    # Светящаяся линия под шапкой — как граница хедера форума
    line = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(line)
    for x in range(40, WIDTH - 40):
        t = abs((x - WIDTH / 2) / (WIDTH / 2 - 40))
        ld.point((x, 108), fill=PANEL_BORDER + (int(220 * (1 - t * 0.85)),))
        ld.point((x, 109), fill=PANEL_BORDER + (int(120 * (1 - t * 0.85)),))
    img.alpha_composite(line)

    # Левая панель: профиль
    left = (40, 132, 460, 588)
    _panel(img, left)
    cx, cy, r = (left[0] + left[2]) // 2, 266, 98
    _ring(img, cx, cy, r + 12)
    initials = "".join(part[:1] for part in card.name.split()[:2]).upper() or "?"
    _avatar(img, card.avatar, cx, cy, r, initials)
    d = ImageDraw.Draw(img)
    name, nf = _fit(d, card.name, 380, 34, 700)
    d.text((cx, 420), name, font=nf, fill=WHITE, anchor="mm")
    if card.subtitle:
        sub, sf = _fit(d, card.subtitle, 360, 20, 500)
        d.text((cx, 456), sub, font=sf, fill=MUTED, anchor="mm")
    _role_badge(img, cx, 522, card.role)

    # Правая панель: заголовок и плитки 2×3
    right = (488, 132, 1240, 588)
    _panel(img, right)
    _glow_text(img, (right[0] + 30, right[1] + 44), "ОСНОВНАЯ ИНФОРМАЦИЯ", _font(24, 700), CYAN, CYAN,
               anchor="lm", blur=6)
    gx0, gy0 = right[0] + 24, right[1] + 82
    gx1, gy1 = right[2] - 24, right[3] - 24
    gap, cols, rows = 16, 2, 3
    tile_w = (gx1 - gx0 - gap * (cols - 1)) / cols
    tile_h = (gy1 - gy0 - gap * (rows - 1)) / rows
    for i, (icon, label, value) in enumerate(card.tiles[: cols * rows]):
        col, row = i % cols, i // cols
        x = int(gx0 + col * (tile_w + gap))
        y = int(gy0 + row * (tile_h + gap))
        _tile(img, (x, y, int(x + tile_w), int(y + tile_h)), icon, label, value)

    out = io.BytesIO()
    # JPEG: ВК надёжнее принимает его при загрузке, и файл в несколько раз меньше PNG.
    img.convert("RGB").save(out, format="JPEG", quality=94, subsampling=0, optimize=True)
    return out.getvalue()
