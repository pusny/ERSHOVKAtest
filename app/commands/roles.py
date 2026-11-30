"""Роли и права: /role, /roles, /rights, /staff."""
from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import PERM_RE, ROLE_NAME_RE, safe_text
from ..core.permissions import ALL_KNOWN_NODES, DEFAULT_CUSTOM_PRIORITY, SYSTEM_ROLES
from .common import check_hierarchy, command, log, mention

if TYPE_CHECKING:
    from ..bot import Bot

SUB_CREATE = {"create", "создать"}
SUB_DELETE = {"delete", "удалить"}
SUB_PERM = {"perm", "право", "права"}
SUB_PRIORITY = {"priority", "приоритет"}
SUB_RESET = {"reset", "сброс"}
RESERVED = SUB_CREATE | SUB_DELETE | SUB_PERM | SUB_PRIORITY | SUB_RESET

USAGE = (
    "Использование:\n"
    "/role <цель> <роль> — выдать роль\n"
    "/role <цель> -<роль> (или <роль>-) — снять роль\n"
    "/role create <имя> <описание> — создать роль\n"
    "/role delete <имя> — удалить роль\n"
    "/role perm <роль> +<право> -<право> … — изменить права роли\n"
    "/role priority <роль> <число> — приоритет (уровень) роли\n"
    "/role reset <системная роль> — вернуть права по умолчанию"
)


def _can_manage_role(ctx: Ctx, role) -> None:
    assert ctx.access is not None
    if ctx.access.is_bot_owner:
        return
    if role["priority"] >= ctx.access.level:
        raise UserError(f"Роль «{role['name']}» не ниже вашей — управлять ею нельзя.")


async def _role_or_error(ctx: Ctx, name: str):
    role = await ctx.bot.repo.get_role(ctx.peer_id, name.lower())
    if role is None:
        raise UserError(f"Роль «{name}» не найдена. Список: /roles")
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
        raise UserError("Использование: /role create <имя> <описание>")
    name = ctx.args[1].lower()
    if not ROLE_NAME_RE.match(name) or name in RESERVED:
        raise UserError("Имя роли: 2–32 символа (буквы, цифры, _), не служебное слово.")
    description = safe_text(ctx.rest(2), 200)
    assert ctx.access is not None
    priority = DEFAULT_CUSTOM_PRIORITY
    if not ctx.access.is_bot_owner and priority >= ctx.access.level:
        priority = ctx.access.level - 1
    if priority < 1:
        raise UserError("Недостаточный уровень для создания ролей.")
    try:
        await ctx.bot.repo.create_role(ctx.peer_id, name, description, priority, ctx.user_id)
    except sqlite3.IntegrityError as exc:
        raise UserError(f"Роль «{name}» уже существует.") from exc
    await log(ctx, None, {"op": "create", "role": name, "priority": priority}, command="role.create")
    await ctx.reply(
        f"Роль «{name}» создана (приоритет {priority}, прав пока нет).\n"
        f"Добавьте права: /role perm {name} +<право>"
    )


async def _delete(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) != 2:
        raise UserError("Использование: /role delete <имя>")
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
        raise UserError("Использование: /role perm <роль> +<право> -<право> …")
    role = await _role_or_error(ctx, ctx.args[1])
    if role["name"] == "owner":
        raise UserError("Права роли owner не изменяются (у неё все права).")
    _can_manage_role(ctx, role)
    assert ctx.access is not None
    added, removed, errors = [], [], []
    for token in ctx.args[2:]:
        sign, node = token[:1], token[1:].lower()
        if sign not in "+-" or not node or not PERM_RE.match(node):
            errors.append(f"«{token}» — ожидается +право или -право")
            continue
        if node.startswith("botowner."):
            errors.append(f"«{node}» — право только владельца бота")
            continue
        if sign == "+":
            wildcard = node == "*" or node.endswith(".*")
            allowed = ctx.access.is_bot_owner or ("*" in ctx.access.perms if wildcard else ctx.access.can(node))
            if not allowed:
                errors.append(f"«{node}» — нельзя выдать право, которого нет у вас")
                continue
            if await ctx.bot.repo.add_role_perm(role["id"], node):
                added.append(node)
        else:
            if await ctx.bot.repo.remove_role_perm(role["id"], node):
                removed.append(node)
    await log(ctx, None, {"role": role["name"], "added": added, "removed": removed}, command="role.perm")
    lines = [f"Права роли «{role['name']}» обновлены."]
    if added:
        lines.append("Добавлены: " + ", ".join(added))
    if removed:
        lines.append("Удалены: " + ", ".join(removed))
    if errors:
        lines.append("Ошибки: " + "; ".join(errors))
    unknown = [n for n in added if n not in ALL_KNOWN_NODES and "*" not in n]
    if unknown:
        lines.append("Внимание, неизвестные права (опечатка?): " + ", ".join(unknown))
    await ctx.reply("\n".join(lines))


