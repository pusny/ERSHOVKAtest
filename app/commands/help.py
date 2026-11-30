"""Справка с inline-кнопками: разделы → список команд → подробная справка по команде."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import perm_code
from ..core.registry import Command
from ..vk import PEER_OFFSET
from ..vk.keyboards import callback, inline
from .common import command

if TYPE_CHECKING:
    from ..bot import Bot

CATEGORIES = [
    ("user", "Пользовательские"),
    ("mod", "Модерация"),
    ("admin", "Администрирование"),
    ("botowner", "Владелец бота"),
]
CATEGORY_TITLES = dict(CATEGORIES)
PER_PAGE = 6

TARGET_HINT = "Цель — ответ на сообщение, упоминание через @ или ID пользователя."

EXAMPLES: dict[str, list[str]] = {
    "help": ["/хелп", "/хелп мут"],
    "stats": ["/инфо", "/инфо @имя", "/инфо — ответом на сообщение"],
    "top": ["/топ", "/топ варны"],
    "online": ["/онлайн"],
    "search": ["/поиск вася"],
    "q": ["/выход"],
    "rules": ["/правила"],
    "report": ["/жалоба спам — ответом на сообщение"],
    "nick": ["/ник Вася", "/ник @имя Петя"],
    "rnick": ["/разник", "/разник @имя"],
    "nlist": ["/ники"],
    "-niki": ["/оффники"],
    "nonick": ["/безника"],
    "project": ["/проект", "/проект сайт https://example.com", "/проект сайт -"],
    "kick": ["/кик @имя спам", "/кик — ответом на сообщение"],
    "mute": ["/мут @имя 1ч флуд", "/мут 30мин — ответом на сообщение"],
    "unmute": ["/размут @имя"],
    "mutlist": ["/муты"],
    "warn": ["/варн @имя оскорбления", "/варн — ответом на сообщение"],
    "unwarn": ["/разварн @имя", "/разварн @имя 2"],
    "warnlist": ["/варны", "/варны @имя"],
    "ban": ["/бан @имя реклама"],
    "unban": ["/разбан @имя"],
    "banlist": ["/банлист"],
    "role": [
        "/роль @имя модератор", "/роль @имя -модератор",
        "/роль создать хелпер 30 Помощник модераторов", "/роль право хелпер +варн +список варнов",
        "/роль приоритет хелпер 40",
    ],
    "roles": ["/роли"],
    "perms": ["/списокправ"],
    "rights": ["/права", "/права @имя"],
    "staff": ["/админы"],
    "settings": ["/настройки", "/настройки порог варнов 5", "/настройки приветствие Добро пожаловать!"],
    "cmd": ["/команда выкл топ", "/команда право топ мут", "/команда пауза инфо 10", "/команда список"],
    "pin": ["/закреп — ответом на сообщение"],
    "unpin": ["/откреп"],
    "say": ["/скажи Всем привет!"],
    "global": ["/сетка"],
    "+global": ["/+глобал ершовка"],
    "-global": ["/-глобал ершовка"],
    "global.join": ["/сетка вход ершовка"],
    "global.leave": ["/сетка выход"],
    "global.list": ["/сетка список"],
    "global.info": ["/сетка инфо", "/сетка инфо ершовка"],
    "mailing": ["/рассылка Сбор в 20:00", "/рассылка — ответом на сообщение"],
    "conversations": ["/беседы"],
    "conversations.sync": ["/беседы синхрон"],
    "conversations.sync_all": ["/беседы синхрон все"],
    "conversations.test": ["/беседы тест 5"],
    "conversations.exit": ["/беседы выход 5"],
}


async def _visible(bot: "Bot", peer_id: int, access) -> dict[str, list[Command]]:
    conv_id = peer_id if peer_id > PEER_OFFSET else None
    groups: dict[str, list[Command]] = {}
    for cmd in bot.registry.commands.values():
        if cmd.scope == "chat" and conv_id is None:
            continue
        eff = await bot.effective_command(cmd, conv_id)
        if eff.enabled and access.can(eff.permission):
            groups.setdefault(cmd.category, []).append(cmd)
    return groups


def _btn(label: str, uid: int, color: str = "secondary", **data) -> dict:
    return callback(label, {"t": "hp", "u": uid, **data}, color)


def _home(groups: dict[str, list[Command]], uid: int) -> tuple[str, dict | None]:
    lines = ["📖 Справка бота", "", "Выберите раздел:"]
    rows = []
    for cat, title in CATEGORIES:
        if cat in groups:
            lines.append(f"• {title} — команд: {len(groups[cat])}")
            rows.append([_btn(title, uid, "primary", v="cat", c=cat, p=1)])
    lines.append("\nПодробно о команде: /хелп <команда>, например /хелп мут")
    return "\n".join(lines), inline(rows)


def _section(groups: dict[str, list[Command]], cat: str, page: int, uid: int) -> tuple[str, dict]:
    cmds = groups.get(cat, [])
    pages = max(1, math.ceil(len(cmds) / PER_PAGE))
    page = min(max(1, page), pages)
    chunk = cmds[(page - 1) * PER_PAGE : page * PER_PAGE]
    lines = [f"📖 {CATEGORY_TITLES.get(cat, cat)}" + (f" (стр. {page}/{pages})" if pages > 1 else ""), ""]
    for cmd in chunk:
        line = cmd.primary + (f" {cmd.usage}" if cmd.usage else "")
        lines.append(f"{line} — {cmd.description}")
    lines.append("\nНажмите на команду, чтобы узнать подробнее.")
    rows: list[list[dict]] = []
    for i in range(0, len(chunk), 2):
        rows.append([_btn(c.primary, uid, v="cmd", n=c.name, c=cat, p=page) for c in chunk[i : i + 2]])
    nav = []
    if page > 1:
        nav.append(_btn("◀ Назад", uid, v="cat", c=cat, p=page - 1))
    nav.append(_btn("☰ Разделы", uid, "primary", v="home"))
    if page < pages:
        nav.append(_btn("Вперёд ▶", uid, v="cat", c=cat, p=page + 1))
    rows.append(nav)
    return "\n".join(lines), inline(rows)


def _detail(cmd: Command, permission: str, uid: int, cat: str | None = None, page: int = 1) -> tuple[str, dict]:
    lines = [f"📖 {cmd.primary} — {cmd.description}", ""]
    lines.append("Как писать: " + cmd.primary + (f" {cmd.usage}" if cmd.usage else ""))
    others = [f"/{a}" for a in cmd.ru_aliases if f"/{a}" != cmd.primary]
    if others:
        lines.append("Другие названия: " + ", ".join(others))
    lines.append(f"Нужное право: {perm_code(permission)}")
    if "цель" in cmd.usage:
        lines.append(TARGET_HINT)
    examples = EXAMPLES.get(cmd.name)
    if examples:
        lines.append("\nПримеры:")
        lines.extend(examples)
    nav = []
    if cat:
        nav.append(_btn("◀ Назад", uid, v="cat", c=cat, p=page))
    nav.append(_btn("☰ Разделы", uid, "primary", v="home"))
    return "\n".join(lines), inline([nav])


def _find(bot: "Bot", words: list[str]) -> Command | None:
    for n in range(min(3, len(words)), 0, -1):
        cmd = bot.registry.get(" ".join(words[:n]))
        if cmd is not None:
            return cmd
    return None


async def cmd_help(ctx: Ctx) -> None:
    bot = ctx.bot
    assert ctx.access is not None
    groups = await _visible(bot, ctx.peer_id, ctx.access)
    if not groups:
        await ctx.reply("Вам пока не доступна ни одна команда. Обратитесь к администратору беседы.")
        return
    if ctx.args:
        cmd = _find(bot, [a.lstrip("/") for a in ctx.args])
        if cmd is None or not any(cmd in cmds for cmds in groups.values()):
            raise UserError("Такой команды нет или она вам недоступна. Список: /хелп")
        eff = await bot.effective_command(cmd, ctx.conv_id)
        text, keyboard = _detail(cmd, eff.permission, ctx.user_id, cmd.category, 1)
    else:
        text, keyboard = _home(groups, ctx.user_id)
    await ctx.reply(text, keyboard=keyboard)


async def on_help_button(bot: "Bot", event: dict, payload: dict) -> None:
    peer_id, user_id = int(event["peer_id"]), int(event["user_id"])
    event_id = event["event_id"]
    if int(payload.get("u", 0)) != user_id:
        await bot.vk.answer_event(event_id, user_id, peer_id, "Это чужая справка. Откройте свою: /хелп")
        return
    conv_id = peer_id if peer_id > PEER_OFFSET else None
    access = await bot.access.compute(conv_id, user_id)
    groups = await _visible(bot, peer_id, access)
    view = payload.get("v")
    if view == "cat" and payload.get("c") in groups:
        text, keyboard = _section(groups, str(payload["c"]), int(payload.get("p", 1)), user_id)
    elif view == "cmd":
        cmd = bot.registry.commands.get(str(payload.get("n", "")))
        if cmd is None or not any(cmd in cmds for cmds in groups.values()):
            await bot.vk.answer_event(event_id, user_id, peer_id, "Команда недоступна.")
            return
        eff = await bot.effective_command(cmd, conv_id)
        text, keyboard = _detail(cmd, eff.permission, user_id, str(payload.get("c") or cmd.category), int(payload.get("p", 1)))
    else:
        if not groups:
            await bot.vk.answer_event(event_id, user_id, peer_id, "Нет доступных команд.")
            return
        text, keyboard = _home(groups, user_id)
    await bot.vk.answer_event(event_id, user_id, peer_id)
    await bot.vk.edit(peer_id, int(event["conversation_message_id"]), text, keyboard)


def register(bot: "Bot") -> None:
    command(bot, "help", ("help", "хелп", "помощь", "команды"), "help.view", cmd_help,
            "справка по командам", "[команда]", scope="any", cooldown=3)
    bot.callbacks["hp"] = lambda event, payload: on_help_button(bot, event, payload)
