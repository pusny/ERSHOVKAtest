"""Настройки беседы: белый список ключей, типизация и валидация.

В базе ключи хранятся на английском (warn_threshold), пользователь видит и вводит
русские названия (порог_варнов). Английские ключи тоже принимаются.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from ..config import Config
from .errors import UserError

if TYPE_CHECKING:
    from ..bot import Bot

_TRUE = {"1", "true", "yes", "on", "да", "вкл", "включить", "+"}
_FALSE = {"0", "false", "no", "off", "нет", "выкл", "выключить", "-"}

# Значения санкции: внутреннее -> русское.
ENUM_RU = {"mute": "мут", "ban": "бан", "kick": "кик", "all": "@all", "active": "активные"}
_ENUM_FROM_RU = {v: k for k, v in ENUM_RU.items()}
_ENUM_FROM_RU.update({"все": "all", "активных": "active", "недавно активные": "active"})


@dataclass(frozen=True)
class SettingSpec:
    key: str
    ru: str
    kind: str  # int | bool | enum | text
    description: str
    default: Callable[[Config], Any]
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    max_length: int = 1000


SPECS: dict[str, SettingSpec] = {s.key: s for s in [
    SettingSpec("warn_threshold", "порог варнов", "int", "сколько предупреждений до наказания",
                lambda c: c.warn_threshold, 1, 100),
    SettingSpec("warn_action", "наказание за варны", "enum", "наказание при пороге: мут, бан или кик",
                lambda c: c.warn_action, choices=("mute", "ban", "kick")),
    SettingSpec("warn_mute_minutes", "мут за варны", "int", "длительность мута за варны, мин",
                lambda c: c.warn_mute_minutes, 1, 525600),
    SettingSpec("warn_reset_after_sanction", "сброс варнов", "bool", "сбрасывать варны после наказания",
                lambda c: c.warn_reset_after_sanction),
    SettingSpec("default_mute_minutes", "мут по умолчанию", "int", "мут без указания срока, мин",
                lambda c: c.default_mute_minutes, 1, 525600),
    SettingSpec("online_window_minutes", "окно онлайна", "int", "за сколько минут считать «онлайн»",
                lambda c: c.online_window_minutes, 1, 10080),
    SettingSpec("page_size", "строк на странице", "int", "строк на странице списков",
                lambda c: c.page_size, 3, 50),
    SettingSpec("top_limit", "размер топа", "int", "сколько мест в топе", lambda c: c.top_limit, 3, 50),
    SettingSpec("strict_access", "строгий доступ", "bool", "команды только участникам с ролью",
                lambda c: c.strict_access),
    SettingSpec("auto_member_role", "авто роль", "bool", "выдавать роль «участник» при первом сообщении",
                lambda c: c.auto_member_role),
    SettingSpec("vk_admin_has_admin_role", "админы вк", "bool", "админы беседы ВК получают права СА",
                lambda c: c.vk_admin_has_admin_role),
    SettingSpec("mailing_cooldown_seconds", "пауза рассылки", "int", "пауза между рассылками, сек",
                lambda c: c.mailing_cooldown_seconds, 0, 86400),
    SettingSpec("call_mention_limit", "порог зова", "int",
                "до скольких участников /зов упоминает каждого (больше — «большой зов»)",
                lambda c: 100, 2, 1000),
    SettingSpec("call_big_mode", "большой зов", "enum",
                "что делать, если участников больше порога: @all или звать недавно активных",
                lambda c: "all", choices=("all", "active")),
    SettingSpec("anti_links", "запрет ссылок", "bool",
                "удалять ссылки от участников без роли руководства", lambda c: False),
    SettingSpec("anti_spam", "антиспам", "bool",
                "мут за флуд и одинаковые сообщения подряд", lambda c: False),
    SettingSpec("spam_limit", "лимит сообщений", "int",
                "сколько сообщений за 10 секунд — уже спам", lambda c: 5, 2, 50),
    SettingSpec("spam_mute_minutes", "мут за спам", "int",
                "на сколько минут мутить за спам", lambda c: 10, 1, 1440),
    SettingSpec("anti_raid", "антирейд", "bool",
                "исключать новых участников при массовом входе", lambda c: False),
    SettingSpec("raid_limit", "лимит входов", "int",
                "сколько входов за минуту — уже рейд", lambda c: 5, 2, 100),
    SettingSpec("reply_unknown", "ответ на неизвестные", "bool", "отвечать на неизвестные команды",
                lambda c: True),
    SettingSpec("rules", "правила", "text", "правила беседы (/правила)", lambda c: "", max_length=3000),
    SettingSpec("welcome", "приветствие", "text", "приветствие новичков (пусто — выключено)",
                lambda c: "", max_length=1000),
]}

_RU_TO_KEY = {s.ru: s.key for s in SPECS.values()}


def resolve_key(name: str) -> str | None:
    """Русское или английское название настройки -> внутренний ключ."""
    low = name.strip().lower()
    if low in SPECS:
        return low
    return _RU_TO_KEY.get(" ".join(low.replace("_", " ").split()))


def parse_bool(raw: str) -> bool:
    low = raw.strip().lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise UserError("Ожидается вкл или выкл (да/нет).")


def parse_value(spec: SettingSpec, raw: str) -> Any:
    raw = raw.strip()
    if spec.kind == "int":
        try:
            value = int(raw)
        except ValueError as exc:
            raise UserError(f"«{spec.ru}» — целое число.") from exc
        if spec.minimum is not None and value < spec.minimum:
            raise UserError(f"«{spec.ru}»: минимум {spec.minimum}.")
        if spec.maximum is not None and value > spec.maximum:
            raise UserError(f"«{spec.ru}»: максимум {spec.maximum}.")
        return value
    if spec.kind == "bool":
        return parse_bool(raw)
    if spec.kind == "enum":
        low = raw.lower()
        low = _ENUM_FROM_RU.get(low, low)
        if low not in spec.choices:
            raise UserError(f"«{spec.ru}»: допустимо {', '.join(ENUM_RU.get(c, c) for c in spec.choices)}.")
        return low
    if len(raw) > spec.max_length:
        raise UserError(f"«{spec.ru}»: максимум {spec.max_length} символов.")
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
    if spec.kind == "enum":
        return ENUM_RU.get(str(value), str(value))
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
        resolved = resolve_key(key)
        if resolved is None:
            raise UserError(f"Неизвестная настройка «{key}». Список: /настройки")
        spec = SPECS[resolved]
        value = parse_value(spec, raw)
        await self.bot.repo.set_setting(peer_id, resolved, serialize(spec, value), by)
        self._cache[(peer_id, resolved)] = value
        return value

    async def reset(self, peer_id: int, key: str) -> Any:
        resolved = resolve_key(key)
        if resolved is None:
            raise UserError(f"Неизвестная настройка «{key}».")
        await self.bot.repo.delete_setting(peer_id, resolved)
        self._cache.pop((peer_id, resolved), None)
        return await self.get(peer_id, resolved)

    def invalidate(self, peer_id: int) -> None:
        for k in [k for k in self._cache if k[0] == peer_id]:
            self._cache.pop(k, None)
