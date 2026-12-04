"""Администрирование беседы: /настройки, /команда, /закреп, /откреп, /скажи."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Callable

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.i18n import perm_code, perm_from_input
from ..core.parsing import PERM_RE, safe_text
from ..core.settings import SPECS, display, parse_bool, resolve_key
from ..vk import VKAPIError
from .common import command, log
from .netutil import NETWORK_WORDS, access_in, network_report, network_targets

if TYPE_CHECKING:
    from ..bot import Bot

PROTECTED_COMMANDS = {"cmd", "settings", "help"}
RESET_WORDS = {"reset", "сброс", "default", "стандарт", "по_умолчанию", "по умолчанию"}
_WORD_RE = re.compile(r"\S+")


def _longest(words: list[str], resolve: Callable[[str], Any], max_words: int = 4) -> tuple[Any, int]:
    """Самое длинное название из первых слов: («порог варнов», 2). Нет — (None, 0)."""
    for n in range(min(max_words, len(words)), 0, -1):
        found = resolve(" ".join(words[:n]))
        if found is not None:
            return found, n
    return None, 0


def _text_after(text: str, n_words: int) -> str:
    words = list(_WORD_RE.finditer(text))
    if n_words <= 0 or n_words > len(words):
        return text.strip() if n_words <= 0 else ""
    return text[words[n_words - 1].end():].strip()


async def cmd_settings(ctx: Ctx) -> None:
    bot = ctx.bot
    if not ctx.args:
        lines = ["Настройки беседы:"]
        for key, spec in SPECS.items():
            value = await bot.settings.get(ctx.peer_id, key)
            lines.append(f"• {spec.ru} = {display(spec, value)} — {spec.description}")
        lines.append("\nИзменить: /настройки <название> <значение>")
        lines.append("Сбросить: /настройки <название> сброс")
        lines.append("Пример: /настройки порог варнов 5")
        lines.append("Команды: /настройки команда <команда> вкл/выкл")
        await ctx.reply("\n".join(lines))
        return

    ctx.require("settings.edit")

    if ctx.args[0].lower() in ("command", "команда"):
        if len(ctx.args) < 3:
            raise UserError("Использование: /настройки команда <команда> вкл/выкл")
        await _toggle_command(ctx, " ".join(ctx.args[1:-1]), parse_bool(ctx.args[-1]))
        return

    key, used = _longest(ctx.args, resolve_key)
    if key is None:
        raise UserError(f"Неизвестная настройка «{' '.join(ctx.args[:3])}». Список: /настройки")
    spec = SPECS[key]
    if len(ctx.args) <= used:
        value = await bot.settings.get(ctx.peer_id, key)
        await ctx.reply(f"{spec.ru} = {display(spec, value)}\n{spec.description}")
        return

    # Текстовые значения берём целиком, с переносами строк.
    raw = _text_after(ctx.args_text, used) if spec.kind == "text" else " ".join(ctx.args[used:])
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


ASSOC_INFO = (
    "🔔 Здесь вы сможете устанавливать свои собственные ассоциации для команд. "
    "Чтобы установить новую ассоциацию напишите /команда <команда> <новое название>. (Пример: /команда хелп справка)\n\n"
    "💬 Ниже вы сможете найти список всех измененных команд. "
    "На одну команду можно устанавливать только одну ассоциацию.\n\n"
    "❗️ Чтобы удалить ассоциацию для команды, достаточно написать /команда <команда>, тем самым вы удалите её. "
    "(Пример: /команда хелп)"
)
ALIAS_RE = re.compile(r"^[0-9a-zа-яё_+-]{1,32}$")
SUBCOMMANDS = {
    "list", "список", "enable", "on", "вкл", "включить", "disable", "off", "выкл", "отключить",
    "perm", "право", "cooldown", "кулдаун", "пауза", "reset", "сброс", "настройки",
}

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


async def _show_aliases(ctx: Ctx) -> None:
    rows = await ctx.bot.repo.list_aliases(ctx.peer_id)
    lines = [ASSOC_INFO, ""]
    if rows:
        lines.append("Изменённые команды:")
        for r in rows:
            cmd = ctx.bot.registry.commands.get(r["command"])
            title = cmd.primary if cmd else "/" + r["command"]
            lines.append(f"• {title} → /{r['alias']}")
    else:
        lines.append("Изменённых команд пока нет.")
    lines.append("\n⚙️ Включение, отключение и права команд: /команда настройки")
    await ctx.reply("\n".join(lines))


async def _set_alias(ctx: Ctx) -> None:
    bot = ctx.bot
    words = [w.lstrip("/") for w in ctx.args]
    cmd, used = _longest(words, bot.registry.get, max_words=3)
    if cmd is None:
        raise UserError(f"Команда «{ctx.args[0]}» не найдена. Пример: /команда хелп справка")
    rest = words[used:]
    current = await bot.repo.get_override(ctx.peer_id, cmd.name)
    old_alias = current["alias"] if current is not None else None
    if not rest:
        if not old_alias:
            raise UserError(f"У команды {cmd.primary} нет ассоциации.")
        await bot.repo.set_override(ctx.peer_id, cmd.name, "alias", None, ctx.user_id)
        await log(ctx, None, {"command": cmd.name, "alias": None}, command="cmd.alias")
        await ctx.reply(f"Ассоциация /{old_alias} для команды {cmd.primary} удалена.")
        return
    if len(rest) > 1:
        raise UserError("Новое название — одно слово. Пример: /команда хелп справка")
    alias = rest[0].lower()
    if not ALIAS_RE.match(alias):
        raise UserError("Название: до 32 символов — буквы, цифры, _ - +, без пробелов.")
    taken = bot.registry.get(alias)
    if taken is not None and taken.name != cmd.name:
        raise UserError(f"Название /{alias} уже занято командой {taken.primary}.")
    owner = await bot.repo.command_by_alias(ctx.peer_id, alias)
    if owner is not None and owner != cmd.name:
        other = bot.registry.commands.get(owner)
        raise UserError(f"Название /{alias} уже занято ассоциацией команды {other.primary if other else owner}.")
    await bot.repo.set_override(ctx.peer_id, cmd.name, "alias", alias, ctx.user_id)
    await log(ctx, None, {"command": cmd.name, "alias": alias}, command="cmd.alias")
    replaced = f" (вместо /{old_alias})" if old_alias and old_alias != alias else ""
    await ctx.reply(f"Готово: теперь команду {cmd.primary} можно вызвать как /{alias}{replaced}.")


async def cmd_cmd(ctx: Ctx) -> None:
    bot = ctx.bot
    sub = ctx.args[0].lower() if ctx.args else ""
    if not sub:
        await _show_aliases(ctx)
        return
    if sub == "настройки":
        await ctx.reply(CMD_USAGE)
        return
    if sub not in SUBCOMMANDS:
        await _set_alias(ctx)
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
    # Название команды может быть из нескольких слов: «сетка вход».
    words = ctx.args[1:]
    if sub in ("cooldown", "кулдаун", "пауза") and len(words) >= 2:
        words = words[:-1]
    cmd, used = _longest(words, bot.registry.get, max_words=3)
    if cmd is None:
        raise UserError(f"Команда «{' '.join(ctx.args[1:3])}» не найдена.")
    rest = ctx.args[1 + used:]

    if sub in ("enable", "on", "вкл", "включить"):
        await _toggle_command(ctx, cmd.name, True)
    elif sub in ("disable", "off", "выкл", "отключить"):
        await _toggle_command(ctx, cmd.name, False)
    elif sub in ("perm", "право"):
        if not rest:
            raise UserError("Использование: /команда право <команда> <право или стандарт>")
        raw = " ".join(rest).lower()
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
        if len(rest) != 1:
            raise UserError("Использование: /команда пауза <команда> <секунды или стандарт>")
        raw = rest[0].lower()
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
    """/скажи <текст> — в этой беседе; /скажи сетка <название> <текст> — во всех беседах сетки."""
    bot = ctx.bot
    if len(ctx.args) >= 2 and ctx.args[0].lower() in NETWORK_WORDS:
        text = _text_after(ctx.args_text, 2)
        if not text:
            raise UserError("Использование: /скажи сетка <название> <текст>")
        network, peers = await network_targets(ctx, ctx.args[1])
        done, skipped = 0, []
        for peer in peers:
            access = await access_in(bot, peer, ctx.user_id)
            if not access.can("say.use"):
                skipped.append(f"{peer}: нет прав")
                continue
            try:
                await bot.vk.send(peer, safe_text(text), dedup_key=f"say:{ctx.peer_id}:{ctx.cmid}:{peer}")
                done += 1
            except VKAPIError as exc:
                skipped.append(f"{peer}: ошибка ВК {exc.code}")
        await log(ctx, None, {"text": text[:200], "network": network["name"]})
        if ctx.peer_id not in peers or len(peers) > 1:
            await ctx.reply(network_report("Сообщение от имени бота", network["name"], done, len(peers), skipped))
        return
    text = ctx.args_text.strip()
    if not text:
        raise UserError("Использование: /скажи <текст> или /скажи сетка <название> <текст>")
    await log(ctx, None, {"text": text[:200]})
    await ctx.reply(safe_text(text))


CLEAN_MAX = 200


async def cmd_clean(ctx: Ctx) -> None:
    """/очистить N — удалить N последних сообщений беседы (и саму команду)."""
    bot = ctx.bot
    if len(ctx.args) != 1 or not ctx.args[0].isdigit() or not 1 <= int(ctx.args[0]) <= CLEAN_MAX:
        raise UserError(f"Использование: /очистить <число от 1 до {CLEAN_MAX}>")
    count = int(ctx.args[0])
    cmid = ctx.cmid
    if not cmid:
        raise UserError("Не удалось определить сообщение команды.")
    # Сообщения в беседе нумеруются подряд: удаляем команду и count сообщений перед ней.
    cmids = [c for c in range(cmid, cmid - count - 1, -1) if c > 0]
    deleted, failed, admin_refused = 0, 0, 0
    for i in range(0, len(cmids), 100):
        batch = cmids[i : i + 100]
        try:
            refused = await bot.vk.delete_messages(ctx.peer_id, batch) or {}
            deleted += len(batch) - len(refused)
            failed += len(refused)
            if isinstance(refused, dict):
                admin_refused += sum(1 for r in refused.values() if "admin" in r.lower())
        except VKAPIError:
            # Пачка не удалилась целиком (например, есть сообщения старше суток) — пробуем по одному.
            for c in batch:
                try:
                    refused_one = await bot.vk.delete_messages(ctx.peer_id, [c])
                    if refused_one:
                        failed += 1
                        if isinstance(refused_one, dict) and "admin" in refused_one.get(c, "").lower():
                            admin_refused += 1
                    else:
                        deleted += 1
                except VKAPIError:
                    failed += 1
    await log(ctx, None, {"requested": count, "deleted": deleted, "failed": failed})
    text = f"🧹 Удалено сообщений: {max(0, deleted - 1)}."
    if failed:
        text += f" Не удалось удалить: {failed}"
        if admin_refused:
            text += f", из них {admin_refused} — сообщения админов беседы (их удаляет только создатель беседы)"
        text += "."
    await bot.vk.send(ctx.peer_id, text, dedup_key=f"clean:{ctx.peer_id}:{cmid}")


def register(bot: "Bot") -> None:
    adm = {"category": "admin"}
    command(bot, "settings", ("settings", "настройки", "сеттингс"), "settings.view", cmd_settings,
            "настройки беседы", "[название] [значение]",
            extra_perms=("settings.edit",), **adm)
    command(bot, "cmd", ("cmd", "команда"), "cmd.manage", cmd_cmd,
            "свои названия (ассоциации) для команд и их настройки", "[команда] [новое_название]", **adm)
    command(bot, "pin", ("pin", "закреп", "пин"), "pin.use", cmd_pin, "закрепить сообщение (ответом)",
            needs_bot_admin=True, **adm)
    command(bot, "unpin", ("unpin", "откреп", "анпин"), "pin.use", cmd_unpin, "открепить сообщение",
            needs_bot_admin=True, **adm)
    command(bot, "say", ("say", "скажи"), "say.use", cmd_say, "сообщение от имени бота",
            "[сетка <название>] <текст>", cooldown=5, **adm)
    command(bot, "clean", ("clean", "очистить", "чистка"), "chat.clean", cmd_clean,
            "удалить последние сообщения беседы", "<число>", needs_bot_admin=True, cooldown=10, category="mod",
            hidden=True)
