"""Роли и права: /роль, /роли, /права, /админы, /списокправ."""
from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import (
    PERMISSIONS, ROLE_ALIASES, perm_code, perm_codes, perm_from_input, role_button, role_emoji, role_from_input, role_title,
)
from ..core.parsing import PERM_RE, ROLE_NAME_RE, clean_label, safe_text
from ..core.permissions import ALL_KNOWN_NODES, DEFAULT_CUSTOM_PRIORITY, SYSTEM_ROLES, VK_ADMIN_ROLE, is_given_role
from .common import check_hierarchy, command, log, mention
from ..vk import VKAPIError
from .netutil import access_in, network_report, network_targets, split_network

if TYPE_CHECKING:
    from ..bot import Bot

# В /админы попадают роли от этого приоритета (Хелпер и выше; Лидер фракции и Тестировщик — нет).
STAFF_MIN_PRIORITY = 20

SUB_CREATE = {"create", "создать"}
SUB_DELETE = {"delete", "удалить"}
SUB_PERM = {"perm", "право", "права"}
SUB_PRIORITY = {"priority", "приоритет"}
SUB_RESET = {"reset", "сброс"}
RESERVED = SUB_CREATE | SUB_DELETE | SUB_PERM | SUB_PRIORITY | SUB_RESET | set(ROLE_ALIASES)

USAGE = (
    "Использование:\n"
    "/роль <цель> <роль или приоритет> — выдать роль (например /роль @имя 55)\n"
    "/роль <цель> -<роль> — снять роль\n"
    "/роль <цель> <приоритет> <сетка> — выдать во всех беседах сетки (например /роль @имя 55 ершовка)\n"
    "/роль <цель> -<приоритет> <сетка> — снять во всех беседах сетки\n"
    "/роль создать <имя> [приоритет] [описание] — создать роль\n"
    "/роль удалить <имя> — удалить роль\n"
    "/роль право <роль> +<право> -<право> … — изменить права роли\n"
    "/роль приоритет <роль> <число> — приоритет роли\n"
    "/роль сброс <системная роль> — вернуть права и приоритет по умолчанию\n\n"
    "Роли и их приоритеты: /роли\n"
    "Пример: /роль @имя са\n"
    "Список прав: /списокправ"
)


def _can_manage_role(ctx: Ctx, role) -> None:
    assert ctx.access is not None
    if ctx.access.is_bot_owner:
        return
    if role["priority"] >= ctx.access.level:
        raise UserError(f"Роль «{role_title(role['name'])}» не ниже вашей — управлять ею нельзя.")


async def _find_role(repo, peer_id: int, token: str):
    """Роль по названию или по приоритету («30» — роль с приоритетом 30). Возвращает (роль, ошибка)."""
    token = token.strip()
    if token.isdigit():
        found = [r for r in await repo.list_roles(peer_id) if r["priority"] == int(token)]
        if not found:
            return None, f"Нет роли с приоритетом {token}. Список: /роли"
        if len(found) > 1:
            names = ", ".join(role_button(r["name"]) for r in found)
            return None, f"Приоритет {token} у нескольких ролей ({names}) — укажите название."
        return found[0], None
    role = await repo.get_role(peer_id, role_from_input(token))
    if role is None:
        return None, f"Роль «{token}» не найдена. Список: /роли"
    return role, None


async def _role_or_error(ctx: Ctx, name: str):
    role, error = await _find_role(ctx.bot.repo, ctx.peer_id, name)
    if role is None:
        raise UserError(error)
    return role


async def cmd_role(ctx: Ctx) -> None:
    sub = ctx.args[0].lower() if ctx.args else ""
    if sub in SUB_CREATE:
        await _create(ctx)
    elif sub in SUB_DELETE:
        await _delete(ctx)
    elif sub in SUB_PERM:
        await _perm(ctx)
    elif sub in SUB_PRIORITY:
        await _priority(ctx)
    elif sub in SUB_RESET:
        await _reset(ctx)
    elif not ctx.args and not ctx.reply_message:
        await ctx.reply(USAGE)
    else:
        await _grant_or_revoke(ctx)


