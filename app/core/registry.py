"""Реестр команд: алиасы (в т.ч. многословные), права, кулдауны, область действия."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Awaitable, Callable

from .parsing import BOT_SUFFIX_RE, tokenize

if TYPE_CHECKING:
    from .context import Ctx

Handler = Callable[["Ctx"], Awaitable[None]]

_WORD_RE = re.compile(r"\S+")
_CYRILLIC_RE = re.compile(r"[а-яё]", re.IGNORECASE)


@dataclass
class Command:
    name: str
    aliases: tuple[str, ...]
    permission: str
    handler: Handler
    description: str
    usage: str = ""
    cooldown: int = 0
    scope: str = "chat"  # chat | any
    category: str = "user"  # user | mod | admin | botowner
    needs_bot_admin: bool = False
    extra_perms: tuple[str, ...] = field(default_factory=tuple)
    hidden: bool = False  # не показывать в /хелп

    @property
    def ru_aliases(self) -> list[str]:
        return [a for a in self.aliases if _CYRILLIC_RE.search(a)]

    @property
    def primary(self) -> str:
        """Основное имя для показа — первый русский алиас."""
        ru = self.ru_aliases
        return "/" + (ru[0] if ru else self.aliases[0])


@dataclass
class Match:
    command: Command
    alias: str
    args_text: str
    args: list[str]


class Registry:
    def __init__(self) -> None:
        self.commands: dict[str, Command] = {}
        self._aliases: dict[tuple[str, ...], str] = {}
        self._max_words = 1

    def add(self, command: Command) -> None:
        if command.name in self.commands:
            raise ValueError(f"Команда {command.name} уже зарегистрирована")
        self.commands[command.name] = command
        for alias in command.aliases:
            key = tuple(alias.lower().split())
            if key in self._aliases:
                raise ValueError(f"Алиас «{alias}» уже занят командой {self._aliases[key]}")
            self._aliases[key] = command.name
            self._max_words = max(self._max_words, len(key))

    def get(self, name_or_alias: str) -> Command | None:
        name = name_or_alias.lower().lstrip("/")
        if name in self.commands:
            return self.commands[name]
        key = tuple(name.split())
        cmd_name = self._aliases.get(key)
        return self.commands.get(cmd_name) if cmd_name else None

    def match(self, text: str) -> Match | None:
        """text — сообщение, начинающееся с «/». Ищется самый длинный подходящий алиас."""
        text = text.strip()
        if not text.startswith("/"):
            return None
        body = text[1:]
        words = list(_WORD_RE.finditer(body))
        if not words:
            return None
        lowered = [w.group(0).lower() for w in words]
        lowered[0] = BOT_SUFFIX_RE.sub("", lowered[0])
        for n in range(min(self._max_words, len(words)), 0, -1):
            key = tuple(lowered[:n])
            name = self._aliases.get(key)
            if name is None:
                continue
            args_text = body[words[n - 1].end():].strip()
            return Match(self.commands[name], " ".join(key), args_text, tokenize(args_text))
        return None
