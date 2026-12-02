"""Пользовательские команды: help, stats, top, online, search, q, rules, report."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from ..core import sanctions
from ..core.context import Ctx
from ..core.errors import UserError
from ..vk import VKAPIError
from ..core.i18n import role_button, role_emoji
from ..core.main_keyboard import main_keyboard
from ..core.parsing import clean_label, safe_text
from ..core.permissions import VK_ADMIN_ROLE
from ..render.stats_card import StatsCard, render_stats_card
from ..repo import now
from .common import command, dt, log, mention

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger(__name__)

TOP_TYPES = {
    "messages": ("messages", "по сообщениям"), "сообщения": ("messages", "по сообщениям"),
    "warns": ("warns", "по предупреждениям"), "варны": ("warns", "по предупреждениям"),
    "mutes": ("mutes", "по мутам"), "муты": ("mutes", "по мутам"),
    "kicks": ("kicks", "по кикам"), "кики": ("kicks", "по кикам"),
    "bans": ("bans", "по банам"), "баны": ("bans", "по банам"),
}


# 15 — «нет доступа к методу с текущими правами», 27 — метод недоступен для ключа сообщества.
NO_PHOTO_SCOPE_CODES = {15, 27}
PHOTO_SCOPE_HINT = (
    "Статистика отправлена текстом: у ключа доступа сообщества нет права «фотографии». "
    "ВК → сообщество → Управление → Работа с API → Ключи доступа: создайте ключ с правами "
    "«сообщения сообщества», «управление сообществом» и «фотографии», вставьте его в VK_TOKEN и перезапустите бота."
)
_PHOTO_RETRY_SECONDS = 600
_photo_scope_retry_at = 0.0


def _remember_no_photo_scope() -> None:
    global _photo_scope_retry_at
    _photo_scope_retry_at = time.monotonic() + _PHOTO_RETRY_SECONDS


async def _stats_data(ctx: Ctx, target: int) -> dict:
    """Все данные для /статс: и для картинки, и для текстового варианта."""
    bot, repo, peer = ctx.bot, ctx.bot.repo, ctx.peer_id
    member = await repo.member(peer, target)
    inviter = member["invited_by"] if member else None
    # Сам себя (так ВК отдаёт создателя беседы) — это не приглашение.
    if inviter is not None and (inviter <= 0 or inviter == target):
        inviter = None
    await bot.users.ensure([target] + ([inviter] if inviter else []))
    users = await repo.get_users([target] + ([inviter] if inviter else []))
    user = users.get(target)

    access = await bot.access.compute(peer, target)
    top_role = access.role_names[0] if access.role_names else None
    if access.vk_admin_role_implicit:
        # Выданная роль (кроме «Пользователь») важнее; без неё — «Админ беседы», а не СА.
        given = [n for n in access.role_names if n not in (VK_ADMIN_ROLE, "member")]
        top_role = given[0] if given else "vk_admin"
    rank, ranked = await repo.message_rank(peer, target)
    active_warns = await repo.count_mod(peer, target, "warns", True)
    threshold = await bot.settings.get(peer, "warn_threshold")
    last = member["last_activity_at"] if member else None

    # «Кто пригласил» — только если человека действительно пригласил другой участник.
    joined = None  # (иконка, подпись, значение для картинки, значение для текста)
    if member and member["joined_via"] == "link":
        joined = ("link", "Вступил", "по ссылке", "по ссылке")
    elif inviter:
        inv = users.get(inviter)
        if inv and inv["screen_name"]:
            joined = ("inviter", "Пригласил", f"@{inv['screen_name']}", f"@{inv['screen_name']}")
        else:
            inv_name = clean_label(inv["display_name"]) if inv and inv["display_name"] else f"id{inviter}"
            joined = ("inviter", "Пригласил", inv_name, f"[id{inviter}|{inv_name}]")

    creator = await repo.get_state(f"chat_creator:{peer}")
    conv = await repo.get_conversation(peer)
    if creator and int(creator) == target:
        status = "Создатель беседы"
    elif conv and conv["bot_owner_user_id"] == target:
        status = "Добавил бота"
    elif await repo.active_ban(peer, target):
        status = "Забанен"
    else:
        mute = await repo.active_mute(peer, target)
        status = f"В муте до {dt(ctx, mute['expires_at'])}" if mute else "Без ограничений"

    return {
        "name": clean_label(user["display_name"]) if user and user["display_name"] else f"id{target}",
        "screen": f"@{user['screen_name']}" if user and user["screen_name"] else "",
        "role": top_role,
        "messages": member["messages_count"] if member else 0,
        "rank": f"#{rank} из {ranked}" if rank else "—",
        "last": dt(ctx, last) if last else "нет данных",
        "nick": await repo.get_nick(peer, target),
        "warns": f"{active_warns} из {threshold}",
        "joined": joined,
        "status": status,
    }


async def cmd_stats(ctx: Ctx) -> None:
    """Статистика: сначала «Загружаю…», затем это сообщение заменяется картинкой (или текстом)."""
    bot = ctx.bot
    target = ctx.take_target(required=False) or ctx.user_id
    if target != ctx.user_id:
        ctx.require("stats.other")
    peer = ctx.peer_id
    data = await _stats_data(ctx, target)

    # Без права «фотографии» у ключа сообщества картинку не загрузить — сразу текст.
    photos_ok = time.monotonic() >= _photo_scope_retry_at
    loading_cmid = None
    if photos_ok:
        loading_cmid = await ctx.reply("⏳ Загружаю статистику…", reply_to=ctx.cmid)
        try:
            last_tile = (
                (data["joined"][0], data["joined"][1], data["joined"][2]) if data["joined"]
                else ("status" if data["status"] != "Создатель беседы" else "crown", "Статус", data["status"])
            )
            card = StatsCard(
                name=data["name"],
                role=role_button(data["role"]) if data["role"] else "Без роли",
                subtitle=data["screen"],
                tiles=[
                    ("messages", "Сообщений", f"{data['messages']:,}".replace(",", " ")),
                    ("rank", "Место в топе", data["rank"]),
                    ("calendar", "Посл. активность", data["last"]),
                    ("nick", "Никнейм", data["nick"] or "не установлен"),
                    ("warn", "Предупреждения", data["warns"]),
                    last_tile,
                ],
                avatar=await bot.vk.user_photo(target),
            )
            png = await asyncio.to_thread(render_stats_card, card)
            attachment = await bot.vk.upload_message_photo(peer, png, "stats.jpg")
            if loading_cmid:
                await bot.vk.edit(peer, loading_cmid, "", attachment=attachment, keep_keyboard=True)
            else:
                await ctx.reply("", attachment=attachment, reply_to=ctx.cmid)
            return
        except VKAPIError as exc:
            if exc.code in NO_PHOTO_SCOPE_CODES:
                _remember_no_photo_scope()
                log.warning(PHOTO_SCOPE_HINT, extra={"data": {"code": exc.code, "method": exc.method}})
            else:
                log.warning("Не удалось отправить карточку статистики, отправляю текст: %s", exc)
        except Exception:  # noqa: BLE001
            log.warning("Не удалось отправить карточку статистики, отправляю текст", exc_info=True)

    role = data["role"]
    lines = [
        "Статистика 📊",
        "",
        f"[id{target}|{data['name']}]",
        f"Роль: {role_emoji(role)}{role_button(role)}" if role else "Роль: нет",
    ]
    if data["joined"]:
        lines.append(f"{'Кто пригласил' if data['joined'][1] == 'Пригласил' else 'Вступил'}: {data['joined'][3]}")
    lines += [
        f"Статус: {data['status']}",
        f"Активность: {data['last']}",
        f"Никнейм: {data['nick'] or 'не установлен'}",
        f"Сообщения: {data['messages']} (место в топе: {data['rank']})",
        f"Предупреждения: {data['warns']}",
    ]
    text = "\n".join(lines)
    if loading_cmid:
        try:
            await bot.vk.edit(peer, loading_cmid, text, keep_keyboard=True)
            return
        except VKAPIError:
            pass
    await ctx.reply(text, reply_to=ctx.cmid)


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


async def cmd_keyboard(ctx: Ctx) -> None:
    await ctx.reply("Кнопки команд включены — они внизу чата.", keyboard=main_keyboard())
    await ctx.bot.mark_main_keyboard(ctx.peer_id)


def register(bot: "Bot") -> None:
    command(bot, "stats", ("stats", "инфо", "статс", "стата", "статистика"), "stats.self", cmd_stats,
            "статистика своя или участника", "[цель]", cooldown=3, extra_perms=("stats.other",))
    command(bot, "top", ("top", "топ"), "top.view", cmd_top,
            "топ беседы", "[сообщения/варны/муты/кики/баны]", cooldown=5)
    command(bot, "online", ("online", "онлайн"), "online.view", cmd_online,
            "кто был активен недавно", cooldown=5)
    command(bot, "search", ("search", "поиск"), "search.use", cmd_search,
            "поиск по нику и имени", "<запрос>", cooldown=3)
    command(bot, "q", ("q", "выход", "выйти"), "q.self", cmd_q,
            "выйти из беседы", needs_bot_admin=True)
    command(bot, "keyboard", ("keyboard", "кнопки", "клавиатура"), "help.view", cmd_keyboard,
            "показать кнопки команд внизу чата", cooldown=10)
    command(bot, "rules", ("rules", "правила"), "rules.view", cmd_rules, "правила беседы", cooldown=5)
    command(bot, "report", ("report", "жалоба", "репорт"), "report.use", cmd_report,
            "пожаловаться на сообщение (ответом)", "[причина]", cooldown=60)
    bot.pager.register("search", "search.use", render_search)
