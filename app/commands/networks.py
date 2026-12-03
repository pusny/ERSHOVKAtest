"""Глобальные сетки бесед и рассылка."""
from __future__ import annotations

import asyncio
import re
import sqlite3
from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import status_title
from ..core.parsing import NETWORK_NAME_RE, safe_text
from ..repo import now
from ..vk import VKAPIError
from .common import command, dt, log, mention

if TYPE_CHECKING:
    from ..bot import Bot

GLOBAL_USAGE = (
    "Глобальные сетки:\n"
    "/+глобал <название> — создать сетку\n"
    "/-глобал <название> — удалить сетку\n"
    "/сетка вход <название> — подключить беседу\n"
    "/сетка выход — отключить беседу\n"
    "/сетка список — список сеток\n"
    "/сетка инфо [название] — информация о сетке\n"
    "/рассылка <текст> — рассылка по беседам сетки\n"
    "/зов сетка <название> [текст] — позвать всех во всех беседах сетки"
)


def _name_arg(ctx: Ctx) -> str:
    if len(ctx.args) != 1:
        raise UserError("Укажите одно название сетки (2–32 символа: буквы, цифры, _ и -).")
    name = ctx.args[0]
    if not NETWORK_NAME_RE.match(name):
        raise UserError("Название сетки: 2–32 символа, буквы, цифры, _ и -.")
    return name


async def _network_or_error(bot: "Bot", name: str):
    network = await bot.repo.get_network_by_name(name)
    if network is None:
        raise UserError(f"Сетка «{name}» не найдена.")
    return network


def _is_network_owner(ctx: Ctx, network) -> bool:
    return network["owner_user_id"] == ctx.user_id or bool(ctx.access and ctx.access.is_bot_owner)


async def cmd_global_help(ctx: Ctx) -> None:
    await ctx.reply(GLOBAL_USAGE)


async def cmd_create(ctx: Ctx) -> None:
    bot = ctx.bot
    name = _name_arg(ctx)
    try:
        network_id = await bot.repo.create_network(name, ctx.user_id)
    except sqlite3.IntegrityError as exc:
        raise UserError(f"Сетка «{name}» уже существует.") from exc
    await log(ctx, None, {"network": name})
    # Беседа, где создали сетку, сразу в неё входит (если ещё не состоит в другой).
    current = await bot.repo.network_of(ctx.peer_id)
    if current is None:
        await bot.repo.join_network(network_id, ctx.peer_id)
        await ctx.reply(f"Сетка «{name}» создана, вы её владелец. Эта беседа уже подключена к ней.\n"
                        f"Подключить другую беседу: /сетка вход {name} (написать в той беседе)")
    else:
        await ctx.reply(f"Сетка «{name}» создана, вы её владелец.\n"
                        f"Эта беседа осталась в сетке «{current['name']}». Перейти: /сетка выход, затем /сетка вход {name}")


async def cmd_delete(ctx: Ctx) -> None:
    name = _name_arg(ctx)
    network = await _network_or_error(ctx.bot, name)
    if not _is_network_owner(ctx, network):
        raise UserError("Удалить сетку может только её владелец или владелец бота.")
    await ctx.bot.confirm.request(
        ctx, "global.delete", {"id": network["id"]},
        f"Удалить сетку «{network['name']}»? Все беседы будут от неё отключены.",
    )


async def confirm_delete(bot: "Bot", peer_id: int, user_id: int, payload: dict) -> str:
    network = await bot.repo.get_network(int(payload["id"]))
    if network is None:
        return "Сетка уже удалена."
    if network["owner_user_id"] != user_id and user_id not in bot.config.bot_owner_ids:
        return "Удалить сетку может только её владелец или владелец бота."
    count = await bot.repo.delete_network(network["id"])
    await bot.repo.log_action(peer_id, user_id, None, "-global", {"network": network["name"]}, f"detached:{count}")
    return f"Сетка «{network['name']}» удалена. Отключено бесед: {count}."


