"""Обработка событий LongPoll: сообщения, сервисные действия беседы, нажатия callback-кнопок."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..vk import PEER_OFFSET, VKAPIError
from ..vk.adapter import chat_id_of
from . import sanctions
from .context import Ctx
from .errors import UserError
from .i18n import perm_code
from .main_keyboard import main_keyboard
from .parsing import BOT_SUFFIX_RE, safe_text, strip_bot_mention, tokenize
from .registry import Match
from .services import payload_of

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger(__name__)

GREETING = (
    "Здравствуйте! Я бот проекта «Ершовка Онлайн». Я назначил владельцем чата в боте пользователя {owner}. "
    "Выдайте мне права администратора, чтобы я мог управлять чатом: кикать, мутить, банить и настраивать доступ."
)


DM_DENIED = (
    "У вас недостаточно прав для использования бота в личных сообщениях.\n"
    "Бот работает в беседах: добавьте сообщество в беседу и используйте команды там (/хелп)."
)
DM_REPLY_COOLDOWN = 30


class Router:
    def __init__(self, bot: "Bot"):
        self.bot = bot

    # ------------------------------------------------------------------ входная точка
    async def handle(self, update: dict) -> None:
        kind = update.get("type")
        obj = update.get("object") or {}
        event_id = update.get("event_id")
        if event_id and not await self.bot.repo.mark_processed(f"e:{event_id}"):
            return
        if kind == "message_new":
            await self.on_message(obj.get("message") or {})
        elif kind == "message_event":
            await self.on_callback(obj)
        elif kind == "message_reaction_event":
            await self.bot.guard.on_reaction(obj)

    # ------------------------------------------------------------------ сообщения
    async def on_message(self, msg: dict) -> None:
        bot = self.bot
        peer_id = int(msg.get("peer_id", 0))
        from_id = int(msg.get("from_id", 0))
        if not peer_id:
            return
        cmid = msg.get("conversation_message_id")
        if cmid and not await bot.repo.mark_processed(f"m:{peer_id}:{cmid}"):
            return

        if peer_id < PEER_OFFSET:
            if from_id > 0:
                await self.on_private(msg, from_id)
            return

        await bot.repo.ensure_conversation(peer_id, chat_id_of(peer_id))
        await bot.access.ensure_system_roles(peer_id)

        action = msg.get("action")
        if action:
            await self.on_action(peer_id, from_id, action, msg)
            return
        if from_id <= 0:
            return

        await bot.repo.upsert_user(from_id, None, from_id in bot.config.bot_owner_ids)
        await bot.repo.touch_member(peer_id, from_id)
        bot.admin.maybe_check(peer_id)
        user = await bot.repo.get_user(from_id)
        if user is not None and not user["display_name"]:
            bot.spawn(bot.users.ensure([from_id]))

        # Чёрный список: автокик при сообщении.
        if await bot.repo.active_ban(peer_id, from_id) and from_id not in bot.config.bot_owner_ids:
            await self._enforce_ban(peer_id, from_id, cmid)
            return

        # Мут: удаляем сообщения, команды не выполняем.
        if await bot.repo.active_mute(peer_id, from_id) and from_id not in bot.config.bot_owner_ids:
            conv = await bot.repo.get_conversation(peer_id)
            if conv and conv["bot_is_admin"] and cmid:
                try:
                    await bot.vk.delete_messages(peer_id, [cmid])
                except VKAPIError as exc:
                    log.debug("Не удалось удалить сообщение замученного: %s", exc)
            return

        # Защита: анрег, запрет ссылок, антиспам.
        if await bot.guard.check_message(peer_id, from_id, msg):
            return

        if await bot.settings.get(peer_id, "auto_member_role") and not await bot.repo.has_any_role(peer_id, from_id):
            role = await bot.repo.get_role(peer_id, "member")
            if role:
                await bot.repo.grant_role(peer_id, from_id, role["id"], None)

        await self.dispatch(Ctx(bot, peer_id, from_id, msg))

    async def on_private(self, msg: dict, user_id: int) -> None:
        """Личные сообщения: команды доступны только глобальным владельцам бота."""
        bot = self.bot
        if user_id in bot.config.bot_owner_ids:
            await self.dispatch(Ctx(bot, user_id, user_id, msg))
            return
        if bot.cooldowns.check(("dm_denied", user_id), DM_REPLY_COOLDOWN):
            return
        await Ctx(bot, user_id, user_id, msg).reply(DM_DENIED)

    async def _enforce_ban(self, peer_id: int, user_id: int, cmid: int | None) -> None:
        bot = self.bot
        conv = await bot.repo.get_conversation(peer_id)
        if not conv or not conv["bot_is_admin"]:
            return
        try:
            if cmid:
                await bot.vk.delete_messages(peer_id, [cmid])
        except VKAPIError:
            pass
        try:
            if await sanctions.kick(bot, peer_id, user_id, None, "автокик: пользователь в бане", record=False):
                mention = await bot.users.mention(peer_id, user_id)
                await bot.vk.send(
                    peer_id, f"{mention} находится в бане этой беседы и был исключён.",
                    dedup_key=f"autokick:{peer_id}:{user_id}:{cmid}",
                )
                await bot.repo.log_action(peer_id, None, user_id, "ban.autokick", None, "ok")
        except (UserError, VKAPIError) as exc:
            log.warning("Автокик не удался: %s", exc)

    # ------------------------------------------------------------------ сервисные действия
    async def on_action(self, peer_id: int, from_id: int, action: dict, msg: dict) -> None:
        bot = self.bot
        kind = action.get("type")
        member_id = int(action.get("member_id") or 0)

        if kind in ("chat_invite_user", "chat_invite_user_by_link"):
            if kind == "chat_invite_user_by_link":
                member_id = member_id or from_id
            if member_id == bot.vk.bot_member_id:
                await self._on_bot_invited(peer_id, from_id, msg.get("conversation_message_id"))
                return
            if member_id <= 0:
                return
            await bot.repo.upsert_user(member_id, None, member_id in bot.config.bot_owner_ids)
            if kind == "chat_invite_user_by_link":
                await bot.repo.ensure_member(peer_id, member_id, True, None, "link")
            elif from_id > 0 and from_id != member_id:
                await bot.repo.ensure_member(peer_id, member_id, True, from_id, "user")
            else:
                await bot.repo.ensure_member(peer_id, member_id, True)
            if await bot.repo.active_ban(peer_id, member_id) and member_id not in bot.config.bot_owner_ids:
                await self._enforce_ban(peer_id, member_id, None)
                return
            if await bot.guard.on_join(peer_id, member_id, from_id):
                return
            welcome = await bot.settings.get(peer_id, "welcome")
            if welcome:
                mention = await bot.users.mention(peer_id, member_id)
                await bot.vk.send(
                    peer_id, f"{mention}, {safe_text(welcome)}",
                    dedup_key=f"welcome:{peer_id}:{member_id}:{msg.get('conversation_message_id')}",
                )
            return

        if kind == "chat_kick_user":
            if member_id == bot.vk.bot_member_id:
                await bot.repo.set_conversation_status(peer_id, "left")
                await bot.repo.log_action(peer_id, from_id, None, "bot.removed", None, "ok")
                return
            if member_id > 0:
                await bot.repo.set_member_in_chat(peer_id, member_id, False)
            return

        if kind == "chat_title_update":
            await bot.repo.set_conversation_title(peer_id, (action.get("text") or "")[:255] or None)
            return

    async def _on_bot_invited(self, peer_id: int, inviter: int, cmid: int | None = None) -> None:
        bot = self.bot
        if inviter > 0:
            await bot.repo.upsert_user(inviter, None, inviter in bot.config.bot_owner_ids)
            await bot.repo.ensure_member(peer_id, inviter, True)
            if await bot.repo.set_conversation_owner_if_empty(peer_id, inviter):
                role = await bot.repo.get_role(peer_id, "owner")
                if role:
                    await bot.repo.grant_role(peer_id, inviter, role["id"], None)
                await bot.repo.log_action(peer_id, inviter, inviter, "bot.invited", {"owner_assigned": True}, "ok")
            else:
                conv = await bot.repo.get_conversation(peer_id)
                await bot.repo.log_action(
                    peer_id, inviter, None, "bot.invited",
                    {"owner_assigned": False, "existing_owner": conv["bot_owner_user_id"] if conv else None}, "ok",
                )
        conv = await bot.repo.get_conversation(peer_id)
        owner_id = conv["bot_owner_user_id"] if conv else None
        owner = await bot.users.mention(peer_id, owner_id) if owner_id else "(не определён)"
        await bot.vk.send(
            peer_id, GREETING.format(owner=owner), keyboard=main_keyboard(), mentions=True,
            dedup_key=f"greet:{peer_id}:{inviter}:{cmid}",
        )
        await bot.mark_main_keyboard(peer_id)
        await bot.admin.check(peer_id)

    # ------------------------------------------------------------------ команды
    async def dispatch(self, ctx: Ctx) -> None:
        bot = self.bot
        text = strip_bot_mention(ctx.message.get("text") or "", bot.config.vk_group_id).strip()
        if not text.startswith("/"):
            return
        match = bot.registry.match(text)
        if match is None and ctx.is_chat:
            match = await self._match_alias(ctx.peer_id, text)
        if match is None:
            if ctx.is_chat and not await bot.settings.get(ctx.peer_id, "reply_unknown"):
                return
            await ctx.reply("Неизвестная команда. Список доступных команд: /хелп")
            return

        cmd = match.command
        ctx.command, ctx.alias, ctx.args, ctx.args_text = cmd, match.alias, match.args, match.args_text
        await ctx.resolve_screen_names()

        if cmd.scope == "chat" and not ctx.is_chat:
            await ctx.reply("Эта команда работает только в беседе.")
            return

        eff = await bot.effective_command(cmd, ctx.conv_id)
        if not eff.enabled:
            await ctx.reply("Эта команда отключена.")
            return

        ctx.access = await bot.access.compute(ctx.conv_id, ctx.user_id)
        if not ctx.access.can(eff.permission):
            await ctx.reply(f"Недостаточно прав для {cmd.primary}: требуется право «{perm_code(eff.permission)}».")
            await bot.repo.log_action(ctx.conv_id, ctx.user_id, None, cmd.name, ctx.args_text[:200], "denied")
            return

        if not ctx.access.is_bot_owner:
            wait = bot.cooldowns.check((ctx.peer_id, ctx.user_id, cmd.name), eff.cooldown)
            if wait:
                await ctx.reply(f"Подождите {wait} сек. перед повторным использованием {cmd.primary}.")
                return

        try:
            if cmd.needs_bot_admin and ctx.is_chat:
                await bot.admin.ensure(ctx.peer_id)
            await cmd.handler(ctx)
        except UserError as exc:
            await ctx.reply(str(exc))
        except VKAPIError as exc:
            log.warning("Ошибка VK API в команде", extra={"data": {"command": cmd.name, "code": exc.code, "method": exc.method}})
            await ctx.reply(bot.describe_vk_error(exc))
            await bot.repo.log_action(ctx.conv_id, ctx.user_id, None, cmd.name, ctx.args_text[:200], f"vk_error:{exc.code}")
        except Exception:  # noqa: BLE001
            log.exception("Ошибка выполнения команды", extra={"data": {"command": cmd.name, "peer_id": ctx.peer_id}})
            await ctx.reply("Произошла внутренняя ошибка. Подробности записаны в лог.")

    async def _match_alias(self, peer_id: int, text: str) -> Match | None:
        """Ассоциация беседы (/cmd <команда> <название>): «/название аргументы»."""
        body = text.strip()[1:]
        first = body.split(maxsplit=1)
        if not first:
            return None
        word = BOT_SUFFIX_RE.sub("", first[0].lower())
        name = await self.bot.repo.command_by_alias(peer_id, word)
        cmd = self.bot.registry.commands.get(name) if name else None
        if cmd is None:
            return None
        args_text = first[1].strip() if len(first) > 1 else ""
        return Match(cmd, word, args_text, tokenize(args_text))

    # ------------------------------------------------------------------ callback-кнопки
    async def on_callback(self, event: dict) -> None:
        payload = payload_of(event)
        kind = payload.get("t")
        try:
            if kind == "pg":
                await self.bot.pager.on_event(event, payload)
            elif kind == "cf":
                await self.bot.confirm.on_event(event, payload)
            elif kind in self.bot.callbacks:
                await self.bot.callbacks[kind](event, payload)
            else:
                await self.bot.vk.answer_event(event["event_id"], int(event["user_id"]), int(event["peer_id"]))
        except VKAPIError as exc:
            log.warning("Ошибка обработки кнопки: %s", exc)
