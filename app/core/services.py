"""Служебные сервисы: имена пользователей, кулдауны, пагинация, подтверждения, контроль прав бота."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Iterable

from ..repo import now
from ..vk import VKAPIError
from ..vk.adapter import NO_ACCESS_CODES
from ..vk.keyboards import callback, inline
from .errors import BotNotAdmin, UserError
from .parsing import clean_label

if TYPE_CHECKING:
    from ..bot import Bot
    from .context import Ctx

log = logging.getLogger(__name__)


# =========================================================================== имена
class UserService:
    def __init__(self, bot: "Bot"):
        self.bot = bot

    async def ensure(self, user_ids: Iterable[int]) -> None:
        ids = {int(u) for u in user_ids if int(u) > 0}
        if not ids:
            return
        known = await self.bot.repo.get_users(ids)
        missing = [
            u for u in ids
            if u not in known or not known[u]["display_name"] or not known[u]["screen_name"]
        ]
        if not missing:
            return
        try:
            info = await self.bot.vk.users_info(missing)
        except VKAPIError as exc:
            log.warning("users.get: %s", exc)
            info = {}
        owners = self.bot.config.bot_owner_ids
        for uid in missing:
            name, screen = info.get(uid, (None, None))
            await self.bot.repo.upsert_user(uid, name, uid in owners, screen)

    async def labels(self, peer_id: int | None, user_ids: Iterable[int]) -> dict[int, str]:
        ids = {int(u) for u in user_ids}
        await self.ensure(ids)
        users = await self.bot.repo.get_users(ids)
        nicks = await self.bot.repo.nick_map(peer_id, ids) if peer_id else {}
        result = {}
        for uid in ids:
            label = nicks.get(uid) or (users[uid]["display_name"] if uid in users else None) or f"id{uid}"
            result[uid] = clean_label(label)
        return result

    async def mentions(self, peer_id: int | None, user_ids: Iterable[int]) -> dict[int, str]:
        labels = await self.labels(peer_id, user_ids)
        return {uid: f"[id{uid}|{label}]" for uid, label in labels.items()}

    async def mention(self, peer_id: int | None, user_id: int | None) -> str:
        if not user_id:
            return "система"
        if user_id < 0:
            return f"[club{-user_id}|сообщество]"
        return (await self.mentions(peer_id, [user_id]))[user_id]


# =========================================================================== кулдауны
class Cooldowns:
    def __init__(self) -> None:
        self._last: dict[tuple, float] = {}

    def check(self, key: tuple, seconds: int) -> int:
        """0 — можно выполнять (и отметка обновлена), иначе — сколько секунд ждать."""
        if seconds <= 0:
            return 0
        t = time.monotonic()
        last = self._last.get(key)
        if last is not None and t - last < seconds:
            return int(math.ceil(seconds - (t - last)))
        self._last[key] = t
        if len(self._last) > 20000:
            cutoff = t - 86400
            self._last = {k: v for k, v in self._last.items() if v > cutoff}
        return 0


# =========================================================================== пагинация
# render(bot, peer_id, viewer_id, arg, offset, limit) -> (заголовок, строки, всего)
Renderer = Callable[["Bot", int, int, str, int, int], Awaitable[tuple[str, list[str], int]]]


@dataclass
class _Page:
    permission: str
    render: Renderer
    empty_text: str | None = None


class Pager:
    def __init__(self, bot: "Bot"):
        self.bot = bot
        self.renderers: dict[str, _Page] = {}

    def register(self, name: str, permission: str, render: Renderer, empty_text: str | None = None) -> None:
        self.renderers[name] = _Page(permission, render, empty_text)

    async def _build(self, name: str, peer_id: int, viewer: int, arg: str, page: int) -> tuple[str, dict | None]:
        spec = self.renderers[name]
        size = await self.bot.settings.get(peer_id, "page_size") if peer_id > 2_000_000_000 else self.bot.config.page_size
        _, _, total = await spec.render(self.bot, peer_id, viewer, arg, 0, 0)
        pages = max(1, math.ceil(total / size))
        page = min(max(1, page), pages)
        header, lines, total = await spec.render(self.bot, peer_id, viewer, arg, (page - 1) * size, size)
        if not lines:
            return spec.empty_text or header + "\n\nСписок пуст.", None
        text = header + "\n\n" + "\n".join(lines)
        if pages > 1:
            text += f"\n\nСтраница {page}/{pages} · всего: {total}"
        keyboard = None
        if pages > 1:
            row = []
            if page > 1:
                row.append(callback("◀ Назад", {"t": "pg", "n": name, "p": page - 1, "a": arg}))
            if page < pages:
                row.append(callback("Вперёд ▶", {"t": "pg", "n": name, "p": page + 1, "a": arg}, "primary"))
            keyboard = inline([row])
        return text, keyboard

    async def send(self, ctx: "Ctx", name: str, arg: str = "") -> None:
        text, keyboard = await self._build(name, ctx.peer_id, ctx.user_id, arg, 1)
        await ctx.reply(text, keyboard=keyboard)

    async def on_event(self, event: dict, payload: dict) -> None:
        bot = self.bot
        peer_id, user_id = int(event["peer_id"]), int(event["user_id"])
        name = str(payload.get("n", ""))
        spec = self.renderers.get(name)
        if spec is None:
            await bot.vk.answer_event(event["event_id"], user_id, peer_id, "Список устарел.")
            return
        access = await bot.access.compute(peer_id if peer_id > 2_000_000_000 else None, user_id)
        if not access.can(spec.permission):
            await bot.vk.answer_event(event["event_id"], user_id, peer_id, "Недостаточно прав.")
            return
        text, keyboard = await self._build(name, peer_id, user_id, str(payload.get("a", "")), int(payload.get("p", 1)))
        await bot.vk.answer_event(event["event_id"], user_id, peer_id)
        await bot.vk.edit(peer_id, int(event["conversation_message_id"]), text, keyboard)


# =========================================================================== подтверждения
# handler(bot, peer_id, user_id, payload) -> текст результата
ConfirmHandler = Callable[["Bot", int, int, dict], Awaitable[str]]


@dataclass
class _Confirm:
    permission: str
    handler: ConfirmHandler


class ConfirmManager:
    def __init__(self, bot: "Bot"):
        self.bot = bot
        self.handlers: dict[str, _Confirm] = {}

    def register(self, action: str, permission: str, handler: ConfirmHandler) -> None:
        self.handlers[action] = _Confirm(permission, handler)

    async def request(self, ctx: "Ctx", action: str, payload: dict, prompt: str) -> None:
        ttl = self.bot.config.confirm_ttl_seconds
        conf_id = await self.bot.repo.create_confirmation(ctx.peer_id, ctx.user_id, action, payload, ttl)
        keyboard = inline([[
            callback("Подтвердить", {"t": "cf", "i": conf_id, "ok": 1}, "negative"),
            callback("Отмена", {"t": "cf", "i": conf_id, "ok": 0}, "secondary"),
        ]])
        await ctx.reply(f"{prompt}\n\nПодтвердить может только инициатор, в течение {ttl} сек.", keyboard=keyboard)

    async def on_event(self, event: dict, payload: dict) -> None:
        bot = self.bot
        peer_id, user_id = int(event["peer_id"]), int(event["user_id"])
        event_id = event["event_id"]
        cmid = event.get("conversation_message_id")
        try:
            conf_id = int(payload.get("i", 0))
        except (TypeError, ValueError):
            conf_id = 0
        row = await bot.repo.get_confirmation(conf_id)
        if row is None or row["conversation_id"] != peer_id:
            await bot.vk.answer_event(event_id, user_id, peer_id, "Подтверждение не найдено.")
            return
        if row["user_id"] != user_id:
            await bot.vk.answer_event(event_id, user_id, peer_id, "Подтвердить может только инициатор.")
            return
        if row["used"]:
            await bot.vk.answer_event(event_id, user_id, peer_id, "Уже обработано.")
            return
        if row["expires_at"] < now():
            await bot.repo.use_confirmation(conf_id)
            await bot.vk.answer_event(event_id, user_id, peer_id, "Время подтверждения истекло.")
            if cmid:
                await bot.vk.edit(peer_id, int(cmid), "Время подтверждения истекло. Действие не выполнено.")
            return
        if not await bot.repo.use_confirmation(conf_id):
            await bot.vk.answer_event(event_id, user_id, peer_id, "Уже обработано.")
            return

        if not int(payload.get("ok", 0)):
            await bot.vk.answer_event(event_id, user_id, peer_id, "Отменено.")
            if cmid:
                await bot.vk.edit(peer_id, int(cmid), "Действие отменено.")
            return

        spec = self.handlers.get(row["action"])
        if spec is None:
            await bot.vk.answer_event(event_id, user_id, peer_id, "Неизвестное действие.")
            return
        access = await bot.access.compute(peer_id if peer_id > 2_000_000_000 else None, user_id)
        if not access.can(spec.permission):
            await bot.vk.answer_event(event_id, user_id, peer_id, "Недостаточно прав.")
            return
        await bot.vk.answer_event(event_id, user_id, peer_id, "Выполняю…")
        try:
            result = await spec.handler(bot, peer_id, user_id, json.loads(row["payload_json"]))
        except UserError as exc:
            result = str(exc)
        except VKAPIError as exc:
            log.warning("Ошибка VK при подтверждённом действии: %s", exc)
            result = bot.describe_vk_error(exc)
        except Exception:  # noqa: BLE001
            log.exception("Ошибка подтверждённого действия %s", row["action"])
            result = "Произошла внутренняя ошибка. Подробности записаны в лог."
        if cmid:
            try:
                await bot.vk.edit(peer_id, int(cmid), result)
                return
            except VKAPIError:
                pass
        await bot.vk.send(peer_id, result)


# =========================================================================== права бота
class AdminWatcher:
    """Отслеживает наличие у бота прав администратора беседы и синхронизирует участников."""

    def __init__(self, bot: "Bot"):
        self.bot = bot
        self._last_check: dict[int, float] = {}
        self._running: set[int] = set()

    def maybe_check(self, peer_id: int) -> None:
        last = self._last_check.get(peer_id, 0.0)
        if peer_id in self._running or time.monotonic() - last < self.bot.config.admin_recheck_seconds:
            return
        self.bot.spawn(self.check(peer_id))

    async def check(self, peer_id: int, notify: bool = True) -> bool | None:
        """True/False — есть ли права; None — не удалось определить."""
        if peer_id in self._running:
            return None
        self._running.add(peer_id)
        self._last_check[peer_id] = time.monotonic()
        try:
            return await self._check(peer_id, notify)
        finally:
            self._running.discard(peer_id)

    async def _check(self, peer_id: int, notify: bool) -> bool | None:
        bot = self.bot
        conv = await bot.repo.get_conversation(peer_id)
        if conv is None:
            return None
        was_admin = bool(conv["bot_is_admin"])
        try:
            data = await bot.vk.get_members(peer_id)
        except VKAPIError as exc:
            if exc.code in NO_ACCESS_CODES:
                if was_admin:
                    log.info("Бот потерял права администратора", extra={"data": {"peer_id": peer_id}})
                await bot.repo.set_bot_admin(peer_id, False)
                return False
            log.warning("Проверка прав бота не удалась: %s", exc)
            return None

        items = (data or {}).get("items", [])
        bot_item = next((i for i in items if int(i.get("member_id", 0)) == bot.vk.bot_member_id), None)
        is_admin = bool(bot_item.get("is_admin")) if bot_item else True
        await bot.repo.set_bot_admin(peer_id, is_admin)

        profiles = (data or {}).get("profiles", [])
        owners = bot.config.bot_owner_ids
        for p in profiles:
            name = f"{p.get('first_name', '')} {p.get('last_name', '')}".strip() or None
            await bot.repo.upsert_user(int(p["id"]), name, int(p["id"]) in owners, p.get("screen_name"))
        present = [int(i["member_id"]) for i in items if int(i.get("member_id", 0)) > 0]
        admins = [int(i["member_id"]) for i in items if int(i.get("member_id", 0)) > 0 and (i.get("is_admin") or i.get("is_owner"))]
        invited = {
            int(i["member_id"]): int(i["invited_by"])
            for i in items if int(i.get("member_id", 0)) > 0 and i.get("invited_by")
        }
        await bot.repo.sync_members(peer_id, present, admins, invited)

        chat_owner = next((int(i["member_id"]) for i in items if i.get("is_owner") and int(i["member_id"]) > 0), None)
        if chat_owner:
            await bot.repo.set_state(f"chat_creator:{peer_id}", str(chat_owner))
        # Если бот был добавлен до появления БД — владельцем в боте становится создатель беседы.
        if conv["bot_owner_user_id"] is None:
            if chat_owner and await bot.repo.set_conversation_owner_if_empty(peer_id, chat_owner):
                role = await bot.repo.get_role(peer_id, "owner")
                if role:
                    await bot.repo.grant_role(peer_id, chat_owner, role["id"], None)
                await bot.repo.log_action(peer_id, None, chat_owner, "owner.auto_from_vk", None, "ok")

        try:
            convs = await bot.vk.get_conversations([peer_id])
            title = ((convs.get(peer_id) or {}).get("chat_settings") or {}).get("title")
            if title:
                await bot.repo.set_conversation_title(peer_id, title)
        except VKAPIError:
            pass

        if is_admin and not was_admin:
            log.info("Бот получил права администратора", extra={"data": {"peer_id": peer_id}})
            await bot.repo.log_action(peer_id, None, None, "bot.admin_granted", None, "ok")
            if notify:
                try:
                    await bot.vk.send(
                        peer_id, "Права администратора получены. Модерация включена.",
                        dedup_key=f"admin_granted:{peer_id}:{int(time.time()) // 3600}",
                    )
                except VKAPIError as exc:
                    log.warning("Не удалось отправить уведомление: %s", exc)
        return is_admin

    async def ensure(self, peer_id: int) -> None:
        conv = await self.bot.repo.get_conversation(peer_id)
        if conv is not None and conv["bot_is_admin"]:
            return
        last = self._last_check.get(peer_id, 0.0)
        if time.monotonic() - last > 3:
            if await self.check(peer_id):
                return
        raise BotNotAdmin()


def payload_of(event: dict) -> dict[str, Any]:
    payload = event.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = {}
    return payload if isinstance(payload, dict) else {}
