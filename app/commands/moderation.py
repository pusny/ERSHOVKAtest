"""Модерация: kick, mute, unmute, mutlist, warn, unwarn, warnlist, ban, unban, banlist."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core import sanctions
from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import format_duration, parse_duration
from .common import check_hierarchy, command, dt, log, mention, reason_of

if TYPE_CHECKING:
    from ..bot import Bot


def _reason_text(reason: str | None) -> str:
    return reason or "не указана"


# ------------------------------------------------------------------ kick
async def cmd_kick(ctx: Ctx) -> None:
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    reason = reason_of(ctx)
    who = await mention(ctx, target)
    if not await sanctions.kick(ctx.bot, ctx.peer_id, target, ctx.user_id, reason):
        raise UserError(f"{who} нет в беседе.")
    await log(ctx, target, {"reason": reason})
    await ctx.reply(f"{who} исключён(а) из беседы.\nМодератор: {await mention(ctx, ctx.user_id)}\nПричина: {_reason_text(reason)}")


# ------------------------------------------------------------------ mute
async def cmd_mute(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    seconds = None
    if ctx.args:
        seconds = parse_duration(ctx.args[0])
        if seconds is not None:
            ctx.args = ctx.args[1:]
    if seconds is None:
        seconds = (await ctx.setting("default_mute_minutes")) * 60
    reason = reason_of(ctx)
    expires_at, mute_id = await sanctions.mute(bot, ctx.peer_id, target, ctx.user_id, seconds, reason)
    await log(ctx, target, {"seconds": seconds, "reason": reason, "mute_id": mute_id})
    await ctx.reply(
        f"{await mention(ctx, target)} в муте на {format_duration(seconds)} (до {dt(ctx, expires_at)}).\n"
        f"Модератор: {await mention(ctx, ctx.user_id)}\nПричина: {_reason_text(reason)}"
    )


async def cmd_unmute(ctx: Ctx) -> None:
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    if not await sanctions.unmute(ctx.bot, ctx.peer_id, target, ctx.user_id):
        raise UserError("У пользователя нет активного мута.")
    await log(ctx, target)
    await ctx.reply(f"Мут с {await mention(ctx, target)} снят.")


async def render_mutlist(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    rows, total = await bot.repo.list_mutes(peer_id, offset, limit)
    names = await bot.users.mentions(peer_id, [r["user_id"] for r in rows] + [r["moderator_id"] for r in rows if r["moderator_id"]])
    lines = []
    for i, r in enumerate(rows, 1):
        line = f"{offset + i}. {names[r['user_id']]} — до {dt(bot, r['expires_at'])}"
        if r["moderator_id"]:
            line += f", выдал {names[r['moderator_id']]}"
        if r["reason"]:
            line += f", причина: {r['reason']}"
        lines.append(line)
    return f"Активные муты ({total}):", lines, total


async def cmd_mutlist(ctx: Ctx) -> None:
    await ctx.bot.scheduler.expire_mutes()
    await ctx.bot.pager.send(ctx, "mutlist")


# ------------------------------------------------------------------ warn
async def cmd_warn(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    reason = reason_of(ctx)
    await bot.users.ensure([target])
    await bot.repo.add_warning(ctx.peer_id, target, ctx.user_id, reason)
    active = len(await bot.repo.active_warnings(ctx.peer_id, target))
    threshold = await ctx.setting("warn_threshold")
    await log(ctx, target, {"reason": reason, "active": active})
    text = (
        f"{await mention(ctx, target)} получает предупреждение ({active}/{threshold}).\n"
        f"Модератор: {await mention(ctx, ctx.user_id)}\nПричина: {_reason_text(reason)}"
    )
    if active >= threshold:
        try:
            text += "\n\n" + await sanctions.apply_warn_sanction(bot, ctx.peer_id, target, ctx.user_id)
        except UserError as exc:
            text += f"\n\nСанкция не применена: {exc}"
    await ctx.reply(text)


async def cmd_unwarn(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    warnings = await bot.repo.active_warnings(ctx.peer_id, target)
    if not warnings:
        raise UserError("У пользователя нет активных предупреждений.")
    if ctx.args:
        if not ctx.args[0].isdigit():
            raise UserError("Укажите номер предупреждения (см. /варны) или ничего — снимется последнее.")
        index = int(ctx.args[0])
        if not 1 <= index <= len(warnings):
            raise UserError(f"Нет предупреждения №{index}. Активных: {len(warnings)}.")
        warning = warnings[index - 1]
    else:
        index = len(warnings)
        warning = warnings[-1]
    await bot.repo.deactivate_warning(warning["id"], ctx.user_id)
    await log(ctx, target, {"warning_id": warning["id"], "index": index})
    await ctx.reply(f"Предупреждение №{index} с {await mention(ctx, target)} снято. Осталось: {len(warnings) - 1}.")


async def render_warnlist(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    user_id = int(arg) if arg else None
    rows, total = await bot.repo.list_warnings(peer_id, user_id, offset, limit)
    names = await bot.users.mentions(peer_id, [r["user_id"] for r in rows] + [r["moderator_id"] for r in rows if r["moderator_id"]])
    lines = []
    for i, r in enumerate(rows, 1):
        line = f"{offset + i}. {names[r['user_id']]} — {dt(bot, r['created_at'])}"
        if r["moderator_id"]:
            line += f", выдал {names[r['moderator_id']]}"
        line += f", причина: {r['reason'] or 'не указана'}"
        lines.append(line)
    header = "Активные предупреждения" + (f" пользователя id{user_id}" if user_id else "") + f" ({total}):"
    return header, lines, total


async def cmd_warnlist(ctx: Ctx) -> None:
    target = ctx.take_target(required=False)
    await ctx.bot.pager.send(ctx, "warnlist", str(target) if target else "")


# ------------------------------------------------------------------ ban
async def cmd_ban(ctx: Ctx) -> None:
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    reason = reason_of(ctx)
    await ctx.bot.users.ensure([target])
    created, kicked = await sanctions.ban(ctx.bot, ctx.peer_id, target, ctx.user_id, reason)
    await log(ctx, target, {"reason": reason, "kicked": kicked})
    who = await mention(ctx, target)
    if not created:
        await ctx.reply(f"{who} уже в бане." + (" Исключён из беседы повторно." if kicked else ""))
        return
    await ctx.reply(
        f"{who} забанен(а) в беседе{' и исключён(а)' if kicked else ''}. При возвращении будет исключён(а) автоматически.\n"
        f"Модератор: {await mention(ctx, ctx.user_id)}\nПричина: {_reason_text(reason)}"
    )


async def cmd_unban(ctx: Ctx) -> None:
    target = ctx.take_target()
    await check_hierarchy(ctx, target)
    if not await ctx.bot.repo.deactivate_ban(ctx.peer_id, target, ctx.user_id):
        raise UserError("Пользователь не в бане.")
    await log(ctx, target)
    await ctx.reply(f"{await mention(ctx, target)} разбанен(а). Теперь его/её можно снова пригласить в беседу.")


async def render_banlist(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    rows, total = await bot.repo.list_bans(peer_id, offset, limit)
    names = await bot.users.mentions(peer_id, [r["user_id"] for r in rows] + [r["moderator_id"] for r in rows if r["moderator_id"]])
    lines = []
    for i, r in enumerate(rows, 1):
        line = f"{offset + i}. {names[r['user_id']]} (ID {r['user_id']}) — {dt(bot, r['created_at'])}"
        if r["moderator_id"]:
            line += f", выдал {names[r['moderator_id']]}"
        line += f", причина: {r['reason'] or 'не указана'}"
        lines.append(line)
    return f"Забаненные ({total}):", lines, total


async def cmd_banlist(ctx: Ctx) -> None:
    await ctx.bot.pager.send(ctx, "banlist")


def register(bot: "Bot") -> None:
    mod = {"category": "mod"}
    command(bot, "kick", ("kick", "кик"), "moderation.kick", cmd_kick, "исключить", "<цель> [причина]",
            needs_bot_admin=True, **mod)
    command(bot, "mute", ("mute", "мут"), "moderation.mute", cmd_mute, "замутить", "<цель> [10мин/1ч/1д/1нед] [причина]",
            needs_bot_admin=True, **mod)
    command(bot, "unmute", ("unmute", "размут", "унмут"), "moderation.unmute", cmd_unmute, "снять мут", "<цель>", **mod)
    command(bot, "mutlist", ("mutlist", "муты", "мутлист", "mutelist"), "moderation.mutlist", cmd_mutlist,
            "активные муты", cooldown=3, **mod)
    command(bot, "warn", ("warn", "варн", "пред"), "moderation.warn", cmd_warn, "предупреждение", "<цель> [причина]", **mod)
    command(bot, "unwarn", ("unwarn", "разварн", "унварн"), "moderation.unwarn", cmd_unwarn,
            "снять предупреждение", "<цель> [номер]", **mod)
    command(bot, "warnlist", ("warnlist", "варны", "варнлист"), "moderation.warnlist", cmd_warnlist,
            "список предупреждений", "[цель]", cooldown=3, **mod)
    command(bot, "ban", ("ban", "бан"), "moderation.ban", cmd_ban, "бан (кик + чёрный список)", "<цель> [причина]",
            needs_bot_admin=True, **mod)
    command(bot, "unban", ("unban", "разбан", "унбан"), "moderation.unban", cmd_unban, "разбан", "<цель>", **mod)
    command(bot, "banlist", ("banlist", "банлист", "бан-инфо"), "moderation.banlist", cmd_banlist,
            "список забаненных", cooldown=3, **mod)
    bot.pager.register("mutlist", "moderation.mutlist", render_mutlist)
    bot.pager.register("warnlist", "moderation.warnlist", render_warnlist)
    bot.pager.register("banlist", "moderation.banlist", render_banlist)
