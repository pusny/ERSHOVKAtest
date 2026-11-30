"""Администрирование беседы: /настройки, /команда, /закреп, /откреп, /скажи."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import perm_code, perm_from_input
from ..core.parsing import PERM_RE, safe_text
from ..core.settings import SPECS, display, parse_bool, resolve_key
from .common import command, log

if TYPE_CHECKING:
    from ..bot import Bot

PROTECTED_COMMANDS = {"cmd", "settings", "help"}
RESET_WORDS = {"reset", "сброс", "default", "стандарт", "по_умолчанию"}


async def cmd_settings(ctx: Ctx) -> None:
    bot = ctx.bot
    if not ctx.args:
        lines = ["Настройки беседы:"]
        for key, spec in SPECS.items():
            value = await bot.settings.get(ctx.peer_id, key)
            lines.append(f"• {spec.ru} = {display(spec, value)} — {spec.description}")
        lines.append("\nИзменить: /настройки <название> <значение>")
        lines.append("Сбросить: /настройки <название> сброс")
        lines.append("Пример: /настройки порог_варнов 5")
        lines.append("Команды: /настройки команда <команда> вкл/выкл")
        await ctx.reply("\n".join(lines))
        return

    ctx.require("settings.edit")
    name = ctx.args[0].lower()

    if name in ("command", "команда"):
        if len(ctx.args) != 3:
            raise UserError("Использование: /настройки команда <команда> вкл/выкл")
        await _toggle_command(ctx, ctx.args[1], parse_bool(ctx.args[2]))
        return

    key = resolve_key(name)
    if key is None:
        raise UserError(f"Неизвестная настройка «{name}». Список: /настройки")
    spec = SPECS[key]
    if len(ctx.args) < 2:
        value = await bot.settings.get(ctx.peer_id, key)
        await ctx.reply(f"{spec.ru} = {display(spec, value)}\n{spec.description}")
        return

    # Текстовые значения берём целиком, с переносами строк.
    raw = ctx.args_text.split(None, 1)[1] if spec.kind == "text" else " ".join(ctx.args[1:])
    if raw.strip().lower() in RESET_WORDS:
        value = await bot.settings.reset(ctx.peer_id, key)
        await log(ctx, None, {"key": key, "op": "reset"})
        await ctx.reply(f"Настройка «{spec.ru}» сброшена: {display(spec, value)}")
        return
    if spec.kind == "text":
        raw = safe_text(raw, spec.max_length)
    value = await bot.settings.set(ctx.peer_id, key, raw, ctx.user_id)
    await log(ctx, None, {"key": key, "value": str(value)[:200]})
    await ctx.reply(f"Настройка «{spec.ru}» = {display(spec, value)}")


async def _toggle_command(ctx: Ctx, name: str, enabled: bool) -> None:
    cmd = ctx.bot.registry.get(name)
    if cmd is None:
        raise UserError(f"Команда «{name}» не найдена.")
    if cmd.name in PROTECTED_COMMANDS and not enabled:
        raise UserError(f"Команду {cmd.primary} отключать нельзя.")
    await ctx.bot.repo.set_override(ctx.peer_id, cmd.name, "enabled", 1 if enabled else 0, ctx.user_id)
    await log(ctx, None, {"command": cmd.name, "enabled": enabled}, command="cmd.toggle")
    await ctx.reply(f"Команда {cmd.primary} {'включена' if enabled else 'отключена'} в этой беседе.")


CMD_USAGE = (
    "Использование:\n"
    "/команда список — изменённые команды в беседе\n"
    "/команда выкл <команда> — отключить команду\n"
    "/команда вкл <команда> — включить команду\n"
    "/команда право <команда> <право или стандарт> — какое право нужно для команды\n"
    "/команда пауза <команда> <секунды или стандарт> — пауза между вызовами\n"
    "/команда сброс <команда> — вернуть всё по умолчанию\n\n"
    "Пример: /команда выкл топ\nСписок прав: /списокправ"
)


async def cmd_cmd(ctx: Ctx) -> None:
    bot = ctx.bot
    sub = ctx.args[0].lower() if ctx.args else ""
    if sub in ("", "help", "помощь"):
        await ctx.reply(CMD_USAGE)
        return
    if sub in ("list", "список"):
        rows = await bot.repo.list_overrides(ctx.peer_id)
        if not rows:
            await ctx.reply("Изменённых команд нет — всё работает по умолчанию.")
            return
        lines = ["Изменённые команды:"]
        for r in rows:
            parts = []
            if r["enabled"] is not None:
                parts.append("включена" if r["enabled"] else "отключена")
            if r["permission_node"]:
                parts.append(f"право «{perm_code(r['permission_node'])}»")
            if r["cooldown_seconds"] is not None:
                parts.append(f"пауза {r['cooldown_seconds']} сек.")
            known = bot.registry.commands.get(r["command"])
            title = known.primary if known else "/" + r["command"]
            lines.append(f"• {title}: {', '.join(parts) or '—'}")
        await ctx.reply("\n".join(lines))
        return
    if len(ctx.args) < 2:
        raise UserError(CMD_USAGE)
    cmd = bot.registry.get(ctx.args[1])
    if cmd is None:
        raise UserError(f"Команда «{ctx.args[1]}» не найдена.")

    if sub in ("enable", "on", "вкл", "включить"):
        await _toggle_command(ctx, cmd.name, True)
    elif sub in ("disable", "off", "выкл", "отключить"):
        await _toggle_command(ctx, cmd.name, False)
    elif sub in ("perm", "право"):
        if len(ctx.args) != 3:
            raise UserError("Использование: /команда право <команда> <право или стандарт>")
        raw = ctx.args[2].lower()
        if cmd.name in PROTECTED_COMMANDS:
            raise UserError(f"Право команды {cmd.primary} менять нельзя.")
        if cmd.permission.startswith("botowner."):
            raise UserError("Права команд владельца бота не меняются.")
        if raw in RESET_WORDS:
            node = None
            await bot.repo.set_override(ctx.peer_id, cmd.name, "permission_node", None, ctx.user_id)
            await ctx.reply(f"Для {cmd.primary} восстановлено право по умолчанию: «{perm_code(cmd.permission)}».")
        else:
            node = perm_from_input(raw)
            if not PERM_RE.match(node) or node.startswith("botowner.") or "*" in node:
                raise UserError("Неизвестное право. Список: /списокправ")
            await bot.repo.set_override(ctx.peer_id, cmd.name, "permission_node", node, ctx.user_id)
            await ctx.reply(f"Для {cmd.primary} теперь нужно право «{perm_code(node)}».")
        await log(ctx, None, {"command": cmd.name, "perm": node}, command="cmd.perm")
    elif sub in ("cooldown", "кулдаун", "пауза"):
        if len(ctx.args) != 3:
            raise UserError("Использование: /команда пауза <команда> <секунды или стандарт>")
        raw = ctx.args[2].lower()
        if raw in RESET_WORDS:
            value = None
        elif raw.isdigit() and int(raw) <= 86400:
            value = int(raw)
        else:
            raise UserError("Пауза — число секунд от 0 до 86400 или «стандарт».")
        await bot.repo.set_override(ctx.peer_id, cmd.name, "cooldown_seconds", value, ctx.user_id)
        await log(ctx, None, {"command": cmd.name, "cooldown": value}, command="cmd.cooldown")
        shown = f"{value} сек." if value is not None else "по умолчанию"
        await ctx.reply(f"Пауза для {cmd.primary}: {shown}")
    elif sub in ("reset", "сброс"):
        await bot.repo.clear_override(ctx.peer_id, cmd.name)
        await log(ctx, None, {"command": cmd.name}, command="cmd.reset")
        await ctx.reply(f"Настройки команды {cmd.primary} сброшены.")
    else:
        raise UserError(CMD_USAGE)


async def cmd_pin(ctx: Ctx) -> None:
    reply = ctx.reply_message
    if not reply or not reply.get("conversation_message_id"):
        raise UserError("Ответьте командой /закреп на сообщение, которое нужно закрепить.")
    await ctx.bot.vk.pin(ctx.peer_id, int(reply["conversation_message_id"]))
    await log(ctx, reply.get("from_id"), {"cmid": reply["conversation_message_id"]})
    await ctx.reply("Сообщение закреплено.")


async def cmd_unpin(ctx: Ctx) -> None:
    await ctx.bot.vk.unpin(ctx.peer_id)
    await log(ctx, None)
    await ctx.reply("Сообщение откреплено.")


async def cmd_say(ctx: Ctx) -> None:
    text = ctx.args_text.strip()
    if not text:
        raise UserError("Использование: /скажи <текст>")
    await log(ctx, None, {"text": text[:200]})
    await ctx.reply(safe_text(text))


def register(bot: "Bot") -> None:
    adm = {"category": "admin"}
    command(bot, "settings", ("settings", "настройки", "сеттингс"), "settings.view", cmd_settings,
            "настройки беседы", "[название] [значение]",
            extra_perms=("settings.edit",), **adm)
    command(bot, "cmd", ("cmd", "команда"), "cmd.manage", cmd_cmd,
            "включить, отключить или настроить команду", "вкл/выкл/право/пауза/сброс <команда>", **adm)
    command(bot, "pin", ("pin", "закреп", "пин"), "pin.use", cmd_pin, "закрепить сообщение (ответом)",
            needs_bot_admin=True, **adm)
    command(bot, "unpin", ("unpin", "откреп", "анпин"), "pin.use", cmd_unpin, "открепить сообщение",
            needs_bot_admin=True, **adm)
    command(bot, "say", ("say", "скажи"), "say.use", cmd_say, "сообщение от имени бота", "<текст>",
            cooldown=5, **adm)
