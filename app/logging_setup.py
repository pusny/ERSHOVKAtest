"""Структурированное логирование в stdout и DATA_DIR/logs без секретов."""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Iterable

from .config import Config

_TOKEN_PARAM_RE = re.compile(r"(access_token=|key=)[^&\s\"']+")


class _Redactor:
    def __init__(self, secrets: Iterable[str]):
        self.secrets = [s for s in secrets if s and len(s) >= 6]

    def __call__(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "***")
        return _TOKEN_PARAM_RE.sub(r"\1***", text)


class JsonFormatter(logging.Formatter):
    def __init__(self, redact: _Redactor):
        super().__init__()
        self.redact = redact

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "data", None)
        if isinstance(extra, dict):
            data.update(extra)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return self.redact(json.dumps(data, ensure_ascii=False, default=str))


class TextFormatter(logging.Formatter):
    def __init__(self, redact: _Redactor):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.redact = redact

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        extra = getattr(record, "data", None)
        if isinstance(extra, dict) and extra:
            text += " " + json.dumps(extra, ensure_ascii=False, default=str)
        return self.redact(text)


def setup_logging(config: Config) -> None:
    redact = _Redactor([config.vk_token])
    formatter: logging.Formatter = JsonFormatter(redact) if config.log_format == "json" else TextFormatter(redact)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(config.log_level)

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    root.addHandler(stream)

    if config.log_to_file:
        try:
            config.logs_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                config.logs_dir / "bot.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
            )
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except OSError as exc:
            root.warning("Не удалось открыть файл логов: %s", exc)

    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("aiosqlite").setLevel(logging.WARNING)
