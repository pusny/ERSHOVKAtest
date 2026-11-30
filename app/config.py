"""Конфигурация: только переменные окружения (и опциональный локальный .env для разработки)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def load_dotenv(path: Path) -> None:
    """Минимальный загрузчик .env для локальной разработки. Реальные env-переменные имеют приоритет."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _str(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _int(name: str, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    raw = _str(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} должен быть целым числом, получено: {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} должен быть >= {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} должен быть <= {maximum}")
    return value


_TRUE = {"1", "true", "yes", "on", "да", "вкл"}
_FALSE = {"0", "false", "no", "off", "нет", "выкл"}


def _bool(name: str, default: bool) -> bool:
    raw = _str(name)
    if raw is None:
        return default
    low = raw.lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise ConfigError(f"{name} должен быть true/false, получено: {raw!r}")


def _ids(name: str) -> frozenset[int]:
    raw = _str(name, "") or ""
    result = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip().lower().removeprefix("id")
        if not part:
            continue
        try:
            result.add(int(part))
        except ValueError as exc:
            raise ConfigError(f"{name}: некорректный ID {part!r}") from exc
    return frozenset(result)


@dataclass(frozen=True)
class Config:
    vk_token: str
    vk_group_id: int
    bot_owner_ids: frozenset[int]
    data_dir: Path
    db_filename: str
    vk_api_version: str
    tz: str
    log_level: str
    log_format: str
    log_to_file: bool
    online_window_minutes: int
    default_mute_minutes: int
    warn_threshold: int
    warn_action: str
    warn_mute_minutes: int
    warn_reset_after_sanction: bool
    page_size: int
    top_limit: int
    strict_access: bool
    auto_member_role: bool
    vk_admin_has_admin_role: bool
    mailing_cooldown_seconds: int
    confirm_ttl_seconds: int
    admin_recheck_seconds: int
    min_nick_length: int
    max_nick_length: int
    max_mute_days: int
    project_url_max_length: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / self.db_filename

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @classmethod
    def from_env(cls) -> "Config":
        if not _str("VK_TOKEN"):
            raise ConfigError("Не задана обязательная переменная окружения VK_TOKEN (ключ доступа сообщества)")

        # VK_GROUP_ID необязателен: если не задан (0), ID сообщества определяется по токену при запуске.
        group_raw = (_str("VK_GROUP_ID", "0") or "0").lower().removeprefix("club").removeprefix("public").lstrip("-")
        try:
            group_id = int(group_raw or "0")
        except ValueError as exc:
            raise ConfigError("VK_GROUP_ID должен быть числом") from exc

        warn_action = (_str("WARN_ACTION", "mute") or "mute").lower()
        if warn_action not in ("mute", "ban", "kick"):
            raise ConfigError("WARN_ACTION должен быть mute, ban или kick")

        # BOT_OWNER_IDS необязателен: владелец каждой беседы — тот, кто добавил бота.
        # Глобальные владельцы нужны только для команд /conversations.
        owners = _ids("BOT_OWNER_IDS")

        min_nick = _int("MIN_NICK_LENGTH", 2, 1, 64)
        max_nick = _int("MAX_NICK_LENGTH", 32, 1, 64)
        if min_nick > max_nick:
            raise ConfigError("MIN_NICK_LENGTH не может быть больше MAX_NICK_LENGTH")

        return cls(
            vk_token=_str("VK_TOKEN") or "",
            vk_group_id=group_id,
            bot_owner_ids=owners,
            data_dir=Path(_str("DATA_DIR", "/app/data") or "/app/data"),
            db_filename=_str("DB_FILENAME", "bot.sqlite3") or "bot.sqlite3",
            vk_api_version=_str("VK_API_VERSION", "5.199") or "5.199",
            tz=_str("TZ", "Europe/Moscow") or "Europe/Moscow",
            log_level=(_str("LOG_LEVEL", "INFO") or "INFO").upper(),
            log_format=(_str("LOG_FORMAT", "json") or "json").lower(),
            log_to_file=_bool("LOG_TO_FILE", True),
            online_window_minutes=_int("ONLINE_WINDOW_MINUTES", 15, 1, 10080),
            default_mute_minutes=_int("DEFAULT_MUTE_MINUTES", 60, 1),
            warn_threshold=_int("WARN_THRESHOLD", 3, 1, 100),
            warn_action=warn_action,
            warn_mute_minutes=_int("WARN_MUTE_MINUTES", 60, 1),
            warn_reset_after_sanction=_bool("WARN_RESET_AFTER_SANCTION", True),
            page_size=_int("PAGE_SIZE", 10, 1, 50),
            top_limit=_int("TOP_LIMIT", 10, 1, 50),
            strict_access=_bool("STRICT_ACCESS", True),
            auto_member_role=_bool("AUTO_MEMBER_ROLE", True),
            vk_admin_has_admin_role=_bool("VK_ADMIN_HAS_ADMIN_ROLE", True),
            mailing_cooldown_seconds=_int("MAILING_COOLDOWN_SECONDS", 300, 0),
            confirm_ttl_seconds=_int("CONFIRM_TTL_SECONDS", 60, 10, 3600),
            admin_recheck_seconds=_int("ADMIN_RECHECK_SECONDS", 60, 10),
            min_nick_length=min_nick,
            max_nick_length=max_nick,
            max_mute_days=_int("MAX_MUTE_DAYS", 365, 1, 3650),
            project_url_max_length=_int("PROJECT_URL_MAX_LENGTH", 2048, 16, 8192),
        )
