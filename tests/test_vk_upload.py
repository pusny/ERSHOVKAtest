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


class _PagedAPI:
    def __init__(self, total):
        self.total = total
        self.calls = []

    async def call(self, method, **params):
        self.calls.append(params)
        off, cnt = params["offset"], params["count"]
        ids = range(off + 1, min(off + cnt, self.total) + 1)
        return {"count": self.total, "items": [{"member_id": i} for i in ids],
                "profiles": [{"id": i} for i in ids]}


def test_get_members_reads_all_pages():
    api = _PagedAPI(450)
    vk = VK(api=api, group_id=1)  # type: ignore[arg-type]
    data = asyncio.run(vk.get_members(2_000_000_001))
    assert len(data["items"]) == 450 and data["count"] == 450
    assert [c["offset"] for c in api.calls] == [0, 200, 400]


class _Resp:
    def __init__(self, data, status=200):
        self.data, self.status, self.headers = data, status, {"Content-Type": "image/jpeg"}
        outer = self

        class _Content:
            async def iter_chunked(self, n):
                for i in range(0, len(outer.data), n):
                    yield outer.data[i:i + n]

        self.content = _Content()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, files):
        self.files = files
        self.requested = []

    def get(self, url, timeout=None):
        self.requested.append(url)
        return _Resp(self.files[url])


class _PhotoAPI:
    def __init__(self, user, files):
        self.user = user
        self.session = _Session(files)

    async def call(self, method, **params):
        return [self.user]


def _jpeg():
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (200, 100, 50)).save(buf, "JPEG")
    return buf.getvalue()


def test_user_photo_falls_back_to_next_size():
    big = "https://sun9-1.userapi.com/big.jpg"
    small = "https://sun9-1.userapi.com/small.jpg"
    api = _PhotoAPI({"photo_400_orig": big, "photo_200": small}, {big: b"<html>oops</html>", small: _jpeg()})
    vk = VK(api=api, group_id=1)  # type: ignore[arg-type]
    data = asyncio.run(vk.user_photo(5))
    assert data == _jpeg() and api.session.requested == [big, small]


def test_user_photo_without_photo():
    api = _PhotoAPI({"photo_400_orig": "https://vk.com/images/camera_400.png"}, {})
    vk = VK(api=api, group_id=1)  # type: ignore[arg-type]
    assert asyncio.run(vk.user_photo(5)) is None
