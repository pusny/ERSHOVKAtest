"""Команды глобального владельца бота: /conversations."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..vk import PEER_OFFSET, VKAPIError
from ..vk.adapter import NO_ACCESS_CODES
from .common import command, dt, log

if TYPE_CHECKING:
    from ..bot import Bot

PERM = "botowner.conversations"
STATUS_TITLES = {"active": "активна", "left": "бот вышел", "removed": "удалена"}


def _peer_arg(ctx: Ctx) -> int:
    if not ctx.args:
        if ctx.is_chat:
            return ctx.peer_id
        raise UserError("Укажите ID беседы (chat_id или peer_id).")
    raw = ctx.args[0].lstrip("#")
    if not raw.isdigit():
        raise UserError("ID беседы — число (chat_id или peer_id).")
    value = int(raw)
    return value if value > PEER_OFFSET else PEER_OFFSET + value


async def render_conversations(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    total = await bot.repo.count_conversations()
    rows = await bot.repo.list_conversations(offset, limit) if limit else []
    lines = []
    for r in rows:
        admin = "админ" if r["bot_is_admin"] else "без прав"
        lines.append(
            f"• {r['id']} (chat {r['vk_chat_id']}) — {r['title'] or 'без названия'} — "
            f"{STATUS_TITLES.get(r['status'], r['status'])}, {admin}"
        )
    return f"Беседы бота ({total}):", lines, total


async def cmd_list(ctx: Ctx) -> None:
    await ctx.bot.pager.send(ctx, "conversations")


async def _sync(bot: "Bot", rows) -> tuple[int, int, list[int]]:
    """Возвращает (обновлено названий, всего, ID недоступных)."""
    peer_ids = [r["id"] for r in rows]
    if not peer_ids:
        return 0, 0, []
    info = await bot.vk.get_conversations(peer_ids)
    updated = 0
    missing = []
    for r in rows:
        item = info.get(r["id"])
        if item is None:
            missing.append(r["id"])
            continue
        title = (item.get("chat_settings") or {}).get("title")
        if title and title != r["title"]:
            updated += 1
        await bot.repo.set_conversation_title(r["id"], title or r["title"])
    return updated, len(rows), missing


async def cmd_sync(ctx: Ctx) -> None:
    rows = await ctx.bot.repo.list_conversations(status="active")
    updated, total, missing = await _sync(ctx.bot, rows)
    await log(ctx, None, {"updated": updated, "total": total})
    text = f"Синхронизация названий: обновлено {updated} из {total}."
    if missing:
        text += f"\nVK не вернул данные по {len(missing)} беседам: {', '.join(map(str, missing[:20]))}"
    await ctx.reply(text)


async def cmd_sync_all(ctx: Ctx) -> None:
    bot = ctx.bot
    rows = await bot.repo.list_conversations()
    updated, total, missing = await _sync(bot, rows)
    admins = 0
    for r in rows:
        if r["id"] in missing:
            continue
        if r["status"] != "active":
            await bot.repo.set_conversation_status(r["id"], "active")
        if await bot.admin.check(r["id"], notify=False):
            admins += 1
    for peer_id in missing:
        await bot.repo.set_conversation_status(peer_id, "left")
    await log(ctx, None, {"updated": updated, "total": total, "missing": len(missing)})
    await ctx.reply(
        f"Полная синхронизация: бесед {total}, обновлено названий {updated}, "
        f"бот админ в {admins}, недоступно {len(missing)} (помечены как «бот вышел»)."
    )


async def cmd_test(ctx: Ctx) -> None:
    bot = ctx.bot
    peer_id = _peer_arg(ctx)
    conv = await bot.repo.get_conversation(peer_id)
    try:
        info = await bot.vk.get_conversations([peer_id])
    except VKAPIError as exc:
        if exc.code not in NO_ACCESS_CODES:
            raise
        info = {}
    item = info.get(peer_id)
    if item is None:
        if conv is not None:
            await bot.repo.delete_conversation(peer_id)
            await log(ctx, None, {"peer_id": peer_id}, result="cleaned")
            await ctx.reply(f"Бота нет в беседе {peer_id}. Запись удалена из базы.")
        else:
            await ctx.reply(f"Бота нет в беседе {peer_id}, записи в базе тоже нет.")
        return
    can_write = bool((item.get("can_write") or {}).get("allowed", False))
    title = (item.get("chat_settings") or {}).get("title")
    is_admin = await bot.admin.check(peer_id, notify=False) if conv is not None else None
    lines = [
        f"Беседа {peer_id}: {title or 'без названия'}",
        "Бот в беседе: да",
        f"Может писать: {'да' if can_write else 'нет'}",
        f"Права администратора: {'да' if is_admin else 'нет' if is_admin is False else 'неизвестно'}",
        f"Запись в базе: {'есть' if conv else 'нет'}",
    ]
    if conv:
        lines.append(f"Добавлена: {dt(ctx, conv['created_at'])}; владелец в боте: id{conv['bot_owner_user_id'] or '—'}")
    await ctx.reply("\n".join(lines))


async def cmd_exit(ctx: Ctx) -> None:
    peer_id = _peer_arg(ctx)
    conv = await ctx.bot.repo.get_conversation(peer_id)
    title = conv["title"] if conv and conv["title"] else str(peer_id)
    await ctx.bot.confirm.request(ctx, "conversations.exit", {"peer_id": peer_id}, f"Вывести бота из беседы «{title}»?")


async def confirm_exit(bot: "Bot", peer_id: int, user_id: int, payload: dict) -> str:
    target = int(payload["peer_id"])
    if target != peer_id:
        try:
            await bot.vk.send(target, "Бот покидает беседу по решению владельца бота. До свидания!")
        except VKAPIError:
            pass
    try:
        await bot.vk.leave(target)
    except VKAPIError as exc:
        await bot.repo.log_action(peer_id, user_id, None, "conversations.exit", {"peer_id": target}, f"vk_error:{exc.code}")
        return f"Не удалось выйти из беседы {target}: {bot.describe_vk_error(exc)}"
    await bot.repo.set_conversation_status(target, "left")
    await bot.repo.log_action(peer_id, user_id, None, "conversations.exit", {"peer_id": target}, "ok")
    return f"Бот вышел из беседы {target}."


def register(bot: "Bot") -> None:
    bo = {"category": "botowner", "scope": "any"}
    command(bot, "conversations", ("conversations", "беседы", "чаты"), PERM, cmd_list, "список бесед бота", **bo)
    command(bot, "conversations.sync", ("conversations sync", "беседы синхрон", "чаты синхрон"), PERM, cmd_sync,
            "обновить названия бесед", **bo)
    command(bot, "conversations.sync_all", ("conversations sync all", "беседы синхрон все", "чаты синхрон все"),
            PERM, cmd_sync_all, "полная пересинхронизация", **bo)
    command(bot, "conversations.test", ("conversations test", "беседы тест", "чаты тест"), PERM, cmd_test,
            "проверить беседу", "[ID]", **bo)
    command(bot, "conversations.exit", ("conversations exit", "беседы выход", "чаты выход"), PERM, cmd_exit,
            "вывести бота из беседы", "[ID]", **bo)
    bot.pager.register("conversations", PERM, render_conversations)
    bot.confirm.register("conversations.exit", PERM, confirm_exit)
