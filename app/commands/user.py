"""Пользовательские команды: help, stats, top, online, search, q, rules, report."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core import sanctions
from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import role_title
from ..core.parsing import safe_text
from ..repo import now
from .common import command, dt, log, mention

if TYPE_CHECKING:
    from ..bot import Bot

CATEGORY_TITLES = {
    "user": "Пользовательские",
    "mod": "Модерация",
    "admin": "Администрирование",
    "botowner": "Владелец бота",
}

TOP_TYPES = {
    "messages": ("messages", "по сообщениям"), "сообщения": ("messages", "по сообщениям"),
    "warns": ("warns", "по предупреждениям"), "варны": ("warns", "по предупреждениям"),
    "mutes": ("mutes", "по мутам"), "муты": ("mutes", "по мутам"),
    "kicks": ("kicks", "по кикам"), "кики": ("kicks", "по кикам"),
    "bans": ("bans", "по банам"), "баны": ("bans", "по банам"),
}


async def cmd_help(ctx: Ctx) -> None:
    bot = ctx.bot
    groups: dict[str, list[str]] = {}
    for cmd in bot.registry.commands.values():
        if cmd.scope == "chat" and not ctx.is_chat:
            continue
        eff = await bot.effective_command(cmd, ctx.conv_id)
        if not eff.enabled or not ctx.can(eff.permission):
            continue
        aliases = ", ".join("/" + a for a in cmd.ru_aliases[1:3])
        line = f"{cmd.primary}"
        if cmd.usage:
            line += f" {cmd.usage}"
        line += f" — {cmd.description}"
        if aliases:
            line += f" ({aliases})"
        groups.setdefault(cmd.category, []).append(line)
    if not groups:
        await ctx.reply("Вам пока не доступна ни одна команда. Обратитесь к администратору беседы.")
        return
    parts = ["Доступные вам команды:"]
    for cat in ("user", "mod", "admin", "botowner"):
        if cat in groups:
            parts.append(f"\n{CATEGORY_TITLES[cat]}:")
            parts.extend(groups[cat])
    await ctx.reply("\n".join(parts))


async def cmd_stats(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target(required=False) or ctx.user_id
    if target != ctx.user_id:
        ctx.require("stats.other")
    repo = bot.repo
    peer = ctx.peer_id
    await bot.users.ensure([target])
    user = await repo.get_user(target)
    member = await repo.member(peer, target)
    nick = await repo.get_nick(peer, target)
    roles = [role_title(r["name"]) for r in await repo.user_roles(peer, target)]
    mute_row = await repo.active_mute(peer, target)
    ban_row = await repo.active_ban(peer, target)
    lines = [
        f"Статистика {await mention(ctx, target)}:",
        f"ID: {target}",
        f"Ник: {nick or '—'}",
        f"Роли: {', '.join(roles) if roles else '—'}",
        f"Сообщений: {member['messages_count'] if member else 0}",
        f"Последняя активность: {dt(ctx, member['last_activity_at'] if member else None)}",
        f"Впервые замечен: {dt(ctx, user['first_seen_at'] if user else None)}",
        f"Варны: {await repo.count_mod(peer, target, 'warns', True)} активных / "
        f"{await repo.count_mod(peer, target, 'warns')} всего",
        f"Муты: {await repo.count_mod(peer, target, 'mutes')}"
        + (f" (сейчас в муте до {dt(ctx, mute_row['expires_at'])})" if mute_row else ""),
        f"Кики: {await repo.count_mod(peer, target, 'kicks')}",
        f"Баны: {await repo.count_mod(peer, target, 'bans')}" + (" (сейчас в бане)" if ban_row else ""),
    ]
    await ctx.reply("\n".join(lines))


async def cmd_top(ctx: Ctx) -> None:
    bot = ctx.bot
    arg = ctx.args[0].lower() if ctx.args else "messages"
    if arg not in TOP_TYPES:
        raise UserError("Тип топа: сообщения, варны, муты, кики или баны. Например: /топ варны")
    kind, title = TOP_TYPES[arg]
    limit = await ctx.setting("top_limit")
    if kind == "messages":
        rows = await bot.repo.top_messages(ctx.peer_id, limit)
    else:
        rows = await bot.repo.top_mod(ctx.peer_id, kind, limit)
    if not rows:
        await ctx.reply(f"Топ {title} пока пуст.")
        return
    names = await bot.users.mentions(ctx.peer_id, [r["user_id"] for r in rows])
    lines = [f"Топ беседы {title}:"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. {names[r['user_id']]} — {r['value']}")
    await ctx.reply("\n".join(lines))


async def cmd_online(ctx: Ctx) -> None:
    bot = ctx.bot
    window = await ctx.setting("online_window_minutes")
    rows = await bot.repo.online(ctx.peer_id, now() - window * 60)
    if not rows:
        await ctx.reply(f"За последние {window} мин. активных участников нет.")
        return
    names = await bot.users.mentions(ctx.peer_id, [r["user_id"] for r in rows])
    lines = [f"Активны за последние {window} мин. ({len(rows)}):"]
    lines += [f"• {names[r['user_id']]} — {dt(ctx, r['last_activity_at'])}" for r in rows[:100]]
    await ctx.reply("\n".join(lines))


async def render_search(bot: "Bot", peer_id: int, viewer: int, arg: str, offset: int, limit: int):
    rows, total = await bot.repo.search_members(peer_id, arg, offset, limit)
    names = {}
    if rows:
        users = await bot.repo.get_users([r["user_id"] for r in rows])
        names = {uid: (u["display_name"] or "") for uid, u in users.items()}
    lines = [
        f"{offset + i}. [id{r['user_id']}|{r['nick'] or names.get(r['user_id']) or r['user_id']}] — ID {r['user_id']}"
        + (f", ник: {r['nick']}" if r["nick"] else "")
        for i, r in enumerate(rows, 1)
    ]
    return f"Результаты поиска «{arg}»:", lines, total


async def cmd_search(ctx: Ctx) -> None:
    query = ctx.args_text.strip()
    if len(query) < 2:
        raise UserError("Укажите запрос от 2 символов: /поиск <ник или имя>")
    query = query[:40]
    await ctx.bot.pager.send(ctx, "search", query)


async def cmd_q(ctx: Ctx) -> None:
    bot = ctx.bot
    name = await mention(ctx, ctx.user_id)
    if not await sanctions.kick(bot, ctx.peer_id, ctx.user_id, ctx.user_id, "самостоятельный выход", record=False):
        raise UserError("Вас уже нет в беседе.")
    await log(ctx, ctx.user_id)
    await ctx.reply(f"{name} покинул(а) беседу по команде /выход.")


async def cmd_rules(ctx: Ctx) -> None:
    rules = await ctx.setting("rules")
    if not rules:
        await ctx.reply("Правила беседы ещё не заданы. Администратор может задать их: /настройки правила <текст>")
        return
    await ctx.reply("Правила беседы:\n\n" + safe_text(rules))


async def cmd_report(ctx: Ctx) -> None:
    bot = ctx.bot
    reply = ctx.reply_message
    if not reply or not reply.get("from_id"):
        raise UserError("Ответьте командой /жалоба на сообщение, на которое хотите пожаловаться.")
    target = int(reply["from_id"])
    reason = safe_text(ctx.args_text, 300) if ctx.args_text else "без причины"
    staff = {r["user_id"] for r in await bot.repo.role_holders(ctx.peer_id, 50)}
    staff |= set(await bot.repo.vk_admins(ctx.peer_id))
    conv = await bot.repo.get_conversation(ctx.peer_id)
    if conv and conv["bot_owner_user_id"]:
        staff.add(conv["bot_owner_user_id"])
    staff.discard(ctx.user_id)
    staff = {s for s in staff if s > 0}
    names = await bot.users.mentions(ctx.peer_id, list(staff)[:10])
    text = (
        f"⚠ Жалоба от {await mention(ctx, ctx.user_id)} на {await mention(ctx, target)}.\n"
        f"Причина: {reason}\n"
        f"Сообщение: {safe_text(reply.get('text') or '(без текста)', 300)}"
    )
    if names:
        text += "\n\nВнимание: " + ", ".join(names.values())
    await ctx.reply(text, mentions=True)
    await log(ctx, target, {"reason": reason, "cmid": reply.get("conversation_message_id")})


def register(bot: "Bot") -> None:
    command(bot, "help", ("help", "хелп", "помощь", "команды"), "help.view", cmd_help,
            "список доступных команд", scope="any", cooldown=5)
    command(bot, "stats", ("stats", "инфо", "стата", "статистика"), "stats.self", cmd_stats,
            "статистика своя или участника", "[цель]", cooldown=3, extra_perms=("stats.other",))
    command(bot, "top", ("top", "топ"), "top.view", cmd_top,
            "топ беседы", "[сообщения/варны/муты/кики/баны]", cooldown=5)
    command(bot, "online", ("online", "онлайн"), "online.view", cmd_online,
            "кто был активен недавно", cooldown=5)
    command(bot, "search", ("search", "поиск"), "search.use", cmd_search,
            "поиск по нику и имени", "<запрос>", cooldown=3)
    command(bot, "q", ("q", "выход", "выйти"), "q.self", cmd_q,
            "выйти из беседы", needs_bot_admin=True)
    command(bot, "rules", ("rules", "правила"), "rules.view", cmd_rules, "правила беседы", cooldown=5)
    command(bot, "report", ("report", "жалоба", "репорт"), "report.use", cmd_report,
            "пожаловаться на сообщение (ответом)", "[причина]", cooldown=60)
    bot.pager.register("search", "search.use", render_search)
