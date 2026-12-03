"""Контекст выполнения команды."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..vk import PEER_OFFSET
from .errors import UserError
from .i18n import perm_code
from .main_keyboard import main_keyboard
from .parsing import MENTION_RE, parse_user_ref, screen_name_of
from .permissions import Access

if TYPE_CHECKING:
    from ..bot import Bot
    from .registry import Command


@dataclass
class Ctx:
    bot: "Bot"
    peer_id: int
    user_id: int
    message: dict
    command: "Command | None" = None
    alias: str = ""
    args: list[str] = field(default_factory=list)
    args_text: str = ""
    access: Access | None = None
    _replies: int = 0

    @property
    def is_chat(self) -> bool:
        return self.peer_id > PEER_OFFSET

    @property
    def conv_id(self) -> int | None:
        return self.peer_id if self.is_chat else None

    @property
    def reply_message(self) -> dict | None:
        return self.message.get("reply_message")

    @property
    def cmid(self) -> int | None:
        return self.message.get("conversation_message_id")

    async def reply(
        self, text: str, keyboard: dict | None = None, mentions: bool = False, parse_links: bool = False,
        attachment: str | None = None, reply_to: int | None = None,
    ) -> int | None:
        # Ключ зависит только от исходного сообщения и порядкового номера ответа,
        # поэтому одинаков в любой копии бота -> VK доставит ответ один раз.
        self._replies += 1
        source = self.message.get("conversation_message_id") or self.message.get("id") or 0
        key = f"r:{self.peer_id}:{self.user_id}:{source}:{self._replies}"
        attach_main = keyboard is None and self.is_chat and await self.bot.needs_main_keyboard(self.peer_id)
        if attach_main:
            keyboard = main_keyboard()
        cmid = await self.bot.vk.send(
            self.peer_id, text, keyboard=keyboard, mentions=mentions, parse_links=parse_links, dedup_key=key,
            attachment=attachment, reply_to=reply_to,
        )
        if attach_main:
            await self.bot.mark_main_keyboard(self.peer_id)
        return cmid

    async def setting(self, key: str) -> Any:
        return await self.bot.settings.get(self.peer_id, key)

    def can(self, node: str) -> bool:
        return bool(self.access and self.access.can(node))

    def require(self, node: str) -> None:
        if not self.can(node):
            raise UserError(f"Недостаточно прав: требуется право «{perm_code(node)}».")

    def rest(self, start: int = 0) -> str:
        """Оставшиеся аргументы одной строкой."""
        return " ".join(self.args[start:]).strip()

    async def resolve_screen_names(self) -> None:
        """Заменяет вручную набранное «@camelot_om» / «vk.com/camelot_om» в первом аргументе на «id123»,
        чтобы такие цели работали так же, как выбранные из подсказки ВК упоминания."""
        if not self.args:
            return
        name = screen_name_of(self.args[0])
        if name is None:
            return
        user_id = await self.bot.vk.resolve_screen_name(name)
        if user_id:
            self.args = [f"id{user_id}"] + self.args[1:]

    def take_target(self, *, required: bool = True, allow_bare: bool = True) -> int | None:
        """Цель по реплаю, упоминанию или ID. Токен цели удаляется из self.args.

        При нескольких разных целях — ошибка.
        """
        reply_uid: int | None = None
        reply = self.reply_message
        if reply and reply.get("from_id"):
            reply_uid = int(reply["from_id"])
        else:
            fwd = self.message.get("fwd_messages") or []
            authors = {int(m["from_id"]) for m in fwd if m.get("from_id")}
            if len(authors) > 1:
                raise UserError("В пересланных сообщениях несколько авторов — укажите одну цель.")
            if authors:
                reply_uid = authors.pop()

        explicit: int | None = None
        if self.args:
            explicit = parse_user_ref(self.args[0], allow_bare=allow_bare and reply_uid is None)
            if explicit is not None:
                self.args = self.args[1:]

        extra = [t for t in self.args if MENTION_RE.match(t) and t.lower().startswith("[id")]
        if extra:
            raise UserError("Указано несколько целей. Укажите одного пользователя.")
        if reply_uid is not None and explicit is not None and reply_uid != explicit:
            raise UserError("Указано несколько целей (реплай и упоминание). Укажите одного пользователя.")

        target = explicit if explicit is not None else reply_uid
        if target is not None and target <= 0:
            raise UserError("Команду нельзя применить к сообществу или боту.")
        if required and target is None:
            raise UserError("Укажите цель: ответьте на сообщение, упомяните пользователя или укажите ID.")
        return target
