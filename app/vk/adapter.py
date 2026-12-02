"""Адаптер VK: все вызовы методов VK API собраны здесь.

Бизнес-логика пользуется только этим классом, поэтому при изменении API VK
правится только этот файл.
"""
from __future__ import annotations

import json
import logging
import random
import zlib
from typing import Any, Iterable

from .api import VKAPI, VKAPIError
from .keyboards import EMPTY_INLINE

log = logging.getLogger(__name__)

PEER_OFFSET = 2_000_000_000
MAX_MESSAGE_LEN = 4000

# Коды ошибок, означающие отсутствие прав администратора/доступа к беседе.
NO_ACCESS_CODES = {917, 925, 15, 7, 945, 946}


def split_text(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    text = text or "…"
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def stable_random_id(key: str) -> int:
    """Детерминированный random_id: VK не отправит второе сообщение с тем же random_id.

    Если по ошибке работают две копии бота, обе посчитают одинаковый random_id
    для ответа на одно и то же сообщение, и пользователь получит ответ один раз.
    """
    value = zlib.crc32(key.encode("utf-8")) & 0x7FFFFFFF
    return value or 1


def chat_id_of(peer_id: int) -> int:
    return peer_id - PEER_OFFSET


async def detect_group_id(api: VKAPI) -> int:
    """ID сообщества, которому принадлежит токен (groups.getById без параметров)."""
    resp = await api.call("groups.getById")
    groups = resp.get("groups") if isinstance(resp, dict) else resp
    if not groups:
        raise VKAPIError(-3, "не удалось определить сообщество по токену", "groups.getById")
    return int(groups[0]["id"])


class VK:
    def __init__(self, api: VKAPI, group_id: int):
        self.api = api
        self.group_id = group_id

    @property
    def bot_member_id(self) -> int:
        return -self.group_id

    # --- сообщения -----------------------------------------------------------------
    async def send(
        self,
        peer_id: int,
        text: str,
        keyboard: dict | None = None,
        mentions: bool = False,
        parse_links: bool = False,
        dedup_key: str | None = None,
    ) -> int | None:
        """Отправить сообщение. Возвращает conversation_message_id последней части.

        dedup_key — ключ для детерминированного random_id (защита от дублей).
        """
        chunks = split_text(text)
        cmid: int | None = None
        for index, chunk in enumerate(chunks):
            last = index == len(chunks) - 1
            random_id = (
                stable_random_id(f"{dedup_key}:{index}") if dedup_key else random.randint(1, 2**31 - 1)
            )
            resp = await self.api.call(
                "messages.send",
                peer_ids=peer_id,
                random_id=random_id,
                message=chunk,
                keyboard=keyboard if (last and keyboard) else None,
                disable_mentions=0 if mentions else 1,
                dont_parse_links=0 if parse_links else 1,
            )
            if isinstance(resp, list) and resp:
                item = resp[0]
                if isinstance(item, dict) and item.get("error"):
                    err = item["error"]
                    raise VKAPIError(int(err.get("code", -1)), str(err.get("description", "send error")), "messages.send")
                if isinstance(item, dict):
                    cmid = item.get("conversation_message_id") or cmid
        return cmid

    async def edit(self, peer_id: int, cmid: int, text: str, keyboard: dict | None = None) -> None:
        await self.api.call(
            "messages.edit",
            peer_id=peer_id,
            conversation_message_id=cmid,
            message=split_text(text)[0],
            keyboard=keyboard if keyboard is not None else EMPTY_INLINE,
            dont_parse_links=1,
            keep_forward_messages=1,
        )

    async def answer_event(self, event_id: str, user_id: int, peer_id: int, text: str | None = None) -> None:
        event_data = None
        if text:
            event_data = json.dumps({"type": "show_snackbar", "text": text[:90]}, ensure_ascii=False)
        try:
            await self.api.call(
                "messages.sendMessageEventAnswer",
                event_id=event_id,
                user_id=user_id,
                peer_id=peer_id,
                event_data=event_data,
            )
        except VKAPIError as exc:
            log.debug("sendMessageEventAnswer: %s", exc)

    async def delete_messages(self, peer_id: int, cmids: Iterable[int]) -> None:
        ids = [c for c in cmids if c]
        if not ids:
            return
        await self.api.call("messages.delete", peer_id=peer_id, cmids=ids, delete_for_all=1)

    async def pin(self, peer_id: int, cmid: int) -> None:
        await self.api.call("messages.pin", peer_id=peer_id, conversation_message_id=cmid)

    async def unpin(self, peer_id: int) -> None:
        await self.api.call("messages.unpin", peer_id=peer_id)

    # --- участники -----------------------------------------------------------------
    async def kick(self, peer_id: int, user_id: int) -> None:
        await self.api.call("messages.removeChatUser", chat_id=chat_id_of(peer_id), member_id=user_id)

    async def leave(self, peer_id: int) -> None:
        await self.api.call("messages.removeChatUser", chat_id=chat_id_of(peer_id), member_id=self.bot_member_id)

    async def get_members(self, peer_id: int) -> dict:
        """messages.getConversationMembers — доступно только если бот администратор беседы."""
        return await self.api.call("messages.getConversationMembers", peer_id=peer_id, fields="first_name,last_name,screen_name")

    async def restrict(self, peer_id: int, user_id: int, read_only: bool, seconds: int | None = None) -> None:
        """Ограничение на отправку сообщений (режим «только чтение»)."""
        params: dict[str, Any] = {
            "peer_id": peer_id,
            "member_ids": user_id,
            "action": "ro" if read_only else "rw",
        }
        if read_only and seconds:
            params["for_"] = seconds  # «for» — ключевое слово Python
        await self.api.call("messages.changeConversationMemberRestrictions", **params)

    # --- справочная информация ---------------------------------------------------------
    async def get_conversations(self, peer_ids: list[int]) -> dict[int, dict]:
        result: dict[int, dict] = {}
        for i in range(0, len(peer_ids), 100):
            batch = peer_ids[i : i + 100]
            resp = await self.api.call("messages.getConversationsById", peer_ids=batch)
            for item in (resp or {}).get("items", []):
                pid = (item.get("peer") or {}).get("id")
                if pid:
                    result[int(pid)] = item
        return result

    async def users_info(self, user_ids: list[int]) -> dict[int, tuple[str, str | None]]:
        """ID -> (имя и фамилия, короткое имя/юзернейм)."""
        info: dict[int, tuple[str, str | None]] = {}
        ids = [u for u in user_ids if u > 0]
        for i in range(0, len(ids), 500):
            resp = await self.api.call("users.get", user_ids=ids[i : i + 500], fields="screen_name")
            for user in resp or []:
                name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip()
                info[int(user["id"])] = (name, user.get("screen_name"))
        return info

    async def users_get(self, user_ids: list[int]) -> dict[int, str]:
        return {uid: name for uid, (name, _) in (await self.users_info(user_ids)).items()}
