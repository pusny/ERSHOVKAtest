"""Низкоуровневый клиент VK API: троттлинг, повторы с backoff, обработка ошибок."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import aiohttp

log = logging.getLogger(__name__)

# 1 — unknown, 6 — too many requests per second, 9 — flood control, 10 — internal server error
RETRY_CODES = {1, 6, 10}
FLOOD_CODE = 9
MAX_ATTEMPTS = 5


class VKAPIError(Exception):
    def __init__(self, code: int, message: str, method: str):
        super().__init__(f"[{code}] {message} ({method})")
        self.code = code
        self.message = message
        self.method = method


def _encode(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (list, tuple, set, frozenset)):
        return ",".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


class VKAPI:
    BASE_URL = "https://api.vk.com/method/"

    def __init__(self, token: str, version: str, rps: float = 18.0):
        self._token = token
        self._version = version
        self._min_interval = 1.0 / rps
        self._last_call = 0.0
        self._rl_lock = asyncio.Lock()
        self._session: aiohttp.ClientSession | None = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("VKAPI не запущен")
        return self._session

    async def start(self) -> None:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40))

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def _throttle(self) -> None:
        loop = asyncio.get_running_loop()
        async with self._rl_lock:
            wait = self._last_call + self._min_interval - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = loop.time()

    async def call(self, method: str, **params: Any) -> Any:
        data = {k.rstrip("_"): _encode(v) for k, v in params.items() if v is not None}
        data["access_token"] = self._token
        data["v"] = self._version

        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self._throttle()
            try:
                async with self.session.post(self.BASE_URL + method, data=data) as resp:
                    payload = await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                if attempt == MAX_ATTEMPTS:
                    raise VKAPIError(-1, f"сетевая ошибка: {type(exc).__name__}", method) from exc
                delay = min(0.5 * 2 ** attempt, 15)
                log.warning("Сетевая ошибка VK API, повтор", extra={"data": {"method": method, "attempt": attempt, "delay": delay}})
                await asyncio.sleep(delay)
                continue

            if isinstance(payload, dict) and "error" in payload:
                err = payload["error"] or {}
                code = int(err.get("error_code", -1))
                msg = str(err.get("error_msg", "unknown"))
                if attempt < MAX_ATTEMPTS and (code in RETRY_CODES or code == FLOOD_CODE):
                    delay = (1.5 * attempt) if code == FLOOD_CODE else (0.4 * attempt)
                    log.warning("VK API ошибка, повтор", extra={"data": {"method": method, "code": code, "attempt": attempt}})
                    await asyncio.sleep(delay)
                    continue
                raise VKAPIError(code, msg, method)
            if not isinstance(payload, dict):
                raise VKAPIError(-2, "неожиданный ответ VK", method)
            return payload.get("response")

        raise VKAPIError(-1, "превышено число попыток", method)
