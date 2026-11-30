"""Bots LongPoll API сообщества."""
from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator

import aiohttp

from .api import VKAPI, VKAPIError

log = logging.getLogger(__name__)


class BotsLongPoll:
    def __init__(self, api: VKAPI, group_id: int, wait: int = 25):
        self.api = api
        self.group_id = group_id
        self.wait = wait
        self.server = ""
        self.key = ""
        self.ts = ""

    async def _refresh(self, keep_ts: bool = False) -> None:
        resp = await self.api.call("groups.getLongPollServer", group_id=self.group_id)
        self.server = resp["server"]
        self.key = resp["key"]
        if not keep_ts or not self.ts:
            self.ts = str(resp["ts"])

    async def listen(self) -> AsyncIterator[dict]:
        backoff = 1.0
        while True:
            try:
                await self._refresh()
                break
            except VKAPIError as exc:
                log.error("Не удалось получить LongPoll-сервер: %s", exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
        log.info("LongPoll подключён")

        backoff = 1.0
        while True:
            try:
                async with self.api.session.get(
                    self.server,
                    params={"act": "a_check", "key": self.key, "ts": self.ts, "wait": self.wait},
                    timeout=aiohttp.ClientTimeout(total=self.wait + 15),
                ) as resp:
                    data = await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                log.warning("Ошибка LongPoll-запроса: %s", type(exc).__name__)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            backoff = 1.0

            if not isinstance(data, dict):
                continue
            failed = data.get("failed")
            if failed:
                if failed == 1 and "ts" in data:
                    self.ts = str(data["ts"])
                    continue
                try:
                    await self._refresh(keep_ts=(failed == 2))
                except VKAPIError as exc:
                    log.error("Не удалось обновить LongPoll-ключ: %s", exc)
                    await asyncio.sleep(5)
                continue

            self.ts = str(data.get("ts", self.ts))
            for update in data.get("updates", []) or []:
                yield update