async def cmd_join(ctx: Ctx) -> None:
    bot = ctx.bot
    name = _name_arg(ctx)
    network = await _network_or_error(bot, name)
    current = await bot.repo.network_of(ctx.peer_id)
    if current is not None:
        if current["id"] == network["id"]:
            raise UserError(f"Беседа уже подключена к сетке «{network['name']}».")
        raise UserError(f"Беседа уже в сетке «{current['name']}». Сначала: /сетка выход")
    if not _is_network_owner(ctx, network):
        raise UserError("Подключать беседы к сетке может только её владелец (или владелец бота).")
    try:
        await bot.repo.join_network(network["id"], ctx.peer_id)
    except sqlite3.IntegrityError as exc:
        raise UserError("Беседа уже подключена к сетке.") from exc
    await log(ctx, None, {"network": network["name"]})
    await ctx.reply(f"Беседа подключена к сетке «{network['name']}».")


async def cmd_leave(ctx: Ctx) -> None:
    current = await ctx.bot.repo.network_of(ctx.peer_id)
    if current is None:
        raise UserError("Беседа не подключена ни к одной сетке.")
    await ctx.bot.repo.leave_network(ctx.peer_id)
    await log(ctx, None, {"network": current["name"]})
    await ctx.reply(f"Беседа отключена от сетки «{current['name']}».")


async def cmd_list(ctx: Ctx) -> None:
    networks = await ctx.bot.repo.list_networks()
    if not networks:
        await ctx.reply("Сеток пока нет. Создать: /+глобал <название>")
        return
    owners = await ctx.bot.users.mentions(ctx.conv_id, [n["owner_user_id"] for n in networks])
    lines = ["Глобальные сетки:"] + [
        f"• {n['name']} — бесед: {n['conv_count']}, владелец: {owners[n['owner_user_id']]}" for n in networks
    ]
    await ctx.reply("\n".join(lines))


async def cmd_info(ctx: Ctx) -> None:
    bot = ctx.bot
    if ctx.args:
        network = await _network_or_error(bot, _name_arg(ctx))
    else:
        network = await bot.repo.network_of(ctx.peer_id)
        if network is None:
            raise UserError("Беседа не в сетке. Укажите название: /сетка инфо <название>")
    convs = await bot.repo.network_conversations(network["id"])
    lines = [
        f"Сетка «{network['name']}»",
        f"Владелец: {await mention(ctx, network['owner_user_id'])}",
        f"Создана: {dt(ctx, network['created_at'])}",
        f"Бесед: {len(convs)}",
    ]
    for c in convs:
        status = "" if c["status"] == "active" else f" [{status_title(c['status'])}]"
        lines.append(f"• {c['title'] or 'Без названия'} (ID {c['id']}){status}")
    await ctx.reply("\n".join(lines))


async def cmd_mailing(ctx: Ctx) -> None:
    bot = ctx.bot
    network = await bot.repo.network_of(ctx.peer_id)
    if network is None:
        raise UserError("Беседа не подключена к сетке. Рассылка работает только внутри сетки.")
    text = ctx.args_text.strip()
    if not text and ctx.reply_message:
        text = (ctx.reply_message.get("text") or "").strip()
    if not text:
        raise UserError("Использование: /рассылка <текст> или ответом на сообщение.")

    cooldown = await ctx.setting("mailing_cooldown_seconds")
    state_key = f"mailing_last:{ctx.peer_id}"
    last = int(await bot.repo.get_state(state_key) or 0)
    assert ctx.access is not None
    if not ctx.access.is_bot_owner and cooldown and now() - last < cooldown:
        raise UserError(f"Рассылку можно повторить через {cooldown - (now() - last)} сек.")
    await bot.repo.set_state(state_key, str(now()))

    conv = await bot.repo.get_conversation(ctx.peer_id)
    source = (conv["title"] if conv and conv["title"] else f"беседа {ctx.peer_id}")
    author = await mention(ctx, ctx.user_id)
    body = f"📢 Рассылка сетки «{network['name']}»\nОт: {author} ({source})\n\n{safe_text(text)}"

    targets = [c for c in await bot.repo.network_conversations(network["id"]) if c["id"] != ctx.peer_id and c["status"] == "active"]
    delivered, failed = 0, []
    for c in targets:
        try:
            await bot.vk.send(c["id"], body, dedup_key=f"mail:{ctx.peer_id}:{ctx.cmid}:{c['id']}")
            delivered += 1
        except VKAPIError as exc:
            failed.append(f"{c['title'] or c['id']} ({exc.code})")
        await asyncio.sleep(0.1)
    await log(ctx, None, {"network": network["name"], "delivered": delivered, "failed": len(failed)})
    report = f"Рассылка завершена: доставлено {delivered} из {len(targets)}."
    if failed:
        report += "\nНе доставлено: " + ", ".join(failed[:20])
    await ctx.reply(report)


