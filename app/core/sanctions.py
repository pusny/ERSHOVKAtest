"""Применение санкций: кик, мут, бан — общие для команд, варнов и автоматики."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..repo import now
from ..vk import VKAPIError
from .errors import UserError
from .parsing import format_duration

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger(__name__)

# Коды VK: 935 — пользователя нет в беседе; 15/945 — нет доступа/нельзя исключить.
NOT_IN_CHAT_CODES = {935}


async def kick(bot: "Bot", peer_id: int, user_id: int, actor_id: int | None, reason: str | None, record: bool = True) -> bool:
    """Исключить пользователя. Возвращает False, если его уже не было в беседе."""
    await bot.admin.ensure(peer_id)
    try:
        await bot.vk.kick(peer_id, user_id)
    except VKAPIError as exc:
        if exc.code in NOT_IN_CHAT_CODES:
            await bot.repo.set_member_in_chat(peer_id, user_id, False)
            return False
        if exc.code in (15, 945, 925):
            raise UserError("ВКонтакте не позволяет исключить этого пользователя (возможно, это администратор беседы).") from exc
        raise
    await bot.repo.set_member_in_chat(peer_id, user_id, False)
    if record:
        await bot.repo.add_kick(peer_id, user_id, actor_id, reason)
    return True


async def mute(bot: "Bot", peer_id: int, user_id: int, actor_id: int, seconds: int, reason: str | None) -> tuple[int, int]:
    """Замутить. Возвращает (expires_at, mute_id). Повторный мут продлевает/обновляет существующий."""
    await bot.admin.ensure(peer_id)
    max_seconds = bot.config.max_mute_days * 86400
    if seconds > max_seconds:
        raise UserError(f"Максимальная длительность мута — {bot.config.max_mute_days} дн.")
    expires_at = now() + seconds
    mute_id, _ = await bot.repo.upsert_mute(peer_id, user_id, actor_id, reason, expires_at)
    applied = False
    try:
        await bot.vk.restrict(peer_id, user_id, read_only=True, seconds=seconds)
        applied = True
    except VKAPIError as exc:
        # Если метод недоступен — мут всё равно работает: бот удаляет сообщения замученного.
        log.info("Ограничение VK не применено, используется удаление сообщений: %s", exc)
    await bot.repo.set_mute_vk_applied(mute_id, applied)
    return expires_at, mute_id


async def lift_vk_restriction(bot: "Bot", peer_id: int, user_id: int) -> None:
    try:
        await bot.vk.restrict(peer_id, user_id, read_only=False)
    except VKAPIError as exc:
        log.info("Снятие ограничения VK не удалось: %s", exc)


async def unmute(bot: "Bot", peer_id: int, user_id: int, actor_id: int | None) -> bool:
    rows = await bot.repo.deactivate_mutes(peer_id, user_id, actor_id)
    if any(r["vk_applied"] for r in rows):
        await lift_vk_restriction(bot, peer_id, user_id)
    return bool(rows)


async def ban(
    bot: "Bot", peer_id: int, user_id: int, actor_id: int, reason: str | None, expires_at: int | None = None,
) -> tuple[bool, bool]:
    """Бан: запись в чёрный список + кик. expires_at — до какого времени (None — навсегда).

    Возвращает (новый_бан, кикнут). Повторный бан обновляет срок и причину.
    """
    await bot.admin.ensure(peer_id)
    _, created = await bot.repo.add_ban(peer_id, user_id, actor_id, reason, expires_at)
    kicked = False
    try:
        kicked = await kick(bot, peer_id, user_id, actor_id, reason or "бан", record=False)
    except UserError:
        raise
    return created, kicked


async def apply_warn_sanction(bot: "Bot", peer_id: int, user_id: int, actor_id: int) -> str:
    """Санкция по достижении порога варнов. Возвращает текст для чата."""
    action = await bot.settings.get(peer_id, "warn_action")
    reason = "достигнут лимит предупреждений"
    if action == "ban":
        await ban(bot, peer_id, user_id, actor_id, reason)
        text = "Пользователь забанен (лимит предупреждений)."
    elif action == "kick":
        await kick(bot, peer_id, user_id, actor_id, reason)
        text = "Пользователь исключён (лимит предупреждений)."
    else:
        minutes = await bot.settings.get(peer_id, "warn_mute_minutes")
        await mute(bot, peer_id, user_id, actor_id, minutes * 60, reason)
        text = f"Пользователь замучен на {format_duration(minutes * 60)} (лимит предупреждений)."
    if await bot.settings.get(peer_id, "warn_reset_after_sanction"):
        await bot.repo.deactivate_all_warnings(peer_id, user_id, actor_id)
        text += " Предупреждения сброшены."
    await bot.repo.log_action(peer_id, actor_id, user_id, "warn.sanction", {"action": action}, "ok")
    return text
