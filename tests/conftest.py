import asyncio
import os
from pathlib import Path

import pytest

from app.config import Config
from app.vk import PEER_OFFSET

GROUP_ID = 100
OWNER_ID = 1  # глобальный владелец бота
PEER = PEER_OFFSET + 1


class FakeVK:
    """Подмена адаптера VK: записывает вызовы и эмулирует беседу."""

    def __init__(self, group_id: int):
        self.group_id = group_id
        self.sent: list[tuple[int, str, dict | None]] = []
        self.keys: list[str | None] = []
        self.attachments: list[str | None] = []
        self.uploads: list[bytes] = []
        self.edit_attachments: list[str | None] = []
        self.undeletable: set[int] = set()  # cmid, которые «ВК» не даёт удалить
        self.fail_upload = False
        self.edits: list[tuple[int, int, str]] = []
        self.kicked: list[tuple[int, int]] = []
        self.restricted: list[tuple[int, int, bool]] = []
        self.deleted: list[int] = []
        self.is_admin = False
        self.members: dict[int, dict] = {}
        self._cmid = 1000

    @property
    def bot_member_id(self) -> int:
        return -self.group_id

    async def send(self, peer_id, text, keyboard=None, mentions=False, parse_links=False, dedup_key=None,
                   attachment=None, reply_to=None):
        self._cmid += 1
        self.sent.append((peer_id, text, keyboard))
        self.keys.append(dedup_key)
        self.attachments.append(attachment)
        return self._cmid

    async def upload_message_photo(self, peer_id, data, filename="image.png"):
        if self.fail_upload:
            from app.vk import VKAPIError
            raise VKAPIError(-1, "upload failed", "photos.upload")
        self.uploads.append(data)
        return f"photo-{self.group_id}_{len(self.uploads)}"

    async def user_photo(self, user_id, max_bytes=0):
        return None

    async def edit(self, peer_id, cmid, text, keyboard=None, attachment=None, keep_keyboard=False):
        self.edits.append((peer_id, cmid, text))
        self.edit_attachments.append(attachment)

    async def answer_event(self, *a, **k):
        pass

    async def delete_messages(self, peer_id, cmids):
        failed = {c: "Access denied: message can not be deleted (admin message)" for c in cmids if c in self.undeletable}
        self.deleted.extend(c for c in cmids if c not in self.undeletable)
        return failed

    async def kick(self, peer_id, user_id):
        self.kicked.append((peer_id, user_id))

    async def leave(self, peer_id):
        pass

    async def pin(self, peer_id, cmid):
        pass

    async def unpin(self, peer_id):
        pass

    async def restrict(self, peer_id, user_id, read_only, seconds=None):
        self.restricted.append((peer_id, user_id, read_only))

    async def get_members(self, peer_id):
        from app.vk import VKAPIError

        if not self.is_admin:
            raise VKAPIError(917, "no access", "messages.getConversationMembers")
        items = [{"member_id": -self.group_id, "is_admin": True}]
        items += [{"member_id": uid, **flags} for uid, flags in self.members.items()]
        profiles = [{"id": uid, "first_name": f"User{uid}", "last_name": ""} for uid in self.members]
        return {"items": items, "profiles": profiles}

    async def get_conversations(self, peer_ids):
        return {p: {"peer": {"id": p}, "chat_settings": {"title": "Тестовая беседа"}, "can_write": {"allowed": True}} for p in peer_ids}

    async def users_get(self, ids):
        return {i: f"User{i}" for i in ids}

    async def resolve_screen_name(self, name):
        return int(name[4:]) if name.startswith("user") and name[4:].isdigit() else None

    async def users_info(self, ids):
        return {i: (f"User{i}", f"user{i}") for i in ids}

    def last(self) -> str:
        return self.sent[-1][1] if self.sent else ""

    def texts(self) -> str:
        return "\n---\n".join(t for _, t, _ in self.sent)


@pytest.fixture
def bot(tmp_path: Path):
    os.environ.update({
        "VK_TOKEN": "test-token-123456",
        "VK_GROUP_ID": str(GROUP_ID),
        "BOT_OWNER_IDS": str(OWNER_ID),
        "DATA_DIR": str(tmp_path),
        "LOG_TO_FILE": "false",
    })
    config = Config.from_env()
    from app.bot import Bot

    b = Bot(config)
    b.vk = FakeVK(GROUP_ID)  # type: ignore[assignment]
    loop = asyncio.new_event_loop()
    loop.run_until_complete(b.db.connect())
    entries = [
        {"command": c.name, "aliases": list(c.aliases), "permission": c.permission,
         "cooldown": 0, "scope": c.scope, "description": c.description}
        for c in b.registry.commands.values()
    ]
    b._global_registry = loop.run_until_complete(b.repo.sync_registry(entries))
    b.loop = loop  # type: ignore[attr-defined]
    yield b
    loop.run_until_complete(b.db.close())
    loop.close()


_counter = {"cmid": 0, "event": 0}


def message(text="", from_id=2, peer_id=PEER, reply_from=None, action=None):
    _counter["cmid"] += 1
    _counter["event"] += 1
    msg = {"peer_id": peer_id, "from_id": from_id, "text": text, "conversation_message_id": _counter["cmid"]}
    if reply_from:
        msg["reply_message"] = {"from_id": reply_from, "conversation_message_id": 1, "text": "плохое сообщение"}
    if action:
        msg["action"] = action
    return {"type": "message_new", "event_id": f"ev{_counter['event']}", "object": {"message": msg}}


def run(bot, update):
    bot.loop.run_until_complete(bot.router.handle(update))
