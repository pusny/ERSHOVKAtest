import asyncio

import pytest

from app.config import Config, ConfigError
from app.vk.adapter import detect_group_id


def test_only_token_is_required(monkeypatch, tmp_path):
    for name in ("VK_GROUP_ID", "BOT_OWNER_IDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VK_TOKEN", "token-abcdef")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    cfg = Config.from_env()
    assert cfg.vk_group_id == 0
    assert cfg.bot_owner_ids == frozenset()


def test_token_missing(monkeypatch):
    monkeypatch.delenv("VK_TOKEN", raising=False)
    with pytest.raises(ConfigError):
        Config.from_env()


class _FakeAPI:
    def __init__(self, resp):
        self.resp = resp

    async def call(self, method, **params):
        assert method == "groups.getById"
        return self.resp


@pytest.mark.parametrize("resp", [{"groups": [{"id": 777}]}, [{"id": 777}]])
def test_detect_group_id(resp):
    assert asyncio.run(detect_group_id(_FakeAPI(resp))) == 777
