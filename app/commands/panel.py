"""/панель — личные функции руководства (скрыта из /хелп, с роли «Руководитель»):

- анрег: вас не могут упоминать те, у кого приоритет не выше вашего (сообщение удаляется),
  и /зов вас не упоминает;
- удаление по реакции: поставьте 🔥 на сообщение — бот его удалит.
Настройки личные и действуют во всех беседах бота.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError
from ..core.guard import react_key, unreg_key
from ..core.permissions import PANEL_MIN_PRIORITY
from ..vk import PEER_OFFSET
from ..vk.keyboards import callback, inline
from .common import command

if TYPE_CHECKING:
    from ..bot import Bot


def _allowed(access) -> bool:
    return access.is_bot_owner or (access.can("panel.use") and access.level >= PANEL_MIN_PRIORITY)


async def _view(bot: "Bot", user_id: int) -> tuple[str, dict]:
    unreg = await bot.repo.get_state(unreg_key(user_id)) == "1"
    react = await bot.repo.get_state(react_key(user_id)) == "1"
    text = (
        "🎛 Панель\n\n"
        f"Анрег: {'✅ включён' if unreg else '❌ выключен'}\n"
        "Вас не смогут упоминать участники с приоритетом не выше вашего — их сообщение удалится. "
        "/зов вас тоже не упомянет.\n\n"
        f"Удаление по реакции 🔥: {'✅ включено' if react else '❌ выключено'}\n"
        "Поставьте 🔥 на сообщение в беседе — бот его удалит (нужны права админа у бота).\n\n"
        "Настройки личные и действуют во всех беседах."
    )
    rows = [
        [callback("Выключить анрег" if unreg else "Включить анрег",
                  {"t": "pn", "u": user_id, "a": "unreg"}, "negative" if unreg else "positive")],
        [callback("Выключить удаление 🔥" if react else "Включить удаление 🔥",
                  {"t": "pn", "u": user_id, "a": "react"}, "negative" if react else "positive")],
    ]
    return text, inline(rows)


async def cmd_panel(ctx: Ctx) -> None:
    assert ctx.access is not None
    if not _allowed(ctx.access):
        raise UserError("Панель доступна с роли «Руководитель».")
    text, keyboard = await _view(ctx.bot, ctx.user_id)
    await ctx.reply(text, keyboard=keyboard)


async def on_panel_button(bot: "Bot", event: dict, payload: dict) -> None:
    peer_id, user_id, event_id = int(event["peer_id"]), int(event["user_id"]), event["event_id"]
    if int(payload.get("u", 0)) != user_id:
        await bot.vk.answer_event(event_id, user_id, peer_id, "Это чужая панель. Откройте свою: /панель")
        return
    access = await bot.access.compute(peer_id if peer_id > PEER_OFFSET else None, user_id)
    if not _allowed(access):
        await bot.vk.answer_event(event_id, user_id, peer_id, "Панель доступна с роли «Руководитель».")
        return
    key = {"unreg": unreg_key, "react": react_key}.get(str(payload.get("a")))
    if key is None:
        await bot.vk.answer_event(event_id, user_id, peer_id)
        return
    state_key = key(user_id)
    enabled = await bot.repo.get_state(state_key) == "1"
    await bot.repo.set_state(state_key, "0" if enabled else "1")
    await bot.repo.log_action(peer_id, user_id, user_id, f"panel.{payload.get('a')}", {"enabled": not enabled}, "ok")
    text, keyboard = await _view(bot, user_id)
    await bot.vk.answer_event(event_id, user_id, peer_id, "Включено" if not enabled else "Выключено")
    await bot.vk.edit(peer_id, int(event["conversation_message_id"]), text, keyboard)


def register(bot: "Bot") -> None:
    command(bot, "panel", ("panel", "панель", "анрег"), "panel.use", cmd_panel,
            "личная панель: анрег и удаление по реакции", hidden=True, category="admin")
    bot.callbacks["pn"] = lambda event, payload: on_panel_button(bot, event, payload)
