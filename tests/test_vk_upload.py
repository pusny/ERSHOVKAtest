import asyncio

import pytest

from app.vk import VKAPIError
from app.vk.adapter import VK


def _vk_with(results):
    vk = VK(api=None, group_id=1)  # type: ignore[arg-type]
    calls = []

    async def once(peer_id, data, filename, content_type):
        calls.append(content_type)
        result = results[len(calls) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    vk._upload_message_photo_once = once  # type: ignore[method-assign]
    return vk, calls


def test_upload_retries_until_success(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
    err = VKAPIError(-1, "VK не принял фото", "photos.upload")
    vk, calls = _vk_with([err, err, "photo-1_5"])
    assert asyncio.run(vk.upload_message_photo(2_000_000_001, b"x", "stats.jpg")) == "photo-1_5"
    assert calls == ["image/jpeg"] * 3


def test_upload_does_not_retry_without_rights(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
    vk, calls = _vk_with([VKAPIError(15, "Access denied", "photos.getMessagesUploadServer")])
    with pytest.raises(VKAPIError):
        asyncio.run(vk.upload_message_photo(2_000_000_001, b"x"))
    assert len(calls) == 1


async def _noop():
    return None