# ====================================================================== /зов
NETWORK_WORDS = {"сетка", "сетке", "сетку", "сеть", "network", "global"}
MENTIONS_PER_LINE = 10
_WORD_RE = re.compile(r"\S+")


def _text_after(text: str, n_words: int) -> str:
    words = list(_WORD_RE.finditer(text))
    if n_words <= 0:
        return text.strip()
    if n_words > len(words):
        return ""
    return text[words[n_words - 1].end():].strip()


ACTIVE_WINDOW = 86400   # «недавно активные» — писали за последние сутки
ACTIVE_CAP = 300        # и не больше стольких упоминаний


async def _mention_lines(bot: "Bot", peer_id: int, user_ids: list[int]) -> list[str]:
    labels = await bot.users.labels(peer_id, user_ids)
    links = [f"[id{u}|{labels[u]}]" for u in user_ids]
    return [", ".join(links[i : i + MENTIONS_PER_LINE]) for i in range(0, len(links), MENTIONS_PER_LINE)]


async def _call_mentions(bot: "Bot", peer_id: int, exclude: int) -> list[str]:
    """Кого и как звать. Смешанный режим:
    - участников не больше «порога зова» — упоминаем каждого (строками по 10);
    - больше — «большой зов»: одно @all или упоминание писавших за сутки.
    """
    conv = await bot.repo.get_conversation(peer_id)
    if conv and conv["bot_is_admin"]:
        await bot.admin.check(peer_id, notify=False)  # свежий список участников из ВК
    members = [u for u in await bot.repo.members_in_chat(peer_id) if u > 0 and u != exclude]
    # Анрег: не упоминаем тех, кого зовущему упоминать нельзя.
    members = [u for u in members if await bot.guard.can_mention(peer_id, exclude, u)]
    if not members:
        return []
    limit = await bot.settings.get(peer_id, "call_mention_limit")
    if len(members) <= limit:
        return await _mention_lines(bot, peer_id, members)
    if await bot.settings.get(peer_id, "call_big_mode") == "active":
        since = now() - ACTIVE_WINDOW
        active = [r["user_id"] for r in await bot.repo.online(peer_id, since) if r["user_id"] not in (exclude,)]
        active = [u for u in active if u > 0][:ACTIVE_CAP]
        if active:
            return [f"(позваны писавшие за сутки: {len(active)})"] + await _mention_lines(bot, peer_id, active)
    return ["@all"]


def _call_text(ctx: Ctx, skip_words: int) -> str:
    text = _text_after(ctx.args_text, skip_words)
    if not text and ctx.reply_message:
        text = (ctx.reply_message.get("text") or "").strip()
    return safe_text(text, 1500) if text else ""


async def cmd_call(ctx: Ctx) -> None:
    if ctx.args and ctx.args[0].lower() in NETWORK_WORDS:
        await _call_network(ctx)
        return
    bot = ctx.bot
    lines = await _call_mentions(bot, ctx.peer_id, ctx.user_id)
    if not lines:
        conv = await bot.repo.get_conversation(ctx.peer_id)
        hint = "" if conv and conv["bot_is_admin"] else (
            " Бот знает только тех, кто писал в беседе — выдайте ему права администратора, чтобы звать всех."
        )
        raise UserError("Звать некого: в беседе нет других участников." + hint)
    author = (await bot.users.labels(ctx.peer_id, [ctx.user_id]))[ctx.user_id]
    text = _call_text(ctx, 0)
    body = f"📢 Зов от {author}" + (f"\n{text}" if text else "") + "\n\n" + "\n".join(lines)
    await ctx.reply(body, mentions=True)
    await log(ctx, None, {"mentions": sum(len(l.split(", ")) for l in lines)}, command="call.chat")


