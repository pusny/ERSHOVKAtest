"""Фоновые задачи: снятие истёкших мутов, очистка подтверждений, перепроверка прав бота."""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from ..vk import VKAPIError
from . import sanctions

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger(__name__)

TICK_SECONDS = 60


class Scheduler:
    def __init__(self, bot: "Bot"):
        self.bot = bot
        self._ticks = 0

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Ошибка планировщика")
            await asyncio.sleep(TICK_SECONDS)

    async def tick(self) -> None:
        self._ticks += 1
        await self.expire_mutes()
        await self.expire_bans()
        await self.bot.repo.cleanup_confirmations()
        if self._ticks % 60 == 1:
            await self.bot.repo.cleanup_processed()
        await self.recheck_admins()

    async def expire_bans(self) -> None:
        """Снимает временные баны, у которых истёк срок."""
        bot = self.bot
        for row in await bot.repo.expired_bans():
            if not await bot.repo.expire_ban(row["id"]):
                continue
            peer_id, user_id = row["conversation_id"], row["user_id"]
            await bot.repo.log_action(peer_id, None, user_id, "ban.expired", {"ban_id": row["id"]}, "ok")
            try:
                who = await bot.users.mention(peer_id, user_id)
                await bot.vk.send(peer_id, f"Срок бана {who} истёк — его/её снова можно пригласить в беседу.",
                                  dedup_key=f"ban_exp:{row['id']}")
            except VKAPIError as exc:
                log.debug("Уведомление о снятии бана не отправлено: %s", exc)

    async def expire_mutes(self) -> None:
        bot = self.bot
        for row in await bot.repo.expired_mutes():
            if not await bot.repo.expire_mute(row["id"]):
                continue
            peer_id, user_id = row["conversation_id"], row["user_id"]
            if row["vk_applied"]:
                await sanctions.lift_vk_restriction(bot, peer_id, user_id)
            await bot.repo.log_action(peer_id, None, user_id, "mute.expired", {"mute_id": row["id"]}, "ok")
            try:
                mention = await bot.users.mention(peer_id, user_id)
                await bot.vk.send(peer_id, f"Срок мута {mention} истёк, ограничения сняты.")
            except VKAPIError as exc:
                log.debug("Уведомление о снятии мута не отправлено: %s", exc)

    async def recheck_admins(self) -> None:
        """Беседы без прав проверяются каждый тик, с правами — раз в 10 тиков."""
        bot = self.bot
        for conv in await bot.repo.list_conversations(status="active"):
            if conv["bot_is_admin"] and self._ticks % 10 != 1:
                continue
            bot.admin.maybe_check(conv["id"])
            await asyncio.sleep(0.2)
