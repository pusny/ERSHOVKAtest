"""Разбор аргументов: токены, цели, длительности, ссылки, ники."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .errors import UserError

TOKEN_RE = re.compile(r"\[[^\]\n]*\]|\S+")
MENTION_RE = re.compile(r"^\[(id|club|public)(\d+)\|[^\]]*\]$", re.IGNORECASE)
ID_RE = re.compile(r"^@?id(\d+)$", re.IGNORECASE)
LINK_RE = re.compile(r"^(?:https?://)?(?:m\.)?vk\.(?:com|ru)/id(\d+)/?$", re.IGNORECASE)
BOT_SUFFIX_RE = re.compile(r"@(?:club|public)\d+$", re.IGNORECASE)
LEADING_BOT_MENTION_RE = re.compile(r"^\s*\[(?:club|public)(\d+)\|[^\]]*\][,:\s]*", re.IGNORECASE)

# Название проекта: русские и латинские буквы, цифры, пробел, _ - . (до 32 символов)
PROJECT_KEY_RE = re.compile(r"^[0-9A-Za-zА-Яа-яЁё _.-]{1,32}$")
ROLE_NAME_RE = re.compile(r"^[0-9a-zа-яё_]{2,32}$")
PERM_RE = re.compile(r"^(\*|[a-z0-9_]+(\.[a-z0-9_]+)*(\.\*)?)$")
NETWORK_NAME_RE = re.compile(r"^[\w-]{2,32}$", re.UNICODE)

_DURATION_RE = re.compile(
    r"^(\d{1,6})(min|мин|m|м|час|ч|h|дн|д|d|нед|н|w)?$", re.IGNORECASE
)
_UNIT_SECONDS = {
    "min": 60, "мин": 60, "m": 60, "м": 60,
    "час": 3600, "ч": 3600, "h": 3600,
    "дн": 86400, "д": 86400, "d": 86400,
    "нед": 604800, "н": 604800, "w": 604800,
}

_MASS_MENTIONS_RE = re.compile(r"@(all|online|everyone|here|все|онлайн|здесь)\b", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text or "")


def strip_bot_mention(text: str, group_id: int) -> str:
    m = LEADING_BOT_MENTION_RE.match(text or "")
    if m and int(m.group(1)) == group_id:
        return text[m.end():]
    return text


def parse_user_ref(token: str, allow_bare: bool = True) -> int | None:
    """[id1|Имя] / id1 / @id1 / vk.com/id1 / 1 (если allow_bare). Для сообществ — отрицательный ID."""
    m = MENTION_RE.match(token)
    if m:
        value = int(m.group(2))
        return value if m.group(1).lower() == "id" else -value
    m = ID_RE.match(token) or LINK_RE.match(token)
    if m:
        return int(m.group(1))
    if allow_bare and token.isdigit() and len(token) <= 12:
        return int(token)
    return None


# Короткое имя ВК, набранное вручную: «@camelot_om» или ссылка «vk.com/camelot_om».
SCREEN_NAME_RE = re.compile(
    r"^(?:@|(?:https?://)?(?:m\.)?vk\.(?:com|ru)/)([a-z0-9_.]{2,32})/?$", re.IGNORECASE
)
_NOT_PEOPLE = {"all", "online", "everyone", "here"}


def screen_name_of(token: str) -> str | None:
    """«@camelot_om» / «vk.com/camelot_om» -> «camelot_om» (ID-ссылки и @all не считаются)."""
    m = SCREEN_NAME_RE.match(token)
    if not m:
        return None
    name = m.group(1).lower()
    if name in _NOT_PEOPLE or ID_RE.match(name) or name.isdigit():
        return None
    return name


def is_mention_token(token: str) -> bool:
    return bool(MENTION_RE.match(token) or ID_RE.match(token))


def parse_duration(token: str) -> int | None:
    """Длительность в секундах: 10m, 1h, 1d, 1w, 10мин, 1ч, 1д. Число без единиц — минуты."""
    m = _DURATION_RE.match(token.strip().lower())
    if not m:
        return None
    value = int(m.group(1))
    unit = m.group(2) or "m"
    seconds = value * _UNIT_SECONDS[unit]
    return seconds if seconds > 0 else None


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    parts = []
    if days:
        parts.append(f"{days} д")
    if hours:
        parts.append(f"{hours} ч")
    if minutes or not parts:
        parts.append(f"{minutes} мин")
    return " ".join(parts)


def validate_url(url: str, max_length: int) -> str:
    url = url.strip()
    if len(url) > max_length:
        raise UserError(f"Ссылка слишком длинная (максимум {max_length} символов).")
    if any(ch.isspace() or unicodedata.category(ch).startswith("C") for ch in url):
        raise UserError("Ссылка содержит недопустимые символы.")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise UserError("Ссылка должна начинаться с http:// или https://")
    if not parsed.hostname or "." not in parsed.hostname and parsed.hostname != "localhost":
        raise UserError("В ссылке не указан корректный хост.")
    return url


def normalize_nick(nick: str) -> str:
    return unicodedata.normalize("NFC", nick.strip())


def nick_key(nick: str) -> str:
    return normalize_nick(nick).casefold()


def validate_nick(nick: str, min_len: int, max_len: int) -> str:
    nick = normalize_nick(nick)
    if not min_len <= len(nick) <= max_len:
        raise UserError(f"Ник должен быть длиной от {min_len} до {max_len} символов.")
    for ch in nick:
        if ch.isalnum() or ch in "_-.":
            continue
        raise UserError("Ник может содержать только буквы, цифры и символы _ - . (без пробелов, @, #, /, \\).")
    return nick


def safe_text(text: str, limit: int = 3500) -> str:
    """Экранирование пользовательского текста: убираем массовые упоминания и управляющие символы."""
    text = "".join(ch for ch in text if ch in "\n\t" or not unicodedata.category(ch).startswith("C"))
    text = _MASS_MENTIONS_RE.sub(lambda m: "@​" + m.group(1), text)
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def clean_label(text: str) -> str:
    """Имя для вставки в [id|...]: без скобок и вертикальной черты."""
    return re.sub(r"[\[\]|]", "", text or "").strip() or "?"


def fmt_dt(ts: int | None, tz: str) -> str:
    if not ts:
        return "—"
    try:
        zone = ZoneInfo(tz)
    except Exception:  # noqa: BLE001
        zone = None
    return datetime.fromtimestamp(int(ts), tz=zone).strftime("%d.%m.%Y %H:%M")
