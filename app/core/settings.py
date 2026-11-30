"""Настройки беседы: белый список ключей, типизация и валидация."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from ..config import Config
from .errors import UserError

if TYPE_CHECKING:
    from ..bot import Bot

_TRUE = {"1", "true", "yes", "on", "да", "вкл", "+"}
_FALSE = {"0", "false", "no", "off", "нет", "выкл", "-"}


@dataclass(frozen=True)
class SettingSpec:
    key: str
    kind: str  # int | bool | enum | text
    description: str
    default: Callable[[Config], Any]
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    max_length: int = 1000


SPECS: dict[str, SettingSpec] = {s.key: s for s in [
    SettingSpec("warn_threshold", "int", "Сколько варнов до санкции", lambda c: c.warn_threshold, 1, 100),
    SettingSpec("warn_action", "enum", "Санкция при пороге варнов", lambda c: c.warn_action, choices=("mute", "ban", "kick")),
    SettingSpec("warn_mute_minutes", "int", "Длительность мута за варны, мин", lambda c: c.warn_mute_minutes, 1, 525600),
    SettingSpec("warn_reset_after_sanction", "bool", "Сбрасывать варны после санкции", lambda c: c.warn_reset_after_sanction),
    SettingSpec("default_mute_minutes", "int", "Мут по умолчанию, мин", lambda c: c.default_mute_minutes, 1, 525600),
    SettingSpec("online_window_minutes", "int", "Окно «онлайна», мин", lambda c: c.online_window_minutes, 1, 10080),
    SettingSpec("page_size", "int", "Строк на странице списков", lambda c: c.page_size, 3, 50),
    SettingSpec("top_limit", "int", "Размер топа", lambda c: c.top_limit, 3, 50),
    SettingSpec("strict_access", "bool", "Команды только с явной ролью", lambda c: c.strict_access),
    SettingSpec("auto_member_role", "bool", "Выдавать роль member при первом сообщении", lambda c: c.auto_member_role),
    SettingSpec("vk_admin_has_admin_role", "bool", "VK-админы получают роль admin", lambda c: c.vk_admin_has_admin_role),
    SettingSpec("mailing_cooldown_seconds", "int", "Кулдаун рассылки, сек", lambda c: c.mailing_cooldown_seconds, 0, 86400),
    SettingSpec("reply_unknown", "bool", "Отвечать на неизвестные команды", lambda c: True),
    SettingSpec("rules", "text", "Правила беседы (/rules)", lambda c: "", max_length=3000),
    SettingSpec("welcome", "text", "Приветствие новых участников (пусто — выкл.)", lambda c: "", max_length=1000),
]}


def parse_bool(raw: str) -> bool:
    low = raw.strip().lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise UserError("Ожидается on/off (да/нет).")


def parse_value(spec: SettingSpec, raw: str) -> Any:
    raw = raw.strip()
    if spec.kind == "int":
        try:
            value = int(raw)
        except ValueError as exc:
            raise UserError(f"«{spec.key}» — целое число.") from exc
        if spec.minimum is not None and value < spec.minimum:
            raise UserError(f"«{spec.key}»: минимум {spec.minimum}.")
        if spec.maximum is not None and value > spec.maximum:
            raise UserError(f"«{spec.key}»: максимум {spec.maximum}.")
        return value
    if spec.kind == "bool":
        return parse_bool(raw)
    if spec.kind == "enum":
        low = raw.lower()
        if low not in spec.choices:
            raise UserError(f"«{spec.key}»: допустимо {', '.join(spec.choices)}.")
        return low
    if len(raw) > spec.max_length:
        raise UserError(f"«{spec.key}»: максимум {spec.max_length} символов.")
    return raw


def serialize(spec: SettingSpec, value: Any) -> str:
    if spec.kind == "bool":
        return "1" if value else "0"
    return str(value)


def deserialize(spec: SettingSpec, raw: str) -> Any:
    try:
        if spec.kind == "int":
            return int(raw)
        if spec.kind == "bool":
            return raw == "1"
    except ValueError:
        return None
    return raw


def display(spec: SettingSpec, value: Any) -> str:
    if spec.kind == "bool":
        return "вкл" if value else "выкл"
    if spec.kind == "text":
        if not value:
            return "(не задано)"
        text = str(value).replace("\n", " ")
        return text if len(text) <= 60 else text[:57] + "…"
    return str(value)


class SettingsService:
    def __init__(self, bot: "Bot"):
        self.bot = bot
        self._cache: dict[tuple[int, str], Any] = {}

    async def get(self, peer_id: int, key: str) -> Any:
        spec = SPECS[key]
        cache_key = (peer_id, key)
        if cache_key in self._cache:
            return self._cache[cache_key]
        raw = await self.bot.repo.get_setting(peer_id, key)
        value = deserialize(spec, raw) if raw is not None else None
        if value is None:
            value = spec.default(self.bot.config)
        self._cache[cache_key] = value
        return value

    async def set(self, peer_id: int, key: str, raw: str, by: int) -> Any:
        spec = SPECS.get(key)
        if spec is None:
            raise UserError(f"Неизвестная настройка «{key}». Список: /settings")
        value = parse_value(spec, raw)
        await self.bot.repo.set_setting(peer_id, key, serialize(spec, value), by)
        self._cache[(peer_id, key)] = value
        return value

    async def reset(self, peer_id: int, key: str) -> Any:
        if key not in SPECS:
            raise UserError(f"Неизвестная настройка «{key}».")
        await self.bot.repo.delete_setting(peer_id, key)
        self._cache.pop((peer_id, key), None)
        return await self.get(peer_id, key)

    def invalidate(self, peer_id: int) -> None:
        for k in [k for k in self._cache if k[0] == peer_id]:
            self._cache.pop(k, None)
