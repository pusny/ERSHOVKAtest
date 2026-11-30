"""Общие хелперы команд."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import fmt_dt, safe_text
from ..core.registry import Command, Handler

if TYPE_CHECKING:
    from ..bot import Bot

MAX_REASON = 300


def command(
    bot: "Bot", name: str, aliases: tuple[str, ...], permission: str, handler: Handler, description: str,
    usage: str = "", **kwargs,
) -> None:
    bot.registry.add(Command(name, aliases, permission, handler, description, usage, **kwargs))


def reason_of(ctx: Ctx) -> str | None:
    text = ctx.rest().strip()
    if not text:
        return None
    return safe_text(text, MAX_REASON)


def dt(ctx_or_bot, ts: int | None) -> str:
    bot = ctx_or_bot.bot if isinstance(ctx_or_bot, Ctx) else ctx_or_bot
    return fmt_dt(ts, bot.config.tz)


async def check_hierarchy(ctx: Ctx, target_id: int, allow_self: bool = False) -> None:
    """Нельзя модерировать пользователя с ролью выше или равной своей (кроме глобального владельца)."""
    bot = ctx.bot
    if target_id == ctx.user_id and not allow_self:
        raise UserError("Нельзя применить эту команду к самому себе.")
    if target_id <= 0:
        raise UserError("Команду нельзя применить к сообществу или боту.")
    assert ctx.access is not None
    if ctx.access.is_bot_owner:
        return
    if target_id in bot.config.bot_owner_ids:
        raise UserError("Нельзя применить эту команду к владельцу бота.")
    if target_id == ctx.user_id:
        return
    target_level = await bot.access.level_of(ctx.peer_id, target_id)
    if target_level >= ctx.access.level:
        raise UserError("Нельзя модерировать пользователя с ролью выше или равной вашей.")


async def mention(ctx: Ctx, user_id: int | None) -> str:
    return await ctx.bot.users.mention(ctx.conv_id, user_id)


async def log(ctx: Ctx, target_id: int | None, args=None, result: str = "ok", command: str | None = None) -> None:
    name = command or (ctx.command.name if ctx.command else "unknown")
    await ctx.bot.repo.log_action(ctx.conv_id, ctx.user_id, target_id, name, args, result)