async def _call_network(ctx: Ctx) -> None:
    bot = ctx.bot
    ctx.require("mailing.use")
    if len(ctx.args) < 2:
        raise UserError("Использование: /зов сетка <название> [текст]")
    network = await _network_or_error(bot, ctx.args[1])
    current = await bot.repo.network_of(ctx.peer_id)
    in_network = current is not None and current["id"] == network["id"]
    if not in_network and not _is_network_owner(ctx, network):
        raise UserError(f"Звать по сетке «{network['name']}» можно из её беседы или её владельцу.")

    cooldown = await ctx.setting("mailing_cooldown_seconds")
    state_key = f"call_net_last:{network['id']}"
    last = int(await bot.repo.get_state(state_key) or 0)
    assert ctx.access is not None
    if not ctx.access.is_bot_owner and cooldown and now() - last < cooldown:
        raise UserError(f"Зов по сетке можно повторить через {cooldown - (now() - last)} сек.")
    await bot.repo.set_state(state_key, str(now()))

    text = _call_text(ctx, 2)
    author = (await bot.users.labels(ctx.peer_id, [ctx.user_id]))[ctx.user_id]
    conv = await bot.repo.get_conversation(ctx.peer_id)
    source = conv["title"] if conv and conv["title"] else f"беседа {ctx.peer_id}"
    header = f"📢 Зов сетки «{network['name']}»\nОт: {author} ({source})" + (f"\n\n{text}" if text else "")

    targets = [c for c in await bot.repo.network_conversations(network["id"]) if c["status"] == "active"]
    delivered, failed = 0, []
    for c in targets:
        lines = await _call_mentions(bot, c["id"], ctx.user_id)
        body = header + ("\n\n" + "\n".join(lines) if lines else "")
        try:
            await bot.vk.send(c["id"], body, mentions=True, dedup_key=f"callnet:{ctx.peer_id}:{ctx.cmid}:{c['id']}")
            delivered += 1
        except VKAPIError as exc:
            failed.append(f"{c['title'] or c['id']} ({exc.code})")
        await asyncio.sleep(0.2)
    await log(ctx, None, {"network": network["name"], "delivered": delivered, "failed": len(failed)},
              command="call.network")
    report = f"Зов по сетке «{network['name']}»: доставлено в {delivered} из {len(targets)} бесед."
    if failed:
        report += "\nНе доставлено: " + ", ".join(failed[:20])
    await ctx.reply(report)


def register(bot: "Bot") -> None:
    adm = {"category": "admin"}
    command(bot, "global", ("global", "сетка", "глобал"), "global.list", cmd_global_help, "справка по сеткам", scope="any")
    command(bot, "+global", ("+global", "+глобал", "создатьсетку"), "global.create", cmd_create,
            "создать сетку", "<название>", **adm)
    command(bot, "-global", ("-global", "-глобал", "удалитьсетку"), "global.delete", cmd_delete,
            "удалить сетку", "<название>", **adm)
    command(bot, "global.join", ("global join", "сетка вход", "глобал вход"), "global.join", cmd_join,
            "подключить беседу к сетке", "<название>", **adm)
    command(bot, "global.leave", ("global leave", "сетка выход", "глобал выход"), "global.leave", cmd_leave,
            "отключить беседу от сетки", **adm)
    command(bot, "global.list", ("global list", "сетка список", "глобал список"), "global.list", cmd_list,
            "список сеток", scope="any", cooldown=3)
    command(bot, "global.info", ("global info", "сетка инфо", "глобал инфо"), "global.info", cmd_info,
            "информация о сетке", "[название]", cooldown=3)
    command(bot, "mailing", ("mailing", "рассылка"), "mailing.use", cmd_mailing,
            "рассылка по беседам сетки", "<текст>", **adm)
    command(bot, "call", ("call", "зов"), "call.chat", cmd_call,
            "позвать всех участников беседы; по сетке — /зов сетка <название>", "[текст]",
            category="mod", cooldown=30)
    bot.confirm.register("global.delete", "global.delete", confirm_delete)