async def _create(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) < 2:
        raise UserError("Использование: /роль создать <имя> [приоритет] [описание]")
    name = ctx.args[1].lower()
    if not ROLE_NAME_RE.match(name) or name.isdigit() or name in RESERVED or name in SYSTEM_ROLES:
        raise UserError(
            "Имя роли: 2–32 символа (буквы, цифры, _), не только цифры, "
            "не служебное слово и не имя системной роли."
        )
    assert ctx.access is not None
    max_priority = 999 if ctx.access.is_bot_owner else ctx.access.level - 1
    if max_priority < 1:
        raise UserError("Недостаточный уровень для создания ролей.")

    # Необязательный приоритет — число сразу после имени: /роль создать хелпер 65 Помощник
    if len(ctx.args) >= 3 and ctx.args[2].isdigit():
        priority = int(ctx.args[2])
        if not 1 <= priority <= max_priority:
            raise UserError(f"Приоритет должен быть от 1 до {max_priority} (ниже вашего приоритета).")
        description = safe_text(ctx.rest(3), 200)
    else:
        priority = min(DEFAULT_CUSTOM_PRIORITY, max_priority)
        description = safe_text(ctx.rest(2), 200)
    try:
        await ctx.bot.repo.create_role(ctx.peer_id, name, description, priority, ctx.user_id)
    except sqlite3.IntegrityError as exc:
        raise UserError(f"Роль «{name}» уже существует.") from exc
    await log(ctx, None, {"op": "create", "role": name, "priority": priority}, command="role.create")
    await ctx.reply(
        f"Роль «{name}» создана (приоритет {priority}, прав пока нет).\n"
        f"Добавьте права: /роль право {name} +<право>\nСписок прав: /списокправ"
    )


async def _delete(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) != 2:
        raise UserError("Использование: /роль удалить <имя>")
    role = await _role_or_error(ctx, ctx.args[1])
    if role["is_system"]:
        raise UserError("Системные роли удалить нельзя.")
    _can_manage_role(ctx, role)
    await ctx.bot.repo.delete_role(role["id"])
    await log(ctx, None, {"op": "delete", "role": role["name"]}, command="role.delete")
    await ctx.reply(f"Роль «{role['name']}» удалена и снята со всех участников.")


async def _perm(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) < 3:
        raise UserError("Использование: /роль право <роль> +<право> -<право> …\nСписок прав: /списокправ")
    role = await _role_or_error(ctx, ctx.args[1])
    if role["name"] == "owner":
        raise UserError("Права роли «Владелец проекта» не изменяются (у неё все права).")
    _can_manage_role(ctx, role)
    assert ctx.access is not None
    added, removed, errors = [], [], []
    for sign, raw in _split_perm_args(ctx.args[2:]):
        token = f"{sign}{raw}"
        node = perm_from_input(raw) if raw else ""
        if sign not in ("+", "-") or not node:
            errors.append(f"«{token}» — ожидается +право или -право")
            continue
        if not PERM_RE.match(node):
            errors.append(f"«{raw}» — неизвестное право (см. /списокправ)")
            continue
        if node.startswith("botowner."):
            errors.append(f"«{raw}» — право только владельца бота")
            continue
        if sign == "+":
            wildcard = node == "*" or node.endswith(".*")
            allowed = ctx.access.is_bot_owner or ("*" in ctx.access.perms if wildcard else ctx.access.can(node))
            if not allowed:
                errors.append(f"«{raw}» — нельзя выдать право, которого нет у вас")
                continue
            if node not in ALL_KNOWN_NODES and "*" not in node:
                errors.append(f"«{raw}» — неизвестное право (см. /списокправ)")
                continue
            if await ctx.bot.repo.add_role_perm(role["id"], node):
                added.append(perm_code(node))
        else:
            if await ctx.bot.repo.remove_role_perm(role["id"], node):
                removed.append(perm_code(node))
    await log(ctx, None, {"role": role["name"], "added": added, "removed": removed}, command="role.perm")
    lines = [f"Права роли «{role_title(role['name'])}» обновлены."]
    if added:
        lines.append("Добавлены: " + ", ".join(added))
    if removed:
        lines.append("Удалены: " + ", ".join(removed))
    if not added and not removed and not errors:
        lines.append("Изменений нет.")
    if errors:
        lines.append("Ошибки: " + "; ".join(errors))
    await ctx.reply("\n".join(lines))


