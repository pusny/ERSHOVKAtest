"""Справка с inline-кнопками: роли → команды роли → подробная справка по команде."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import perm_code, role_button, role_emoji
from ..core.permissions import HELP_LEVELS, SYSTEM_ROLES, node_matches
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
# Кнопок новых команд на странице роли (VK: не больше 10 кнопок в сообщении).
LEVEL_BUTTONS = 8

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
    "call": ["/зов", "/зов Все на сбор в 20:00", "/зов — ответом на сообщение", "/зов сетка ершовка Сбор в 20:00"],
    "conversations": ["/беседы"],
    "conversations.sync": ["/беседы синхрон"],
    "conversations.sync_all": ["/беседы синхрон все"],
    "conversations.test": ["/беседы тест 5"],
    "conversations.exit": ["/беседы выход 5"],
}


def _btn(label: str, uid: int, color: str = "secondary", **data) -> dict:
    return callback(label, {"t": "hp", "u": uid, **data}, color)


def _is_bot_owner_cmd(cmd: Command) -> bool:
    return cmd.permission.startswith("botowner.")


async def _level_info(bot: "Bot", peer_id: int) -> dict[str, tuple[int, set[str]]]:
    """Уровень -> (приоритет, права). В беседе — из БД (с учётом изменений), в ЛС — по умолчанию."""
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


def _home(uid: int, bot_owner: bool) -> tuple[str, dict]:
    lines = [
        "📖 Справка бота",
        "",
        "Выберите роль — покажу, какие команды ей доступны.",
        "У каждой роли видны все её команды, включая команды ролей с меньшим приоритетом.",
        "",
        "Подробно о команде: /хелп <команда>, например /хелп мут",
    ]
    # Зелёные: в тёмной теме ВК «основной» цвет белый, а синего нет — выбран зелёный.
    buttons = [_btn(role_button(key), uid, "positive", v="lvl", r=key, p=1)
               for key in HELP_LEVELS]
    if bot_owner:
        buttons.append(_btn("Владелец бота", uid, "negative", v="cat", c="botowner", p=1))
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return "\n".join(lines), inline(rows)


def _command_page(
    header: list[str], cmds: list[Command], page: int, uid: int, back: dict,
) -> tuple[str, dict]:
    pages = max(1, math.ceil(len(cmds) / PER_PAGE))
    page = min(max(1, page), pages)
    chunk = cmds[(page - 1) * PER_PAGE : page * PER_PAGE]
    lines = list(header)
    if pages > 1:
        lines[0] += f" (стр. {page}/{pages})"
    for cmd in chunk:
        line = cmd.primary + (f" {cmd.usage}" if cmd.usage else "")
        lines.append(f"{line} — {cmd.description}")
    if chunk:
        lines.append("\nНажмите на команду, чтобы узнать подробнее.")
    rows: list[list[dict]] = []
    for i in range(0, len(chunk), 2):
        rows.append([_btn(c.primary, uid, v="cmd", n=c.name, b=back, p=page) for c in chunk[i : i + 2]])
    nav = []
    if page > 1:
        nav.append(_btn("◀ Назад", uid, **{**back, "p": page - 1}))
    nav.append(_btn("☰ Роли", uid, "primary", v="home"))
    if page < pages:
        nav.append(_btn("Вперёд ▶", uid, **{**back, "p": page + 1}))
    rows.append(nav)
    return "\n".join(lines), inline(rows)


async def _level_view(bot: "Bot", peer_id: int, key: str, page: int, uid: int) -> tuple[str, dict]:
    """Все команды роли: сначала новые для неё, затем доступные с младших ролей."""
    by_level, priorities = await _level_commands(bot, peer_id)
    index = HELP_LEVELS.index(key)
    cmds = by_level[key]
    earlier: set[str] = set()
    for k in HELP_LEVELS[:index]:
        earlier |= {c.name for c in by_level[k]}
    new = [c for c in cmds if c.name not in earlier] if index else []
    rest = [c for c in cmds if c not in new]

    def fmt(cmd: Command) -> str:
        return f"{cmd.primary} — {cmd.description}"

    lines = [f"📖 {role_emoji(key)}{role_button(key)} — приоритет {priorities[key]}", f"Доступно команд: {len(cmds)}", ""]
    if key == "owner":
        lines += ["Все команды беседы без ограничений. Может назначать и снимать любые уровни.", ""]
    if new:
        lines.append("🆕 Новое у этой роли:")
        lines += [fmt(c) for c in new]
        lines.append("")
    if rest:
        lines.append("Также доступно:" if index else "Команды:")
        lines += [fmt(c) for c in rest]
    buttons = new[:LEVEL_BUTTONS]
    lines.append("\nПодробнее о команде: /хелп <команда>" + (" или кнопка ниже" if buttons else ""))

    back = {"v": "lvl", "r": key}
    rows = [
        [_btn(c.primary, uid, v="cmd", n=c.name, b=back, p=1) for c in buttons[i : i + 2]]
        for i in range(0, len(buttons), 2)
    ]
    rows.append([_btn("☰ Роли", uid, "primary", v="home")])
    return "\n".join(lines), inline(rows)


def _section(groups: dict[str, list[Command]], cat: str, page: int, uid: int) -> tuple[str, dict]:
    header = [f"📖 {CATEGORY_TITLES.get(cat, cat)}", ""]
    return _command_page(header, groups.get(cat, []), page, uid, {"v": "cat", "c": cat})


# Подсказки, которые видят только те, у кого есть дополнительное право (например, менять проекты).
MANAGE_HINTS: dict[str, tuple[str, list[str]]] = {
    "project": ("project.manage", [
        "/проект Форум https://forum.ershovka.online — добавить или изменить ссылку",
        "/проект Форум - — удалить",
        "/проект Форум цвет зелёный — цвет кнопки",
    ]),
}


def _manage_hint(cmd: Command, access) -> str:
    hint = MANAGE_HINTS.get(cmd.name)
    if hint is None or not access.can(hint[0]):
        return ""
    return "\n\nУправление:\n" + "\n".join(hint[1])


def _detail(cmd: Command, permission: str, uid: int, back: dict | None = None, page: int = 1) -> tuple[str, dict]:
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
    if back:
        nav.append(_btn("◀ Назад", uid, **{**back, "p": page}))
    nav.append(_btn("☰ Роли", uid, "primary", v="home"))
    return "\n".join(lines), inline([nav])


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


async def _botowner_groups(bot: "Bot", access) -> dict[str, list[Command]]:
    if not access.is_bot_owner:
        return {}
    return {"botowner": [c for c in bot.registry.commands.values() if _is_bot_owner_cmd(c)]}


async def cmd_help(ctx: Ctx) -> None:
    bot = ctx.bot
    assert ctx.access is not None
    if ctx.args:
        cmd = _find(bot, [a.lstrip("/") for a in ctx.args])
        if cmd is None or not _can_see(cmd, ctx.access):
            raise UserError("Такой команды нет. Список: /хелп")
        eff = await bot.effective_command(cmd, ctx.conv_id)
        level = await _min_level(bot, ctx.peer_id, cmd)
        back = {"v": "lvl", "r": level} if level else ({"v": "cat", "c": "botowner"} if _is_bot_owner_cmd(cmd) else None)
        text, keyboard = _detail(cmd, eff.permission, ctx.user_id, back, 1)
        text += _manage_hint(cmd, ctx.access)
        if level:
            text += f"\n\nДоступна с роли: {role_button(level)}"
        if not ctx.access.can(eff.permission):
            text += "\nУ вас пока нет доступа к этой команде."
    else:
        text, keyboard = _home(ctx.user_id, ctx.access.is_bot_owner)
    await ctx.reply(text, keyboard=keyboard)


async def on_help_button(bot: "Bot", event: dict, payload: dict) -> None:
    peer_id, user_id = int(event["peer_id"]), int(event["user_id"])
    event_id = event["event_id"]
    if int(payload.get("u", 0)) != user_id:
        await bot.vk.answer_event(event_id, user_id, peer_id, "Это чужая справка. Откройте свою: /хелп")
        return
    conv_id = peer_id if peer_id > PEER_OFFSET else None
    access = await bot.access.compute(conv_id, user_id)
    view = payload.get("v")
    page = int(payload.get("p", 1))
    if view == "lvl" and payload.get("r") in HELP_LEVELS:
        text, keyboard = await _level_view(bot, peer_id, str(payload["r"]), page, user_id)
    elif view == "cat" and payload.get("c") == "botowner" and access.is_bot_owner:
        text, keyboard = _section(await _botowner_groups(bot, access), "botowner", page, user_id)
    elif view == "cmd":
        cmd = bot.registry.commands.get(str(payload.get("n", "")))
        if cmd is None or not _can_see(cmd, access):
            await bot.vk.answer_event(event_id, user_id, peer_id, "Команда недоступна.")
            return
        eff = await bot.effective_command(cmd, conv_id)
        back = payload.get("b") if isinstance(payload.get("b"), dict) else None
        text, keyboard = _detail(cmd, eff.permission, user_id, back, page)
        text += _manage_hint(cmd, access)
        level = await _min_level(bot, peer_id, cmd)
        if level:
            text += f"\n\nДоступна с роли: {role_button(level)}"
    else:
        text, keyboard = _home(user_id, access.is_bot_owner)
    await bot.vk.answer_event(event_id, user_id, peer_id)
    await bot.vk.edit(peer_id, int(event["conversation_message_id"]), text, keyboard)


def register(bot: "Bot") -> None:
    command(bot, "help", ("help", "хелп", "помощь", "команды"), "help.view", cmd_help,
            "справка по командам и ролям", "[команда]", scope="any", cooldown=3)
    bot.callbacks["hp"] = lambda event, payload: on_help_button(bot, event, payload)
