"""SQLite (WAL) через aiosqlite: подключение, схема, транзакции.

Идентификаторы:
  * conversations.id == peer_id беседы VK (2000000000 + chat_id), vk_chat_id == chat_id;
  * users.id == vk_user_id.
Это упрощает связи и делает записи детерминированными.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

import aiosqlite

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    vk_chat_id INTEGER NOT NULL UNIQUE,
    title TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    bot_owner_user_id INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    bot_is_admin INTEGER NOT NULL DEFAULT 0,
    last_sync_at INTEGER
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    vk_user_id INTEGER NOT NULL UNIQUE,
    display_name TEXT,
    first_seen_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    is_bot_owner INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS conversation_users (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    messages_count INTEGER NOT NULL DEFAULT 0,
    last_activity_at INTEGER,
    joined_at INTEGER NOT NULL,
    is_vk_admin INTEGER NOT NULL DEFAULT 0,
    in_chat INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (conversation_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_cu_activity ON conversation_users(conversation_id, last_activity_at);

CREATE TABLE IF NOT EXISTS nicknames (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    nick TEXT NOT NULL,
    nick_norm TEXT NOT NULL,
    set_by INTEGER,
    set_at INTEGER NOT NULL,
    PRIMARY KEY (conversation_id, user_id),
    UNIQUE (conversation_id, nick),
    UNIQUE (conversation_id, nick_norm)
);

CREATE TABLE IF NOT EXISTS roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    is_system INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 20,
    created_by INTEGER,
    created_at INTEGER NOT NULL,
    UNIQUE (conversation_id, name)
);

CREATE TABLE IF NOT EXISTS role_permissions (
    role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_node TEXT NOT NULL,
    PRIMARY KEY (role_id, permission_node)
);

CREATE TABLE IF NOT EXISTS user_roles (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    granted_by INTEGER,
    granted_at INTEGER NOT NULL,
    PRIMARY KEY (conversation_id, user_id, role_id)
);
CREATE INDEX IF NOT EXISTS ix_user_roles_user ON user_roles(user_id);

CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER,
    reason TEXT,
    created_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    removed_by INTEGER,
    removed_at INTEGER
);
CREATE INDEX IF NOT EXISTS ix_warnings ON warnings(conversation_id, user_id, active);

CREATE TABLE IF NOT EXISTS mutes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER,
    reason TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    vk_applied INTEGER NOT NULL DEFAULT 0,
    removed_by INTEGER,
    removed_at INTEGER
);
CREATE INDEX IF NOT EXISTS ix_mutes_active ON mutes(active, expires_at);
CREATE INDEX IF NOT EXISTS ix_mutes_user ON mutes(conversation_id, user_id, active);

CREATE TABLE IF NOT EXISTS bans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER,
    reason TEXT,
    created_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    removed_by INTEGER,
    removed_at INTEGER
);
CREATE INDEX IF NOT EXISTS ix_bans ON bans(conversation_id, user_id, active);

CREATE TABLE IF NOT EXISTS kicks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER,
    reason TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_kicks ON kicks(conversation_id, user_id);

CREATE TABLE IF NOT EXISTS settings (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_by INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (conversation_id, key)
);

CREATE TABLE IF NOT EXISTS projects (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    url TEXT NOT NULL,
    updated_by INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (conversation_id, key)
);

CREATE TABLE IF NOT EXISTS global_networks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    name_norm TEXT NOT NULL UNIQUE,
    owner_user_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS network_conversations (
    network_id INTEGER NOT NULL REFERENCES global_networks(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
    joined_at INTEGER NOT NULL,
    PRIMARY KEY (network_id, conversation_id)
);

CREATE TABLE IF NOT EXISTS action_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER,
    actor_id INTEGER,
    target_id INTEGER,
    command TEXT NOT NULL,
    args_json TEXT,
    result TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_action_logs ON action_logs(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS confirmations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS command_registry (
    command TEXT PRIMARY KEY,
    aliases_json TEXT NOT NULL,
    permission_node TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    cooldown_seconds INTEGER NOT NULL DEFAULT 0,
    scope TEXT NOT NULL DEFAULT 'chat',
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS command_overrides (
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    command TEXT NOT NULL,
    enabled INTEGER,
    permission_node TEXT,
    cooldown_seconds INTEGER,
    updated_by INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (conversation_id, command)
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_key TEXT PRIMARY KEY,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Колонки, добавленные после первой версии схемы (добавляются автоматически).
EXTRA_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "users": [("screen_name", "TEXT")],
    "conversation_users": [("invited_by", "INTEGER"), ("joined_via", "TEXT")],
    "command_overrides": [("alias", "TEXT")],
    "projects": [("color", "TEXT")],
    "bans": [("expires_at", "INTEGER")],
}

_in_tx: contextvars.ContextVar[bool] = contextvars.ContextVar("_in_tx", default=False)


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не подключена")
        return self._conn

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.executescript(SCHEMA)
        await self._add_missing_columns()
        row = await self.fetchone("SELECT version FROM schema_version LIMIT 1")
        if row is None:
            await self.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
        elif row["version"] < SCHEMA_VERSION:
            # Место для будущих миграций.
            await self.execute("UPDATE schema_version SET version=?", (SCHEMA_VERSION,))
        log.info("База данных готова", extra={"data": {"path": str(self.path)}})

    async def _add_missing_columns(self) -> None:
        """Добавляет колонки, появившиеся в новых версиях, в уже существующую базу."""
        for table, columns in EXTRA_COLUMNS.items():
            existing = {row["name"] for row in await self.fetchall(f"PRAGMA table_info({table})")}
            for name, sql_type in columns:
                if name not in existing:
                    await self.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
                    log.info("Добавлена колонка", extra={"data": {"table": table, "column": name}})

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @asynccontextmanager
    async def tx(self) -> AsyncIterator[None]:
        """Атомарная транзакция. Вложенные вызовы выполняются в рамках внешней."""
        if _in_tx.get():
            yield
            return
        async with self._lock:
            token = _in_tx.set(True)
            try:
                await self.conn.execute("BEGIN IMMEDIATE")
                try:
                    yield
                except BaseException:
                    await self.conn.execute("ROLLBACK")
                    raise
                else:
                    await self.conn.execute("COMMIT")
            finally:
                _in_tx.reset(token)

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Cursor:
        if _in_tx.get():
            return await self.conn.execute(sql, params)
        async with self._lock:
            return await self.conn.execute(sql, params)

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Row | None:
        async with self.conn.execute(sql, params) as cur:
            return await cur.fetchone()

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[aiosqlite.Row]:
        async with self.conn.execute(sql, params) as cur:
            return list(await cur.fetchall())

    async def fetchval(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = await self.fetchone(sql, params)
        if row is None:
            return default
        value = row[0]
        return default if value is None else value
