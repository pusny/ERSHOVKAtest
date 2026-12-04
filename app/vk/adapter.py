"""Адаптер VK: все вызовы методов VK API собраны здесь.

Бизнес-логика пользуется только этим классом, поэтому при изменении API VK
правится только этот файл.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import zlib
from typing import Any, Iterable
from urllib.parse import urlparse

import aiohttp

from .api import VKAPI, VKAPIError
from .keyboards import EMPTY_INLINE

log = logging.getLogger(__name__)

PEER_OFFSET = 2_000_000_000
# Откуда можно скачивать аватарки (CDN ВКонтакте).
_VK_MEDIA_HOSTS = ("userapi.com", "vk.com", "vk.me", "vkuser.net", "vk-cdn.net")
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


def _is_image(data: bytes) -> bool:
    """Открывается ли файл как картинка (Pillow; если его нет — проверяем сигнатуру)."""
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            img.load()
        return True
    except ImportError:
        return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[8:12] == b"WEBP"
    except Exception:  # noqa: BLE001
        return False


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
        attachment: str | None = None,
        reply_to: int | None = None,
    ) -> int | None:
        """Отправить сообщение. Возвращает conversation_message_id последней части.

        dedup_key — ключ для детерминированного random_id (защита от дублей).
        attachment — вложение (например, «photo-1_2_key»); текст тогда может быть пустым.
        """
        chunks = split_text(text) if (text or not attachment) else [""]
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
                message=chunk or None,
                attachment=attachment if last else None,
                forward=(
                    {"peer_id": peer_id, "conversation_message_ids": [reply_to], "is_reply": True}
                    if (reply_to and index == 0) else None
                ),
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

    async def upload_message_photo(
        self, peer_id: int, data: bytes, filename: str = "image.jpg", attempts: int = 3,
    ) -> str:
        """Загружает картинку для отправки в беседу. Возвращает строку вложения «photo…».

        Сервер загрузки ВК иногда не принимает файл с первого раза — пробуем ещё,
        каждый раз с новым адресом загрузки.
        """
        content_type = "image/png" if filename.lower().endswith(".png") else "image/jpeg"
        last_error: VKAPIError | None = None
        for attempt in range(1, attempts + 1):
            try:
                return await self._upload_message_photo_once(peer_id, data, filename, content_type)
            except VKAPIError as exc:
                if exc.code in NO_ACCESS_CODES or exc.code in (15, 27):
                    raise  # нет прав — повтор не поможет
                last_error = exc
                log.warning("Загрузка фото не удалась, попытка %s из %s: %s", attempt, attempts, exc)
                if attempt < attempts:
                    await asyncio.sleep(0.7 * attempt)
        assert last_error is not None
        raise last_error

    async def _upload_message_photo_once(self, peer_id: int, data: bytes, filename: str, content_type: str) -> str:
        server = await self.api.call("photos.getMessagesUploadServer", peer_id=peer_id)
        form = aiohttp.FormData()
        form.add_field("photo", data, filename=filename, content_type=content_type)
        try:
            async with self.api.session.post(server["upload_url"], data=form,
                                             timeout=aiohttp.ClientTimeout(total=60)) as resp:
                status = resp.status
                raw = await resp.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise VKAPIError(-1, f"ошибка загрузки фото: {type(exc).__name__}", "photos.upload") from exc
        try:
            uploaded = json.loads(raw)
        except ValueError:
            uploaded = None
        if not isinstance(uploaded, dict) or not uploaded.get("photo") or uploaded.get("photo") == "[]":
            # В ответе сервера загрузки нет токена — его можно показать в логе для диагностики.
            short = " ".join(raw.split())[:200]
            raise VKAPIError(-1, f"VK не принял фото (HTTP {status}, ответ: {short})", "photos.upload")
        saved = await self.api.call(
            "photos.saveMessagesPhoto", photo=uploaded["photo"], server=uploaded["server"], hash=uploaded["hash"],
        )
        photo = saved[0]
        key = f"_{photo['access_key']}" if photo.get("access_key") else ""
        return f"photo{photo['owner_id']}_{photo['id']}{key}"

    async def user_photo(self, user_id: int, max_bytes: int = 3 * 1024 * 1024) -> bytes | None:
        """Аватарка пользователя или None. Пробует размеры по очереди (200 → 400 → 100) и берёт
        первый файл, который действительно открывается как картинка."""
        fields = ("photo_200", "photo_400_orig", "photo_100")
        try:
            resp = await self.api.call("users.get", user_ids=user_id, fields=",".join(fields))
        except VKAPIError as exc:
            log.warning("Аватарка: users.get не удался: %s", exc)
            return None
        user = (resp or [{}])[0] if resp else {}
        urls = [user.get(f) for f in fields if user.get(f)]
        if not urls:
            log.warning("Аватарка: ВК не вернул ссылок на фото", extra={"data": {"user_id": user_id}})
            return None
        problems: list[str] = []
        for url in urls:
            if "camera_" in url or "deactivated_" in url:
                return None  # у пользователя нет фото — рисуем инициалы
            data, problem = await self._download_image(url, max_bytes)
            if data is not None:
                return data
            problems.append(problem)
        log.warning("Аватарка: не удалось получить ни один размер",
                    extra={"data": {"user_id": user_id, "problems": problems}})
        return None

    async def _download_image(self, url: str, max_bytes: int) -> tuple[bytes | None, str]:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not host.endswith(_VK_MEDIA_HOSTS):
            return None, f"неожиданный адрес {host}"
        try:
            async with self.api.session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    return None, f"{host}: HTTP {r.status}"
                content_type = r.headers.get("Content-Type", "")
                chunks: list[bytes] = []
                size = 0
                async for chunk in r.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        return None, f"{host}: файл больше {max_bytes} байт"
                    chunks.append(chunk)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            return None, f"{host}: {type(exc).__name__}"
        data = b"".join(chunks)
        if not data:
            return None, f"{host}: пустой ответ"
        if not _is_image(data):
            return None, f"{host}: не картинка ({content_type}, начало {data[:12]!r})"
        return data, ""

    async def edit(
        self, peer_id: int, cmid: int, text: str, keyboard: dict | None = None,
        attachment: str | None = None, keep_keyboard: bool = False,
    ) -> None:
        """Изменить сообщение. С attachment текст может быть пустым.

        keep_keyboard — не трогать клавиатуру сообщения (например, кнопки внизу чата).
        """
        await self.api.call(
            "messages.edit",
            peer_id=peer_id,
            conversation_message_id=cmid,
            message=split_text(text)[0] if (text or not attachment) else None,
            attachment=attachment,
            keyboard=None if keep_keyboard else (keyboard if keyboard is not None else EMPTY_INLINE),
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

    async def delete_messages(self, peer_id: int, cmids: Iterable[int]) -> dict[int, str]:
        """Удалить сообщения у всех. Возвращает {cmid: причина} для сообщений, которые ВК удалить
        не дал (например, «admin message» — сообщение админа беседы). Ошибка запроса целиком —
        исключение VKAPIError."""
        ids = [c for c in cmids if c]
        if not ids:
            return {}
        resp = await self.api.call("messages.delete", peer_id=peer_id, cmids=ids, delete_for_all=1)
        failed: dict[int, str] = {}
        if isinstance(resp, list):
            for item in resp:
                if isinstance(item, dict) and (item.get("error") or item.get("response") == 0):
                    cmid = item.get("conversation_message_id") or item.get("cmid")
                    if cmid:
                        failed[int(cmid)] = str((item.get("error") or {}).get("description", ""))
        elif isinstance(resp, dict):
            failed = {int(k): "" for k, v in resp.items() if str(k).isdigit() and not v}
        if failed:
            log.info("ВК не удалил сообщения", extra={"data": {"peer_id": peer_id, "cmids": list(failed),
                                                             "response": str(resp)[:300]}})
        return failed

    async def pin(self, peer_id: int, cmid: int) -> None:
        await self.api.call("messages.pin", peer_id=peer_id, conversation_message_id=cmid)

    async def unpin(self, peer_id: int) -> None:
        await self.api.call("messages.unpin", peer_id=peer_id)

    # --- участники -----------------------------------------------------------------
    async def kick(self, peer_id: int, user_id: int) -> None:
        await self.api.call("messages.removeChatUser", chat_id=chat_id_of(peer_id), member_id=user_id)

    async def leave(self, peer_id: int) -> None:
        await self.api.call("messages.removeChatUser", chat_id=chat_id_of(peer_id), member_id=self.bot_member_id)

    async def get_members(self, peer_id: int, page_size: int = 200) -> dict:
        """Все участники беседы (messages.getConversationMembers, порциями по 200).

        Доступно только если бот — администратор беседы.
        """
        items: list[dict] = []
        profiles: list[dict] = []
        groups: list[dict] = []
        offset = 0
        total = None
        while True:
            resp = await self.api.call(
                "messages.getConversationMembers", peer_id=peer_id, offset=offset, count=page_size,
                fields="first_name,last_name,screen_name",
            ) or {}
            batch = resp.get("items", [])
            items += batch
            profiles += resp.get("profiles", [])
            groups += resp.get("groups", [])
            total = resp.get("count", total)
            offset += page_size
            if not batch or len(batch) < page_size or (total is not None and offset >= total):
                break
        return {"count": total if total is not None else len(items), "items": items,
                "profiles": profiles, "groups": groups}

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

    async def resolve_screen_name(self, screen_name: str) -> int | None:
        """ID пользователя по короткому имени (camelot_om) или None, если это не пользователь."""
        try:
            resp = await self.api.call("utils.resolveScreenName", screen_name=screen_name)
        except VKAPIError:
            return None
        if isinstance(resp, dict) and resp.get("type") == "user" and resp.get("object_id"):
            return int(resp["object_id"])
        return None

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
