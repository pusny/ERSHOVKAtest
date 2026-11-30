"""Ссылки проектов: /project."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.parsing import PROJECT_KEY_RE, validate_url
from ..vk.keyboards import inline, link
from .common import command, log

if TYPE_CHECKING:
    from ..bot import Bot

MAX_BUTTONS = 6


async def cmd_project(ctx: Ctx) -> None:
    bot = ctx.bot
    args = ctx.args

    if not args:
        projects = await bot.repo.list_projects(ctx.peer_id)
        if not projects:
            await ctx.reply("Ссылки проектов ещё не добавлены. Добавить: /project <название> <ссылка>")
            return
        lines = ["Проекты:"] + [f"• {p['key']} — {p['url']}" for p in projects]
        rows = [[link(p["key"], p["url"])] for p in projects[:MAX_BUTTONS]]
        await ctx.reply("\n".join(lines), keyboard=inline(rows))
        return

    key = args[0]
    if not PROJECT_KEY_RE.match(key):
        raise UserError("Название проекта: 1–32 символа, латиница, цифры, _ и -.")

    if len(args) == 1:
        project = await bot.repo.get_project(ctx.peer_id, key)
        if not project:
            raise UserError(f"Проект «{key}» не найден.")
        await ctx.reply(f"{project['key']}: {project['url']}", keyboard=inline([[link(project["key"], project["url"])]]))
        return

    ctx.require("project.manage")
    if len(args) > 2:
        raise UserError("Использование: /project <название> <ссылка> или /project <название> -")

    if args[1] == "-":
        if not await bot.repo.delete_project(ctx.peer_id, key):
            raise UserError(f"Проект «{key}» не найден.")
        await log(ctx, None, {"key": key, "op": "delete"})
        await ctx.reply(f"Ссылка проекта «{key}» удалена.")
        return

    url = validate_url(args[1], bot.config.project_url_max_length)
    created = await bot.repo.set_project(ctx.peer_id, key, url, ctx.user_id)
    await log(ctx, None, {"key": key, "url": url, "op": "create" if created else "update"})
    await ctx.reply(f"Ссылка проекта «{key}» {'добавлена' if created else 'обновлена'}.")


def register(bot: "Bot") -> None:
    command(bot, "project", ("project", "проект", "проекты"), "project.view", cmd_project,
            "ссылки проектов; изменить: <название> <ссылка>, удалить: <название> -", "[название] [ссылка или -]",
            extra_perms=("project.manage",))
