"""Модерация: кик, мут, размут, муты, варн, разварн, варны, бан (в т.ч. временный), разбан, банлист.

Любое наказание можно выдать по всей сетке: «/бан @имя 7д сетка ершовка причина».
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Awaitable, Callable

from ..core import sanctions
from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import format_duration, parse_duration, safe_text
from ..repo import now
from ..vk import VKAPIError
from .common import MAX_REASON, check_hierarchy, command, dt, log, mention
from .netutil import access_in, network_report, network_targets, split_network

if TYPE_CHECKING:
    from ..bot import Bot


def _reason_text(reason: str | None) -> str:
    return reason or "не указана"


def _reason(args: list[str]) -> str | None:
    text = " ".join(args).strip()
    return safe_text(text, MAX_REASON) if text else None


def _take_duration(args: list[str]) -> tuple[int | None, list[str]]:
    if args:
        seconds = parse_duration(args[0])
        if seconds is not None:
            return seconds, args[1:]
    return None, args


async def _run(
    ctx: Ctx, target: int, perm: str, title: str, network_name: str | None,
    action: Callable[[int], Awaitable[str]],
) -> None:
    """Выполнить наказание в текущей беседе или во всех беседах сетки.

    action(peer_id) делает дело в беседе и возвращает текст для неё (или бросает UserError).
    """
    bot = ctx.bot
    if network_name is None:
        await ctx.reply(await action(ctx.peer_id))
        return
    if target == ctx.user_id:
        raise UserError("Нельзя применить эту команду к самому себе.")
    if target in bot.config.bot_owner_ids and not (ctx.access and ctx.access.is_bot_owner):
        raise UserError("Нельзя применить эту команду к владельцу бота.")
    network, peers = await network_targets(ctx, network_name)
    done, skipped = 0, []
    for peer in peers:
        conv = await bot.repo.get_conversation(peer)
        label = (conv["title"] if conv and conv["title"] else str(peer))[:30]
        access = await access_in(bot, peer, ctx.user_id)
        if not access.can(perm):
            skipped.append(f"{label}: нет прав")
            continue
        if not access.is_bot_owner and await bot.access.level_of(peer, target) >= access.level:
            skipped.append(f"{label}: роль цели не ниже вашей")
            continue
        try:
            text = await action(peer)
        except UserError as exc:
            skipped.append(f"{label}: {exc}")
            continue
        except VKAPIError as exc:
            skipped.append(f"{label}: ошибка ВК {exc.code}")
            continue
        done += 1
        if peer != ctx.peer_id:
            try:
                await bot.vk.send(peer, f"🌐 По сетке «{network['name']}»:\n{text}",
                                  dedup_key=f"netmod:{ctx.peer_id}:{ctx.cmid}:{peer}")
            except VKAPIError:
                pass
    await ctx.reply(network_report(title, network["name"], done, len(peers), skipped))


# ------------------------------------------------------------------ кик
async def cmd_kick(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    args, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    reason = _reason(args)
    who = await mention(ctx, target)
    moderator = await mention(ctx, ctx.user_id)

    async def act(peer: int) -> str:
        if not await sanctions.kick(bot, peer, target, ctx.user_id, reason):
            raise UserError("нет в беседе")
        await bot.repo.log_action(peer, ctx.user_id, target, "kick", {"reason": reason}, "ok")
        return f"{who} исключён(а) из беседы.\nМодератор: {moderator}\nПричина: {_reason_text(reason)}"

    await _run(ctx, target, "moderation.kick", f"Кик {who}", network_name, act)


# ------------------------------------------------------------------ мут
async def cmd_mute(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    args, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    seconds, args = _take_duration(args)
    if seconds is None:
        seconds = (await ctx.setting("default_mute_minutes")) * 60
    reason = _reason(args)
    who = await mention(ctx, target)
    moderator = await mention(ctx, ctx.user_id)

    async def act(peer: int) -> str:
        expires_at, mute_id = await sanctions.mute(bot, peer, target, ctx.user_id, seconds, reason)
        await bot.repo.log_action(peer, ctx.user_id, target, "mute",
                                  {"seconds": seconds, "reason": reason, "mute_id": mute_id}, "ok")
        return (f"{who} в муте на {format_duration(seconds)} (до {dt(ctx, expires_at)}).\n"
                f"Модератор: {moderator}\nПричина: {_reason_text(reason)}")

    await _run(ctx, target, "moderation.mute", f"Мут {who}", network_name, act)


async def cmd_unmute(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    _, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    who = await mention(ctx, target)

    async def act(peer: int) -> str:
        if not await sanctions.unmute(bot, peer, target, ctx.user_id):
            raise UserError("нет активного мута")
        await bot.repo.log_action(peer, ctx.user_id, target, "unmute", None, "ok")
        return f"Мут с {who} снят."

    await _run(ctx, target, "moderation.unmute", f"Снятие мута с {who}", network_name, act)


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


# ------------------------------------------------------------------ варны
async def cmd_warn(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    args, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    reason = _reason(args)
    await bot.users.ensure([target])
    who = await mention(ctx, target)
    moderator = await mention(ctx, ctx.user_id)

    async def act(peer: int) -> str:
        await bot.repo.add_warning(peer, target, ctx.user_id, reason)
        active = len(await bot.repo.active_warnings(peer, target))
        threshold = await bot.settings.get(peer, "warn_threshold")
        await bot.repo.log_action(peer, ctx.user_id, target, "warn", {"reason": reason, "active": active}, "ok")
        text = (f"{who} получает предупреждение ({active}/{threshold}).\n"
                f"Модератор: {moderator}\nПричина: {_reason_text(reason)}")
        if active >= threshold:
            try:
                text += "\n\n" + await sanctions.apply_warn_sanction(bot, peer, target, ctx.user_id)
            except UserError as exc:
                text += f"\n\nСанкция не применена: {exc}"
        return text

    await _run(ctx, target, "moderation.warn", f"Предупреждение {who}", network_name, act)


async def cmd_unwarn(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    args, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    index_arg = None
    if args:
        if not args[0].isdigit():
            raise UserError("Укажите номер предупреждения (см. /варны) или ничего — снимется последнее.")
        index_arg = int(args[0])
    who = await mention(ctx, target)

    async def act(peer: int) -> str:
        warnings = await bot.repo.active_warnings(peer, target)
        if not warnings:
            raise UserError("нет активных предупреждений")
        if index_arg is not None:
            if not 1 <= index_arg <= len(warnings):
                raise UserError(f"нет предупреждения №{index_arg} (активных: {len(warnings)})")
            index, warning = index_arg, warnings[index_arg - 1]
        else:
            index, warning = len(warnings), warnings[-1]
        await bot.repo.deactivate_warning(warning["id"], ctx.user_id)
        await bot.repo.log_action(peer, ctx.user_id, target, "unwarn", {"warning_id": warning["id"]}, "ok")
        return f"Предупреждение №{index} с {who} снято. Осталось: {len(warnings) - 1}."

    await _run(ctx, target, "moderation.unwarn", f"Снятие предупреждения с {who}", network_name, act)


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
    who = (await bot.users.labels(peer_id, [user_id]))[user_id] if user_id else ""
    header = "Активные предупреждения" + (f" — {who}" if who else "") + f" ({total}):"
    return header, lines, total


async def cmd_warnlist(ctx: Ctx) -> None:
    target = ctx.take_target(required=False)
    await ctx.bot.pager.send(ctx, "warnlist", str(target) if target else "")


# ------------------------------------------------------------------ бан
async def cmd_ban(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    args, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    seconds, args = _take_duration(args)   # «/бан @имя 1д причина» — временный бан
    reason = _reason(args)
    await bot.users.ensure([target])
    who = await mention(ctx, target)
    moderator = await mention(ctx, ctx.user_id)

    async def act(peer: int) -> str:
        expires_at = now() + seconds if seconds else None
        created, kicked = await sanctions.ban(bot, peer, target, ctx.user_id, reason, expires_at)
        await bot.repo.log_action(peer, ctx.user_id, target, "ban",
                                  {"reason": reason, "kicked": kicked, "seconds": seconds}, "ok")
        term = f"на {format_duration(seconds)} (до {dt(ctx, expires_at)})" if seconds else "навсегда"
        if not created:
            return f"{who}: бан обновлён — {term}." + (" Исключён(а) из беседы повторно." if kicked else "")
        return (f"{who} забанен(а) {term}{' и исключён(а)' if kicked else ''}. "
                f"При возвращении будет исключён(а) автоматически.\n"
                f"Модератор: {moderator}\nПричина: {_reason_text(reason)}")

    await _run(ctx, target, "moderation.ban", f"Бан {who}", network_name, act)


async def cmd_unban(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target()
    _, network_name = split_network(ctx.args)
    if network_name is None:
        await check_hierarchy(ctx, target)
    who = await mention(ctx, target)

    async def act(peer: int) -> str:
        if not await bot.repo.deactivate_ban(peer, target, ctx.user_id):
            raise UserError("не в бане")
        await bot.repo.log_action(peer, ctx.user_id, target, "unban", None, "ok")
        return f"{who} разбанен(а). Теперь его/её можно снова пригласить в беседу."

    await _run(ctx, target, "moderation.unban", f"Разбан {who}", network_name, act)


async def render_banlist(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    rows, total = await bot.repo.list_bans(peer_id, offset, limit)
    names = await bot.users.mentions(peer_id, [r["user_id"] for r in rows] + [r["moderator_id"] for r in rows if r["moderator_id"]])
    lines = []
    for i, r in enumerate(rows, 1):
        until = f"до {dt(bot, r['expires_at'])}" if r["expires_at"] else "навсегда"
        line = f"{offset + i}. {names[r['user_id']]} — {until}"
        if r["moderator_id"]:
            line += f", выдал {names[r['moderator_id']]}"
        line += f", причина: {r['reason'] or 'не указана'}"
        lines.append(line)
    return f"Забаненные ({total}):", lines, total


async def cmd_banlist(ctx: Ctx) -> None:
    await ctx.bot.scheduler.expire_bans()
    await ctx.bot.pager.send(ctx, "banlist")


def register(bot: "Bot") -> None:
    mod = {"category": "mod"}
    net = " [сетка <название>]"
    command(bot, "kick", ("kick", "кик"), "moderation.kick", cmd_kick, "исключить",
            "<цель>" + net + " [причина]", needs_bot_admin=True, **mod)
    command(bot, "mute", ("mute", "мут"), "moderation.mute", cmd_mute, "замутить",
            "<цель> [10мин/1ч/1д/1нед]" + net + " [причина]", needs_bot_admin=True, **mod)
    command(bot, "unmute", ("unmute", "размут", "унмут"), "moderation.unmute", cmd_unmute, "снять мут",
            "<цель>" + net, **mod)
    command(bot, "mutlist", ("mutlist", "муты", "мутлист", "mutelist"), "moderation.mutlist", cmd_mutlist,
            "активные муты", cooldown=3, **mod)
    command(bot, "warn", ("warn", "варн", "пред"), "moderation.warn", cmd_warn, "предупреждение",
            "<цель>" + net + " [причина]", **mod)
    command(bot, "unwarn", ("unwarn", "разварн", "унварн"), "moderation.unwarn", cmd_unwarn,
            "снять предупреждение", "<цель> [номер]" + net, **mod)
    command(bot, "warnlist", ("warnlist", "варны", "варнлист"), "moderation.warnlist", cmd_warnlist,
            "список предупреждений", "[цель]", cooldown=3, **mod)
    command(bot, "ban", ("ban", "бан"), "moderation.ban", cmd_ban, "бан: кик + чёрный список (можно на срок)",
            "<цель> [1д/7д/30д]" + net + " [причина]", needs_bot_admin=True, **mod)
    command(bot, "unban", ("unban", "разбан", "унбан"), "moderation.unban", cmd_unban, "разбан",
            "<цель>" + net, **mod)
    command(bot, "banlist", ("banlist", "банлист", "бан-инфо"), "moderation.banlist", cmd_banlist,
            "список забаненных", cooldown=3, **mod)
    bot.pager.register("mutlist", "moderation.mutlist", render_mutlist)
    bot.pager.register("warnlist", "moderation.warnlist", render_warnlist)
    bot.pager.register("banlist", "moderation.banlist", render_banlist)
