"""Защита беседы и личные функции руководства.

- запрет ссылок, антиспам, антирейд (включаются в /настройки);
- «анрег»: пользователя не могут упоминать те, у кого приоритет не выше его;
- удаление сообщения реакцией 🔥 (для тех, кто включил это в /панель).
"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque
from typing import TYPE_CHECKING

from ..vk import VKAPIError
from . import sanctions
from .errors import UserError
from .parsing import format_duration

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger(__name__)

# Кто освобождён от антиспама/запрета ссылок/антирейда: роль от Хелпера и выше, админы ВК, владелец бота.
STAFF_MIN_PRIORITY = 20

LINK_RE = re.compile(
    r"(https?://|www\.|\bvk\.cc/|\bt\.me/|\bdiscord\.gg/"
    r"|\b[a-z0-9-]{2,}\.(?:ru|com|net|org|me|cc|gg|io|su|xyz|top|link|ly|site|online|club|info|pro|app|рф)\b)",
    re.IGNORECASE,
)
MENTION_ID_RE = re.compile(r"\[id(\d+)\|", re.IGNORECASE)

SPAM_WINDOW = 10        # секунд
SPAM_REPEATS = 3        # одинаковых сообщений подряд
RAID_WINDOW = 60        # секунд
RAID_LOCK = 600         # сколько длится режим антирейда, секунд
NOTICE_PAUSE = 30       # не чаще одного предупреждения на человека за столько секунд

# ID реакции «🔥» во ВКонтакте. Если удаление по реакции не срабатывает — посмотрите в логах
# строку «Реакция на сообщение» и подставьте сюда нужный reaction_id.
FIRE_REACTION_IDS = {2}


def unreg_key(user_id: int) -> str:
    return f"unreg:{user_id}"


def react_key(user_id: int) -> str:
    return f"react_del:{user_id}"


class Guard:
    def __init__(self, bot: "Bot"):
        self.bot = bot
        self._msgs: dict[tuple[int, int], deque] = defaultdict(deque)
        self._last_text: dict[tuple[int, int], tuple[str, int]] = {}
        self._joins: dict[int, deque] = defaultdict(deque)
        self._raid_until: dict[int, float] = {}
        self._notice_at: dict[tuple, float] = {}

    # ------------------------------------------------------------------ общее
    async def _bot_admin(self, peer_id: int) -> bool:
        conv = await self.bot.repo.get_conversation(peer_id)
        return bool(conv and conv["bot_is_admin"])

    async def is_staff(self, peer_id: int, user_id: int) -> bool:
        access = await self.bot.access.compute(peer_id, user_id)
        return access.is_bot_owner or access.is_vk_admin or access.level >= STAFF_MIN_PRIORITY

    async def _delete(self, peer_id: int, cmid: int | None) -> bool:
        ok, _ = await self._delete_with_reason(peer_id, cmid)
        return ok

    async def _delete_with_reason(self, peer_id: int, cmid: int | None) -> tuple[bool, str]:
        """(удалено?, причина отказа ВК)."""
        if not cmid:
            return False, ""
        try:
            failed = await self.bot.vk.delete_messages(peer_id, [cmid])
        except VKAPIError as exc:
            log.info("Не удалось удалить сообщение", extra={"data": {"peer_id": peer_id, "cmid": cmid,
                                                                     "code": exc.code, "error": exc.message}})
            return False, exc.message
        if cmid in (failed or {}):
            return False, failed.get(cmid, "") if isinstance(failed, dict) else ""
        return True, ""

    async def _notice(self, peer_id: int, key: tuple, text: str) -> None:
        now = time.monotonic()
        if now - self._notice_at.get(key, 0) < NOTICE_PAUSE:
            return
        self._notice_at[key] = now
        try:
            await self.bot.vk.send(peer_id, text)
        except VKAPIError:
            pass

    # ------------------------------------------------------------------ сообщения
    async def check_message(self, peer_id: int, user_id: int, msg: dict) -> bool:
        """Проверки сообщения. True — сообщение удалено/обработано, дальше его не обрабатывать."""
        bot = self.bot
        text = msg.get("text") or ""
        cmid = msg.get("conversation_message_id")

        if MENTION_ID_RE.search(text) and await self._check_unreg(peer_id, user_id, text, cmid):
            return True

        links = await bot.settings.get(peer_id, "anti_links")
        spam = await bot.settings.get(peer_id, "anti_spam")
        if not (links or spam):
            return False
        if not await self._bot_admin(peer_id) or await self.is_staff(peer_id, user_id):
            return False

        if links and LINK_RE.search(text):
            await self._delete(peer_id, cmid)
            who = await bot.users.mention(peer_id, user_id)
            await self._notice(peer_id, ("links", peer_id, user_id), f"🔗 {who}, ссылки в беседе запрещены.")
            return True

        if spam and await self._is_spam(peer_id, user_id, text):
            await self._delete(peer_id, cmid)
            minutes = await bot.settings.get(peer_id, "spam_mute_minutes")
            who = await bot.users.mention(peer_id, user_id)
            try:
                await sanctions.mute(bot, peer_id, user_id, bot.vk.bot_member_id, minutes * 60, "антиспам")
                await bot.repo.log_action(peer_id, None, user_id, "antispam.mute", {"minutes": minutes}, "ok")
                await self._notice(peer_id, ("spam", peer_id, user_id),
                                   f"🛑 {who} в муте на {format_duration(minutes * 60)}: спам.")
            except (UserError, VKAPIError) as exc:
                log.info("Антиспам: мут не выдан: %s", exc)
            return True
        return False

    async def _is_spam(self, peer_id: int, user_id: int, text: str) -> bool:
        key = (peer_id, user_id)
        now = time.time()
        times = self._msgs[key]
        times.append(now)
        while times and now - times[0] > SPAM_WINDOW:
            times.popleft()
        limit = await self.bot.settings.get(peer_id, "spam_limit")
        same, count = self._last_text.get(key, ("", 0))
        norm = " ".join(text.lower().split())
        count = count + 1 if norm and norm == same else 1
        self._last_text[key] = (norm, count)
        if len(times) > limit or count >= SPAM_REPEATS:
            times.clear()
            self._last_text.pop(key, None)
            return True
        return False

    # ------------------------------------------------------------------ анрег
    async def is_unreg(self, user_id: int) -> bool:
        return await self.bot.repo.get_state(unreg_key(user_id)) == "1"

    async def can_mention(self, peer_id: int, author_id: int, target_id: int) -> bool:
        """Можно ли автору упоминать target: да, если у target нет анрега или приоритет автора выше."""
        if author_id == target_id or not await self.is_unreg(target_id):
            return True
        author = await self.bot.access.compute(peer_id, author_id)
        if author.is_bot_owner:
            return True
        return author.level > await self.bot.access.level_of(peer_id, target_id)

    async def _check_unreg(self, peer_id: int, user_id: int, text: str, cmid: int | None) -> bool:
        for uid in {int(m) for m in MENTION_ID_RE.findall(text)}:
            if await self.can_mention(peer_id, user_id, uid):
                continue
            if not await self._bot_admin(peer_id):
                return False
            await self._delete(peer_id, cmid)
            who = await self.bot.users.mention(peer_id, user_id)
            await self._notice(peer_id, ("unreg", peer_id, user_id),
                               f"🚫 {who}, этого пользователя нельзя упоминать — сообщение удалено.")
            await self.bot.repo.log_action(peer_id, None, user_id, "unreg.deleted", {"target": uid}, "ok")
            return True
        return False

    # ------------------------------------------------------------------ реакции
    async def on_reaction(self, obj: dict) -> None:
        """Реакция 🔥 от пользователя, включившего удаление по реакции, удаляет сообщение."""
        bot = self.bot
        peer_id = int(obj.get("peer_id") or 0)
        user_id = int(obj.get("reacted_id") or obj.get("user_id") or 0)
        cmid = obj.get("cmid") or obj.get("conversation_message_id")
        reaction = obj.get("reaction_id")
        log.info("Реакция на сообщение", extra={"data": {"peer_id": peer_id, "user_id": user_id, "cmid": cmid,
                                                         "reaction_id": reaction, "event": str(obj)[:300]}})
        if not peer_id or user_id <= 0 or not cmid or reaction not in FIRE_REACTION_IDS:
            return
        if await bot.repo.get_state(react_key(user_id)) != "1":
            return
        access = await bot.access.compute(peer_id, user_id)
        if not access.can("panel.use"):
            return
        if not await self._bot_admin(peer_id):
            await self._notice(peer_id, ("react_fail", peer_id, user_id),
                               "⚠️ Не удалось удалить сообщение: у бота нет прав администратора в беседе.")
            return
        ok, reason = await self._delete_with_reason(peer_id, int(cmid))
        if ok:
            await bot.repo.log_action(peer_id, user_id, None, "reaction.delete", {"cmid": cmid}, "ok")
            return
        await bot.repo.log_action(peer_id, user_id, None, "reaction.delete", {"cmid": cmid}, "vk_refused")
        if "admin" in reason.lower():
            why = "это сообщение админа беседы, такие ВКонтакте разрешает удалять только создателю беседы"
        else:
            why = "ВКонтакте отказал в удалении (например, сообщение старше суток)"
        await self._notice(peer_id, ("react_fail", peer_id, user_id), f"⚠️ Не удалось удалить сообщение: {why}.")

    # ------------------------------------------------------------------ антирейд
    async def on_join(self, peer_id: int, member_id: int, inviter_id: int) -> bool:
        """Вход участника. True — участник исключён антирейдом."""
        bot = self.bot
        if not await bot.settings.get(peer_id, "anti_raid"):
            return False
        if inviter_id > 0 and inviter_id != member_id and await self.is_staff(peer_id, inviter_id):
            return False  # пригласил кто-то из руководства — это не рейд
        now = time.time()
        joins = self._joins[peer_id]
        joins.append(now)
        while joins and now - joins[0] > RAID_WINDOW:
            joins.popleft()
        limit = await bot.settings.get(peer_id, "raid_limit")
        started = False
        if len(joins) > limit and self._raid_until.get(peer_id, 0) < now:
            self._raid_until[peer_id] = now + RAID_LOCK
            started = True
        if self._raid_until.get(peer_id, 0) < now:
            return False
        if started:
            try:
                await bot.vk.send(peer_id, f"🛡 Антирейд: слишком много входов за минуту. "
                                           f"{RAID_LOCK // 60} минут новые участники будут исключаться.")
            except VKAPIError:
                pass
        try:
            kicked = await sanctions.kick(bot, peer_id, member_id, None, "антирейд", record=True)
        except (UserError, VKAPIError) as exc:
            log.info("Антирейд: не удалось исключить: %s", exc)
            return False
        if kicked:
            await bot.repo.log_action(peer_id, None, member_id, "antiraid.kick", None, "ok")
        return kicked
