"""Регистрация всех команд."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..bot import Bot


def register_all(bot: "Bot") -> None:
    from . import admin, botowner, help, moderation, networks, nicks, panel, projects, roles, user

    for module in (help, user, nicks, projects, moderation, roles, admin, networks, panel, botowner):
        module.register(bot)
