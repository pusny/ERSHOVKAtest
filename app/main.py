"""Точка входа: python -m app.main"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from .config import Config, ConfigError, load_dotenv
from .logging_setup import setup_logging
from .vk import VKAPIError


def run() -> None:
    load_dotenv(Path(os.getcwd()) / ".env")
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        sys.exit(2)

    config.data_dir.mkdir(parents=True, exist_ok=True)
    setup_logging(config)

    from .bot import Bot

    bot = Bot(config)

    async def _main() -> None:
        loop = asyncio.get_running_loop()
        main_task = asyncio.current_task()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, main_task.cancel)  # type: ignore[union-attr]
            except (NotImplementedError, RuntimeError):
                pass  # Windows
        try:
            await bot.run()
        except asyncio.CancelledError:
            logging.getLogger(__name__).info("Остановка бота")
        except VKAPIError as exc:
            hint = " Проверьте VK_TOKEN: нужен ключ доступа сообщества." if exc.code == 5 else ""
            logging.getLogger(__name__).error("Не удалось запустить бота: ошибка VK %s (%s).%s", exc.code, exc.method, hint)
            raise SystemExit(1) from None

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
