"""Сборка всех компонентов и главный цикл."""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
import socket
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Coroutine

from .config import Config
from .core.guard import Guard
from .core.main_keyboard import MAIN_KEYBOARD_VERSION
from .core.permissions import AccessService
from .core.registry import Command, Registry
from .core.router import Router
from .core.scheduler import Scheduler
from .core.services import AdminWatcher, ConfirmManager, Cooldowns, Pager, UserService
from .core.settings import SettingsService
from .db import Database
from .repo import Repo
from .vk import VK, VKAPI, VKAPIError, PEER_OFFSET
from .vk.adapter import detect_group_id
from .vk.longpoll import BotsLongPoll

log = logging.getLogger(__name__)

MAX_CONCURRENT_EVENTS = 32

VK_ERROR_TEXTS = {
    917: "Выдайте мне права администратора в беседе, иначе я не смогу выполнить это действие.",
    925: "Выдайте мне права администратора в беседе, иначе я не смогу выполнить это действие.",
    15: "ВКонтакте запретил это действие: недостаточно прав.",
    935: "Пользователя нет в беседе.",
    945: "Беседа недоступна для бота.",
    9: "ВКонтакте временно ограничил частоту действий. Попробуйте позже.",
    6: "Слишком много запросов к ВКонтакте. Попробуйте чуть позже.",
}


@dataclass
class EffectiveCommand:
    enabled: bool
    permission: str
    cooldown: int


class Bot:
    def __init__(self, config: Config):
        self.config = config
        self.db = Database(config.db_path)
        self.repo = Repo(self.db)
        self.api = VKAPI(config.vk_token, config.vk_api_version)
        self.vk = VK(self.api, config.vk_group_id)
        self.registry = Registry()
        self.settings = SettingsService(self)
        self.access = AccessService(self)
        self.users = UserService(self)
        self.cooldowns = Cooldowns()
        self.pager = Pager(self)
        self.confirm = ConfirmManager(self)
        self.admin = AdminWatcher(self)
        self.guard = Guard(self)
        self.router = Router(self)
        self.scheduler = Scheduler(self)
        self._global_registry: dict[str, Any] = {}
        # Обработчики callback-кнопок по типу payload["t"] (кроме встроенных pg/cf).
        self.callbacks: dict[str, Callable[[dict, dict], Awaitable[None]]] = {}
        self._tasks: set[asyncio.Task] = set()
        self._peer_locks: dict[int, asyncio.Lock] = {}
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_EVENTS)

        from .commands import register_all

        register_all(self)

    # ------------------------------------------------------------------ утилиты
    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("Ошибка фоновой задачи", exc_info=task.exception())

    async def needs_main_keyboard(self, peer_id: int) -> bool:
        return await self.repo.get_state(f"main_kb:{peer_id}") != MAIN_KEYBOARD_VERSION

    async def mark_main_keyboard(self, peer_id: int) -> None:
        await self.repo.set_state(f"main_kb:{peer_id}", MAIN_KEYBOARD_VERSION)

    @staticmethod
    def describe_vk_error(exc: VKAPIError) -> str:
        return VK_ERROR_TEXTS.get(exc.code, f"ВКонтакте вернул ошибку (код {exc.code}). Попробуйте позже.")

    async def effective_command(self, cmd: Command, peer_id: int | None) -> EffectiveCommand:
        row = self._global_registry.get(cmd.name)
        enabled = bool(row["enabled"]) if row is not None else True
        permission = row["permission_node"] if row is not None else cmd.permission
        cooldown = int(row["cooldown_seconds"]) if row is not None else cmd.cooldown
        if peer_id is not None:
            ov = await self.repo.get_override(peer_id, cmd.name)
            if ov is not None:
                if ov["enabled"] is not None:
                    enabled = bool(ov["enabled"])
                if ov["permission_node"]:
                    permission = ov["permission_node"]
                if ov["cooldown_seconds"] is not None:
                    cooldown = int(ov["cooldown_seconds"])
        return EffectiveCommand(enabled, permission, cooldown)

    # ------------------------------------------------------------------ жизненный цикл
    async def _resolve_group_id(self) -> None:
        if self.config.vk_group_id:
            return
        group_id = await detect_group_id(self.api)
        self.config = dataclasses.replace(self.config, vk_group_id=group_id)
        self.vk.group_id = group_id
        log.info("ID сообщества определён по токену", extra={"data": {"group_id": group_id}})

    async def start(self) -> None:
        await self.db.connect()
        await self.api.start()
        await self._resolve_group_id()
        if not self.config.bot_owner_ids:
            log.info("BOT_OWNER_IDS не задан: глобальных владельцев нет, владелец беседы — тот, кто добавил бота")
        entries = [
            {
                "command": c.name,
                "aliases": list(c.aliases),
                "permission": c.permission,
                "cooldown": c.cooldown,
                "scope": c.scope,
                "description": c.description,
            }
            for c in self.registry.commands.values()
        ]
        self._global_registry = await self.repo.sync_registry(entries)
        for owner_id in self.config.bot_owner_ids:
            await self.repo.upsert_user(owner_id, None, True)
        log.info("Бот запущен", extra={"data": {
            "commands": len(self.registry.commands), "group_id": self.config.vk_group_id,
            "host": socket.gethostname(), "pid": os.getpid(),
        }})

    async def stop(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.api.close()
        await self.db.close()

    async def _process(self, update: dict) -> None:
        obj = update.get("object") or {}
        peer_id = int((obj.get("message") or obj).get("peer_id") or 0)
        lock = self._peer_locks.setdefault(peer_id, asyncio.Lock())
        async with self._semaphore:
            async with lock:
                try:
                    await self.router.handle(update)
                except Exception:  # noqa: BLE001
                    log.exception("Ошибка обработки события", extra={"data": {"type": update.get("type"), "peer_id": peer_id}})

    async def run(self) -> None:
        try:
            await self.start()
            self.spawn(self.scheduler.run())
            longpoll = BotsLongPoll(self.api, self.config.vk_group_id)
            async for update in longpoll.listen():
                self.spawn(self._process(update))
        finally:
            # Закрываем всё при любом исходе, иначе поток aiosqlite не даст процессу завершиться.
            await self.stop()


__all__ = ["Bot", "PEER_OFFSET"]
