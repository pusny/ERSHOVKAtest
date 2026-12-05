"""Справка: доступные команды по разделам (основное, модерация, роли…).

/хелп            — все доступные вам команды по разделам (без кнопок);
/хелп <команда>  — подробная справка по команде.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import perm_code, role_full_title
from ..core.permissions import HELP_LEVELS, SYSTEM_ROLES, node_matches
from ..core.registry import Command
from ..vk import PEER_OFFSET
from .common import command

if TYPE_CHECKING:
    from ..bot import Bot

TARGET_HINT = "Цель — ответ на сообщение, упоминание через @ или ID пользователя."

EXAMPLES: dict[str, list[str]] = {
    "help": ["/хелп", "/хелп мут"],
    "stats": ["/статс", "/статс @имя", "/статс — ответом на сообщение"],
    "top": ["/топ", "/топ варны"],
    "online": ["/онлайн"],
    "search": ["/поиск вася"],
    "q": ["/выход"],
    "rules": ["/правила"],
    "nick": ["/ник Вася", "/ник @имя Петя"],
    "rnick": ["/разник", "/разник @имя"],
    "nlist": ["/ники"],
    "-niki": ["/оффники"],
    "nonick": ["/безника"],
    "project": ["/проект", "/проект Форум"],
    "kick": ["/кик @имя спам", "/кик — ответом на сообщение"],
    "mute": ["/мут @имя 1ч флуд", "/мут 30мин — ответом на сообщение", "/мут @имя 1д сетка ершовка флуд"],
    "unmute": ["/размут @имя"],
    "mutlist": ["/муты"],
    "warn": ["/варн @имя оскорбления", "/варн — ответом на сообщение"],
    "unwarn": ["/разварн @имя", "/разварн @имя 2"],
    "warnlist": ["/варны", "/варны @имя"],
    "ban": ["/бан @имя реклама", "/бан @имя 7д спам", "/бан @имя сетка ершовка реклама"],
    "unban": ["/разбан @имя"],
    "banlist": ["/банлист"],
    "role": [
        "/роль @имя га", "/роль @имя 55", "/роль @имя -га", "/роль @имя 55 ершовка", "/роль @имя -55 ершовка",
        "/роль создать хелпер 25 Помощник", "/роль право хелпер +варн",
    ],
    "roles": ["/роли", "/роли га"],
    "perms": ["/списокправ"],
    "rights": ["/права", "/права @имя"],
    "staff": ["/админы"],
    "settings": ["/настройки", "/настройки порог варнов 5", "/настройки запрет ссылок вкл"],
    "cmd": ["/команда хелп справка", "/команда выкл топ", "/команда пауза статс 10"],
    "pin": ["/закреп — ответом на сообщение"],
    "unpin": ["/откреп"],
    "say": ["/скажи Всем привет!", "/скажи сетка ершовка Всем привет!"],
    "clean": ["/очистить 10"],
    "global": ["/сетка"],
    "+global": ["/+глобал ершовка"],
    "-global": ["/-глобал ершовка"],
    "global.join": ["/сетка вход ершовка"],
    "global.leave": ["/сетка выход"],
    "global.list": ["/сетка список"],
    "global.info": ["/сетка инфо", "/сетка инфо ершовка"],
    "mailing": ["/рассылка Сбор в 20:00", "/рассылка — ответом на сообщение"],
    "call": ["/зов", "/зов Все на сбор в 20:00", "/зов сетка ершовка Сбор в 20:00"],
    "conversations": ["/беседы"],
    "conversations.sync": ["/беседы синхрон"],
    "conversations.sync_all": ["/беседы синхрон все"],
    "conversations.test": ["/беседы тест 5"],
    "conversations.exit": ["/беседы выход 5"],
}

# Подсказки, которые видят только те, у кого есть дополнительное право (например, менять проекты).
MANAGE_HINTS: dict[str, tuple[str, list[str]]] = {
    "project": ("project.manage", [
        "/проект <название> <ссылка> — добавить или изменить ссылку",
        "/проект <название> - — удалить ссылку",
        "/проект <название> цвет <цвет> — цвет кнопки",
    ]),
}


def _is_bot_owner_cmd(cmd: Command) -> bool:
    return cmd.permission.startswith("botowner.")


async def _level_info(bot: "Bot", peer_id: int) -> dict[str, tuple[int, set[str]]]:
    """Роль -> (приоритет, права). В беседе — из БД (с учётом изменений), в ЛС — по умолчанию."""
    conv_id = peer_id if peer_id > PEER_OFFSET else None
    info: dict[str, tuple[int, set[str]]] = {}
    for key in HELP_LEVELS:
        priority, _, perms = SYSTEM_ROLES[key]
        role = await bot.repo.get_role(conv_id, key) if conv_id else None
        if role is not None:
            db_perms = await bot.repo.role_perms([role["id"]])
            info[key] = (role["priority"], db_perms[role["id"]])
        else:
            info[key] = (priority, set(perms))
    return info


async def _level_commands(bot: "Bot", peer_id: int) -> tuple[dict[str, list[Command]], dict[str, int]]:
    """Роль -> все команды, доступные этой роли (без скрытых и команд владельца бота)."""
    conv_id = peer_id if peer_id > PEER_OFFSET else None
    info = await _level_info(bot, peer_id)
    effective = {}
    for cmd in bot.registry.commands.values():
        if _is_bot_owner_cmd(cmd) or cmd.hidden:
            continue
        eff = await bot.effective_command(cmd, conv_id)
        if eff.enabled:
            effective[cmd.name] = eff.permission
    result: dict[str, list[Command]] = {}
    for key, (_, perms) in info.items():
        result[key] = [
            bot.registry.commands[name] for name, node in effective.items()
            if any(node_matches(p, node) for p in perms)
        ]
    return result, {key: prio for key, (prio, _) in info.items()}


# Разделы справки: (заголовок, команды по порядку). Команды не из списка попадают в «Другое».
SECTIONS: list[tuple[str, list[str]]] = [
    ("📋 Основное", ["help", "stats", "top", "online", "search", "rules", "keyboard", "q"]),
    ("🔗 Проекты", ["project"]),
    ("🏷 Никнеймы", ["nick", "rnick", "nlist", "nonick", "-niki"]),
    ("🚨 Модерация", ["kick", "mute", "unmute", "mutlist", "warn", "unwarn", "warnlist",
                     "ban", "unban", "banlist", "clean", "pin", "unpin"]),
    ("🎭 Роли", ["roles", "staff", "rights", "role", "perms"]),
    ("📢 Объявления", ["call", "say", "mailing"]),
    ("⚙️ Настройки", ["settings", "cmd"]),
    ("🌐 Сетки", ["global", "global.list", "global.info", "global.join", "global.leave", "+global", "-global"]),
    ("💬 Беседы бота", ["conversations", "conversations.sync", "conversations.sync_all",
                       "conversations.test", "conversations.exit"]),
]


def _short_line(cmd: Command) -> str:
    return f"{cmd.primary} — {cmd.description}"


async def _overview(bot: "Bot", peer_id: int, access) -> str:
    """Все доступные пользователю команды по разделам (основное, модерация, роли…).

    Показываются только команды, на которые у спросившего есть права, поэтому владелец
    видит всё, а пользователь — только свои команды.
    """
    conv_id = peer_id if peer_id > PEER_OFFSET else None
    available: dict[str, Command] = {}
    for cmd in bot.registry.commands.values():
        if cmd.hidden or (cmd.scope == "chat" and conv_id is None):
            continue
        eff = await bot.effective_command(cmd, conv_id)
        if eff.enabled and access.can(eff.permission):
            available[cmd.name] = cmd

    if not available:
        return "Вам пока не доступна ни одна команда. Обратитесь к администрации беседы."
    lines = ["📖 Команды, доступные вам"]
    sections = [*SECTIONS, ("📌 Другое", [n for n in available if not any(n in s for _, s in SECTIONS)])]
    for title, names in sections:
        block = [_short_line(available[n]) for n in names if n in available]
        for name in names:
            hint = MANAGE_HINTS.get(name)
            if name in available and hint is not None and access.can(hint[0]):
                block.extend(hint[1])
        if block:
            lines += ["", title, *block]
    lines += ["", "Подробно о команде: /хелп <команда>, например /хелп мут"]
    return "\n".join(lines)


def _manage_hint(cmd: Command, access) -> str:
    hint = MANAGE_HINTS.get(cmd.name)
    if hint is None or not access.can(hint[0]):
        return ""
    return "\n\nУправление:\n" + "\n".join(hint[1])


def _detail(cmd: Command, permission: str) -> str:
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
    return "\n".join(lines)


async def _min_level(bot: "Bot", peer_id: int, cmd: Command) -> str | None:
    by_level, _ = await _level_commands(bot, peer_id)
    for key in HELP_LEVELS:
        if any(c.name == cmd.name for c in by_level[key]):
            return key
    return None


def _find(bot: "Bot", words: list[str]) -> Command | None:
    for n in range(min(3, len(words)), 0, -1):
        cmd = bot.registry.get(" ".join(words[:n]))
        if cmd is not None:
            return cmd
    return None


def _can_see(cmd: Command, access) -> bool:
    if cmd.hidden:
        return access.can(cmd.permission)
    return not _is_bot_owner_cmd(cmd) or access.is_bot_owner


async def cmd_help(ctx: Ctx) -> None:
    bot = ctx.bot
    assert ctx.access is not None
    if not ctx.args:
        await ctx.reply(await _overview(bot, ctx.peer_id, ctx.access))
        return
    cmd = _find(bot, [a.lstrip("/") for a in ctx.args])
    if cmd is None or not _can_see(cmd, ctx.access):
        raise UserError("Такой команды нет. Список: /хелп")
    eff = await bot.effective_command(cmd, ctx.conv_id)
    text = _detail(cmd, eff.permission) + _manage_hint(cmd, ctx.access)
    level = await _min_level(bot, ctx.peer_id, cmd)
    if level:
        text += f"\n\nДоступна с роли: {role_full_title(level)}"
    if not ctx.access.can(eff.permission):
        text += "\nУ вас пока нет доступа к этой команде."
    await ctx.reply(text)


async def on_old_help_button(bot: "Bot", event: dict, payload: dict) -> None:
    """Кнопки старой справки больше не используются."""
    await bot.vk.answer_event(event["event_id"], int(event["user_id"]), int(event["peer_id"]),
                              "Справка обновилась — напишите /хелп")


def register(bot: "Bot") -> None:
    command(bot, "help", ("help", "хелп", "помощь", "команды"), "help.view", cmd_help,
            "список ваших команд; подробно — /хелп <команда>", "[команда]", scope="any", cooldown=3)
    bot.callbacks["hp"] = lambda event, payload: on_old_help_button(bot, event, payload)