def _split_perm_args(tokens: list[str]) -> list[tuple[str, str]]:
    """«+выдача ролей -бан» -> [("+", "выдача ролей"), ("-", "бан")].

    Слово без + или - в начале продолжает название предыдущего права.
    """
    items: list[tuple[str, list[str]]] = []
    for token in tokens:
        if token[:1] in ("+", "-"):
            items.append((token[:1], [token[1:]] if token[1:] else []))
        elif items:
            items[-1][1].append(token)
        else:
            items.append(("", [token]))
    return [(sign, " ".join(words)) for sign, words in items]


async def _priority(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) != 3 or not ctx.args[2].isdigit():
        raise UserError("Использование: /роль приоритет <роль> <число 1–999>")
    role = await _role_or_error(ctx, ctx.args[1])
    if role["is_system"]:
        raise UserError("Приоритет системных ролей не изменяется.")
    _can_manage_role(ctx, role)
    value = int(ctx.args[2])
    assert ctx.access is not None
    if not 1 <= value <= 999 or (not ctx.access.is_bot_owner and value >= ctx.access.level):
        raise UserError(f"Приоритет должен быть от 1 до {min(999, ctx.access.level - 1)}.")
    await ctx.bot.repo.set_role_priority(role["id"], value)
    await log(ctx, None, {"role": role["name"], "priority": value}, command="role.priority")
    await ctx.reply(f"Приоритет роли «{role['name']}» — {value}.")


async def _reset(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) < 2:
        raise UserError("Использование: /роль сброс <системная роль>")
    role = await _role_or_error(ctx, " ".join(ctx.args[1:]))
    if role["name"] not in SYSTEM_ROLES:
        raise UserError("Сбросить можно только системную роль. Список: /роли")
    _can_manage_role(ctx, role)
    priority, description, perms = SYSTEM_ROLES[role["name"]]
    # Возвращаем и права, и уровень: так роль, созданная вручную с таким же именем,
    # становится полноценной системной.
    await ctx.bot.repo.make_system_role(role["id"], priority, description)
    await ctx.bot.repo.replace_role_perms(role["id"], perms)
    await log(ctx, None, {"role": role["name"]}, command="role.reset")
    await ctx.reply(f"Роль «{role_title(role['name'])}» сброшена по умолчанию: приоритет {priority}, стандартные права.")


async def _trailing_network(ctx: Ctx, args: list[str]) -> tuple[list[str], str | None]:
    """«/роль @имя 55 ершовка»: последнее слово — сетка, если это не часть названия роли.

    Сначала пробуем всё как роль («главный следящий»), и только если такой роли нет,
    а последнее слово — существующая сетка, а остальное — роль, выдаём по сетке.
    """
    if len(args) < 2:
        return args, None
    whole = " ".join(args).lower().strip("-").strip()
    role, _ = await _find_role(ctx.bot.repo, ctx.peer_id, whole)
    if role is not None:
        return args, None
    if await ctx.bot.repo.get_network_by_name(args[-1]) is None:
        return args, None
    rest = " ".join(args[:-1]).lower().strip("-").strip()
    role, _ = await _find_role(ctx.bot.repo, ctx.peer_id, rest)
    if role is None:
        return args, None
    return args[:-1], args[-1]


