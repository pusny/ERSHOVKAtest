"""Администрирование беседы: /settings, /cmd, /pin, /unpin, /say."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import PERM_RE, safe_text
from ..core.settings import SPECS, display, parse_bool
from .common import command, log

if TYPE_CHECKING:
    from ..bot import Bot

PROTECTED_COMMANDS = {"cmd", "settings", "help"}


async def cmd_settings(ctx: Ctx) -> None:
    bot = ctx.bot
    if not ctx.args:
        lines = ["Настройки беседы (ключ — значение):"]
        for key, spec in SPECS.items():
            value = await bot.settings.get(ctx.peer_id, key)
            lines.append(f"• {key} = {display(spec, value)} — {spec.description}")
        lines.append("\nИзменить: /settings <ключ> <значение>; сбросить: /settings <ключ> reset")
        lines.append("Команды: /settings command <команда> on|off")
        await ctx.reply("\n".join(lines))
        return

    ctx.require("settings.edit")
    key = ctx.args[0].lower()

    if key in ("command", "команда"):
        if len(ctx.args) != 3:
            raise UserError("Использование: /settings command <команда> on|off")
        await _toggle_command(ctx, ctx.args[1], parse_bool(ctx.args[2]))
        return

    if key not in SPECS:
        raise UserError(f"Неизвестная настройка «{key}». Список: /settings")
    spec = SPECS[key]
    if len(ctx.args) < 2:
        value = await bot.settings.get(ctx.peer_id, key)
        await ctx.reply(f"{key} = {display(spec, value)}\n{spec.description}")
        return

    # Текстовые значения берём целиком, с переносами строк.
    raw = ctx.args_text.split(None, 1)[1] if spec.kind == "text" else " ".join(ctx.args[1:])
    if raw.strip().lower() in ("reset", "сброс", "default"):
        value = await bot.settings.reset(ctx.peer_id, key)
        await log(ctx, None, {"key": key, "op": "reset"})
        await ctx.reply(f"Настройка «{key}» сброшена: {display(spec, value)}")
        return
    if spec.kind == "text":
        raw = safe_text(raw, spec.max_length)
    value = await bot.settings.set(ctx.peer_id, key, raw, ctx.user_id)
    await log(ctx, None, {"key": key, "value": str(value)[:200]})
    await ctx.reply(f"Настройка «{key}» = {display(spec, value)}")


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
    "/cmd list — настройки команд в беседе\n"
    "/cmd enable|disable <команда>\n"
    "/cmd perm <команда> <право|default> — сменить право доступа\n"
    "/cmd cooldown <команда> <сек|default>\n"
    "/cmd reset <команда> — сбросить все переопределения"
)


async def cmd_cmd(ctx: Ctx) -> None:
    bot = ctx.bot
    sub = ctx.args[0].lower() if ctx.args else ""
    if sub in ("", "help"):
        await ctx.reply(CMD_USAGE)
        return
    if sub in ("list", "список"):
        rows = await bot.repo.list_overrides(ctx.peer_id)
        if not rows:
            await ctx.reply("Переопределений команд нет — действуют значения по умолчанию.")
            return
        lines = ["Переопределения команд:"]
        for r in rows:
            parts = []
            if r["enabled"] is not None:
                parts.append("вкл" if r["enabled"] else "выкл")
            if r["permission_node"]:
                parts.append(f"право {r['permission_node']}")
            if r["cooldown_seconds"] is not None:
                parts.append(f"кулдаун {r['cooldown_seconds']} с")
            lines.append(f"• /{r['command']}: {', '.join(parts) or '—'}")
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
            raise UserError("Использование: /cmd perm <команда> <право|default>")
        node = ctx.args[2].lower()
        if cmd.name in PROTECTED_COMMANDS:
            raise UserError(f"Право команды {cmd.primary} менять нельзя.")
        if cmd.permission.startswith("botowner."):
            raise UserError("Права команд владельца бота не переопределяются.")
        if node == "default":
            await bot.repo.set_override(ctx.peer_id, cmd.name, "permission_node", None, ctx.user_id)
            await ctx.reply(f"Для {cmd.primary} восстановлено право по умолчанию: {cmd.permission}.")
        else:
            if not PERM_RE.match(node) or node.startswith("botowner.") or "*" in node:
                raise UserError("Некорректное право.")
            await bot.repo.set_override(ctx.peer_id, cmd.name, "permission_node", node, ctx.user_id)
            await ctx.reply(f"Для {cmd.primary} теперь требуется право «{node}».")
        await log(ctx, None, {"command": cmd.name, "perm": node}, command="cmd.perm")
    elif sub in ("cooldown", "кулдаун"):
        if len(ctx.args) != 3:
            raise UserError("Использование: /cmd cooldown <команда> <сек|default>")
        raw = ctx.args[2].lower()
        if raw == "default":
            value = None
        elif raw.isdigit() and int(raw) <= 86400:
            value = int(raw)
        else:
            raise UserError("Кулдаун — число секунд от 0 до 86400 или default.")
        await bot.repo.set_override(ctx.peer_id, cmd.name, "cooldown_seconds", value, ctx.user_id)
        await log(ctx, None, {"command": cmd.name, "cooldown": value}, command="cmd.cooldown")
        await ctx.reply(f"Кулдаун {cmd.primary}: {value if value is not None else 'по умолчанию'}.")
    elif sub in ("reset", "сброс"):
        await bot.repo.clear_override(ctx.peer_id, cmd.name)
        await log(ctx, None, {"command": cmd.name}, command="cmd.reset")
        await ctx.reply(f"Настройки команды {cmd.primary} сброшены.")
    else:
        raise UserError(CMD_USAGE)


async def cmd_pin(ctx: Ctx) -> None:
    reply = ctx.reply_message
    if not reply or not reply.get("conversation_message_id"):
        raise UserError("Ответьте командой /pin на сообщение, которое нужно закрепить.")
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
        raise UserError("Использование: /say <текст>")
    await log(ctx, None, {"text": text[:200]})
    await ctx.reply(safe_text(text))


def register(bot: "Bot") -> None:
    adm = {"category": "admin"}
    command(bot, "settings", ("settings", "настройки", "сеттингс"), "settings.view", cmd_settings,
            "настройки беседы; изменение: <ключ> <значение>", "[ключ] [значение]",
            extra_perms=("settings.edit",), **adm)
    command(bot, "cmd", ("cmd", "команда"), "cmd.manage", cmd_cmd,
            "включение/отключение и права команд", "enable|disable|perm|cooldown|reset <команда>", **adm)
    command(bot, "pin", ("pin", "закреп", "пин"), "pin.use", cmd_pin, "закрепить сообщение (ответом)",
            needs_bot_admin=True, **adm)
    command(bot, "unpin", ("unpin", "откреп", "анпин"), "pin.use", cmd_unpin, "открепить сообщение",
            needs_bot_admin=True, **adm)
    command(bot, "say", ("say", "скажи"), "say.use", cmd_say, "сообщение от имени бота", "<текст>",
            cooldown=5, **adm)