async def _priority(ctx: Ctx) -> None:
    ctx.require("roles.edit")
    if len(ctx.args) != 3 or not ctx.args[2].isdigit():
        raise UserError("Использование: /role priority <роль> <число 1–999>")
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
    if len(ctx.args) != 2:
        raise UserError("Использование: /role reset <системная роль>")
    role = await _role_or_error(ctx, ctx.args[1])
    if role["name"] not in SYSTEM_ROLES:
        raise UserError("Сбросить можно только системную роль (owner, admin, moderator, member).")
    _can_manage_role(ctx, role)
    await ctx.bot.repo.replace_role_perms(role["id"], SYSTEM_ROLES[role["name"]][2])
    await log(ctx, None, {"role": role["name"]}, command="role.reset")
    await ctx.reply(f"Права роли «{role['name']}» сброшены к значениям по умолчанию.")


async def _grant_or_revoke(ctx: Ctx) -> None:
    target = ctx.take_target()
    if len(ctx.args) != 1:
        raise UserError(USAGE)
    token = ctx.args[0].lower()
    revoke = token.startswith("-") or token.endswith("-")
    name = token.strip("-")
    role = await _role_or_error(ctx, name)
    _can_manage_role(ctx, role)
    await check_hierarchy(ctx, target)
    repo = ctx.bot.repo
    who = await mention(ctx, target)
    if revoke:
        if not await repo.revoke_role(ctx.peer_id, target, role["id"]):
            raise UserError(f"У {who} нет роли «{role['name']}».")
        await log(ctx, target, {"role": role["name"], "op": "revoke"}, command="role.revoke")
        await ctx.reply(f"Роль «{role['name']}» снята с {who}.")
    else:
        await ctx.bot.users.ensure([target])
        if not await repo.grant_role(ctx.peer_id, target, role["id"], ctx.user_id):
            raise UserError(f"У {who} уже есть роль «{role['name']}».")
        await log(ctx, target, {"role": role["name"], "op": "grant"}, command="role.grant")
        await ctx.reply(f"{who} получает роль «{role['name']}».")


async def cmd_roles(ctx: Ctx) -> None:
    repo = ctx.bot.repo
    roles = await repo.list_roles(ctx.peer_id)
    perms = await repo.role_perms([r["id"] for r in roles])
    lines = ["Роли беседы:"]
    for r in roles:
        tag = " [системная]" if r["is_system"] else ""
        lines.append(f"\n• {r['name']} (приоритет {r['priority']}){tag} — {r['description'] or 'без описания'}")
        nodes = sorted(perms.get(r["id"], set()))
        lines.append("  Права: " + (", ".join(nodes) if nodes else "нет"))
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
        grouped.setdefault(r["conversation_id"], (title, []))[1].append(r["name"])
    for c in owned:
        title = c["title"] or f"Беседа {c['id']}"
        entry = grouped.setdefault(c["id"], (title, []))
        if "owner" not in entry[1]:
            entry[1].insert(0, "owner")
    lines = [f"Роли {await bot.users.mention(ctx.conv_id, target)}:"]
    if target in bot.config.bot_owner_ids:
        lines.append("★ Глобальный владелец бота — все права во всех беседах.")
    if not grouped:
        lines.append("Ролей нет.")
    for peer_id, (title, names) in sorted(grouped.items()):
        lines.append(f"• {title} (ID {peer_id}): {', '.join(names)}")
    await ctx.reply("\n".join(lines))


async def cmd_staff(ctx: Ctx) -> None:
    bot = ctx.bot
    repo = bot.repo
    conv = await repo.get_conversation(ctx.peer_id)
    if conv and conv["bot_is_admin"]:
        await bot.admin.check(ctx.peer_id, notify=False)
    entries: dict[int, list[str]] = {}
    if conv and conv["bot_owner_user_id"]:
        entries.setdefault(conv["bot_owner_user_id"], []).append("владелец в боте")
    for uid in await repo.vk_admins(ctx.peer_id):
        entries.setdefault(uid, []).append("VK-админ")
    for r in await repo.role_holders(ctx.peer_id, 50):
        label = r["name"]
        if label not in entries.setdefault(r["user_id"], []):
            entries[r["user_id"]].append(label)
    if not entries:
        await ctx.reply("Администрация беседы не найдена.")
        return
    names = await bot.users.mentions(ctx.peer_id, entries.keys())
    lines = ["Администрация беседы:"] + [f"• {names[uid]} — {', '.join(tags)}" for uid, tags in entries.items()]
    if not (conv and conv["bot_is_admin"]):
        lines.append("\n(Без прав администратора бот не видит актуальный список VK-админов.)")
    await ctx.reply("\n".join(lines))


def register(bot: "Bot") -> None:
    command(bot, "role", ("role", "роль"), "roles.manage", cmd_role,
            "выдать/снять роль; create/delete/perm/priority/reset", "<цель> <роль|-роль>",
            category="admin", extra_perms=("roles.edit",))
    command(bot, "roles", ("roles", "роли"), "roles.view", cmd_roles, "роли беседы и их права", cooldown=3)
    command(bot, "rights", ("rights", "права"), "rights.view", cmd_rights,
            "роли пользователя во всех беседах", "[цель]", scope="any", cooldown=3, extra_perms=("rights.other",))
    command(bot, "staff", ("staff", "инфо админы", "стафф", "админы"), "staff.view", cmd_staff,
            "администрация беседы", cooldown=5)