async def _apply_role(bot, peer_id: int, target: int, role, by: int, revoke: bool) -> tuple[bool, list]:
    """Выдаёт или снимает роль. У участника одна роль: новая заменяет прежние (как в чат-менеджерах).

    Возвращает (изменилось ли что-то, прежние роли участника без этой).
    """
    repo = bot.repo
    current = list(await repo.user_roles(peer_id, target))
    others = [r for r in current if r["id"] != role["id"]]
    if revoke:
        return await repo.revoke_role(peer_id, target, role["id"]), others
    same = [r for r in current if r["id"] == role["id"]]
    if same and not others and is_given_role(same[0]):
        return False, []
    for r in others:
        await repo.revoke_role(peer_id, target, r["id"])
    if same and not is_given_role(same[0]):
        # «Пользователь», который бот поставил сам, становится выданным: важнее админки беседы ВК.
        await repo.revoke_role(peer_id, target, role["id"])
        same = []
    if not same:
        await repo.grant_role(peer_id, target, role["id"], by)
    return True, others


def _role_change_text(who: str, role, previous: list, revoke: bool) -> str:
    title = role_title(role["name"])
    if revoke:
        return f"Роль «{title}» снята с {who}. Теперь: {role_emoji('member')}{role_button('member')}."
    previous = [r for r in previous if r["name"] != "member"]
    if not previous:
        return f"{who} получает роль «{title}»."
    old = max(previous, key=lambda r: r["priority"])
    arrow, verb = ("⬆️", "повышен(а)") if role["priority"] > old["priority"] else ("⬇️", "понижен(а)")
    return (f"{arrow} {who} {verb}: {role_emoji(old['name'])}{role_button(old['name'])} → "
            f"{role_emoji(role['name'])}{role_button(role['name'])}.")


async def _grant_or_revoke(ctx: Ctx) -> None:
    target = ctx.take_target()
    args, network_name = split_network(ctx.args)
    if not args:
        raise UserError(USAGE)
    if network_name is None:
        args, network_name = await _trailing_network(ctx, args)
    # Название может быть из нескольких слов («спец администратор») или приоритетом («30»).
    token = " ".join(args).lower()
    revoke = token.startswith("-") or token.endswith("-")
    name = token.strip("-").strip()
    if network_name:
        await _grant_or_revoke_network(ctx, target, name, revoke, network_name)
        return
    role = await _role_or_error(ctx, name)
    _can_manage_role(ctx, role)
    await check_hierarchy(ctx, target)
    who = await mention(ctx, target)
    title = role_title(role["name"])
    if not revoke:
        await ctx.bot.users.ensure([target])
    changed, previous = await _apply_role(ctx.bot, ctx.peer_id, target, role, ctx.user_id, revoke)
    if not changed:
        raise UserError(f"У {who} нет роли «{title}»." if revoke else f"У {who} уже есть роль «{title}».")
    await log(ctx, target, {"role": role["name"], "op": "revoke" if revoke else "grant",
                            "previous": [r["name"] for r in previous]},
              command="role.revoke" if revoke else "role.grant")
    await ctx.reply(_role_change_text(who, role, previous, revoke))


