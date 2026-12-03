"""Ссылки проектов: /project."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import PROJECT_KEY_RE, validate_url
from ..vk.keyboards import callback, inline, link
from .common import command, log

if TYPE_CHECKING:
    from ..bot import Bot

MAX_BUTTONS = 10  # VK: не больше 10 кнопок в сообщении
PROJECTS_PROMPT = "Проекты:\nНажмите на проект, чтобы увидеть ссылку."


# Цвета кнопок ВК: основной (синий в светлой теме, белый в тёмной), обычный серый, зелёный, красный.
COLOR_WORDS = {
    "синий": "primary", "голубой": "primary", "основной": "primary", "белый": "primary",
    "серый": "secondary", "обычный": "secondary",
    "зелёный": "positive", "зеленый": "positive",
    "красный": "negative",
}
COLOR_TITLES = {"primary": "основной (синий/белый)", "secondary": "серый", "positive": "зелёный", "negative": "красный"}


def _projects_keyboard(projects) -> dict:
    buttons = [
        callback(p["key"], {"t": "pj", "k": p["key"]}, p["color"] or "primary") for p in projects[:MAX_BUTTONS]
    ]
    return inline([buttons[i : i + 2] for i in range(0, len(buttons), 2)])


async def on_project_button(bot: "Bot", event: dict, payload: dict) -> None:
    """Нажатие на проект: сообщение показывает его ссылку, кнопки остаются для выбора другого."""
    peer_id, user_id, event_id = int(event["peer_id"]), int(event["user_id"]), event["event_id"]
    access = await bot.access.compute(peer_id if peer_id > 2_000_000_000 else None, user_id)
    if not access.can("project.view"):
        await bot.vk.answer_event(event_id, user_id, peer_id, "Недостаточно прав.")
        return
    project = await bot.repo.get_project(peer_id, str(payload.get("k", "")))
    if project is None:
        await bot.vk.answer_event(event_id, user_id, peer_id, "Проект удалён.")
        return
    projects = await bot.repo.list_projects(peer_id)
    await bot.vk.answer_event(event_id, user_id, peer_id)
    await bot.vk.edit(
        peer_id, int(event["conversation_message_id"]),
        f"Проекты:\n• {project['key']} — {project['url']}", _projects_keyboard(projects),
    )


async def cmd_project(ctx: Ctx) -> None:
    bot = ctx.bot
    args = ctx.args

    if not args:
        projects = await bot.repo.list_projects(ctx.peer_id)
        if not projects:
            await ctx.reply("Ссылки проектов ещё не добавлены. Добавить: /проект <название> <ссылка>")
            return
        await ctx.reply(PROJECTS_PROMPT, keyboard=_projects_keyboard(projects))
        return

    # «/проект Форум цвет зелёный» — цвет кнопки проекта.
    if len(args) >= 3 and args[-2].lower() == "цвет":
        ctx.require("project.manage")
        color = COLOR_WORDS.get(args[-1].lower())
        if color is None:
            raise UserError("Цвет: синий, зелёный, красный или серый. "
                            "В тёмной теме ВК «синий» (основной) показывается белым.")
        key = " ".join(args[:-2]).strip()
        if not await bot.repo.set_project_color(ctx.peer_id, key, color):
            raise UserError(f"Проект «{key}» не найден.")
        await log(ctx, None, {"key": key, "color": color, "op": "color"})
        await ctx.reply(f"Цвет кнопки «{key}»: {COLOR_TITLES[color]}.")
        return

    # Последнее слово — ссылка или «-» (удалить); всё, что перед ним, — название (можно из нескольких слов).
    last = args[-1]
    is_action = len(args) > 1 and (last == "-" or "://" in last or last.lower().startswith("www."))
    key = " ".join(args[:-1] if is_action else args).strip()
    if not PROJECT_KEY_RE.match(key) or not key.strip(" _.-"):
        raise UserError("Название проекта: до 32 символов — буквы (русские или латинские), цифры, пробел, _ - .")

    if not is_action:
        project = await bot.repo.get_project(ctx.peer_id, key)
        if not project:
            raise UserError(f"Проект «{key}» не найден.")
        await ctx.reply(f"{project['key']}: {project['url']}", keyboard=inline([[link(project["key"], project["url"])]]))
        return

    ctx.require("project.manage")

    if last == "-":
        if not await bot.repo.delete_project(ctx.peer_id, key):
            raise UserError(f"Проект «{key}» не найден.")
        await log(ctx, None, {"key": key, "op": "delete"})
        await ctx.reply(f"Ссылка проекта «{key}» удалена.")
        return

    url = validate_url(last, bot.config.project_url_max_length)
    created = await bot.repo.set_project(ctx.peer_id, key, url, ctx.user_id)
    await log(ctx, None, {"key": key, "url": url, "op": "create" if created else "update"})
    await ctx.reply(f"Ссылка проекта «{key}» {'добавлена' if created else 'обновлена'}.")


def register(bot: "Bot") -> None:
    command(bot, "project", ("project", "проект", "проекты"), "project.view", cmd_project,
            "ссылки проектов; изменить: <название> <ссылка>, удалить: <название> -", "[название] [ссылка или -]",
            extra_perms=("project.manage",))
    bot.callbacks["pj"] = lambda event, payload: on_project_button(bot, event, payload)
