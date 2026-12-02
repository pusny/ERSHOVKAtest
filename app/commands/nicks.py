"""Ники: /nick, /rnick, /nlist, /-niki, /nonick."""
from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import clean_label, nick_key, validate_nick
from .common import check_hierarchy, command, log, mention

if TYPE_CHECKING:
    from ..bot import Bot


async def cmd_nick(ctx: Ctx) -> None:
    bot = ctx.bot
    has_reply = bool(ctx.reply_message or ctx.message.get("fwd_messages"))
    target = ctx.take_target(required=False, allow_bare=len(ctx.args) >= 2) if (has_reply or ctx.args) else None
    target = target or ctx.user_id
    other = target != ctx.user_id

    if not ctx.args:
        current = await bot.repo.get_nick(ctx.peer_id, target)
        who = "Ваш ник" if not other else f"Ник {await mention(ctx, target)}"
        await ctx.reply(f"{who}: {current}" if current else f"{who} не установлен. Установить: /ник <ник>")
        return
    if len(ctx.args) > 1:
        raise UserError("Ник не должен содержать пробелов.")

    if other:
        ctx.require("nick.other")
        await check_hierarchy(ctx, target)
    nick = validate_nick(ctx.args[0], bot.config.min_nick_length, bot.config.max_nick_length)
    norm = nick_key(nick)
    owner = await bot.repo.nick_owner(ctx.peer_id, norm)
    if owner is not None and owner != target:
        raise UserError("Такой ник уже занят в этой беседе.")
    await bot.users.ensure([target])
    try:
        await bot.repo.set_nick(ctx.peer_id, target, nick, norm, ctx.user_id)
    except sqlite3.IntegrityError as exc:
        raise UserError("Такой ник уже занят в этой беседе.") from exc
    await log(ctx, target, {"nick": nick})
    if other:
        await ctx.reply(f"Ник {await mention(ctx, target)} установлен: {nick}")
    else:
        await ctx.reply(f"Ваш ник установлен: {nick}")


async def cmd_rnick(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target(required=False) or ctx.user_id
    if target != ctx.user_id:
        ctx.require("nick.reset.other")
        await check_hierarchy(ctx, target)
    if not await bot.repo.delete_nick(ctx.peer_id, target):
        raise UserError("Ник не установлен.")
    await log(ctx, target)
    await ctx.reply("Ник снят." if target == ctx.user_id else f"Ник {await mention(ctx, target)} снят.")


async def render_nlist(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    rows, total = await bot.repo.list_nicks(peer_id, offset, limit)
    ids = [r["user_id"] for r in rows]
    await bot.users.ensure(ids)
    users = await bot.repo.get_users(ids)
    lines = []
    for r in rows:
        user = users.get(r["user_id"])
        name = clean_label(user["display_name"]) if user and user["display_name"] else "Пользователь"
        # Имя — ссылка на профиль (без уведомления), затем ник: «Никита Романов - Менеджер».
        lines.append(f"[id{r['user_id']}|{name}] - {r['nick']}")
    return f"Ники беседы ({total}):", lines, total


async def cmd_nlist(ctx: Ctx) -> None:
    await ctx.bot.pager.send(ctx, "nlist")


async def cmd_reset_all(ctx: Ctx) -> None:
    await ctx.bot.confirm.request(ctx, "nick.reset_all", {}, "Удалить ВСЕ ники в этой беседе?")


async def confirm_reset_all(bot: "Bot", peer_id: int, user_id: int, payload: dict) -> str:
    count = await bot.repo.delete_all_nicks(peer_id)
    await bot.repo.log_action(peer_id, user_id, None, "-niki", None, f"deleted:{count}")
    return f"Все ники сброшены. Удалено: {count}."


async def render_nonick(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    members = await bot.repo.members_in_chat(peer_id)
    with_nicks = await bot.repo.users_with_nicks(peer_id)
    ids = [m for m in members if m not in with_nicks]
    page = ids[offset : offset + limit] if limit else []
    names = await bot.users.labels(peer_id, page) if page else {}
    lines = [f"{offset + i}. [id{uid}|{names[uid]}] — ID {uid}" for i, uid in enumerate(page, 1)]
    return f"Участники без ника ({len(ids)}):", lines, len(ids)


async def cmd_nonick(ctx: Ctx) -> None:
    conv = await ctx.bot.repo.get_conversation(ctx.peer_id)
    if conv and conv["bot_is_admin"]:
        await ctx.bot.admin.check(ctx.peer_id, notify=False)
    else:
        await ctx.reply("Без прав администратора список строится по участникам, которых видел бот.")
    await ctx.bot.pager.send(ctx, "nonick")


def register(bot: "Bot") -> None:
    command(bot, "nick", ("nick", "ник"), "nick.self", cmd_nick,
            "установить ник себе или цели", "[цель] <ник>", extra_perms=("nick.other",))
    command(bot, "rnick", ("rnick", "разник", "снятьник"), "nick.reset.self", cmd_rnick,
            "снять ник", "[цель]", extra_perms=("nick.reset.other",))
    command(bot, "nlist", ("nlist", "ники", "никлист"), "nick.list", cmd_nlist, "список ников", cooldown=3)
    command(bot, "-niki", ("-niki", "оффники", "сбросники"), "nick.reset.all", cmd_reset_all,
            "сбросить все ники", category="admin")
    command(bot, "nonick", ("nonick", "безника", "ноник"), "nick.nonick", cmd_nonick,
            "участники без ника", category="mod", cooldown=5)
    bot.pager.register("nlist", "nick.list", render_nlist, empty_text="Не найдено пользователей с никами.")
    bot.pager.register("nonick", "nick.nonick", render_nonick)
    bot.confirm.register("nick.reset_all", "nick.reset.all", confirm_reset_all)