async def _grant_or_revoke_network(ctx: Ctx, target: int, name: str, revoke: bool, network_name: str) -> None:
    """Глобальная роль: выдать/снять во всех беседах сетки, где у автора хватает прав.

    В каждой беседе сетки (кроме текущей) бот пишет, кому и какая роль выдана и кем.
    """
    bot = ctx.bot
    network, peers = await network_targets(ctx, network_name)
    if target in bot.config.bot_owner_ids or target <= 0:
        raise UserError("Этому пользователю роль так не выдать.")
    await bot.users.ensure([target])
    done, skipped, title = 0, [], name
    for peer in peers:
        conv = await bot.repo.get_conversation(peer)
        label = (conv["title"] if conv and conv["title"] else str(peer))[:30]
        access = await access_in(bot, peer, ctx.user_id)
        if not access.can("roles.manage"):
            skipped.append(f"{label}: нет права выдавать роли")
            continue
        role, error = await _find_role(bot.repo, peer, name)
        if role is None:
            skipped.append(f"{label}: {error.split('. ')[0]}")
            continue
        title = role_title(role["name"])
        if not access.is_bot_owner:
            if role["priority"] >= access.level:
                skipped.append(f"{label}: роль не ниже вашей")
                continue
            if target != ctx.user_id and await bot.access.level_of(peer, target) >= access.level:
                skipped.append(f"{label}: у пользователя роль не ниже вашей")
                continue
        changed, previous = await _apply_role(bot, peer, target, role, ctx.user_id, revoke)
        if not changed:
            skipped.append(f"{label}: {'роли и так нет' if revoke else 'роль уже есть'}")
            continue
        done += 1
        await bot.repo.log_action(peer, ctx.user_id, target, "role.network",
                                  {"role": role["name"], "revoke": revoke, "network": network["name"],
                                   "previous": [r["name"] for r in previous]}, "ok")
        if peer != ctx.peer_id:
            who_here = await bot.users.mention(peer, target)
            by_here = await bot.users.mention(peer, ctx.user_id)
            text = (f"🌐 По сетке «{network['name']}»:\n"
                    f"{_role_change_text(who_here, role, previous, revoke)}\n"
                    f"{'Снял(а)' if revoke else 'Выдал(а)'}: {by_here}")
            try:
                await bot.vk.send(peer, text, dedup_key=f"netrole:{ctx.peer_id}:{ctx.cmid}:{peer}")
            except VKAPIError:
                pass
    who = await mention(ctx, target)
    action = f"Роль «{title}» {'снята с' if revoke else 'выдана'} {who}"
    await ctx.reply(network_report(action, network["name"], done, len(peers), skipped))


async def cmd_roles(ctx: Ctx) -> None:
    """Без аргумента — короткий список ролей; с ролью — её права: /роли га."""
    repo = ctx.bot.repo
    if ctx.args:
        role = await _role_or_error(ctx, " ".join(ctx.args))
        perms = (await repo.role_perms([role["id"]]))[role["id"]]
        codes = perm_codes(perms)
        lines = [
            f"{role_emoji(role['name'])}{role_button(role['name'])} — приоритет {role['priority']}",
            role["description"] or "без описания",
            "",
            "Права: " + (", ".join(codes) if codes else "нет"),
            "\nОписание прав: /списокправ",
        ]
        await ctx.reply("\n".join(lines))
        return
    roles = await repo.list_roles(ctx.peer_id)
    lines = ["Роли беседы:", ""]
    for r in roles:
        lines.append(f"{role_emoji(r['name'])}{role_button(r['name'])} — приоритет {r['priority']}")
    lines.append("\nПрава роли: /роли <роль>, например /роли га")
    await ctx.reply("\n".join(lines))


async def cmd_perms(ctx: Ctx) -> None:
    lines = ["Права (используются в /роль право):", "все — все права"]
    for node, code, title in PERMISSIONS:
        if node.startswith("botowner."):
            continue
        lines.append(f"{code} — {title}")
    lines.append("\nГруппы: модерация.*, ники.*, роли.*, сетки.*, проекты.*, настройки.*, статистика.*")
    lines.append("Пример: /роль право модератор +бан +список банов -варн")
    await ctx.reply("\n".join(lines))


async def cmd_rights(ctx: Ctx) -> None:
    bot = ctx.bot
    target = ctx.take_target(required=False) or ctx.user_id
    if target != ctx.user_id:
        ctx.require("rights.other")
    rows = await bot.repo.user_roles_everywhere(target)
    owned = await bot.repo.conversations_owned_by(target)
    grouped: dict[int, tuple[str, list[str]]] = {}
    for r in rows:
        title = r["title"] or f"Беседа {r['conversation_id']}"
        grouped.setdefault(r["conversation_id"], (title, []))[1].append(role_title(r["name"]))
    for c in owned:
        title = c["title"] or f"Беседа {c['id']}"
        entry = grouped.setdefault(c["id"], (title, []))
        if role_title("owner") not in entry[1]:
            entry[1].insert(0, role_title("owner"))
    lines = [f"Роли {await bot.users.mention(ctx.conv_id, target)}:"]
    if target in bot.config.bot_owner_ids:
        lines.append("★ Глобальный владелец бота — все права во всех беседах.")
    if not grouped:
        lines.append("Ролей нет.")
    for peer_id, (title, names) in sorted(grouped.items()):
        lines.append(f"• {title} (ID {peer_id}): {', '.join(names)}")
    await ctx.reply("\n".join(lines))


async def cmd_staff(ctx: Ctx) -> None:
    """«Никита Романов - 🥑Владелец»: у каждого — его самая высокая роль, от старших к младшим."""
    bot = ctx.bot
    repo = bot.repo
    conv = await repo.get_conversation(ctx.peer_id)
    if conv and conv["bot_is_admin"]:
        await bot.admin.check(ctx.peer_id, notify=False)

    best: dict[int, tuple[int, str]] = {}

    def offer(uid: int, priority: int, name: str) -> None:
        if uid > 0 and (uid not in best or priority > best[uid][0]):
            best[uid] = (priority, name)

    if conv and conv["bot_owner_user_id"]:
        offer(conv["bot_owner_user_id"], SYSTEM_ROLES["owner"][0], "owner")
    for r in await repo.role_holders(ctx.peer_id, STAFF_MIN_PRIORITY):
        offer(r["user_id"], r["priority"], r["name"])
    if await bot.settings.get(ctx.peer_id, "vk_admin_has_admin_role"):
        vk_role = await repo.get_role(ctx.peer_id, VK_ADMIN_ROLE)
        with_role = {r["user_id"] for r in await repo.role_holders(ctx.peer_id, 0) if is_given_role(r)}
        for uid in await repo.vk_admins(ctx.peer_id):
            # Выданная роль важнее, даже «Пользователь»; без неё — «Админ беседы» (права как у СА).
            if uid > 0 and uid not in best and uid not in with_role:
                best[uid] = (vk_role["priority"] if vk_role else SYSTEM_ROLES[VK_ADMIN_ROLE][0], "vk_admin")

    if not best:
        await ctx.reply("Админов в беседе пока нет.")
        return
    await bot.users.ensure(best.keys())
    users = await repo.get_users(best.keys())
    ordered = sorted(best.items(), key=lambda item: (-item[1][0], item[0]))
    lines = ["Админы беседы", ""]
    for uid, (_, role_name) in ordered:
        user = users.get(uid)
        name = clean_label(user["display_name"]) if user and user["display_name"] else f"id{uid}"
        lines.append(f"[id{uid}|{name}] - {role_emoji(role_name)}{role_button(role_name)}")
    await ctx.reply("\n".join(lines))


def register(bot: "Bot") -> None:
    command(bot, "role", ("role", "роль"), "roles.manage", cmd_role,
            "выдать или снять роль; создать, удалить, право, приоритет, сброс", "<цель> <роль или приоритет> [сетка]",
            category="admin", extra_perms=("roles.edit",))
    command(bot, "roles", ("roles", "роли"), "roles.view", cmd_roles, "роли беседы; права роли — /роли <роль>",
            "[роль]", cooldown=3)
    command(bot, "perms", ("perms", "списокправ", "праваролей"), "roles.edit", cmd_perms,
            "все права с описанием", cooldown=3)
    command(bot, "rights", ("rights", "права"), "rights.view", cmd_rights,
            "роли пользователя во всех беседах", "[цель]", scope="any", cooldown=3, extra_perms=("rights.other",))
    command(bot, "staff", ("staff", "админы", "инфо админы", "стафф"), "staff.view", cmd_staff,
            "администрация беседы", cooldown=5)
