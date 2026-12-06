"""Доступ к данным. Только параметризованные запросы."""
from __future__ import annotations

import json
import time
from typing import Any, Iterable

import aiosqlite

from .db import Database

Row = aiosqlite.Row

MOD_TABLES = {"warns": "warnings", "mutes": "mutes", "kicks": "kicks", "bans": "bans"}


def now() -> int:
    return int(time.time())


def _placeholders(n: int) -> str:
    return ",".join("?" * n)


def like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Repo:
    def __init__(self, db: Database):
        self.db = db

    # ======================================================================= беседы
    async def get_conversation(self, peer_id: int) -> Row | None:
        return await self.db.fetchone("SELECT * FROM conversations WHERE id=?", (peer_id,))

    async def ensure_conversation(self, peer_id: int, chat_id: int) -> tuple[Row, bool]:
        """Создать запись беседы при необходимости. Возвращает (row, created)."""
        row = await self.get_conversation(peer_id)
        if row is not None:
            if row["status"] != "active":
                await self.db.execute(
                    "UPDATE conversations SET status='active', updated_at=? WHERE id=?", (now(), peer_id)
                )
                row = await self.get_conversation(peer_id)
            return row, False  # type: ignore[return-value]
        ts = now()
        await self.db.execute(
            "INSERT OR IGNORE INTO conversations(id, vk_chat_id, status, created_at, updated_at) VALUES (?,?,?,?,?)",
            (peer_id, chat_id, "active", ts, ts),
        )
        return await self.get_conversation(peer_id), True  # type: ignore[return-value]

    async def set_conversation_owner_if_empty(self, peer_id: int, user_id: int) -> bool:
        cur = await self.db.execute(
            "UPDATE conversations SET bot_owner_user_id=?, updated_at=? WHERE id=? AND bot_owner_user_id IS NULL",
            (user_id, now(), peer_id),
        )
        return cur.rowcount > 0

    async def set_conversation_owner(self, peer_id: int, user_id: int | None) -> None:
        await self.db.execute(
            "UPDATE conversations SET bot_owner_user_id=?, updated_at=? WHERE id=?", (user_id, now(), peer_id)
        )

    async def set_bot_admin(self, peer_id: int, is_admin: bool) -> None:
        await self.db.execute(
            "UPDATE conversations SET bot_is_admin=?, last_sync_at=?, updated_at=? WHERE id=?",
            (1 if is_admin else 0, now(), now(), peer_id),
        )

    async def set_conversation_title(self, peer_id: int, title: str | None) -> None:
        await self.db.execute(
            "UPDATE conversations SET title=?, last_sync_at=?, updated_at=? WHERE id=?",
            (title, now(), now(), peer_id),
        )

    async def set_conversation_status(self, peer_id: int, status: str) -> None:
        extra = ", bot_is_admin=0" if status != "active" else ""
        await self.db.execute(
            f"UPDATE conversations SET status=?, updated_at=?{extra} WHERE id=?", (status, now(), peer_id)
        )

    async def delete_conversation(self, peer_id: int) -> None:
        await self.db.execute("DELETE FROM conversations WHERE id=?", (peer_id,))

    async def list_conversations(self, offset: int = 0, limit: int = 1000, status: str | None = None) -> list[Row]:
        if status:
            return await self.db.fetchall(
                "SELECT * FROM conversations WHERE status=? ORDER BY id LIMIT ? OFFSET ?", (status, limit, offset)
            )
        return await self.db.fetchall("SELECT * FROM conversations ORDER BY id LIMIT ? OFFSET ?", (limit, offset))

    async def count_conversations(self) -> int:
        return await self.db.fetchval("SELECT COUNT(*) FROM conversations", default=0)

    # ======================================================================= пользователи
    async def upsert_user(
        self, user_id: int, display_name: str | None = None, is_bot_owner: bool = False,
        screen_name: str | None = None,
    ) -> None:
        ts = now()
        await self.db.execute(
            """
            INSERT INTO users(id, vk_user_id, display_name, first_seen_at, updated_at, is_bot_owner, screen_name)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                display_name=COALESCE(excluded.display_name, users.display_name),
                screen_name=COALESCE(excluded.screen_name, users.screen_name),
                is_bot_owner=excluded.is_bot_owner,
                updated_at=excluded.updated_at
            """,
            (user_id, user_id, display_name, ts, ts, 1 if is_bot_owner else 0, screen_name),
        )

    async def get_users(self, user_ids: Iterable[int]) -> dict[int, Row]:
        ids = list({int(u) for u in user_ids})
        if not ids:
            return {}
        rows = await self.db.fetchall(f"SELECT * FROM users WHERE id IN ({_placeholders(len(ids))})", ids)
        return {r["id"]: r for r in rows}

    async def get_user(self, user_id: int) -> Row | None:
        return await self.db.fetchone("SELECT * FROM users WHERE id=?", (user_id,))

    async def touch_member(self, peer_id: int, user_id: int, count_message: bool = True) -> None:
        ts = now()
        await self.db.execute(
            """
            INSERT INTO conversation_users(conversation_id, user_id, messages_count, last_activity_at, joined_at, in_chat)
            VALUES (?,?,?,?,?,1)
            ON CONFLICT(conversation_id, user_id) DO UPDATE SET
                messages_count=conversation_users.messages_count + excluded.messages_count,
                last_activity_at=excluded.last_activity_at,
                in_chat=1
            """,
            (peer_id, user_id, 1 if count_message else 0, ts, ts),
        )

    async def ensure_member(
        self, peer_id: int, user_id: int, in_chat: bool = True,
        invited_by: int | None = None, joined_via: str | None = None,
    ) -> None:
        """joined_via: «user» — пригласил invited_by, «link» — вошёл по ссылке."""
        await self.db.execute(
            """
            INSERT INTO conversation_users(conversation_id, user_id, joined_at, in_chat, invited_by, joined_via)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(conversation_id, user_id) DO UPDATE SET
                in_chat=excluded.in_chat,
                invited_by=CASE WHEN excluded.joined_via IS NOT NULL THEN excluded.invited_by
                                ELSE conversation_users.invited_by END,
                joined_via=COALESCE(excluded.joined_via, conversation_users.joined_via)
            """,
            (peer_id, user_id, now(), 1 if in_chat else 0, invited_by, joined_via),
        )

    async def set_member_in_chat(self, peer_id: int, user_id: int, in_chat: bool) -> None:
        await self.db.execute(
            "UPDATE conversation_users SET in_chat=? WHERE conversation_id=? AND user_id=?",
            (1 if in_chat else 0, peer_id, user_id),
        )

    async def sync_members(
        self, peer_id: int, present: Iterable[int], admins: Iterable[int],
        invited: dict[int, int] | None = None,
    ) -> None:
        present_ids = list(set(present))
        admin_ids = set(admins)
        ts = now()
        async with self.db.tx():
            await self.db.execute(
                "UPDATE conversation_users SET in_chat=0, is_vk_admin=0 WHERE conversation_id=?", (peer_id,)
            )
            for uid in present_ids:
                await self.db.execute(
                    """
                    INSERT INTO conversation_users(conversation_id, user_id, joined_at, in_chat, is_vk_admin, invited_by)
                    VALUES (?,?,?,1,?,?)
                    ON CONFLICT(conversation_id, user_id) DO UPDATE SET in_chat=1, is_vk_admin=excluded.is_vk_admin,
                        invited_by=COALESCE(conversation_users.invited_by, excluded.invited_by)
                    """,
                    (peer_id, uid, ts, 1 if uid in admin_ids else 0, (invited or {}).get(uid)),
                )

    async def member(self, peer_id: int, user_id: int) -> Row | None:
        return await self.db.fetchone(
            "SELECT * FROM conversation_users WHERE conversation_id=? AND user_id=?", (peer_id, user_id)
        )

    async def vk_admins(self, peer_id: int) -> list[int]:
        rows = await self.db.fetchall(
            "SELECT user_id FROM conversation_users WHERE conversation_id=? AND is_vk_admin=1 AND in_chat=1",
            (peer_id,),
        )
        return [r["user_id"] for r in rows]

    async def online(self, peer_id: int, since: int) -> list[Row]:
        return await self.db.fetchall(
            """SELECT user_id, last_activity_at FROM conversation_users
               WHERE conversation_id=? AND last_activity_at>=? AND in_chat=1
               ORDER BY last_activity_at DESC""",
            (peer_id, since),
        )

    async def members_in_chat(self, peer_id: int) -> list[int]:
        rows = await self.db.fetchall(
            "SELECT user_id FROM conversation_users WHERE conversation_id=? AND in_chat=1 ORDER BY user_id", (peer_id,)
        )
        return [r["user_id"] for r in rows]

    async def top_messages(self, peer_id: int, limit: int) -> list[Row]:
        return await self.db.fetchall(
            """SELECT user_id, messages_count AS value FROM conversation_users
               WHERE conversation_id=? AND messages_count>0 ORDER BY messages_count DESC LIMIT ?""",
            (peer_id, limit),
        )

    async def message_rank(self, peer_id: int, user_id: int) -> tuple[int | None, int]:
        """Место участника по числу сообщений и сколько всего участников писали."""
        total = await self.db.fetchval(
            "SELECT COUNT(*) FROM conversation_users WHERE conversation_id=? AND messages_count>0", (peer_id,), 0
        )
        mine = await self.db.fetchval(
            "SELECT messages_count FROM conversation_users WHERE conversation_id=? AND user_id=?", (peer_id, user_id), 0
        )
        if not mine:
            return None, total
        above = await self.db.fetchval(
            "SELECT COUNT(*) FROM conversation_users WHERE conversation_id=? AND messages_count>?", (peer_id, mine), 0
        )
        return above + 1, total

    async def top_mod(self, peer_id: int, kind: str, limit: int) -> list[Row]:
        table = MOD_TABLES[kind]
        return await self.db.fetchall(
            f"""SELECT user_id, COUNT(*) AS value FROM {table}
                WHERE conversation_id=? GROUP BY user_id ORDER BY value DESC LIMIT ?""",
            (peer_id, limit),
        )

    async def count_mod(self, peer_id: int, user_id: int, kind: str, active_only: bool = False) -> int:
        table = MOD_TABLES[kind]
        cond = " AND active=1" if active_only and kind != "kicks" else ""
        return await self.db.fetchval(
            f"SELECT COUNT(*) FROM {table} WHERE conversation_id=? AND user_id=?{cond}", (peer_id, user_id), 0
        )

    async def search_members(self, peer_id: int, query: str, offset: int, limit: int) -> tuple[list[Row], int]:
        pattern = f"%{like_escape(query.casefold())}%"
        base = """
            FROM conversation_users cu
            LEFT JOIN users u ON u.id = cu.user_id
            LEFT JOIN nicknames n ON n.conversation_id = cu.conversation_id AND n.user_id = cu.user_id
            WHERE cu.conversation_id=? AND (
                n.nick_norm LIKE ? ESCAPE '\\' OR lower(u.display_name) LIKE ? ESCAPE '\\'
                OR u.display_name LIKE ? ESCAPE '\\' OR CAST(cu.user_id AS TEXT) LIKE ? ESCAPE '\\'
            )
        """
        params = (peer_id, pattern, pattern, f"%{like_escape(query)}%", pattern)
        total = await self.db.fetchval("SELECT COUNT(*) " + base, params, 0)
        rows = await self.db.fetchall(
            "SELECT cu.user_id, n.nick, u.display_name " + base + " ORDER BY cu.user_id LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        return rows, total

    # ======================================================================= ники
    async def get_nick(self, peer_id: int, user_id: int) -> str | None:
        return await self.db.fetchval(
            "SELECT nick FROM nicknames WHERE conversation_id=? AND user_id=?", (peer_id, user_id)
        )

    async def nick_owner(self, peer_id: int, nick_norm: str) -> int | None:
        return await self.db.fetchval(
            "SELECT user_id FROM nicknames WHERE conversation_id=? AND nick_norm=?", (peer_id, nick_norm)
        )

    async def set_nick(self, peer_id: int, user_id: int, nick: str, nick_norm: str, set_by: int) -> None:
        await self.db.execute(
            """
            INSERT INTO nicknames(conversation_id, user_id, nick, nick_norm, set_by, set_at) VALUES (?,?,?,?,?,?)
            ON CONFLICT(conversation_id, user_id) DO UPDATE SET
                nick=excluded.nick, nick_norm=excluded.nick_norm, set_by=excluded.set_by, set_at=excluded.set_at
            """,
            (peer_id, user_id, nick, nick_norm, set_by, now()),
        )

    async def delete_nick(self, peer_id: int, user_id: int) -> bool:
        cur = await self.db.execute(
            "DELETE FROM nicknames WHERE conversation_id=? AND user_id=?", (peer_id, user_id)
        )
        return cur.rowcount > 0

    async def delete_all_nicks(self, peer_id: int) -> int:
        cur = await self.db.execute("DELETE FROM nicknames WHERE conversation_id=?", (peer_id,))
        return cur.rowcount

    async def list_nicks(self, peer_id: int, offset: int, limit: int) -> tuple[list[Row], int]:
        total = await self.db.fetchval("SELECT COUNT(*) FROM nicknames WHERE conversation_id=?", (peer_id,), 0)
        rows = await self.db.fetchall(
            "SELECT user_id, nick FROM nicknames WHERE conversation_id=? ORDER BY nick_norm LIMIT ? OFFSET ?",
            (peer_id, limit, offset),
        )
        return rows, total

    async def nick_map(self, peer_id: int, user_ids: Iterable[int]) -> dict[int, str]:
        ids = list({int(u) for u in user_ids})
        if not ids:
            return {}
        rows = await self.db.fetchall(
            f"SELECT user_id, nick FROM nicknames WHERE conversation_id=? AND user_id IN ({_placeholders(len(ids))})",
            (peer_id, *ids),
        )
        return {r["user_id"]: r["nick"] for r in rows}

    async def users_with_nicks(self, peer_id: int) -> set[int]:
        rows = await self.db.fetchall("SELECT user_id FROM nicknames WHERE conversation_id=?", (peer_id,))
        return {r["user_id"] for r in rows}

    # ======================================================================= роли
    async def get_role(self, peer_id: int, name: str) -> Row | None:
        return await self.db.fetchone("SELECT * FROM roles WHERE conversation_id=? AND name=?", (peer_id, name))

    async def list_roles(self, peer_id: int) -> list[Row]:
        return await self.db.fetchall(
            "SELECT * FROM roles WHERE conversation_id=? ORDER BY priority DESC, name", (peer_id,)
        )

    async def create_role(
        self, peer_id: int, name: str, description: str, priority: int, created_by: int | None,
        perms: Iterable[str] = (), is_system: bool = False,
    ) -> int:
        async with self.db.tx():
            cur = await self.db.execute(
                """INSERT INTO roles(conversation_id, name, description, is_system, priority, created_by, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (peer_id, name, description, 1 if is_system else 0, priority, created_by, now()),
            )
            role_id = int(cur.lastrowid)
            for perm in perms:
                await self.db.execute(
                    "INSERT OR IGNORE INTO role_permissions(role_id, permission_node) VALUES (?,?)", (role_id, perm)
                )
        return role_id

    async def move_role_holders(self, old_role_id: int, new_role_id: int) -> None:
        """Все, у кого была старая роль, получают новую (у кого она уже есть — без дублей)."""
        await self.db.execute(
            "UPDATE OR IGNORE user_roles SET role_id=? WHERE role_id=?", (new_role_id, old_role_id)
        )
        await self.db.execute("DELETE FROM user_roles WHERE role_id=?", (old_role_id,))

    async def delete_role(self, role_id: int) -> None:
        await self.db.execute("DELETE FROM roles WHERE id=?", (role_id,))

    async def make_system_role(self, role_id: int, priority: int, description: str) -> None:
        await self.db.execute(
            "UPDATE roles SET is_system=1, priority=?, description=? WHERE id=?", (priority, description, role_id)
        )

    async def make_custom_role(self, role_id: int) -> None:
        await self.db.execute("UPDATE roles SET is_system=0 WHERE id=?", (role_id,))

    async def role_has_holders(self, role_id: int) -> bool:
        return bool(await self.db.fetchval("SELECT 1 FROM user_roles WHERE role_id=? LIMIT 1", (role_id,)))

    async def set_role_description(self, role_id: int, description: str) -> None:
        await self.db.execute("UPDATE roles SET description=? WHERE id=?", (description, role_id))

    async def set_role_priority(self, role_id: int, priority: int) -> None:
        await self.db.execute("UPDATE roles SET priority=? WHERE id=?", (priority, role_id))

    async def role_perms(self, role_ids: Iterable[int]) -> dict[int, set[str]]:
        ids = list(set(role_ids))
        result: dict[int, set[str]] = {i: set() for i in ids}
        if not ids:
            return result
        rows = await self.db.fetchall(
            f"SELECT role_id, permission_node FROM role_permissions WHERE role_id IN ({_placeholders(len(ids))})", ids
        )
        for r in rows:
            result[r["role_id"]].add(r["permission_node"])
        return result

    async def add_role_perm(self, role_id: int, perm: str) -> bool:
        cur = await self.db.execute(
            "INSERT OR IGNORE INTO role_permissions(role_id, permission_node) VALUES (?,?)", (role_id, perm)
        )
        return cur.rowcount > 0

    async def remove_role_perm(self, role_id: int, perm: str) -> bool:
        cur = await self.db.execute(
            "DELETE FROM role_permissions WHERE role_id=? AND permission_node=?", (role_id, perm)
        )
        return cur.rowcount > 0

    async def replace_role_perms(self, role_id: int, perms: Iterable[str]) -> None:
        async with self.db.tx():
            await self.db.execute("DELETE FROM role_permissions WHERE role_id=?", (role_id,))
            for perm in perms:
                await self.db.execute(
                    "INSERT OR IGNORE INTO role_permissions(role_id, permission_node) VALUES (?,?)", (role_id, perm)
                )

    async def user_roles(self, peer_id: int, user_id: int) -> list[Row]:
        return await self.db.fetchall(
            """SELECT r.*, ur.granted_by AS granted_by FROM user_roles ur JOIN roles r ON r.id = ur.role_id
               WHERE ur.conversation_id=? AND ur.user_id=? ORDER BY r.priority DESC""",
            (peer_id, user_id),
        )

    async def has_any_role(self, peer_id: int, user_id: int) -> bool:
        return bool(await self.db.fetchval(
            "SELECT 1 FROM user_roles WHERE conversation_id=? AND user_id=? LIMIT 1", (peer_id, user_id)
        ))

    async def grant_role(self, peer_id: int, user_id: int, role_id: int, granted_by: int | None) -> bool:
        cur = await self.db.execute(
            """INSERT OR IGNORE INTO user_roles(conversation_id, user_id, role_id, granted_by, granted_at)
               VALUES (?,?,?,?,?)""",
            (peer_id, user_id, role_id, granted_by, now()),
        )
        return cur.rowcount > 0

    async def revoke_role(self, peer_id: int, user_id: int, role_id: int) -> bool:
        cur = await self.db.execute(
            "DELETE FROM user_roles WHERE conversation_id=? AND user_id=? AND role_id=?", (peer_id, user_id, role_id)
        )
        return cur.rowcount > 0

    async def user_roles_everywhere(self, user_id: int) -> list[Row]:
        return await self.db.fetchall(
            """SELECT ur.conversation_id, c.title, r.name, r.priority FROM user_roles ur
               JOIN roles r ON r.id = ur.role_id
               LEFT JOIN conversations c ON c.id = ur.conversation_id
               WHERE ur.user_id=? ORDER BY ur.conversation_id, r.priority DESC""",
            (user_id,),
        )

    async def conversations_owned_by(self, user_id: int) -> list[Row]:
        return await self.db.fetchall(
            "SELECT id, title FROM conversations WHERE bot_owner_user_id=?", (user_id,)
        )

    async def role_holders(self, peer_id: int, min_priority: int) -> list[Row]:
        return await self.db.fetchall(
            """SELECT ur.user_id, r.name, r.priority, ur.granted_by FROM user_roles ur JOIN roles r ON r.id = ur.role_id
               WHERE ur.conversation_id=? AND r.priority>=? ORDER BY r.priority DESC, ur.user_id""",
            (peer_id, min_priority),
        )

    # ======================================================================= варны
    async def add_warning(self, peer_id: int, user_id: int, moderator_id: int, reason: str | None) -> int:
        cur = await self.db.execute(
            "INSERT INTO warnings(conversation_id, user_id, moderator_id, reason, created_at) VALUES (?,?,?,?,?)",
            (peer_id, user_id, moderator_id, reason, now()),
        )
        return int(cur.lastrowid)

    async def active_warnings(self, peer_id: int, user_id: int) -> list[Row]:
        return await self.db.fetchall(
            "SELECT * FROM warnings WHERE conversation_id=? AND user_id=? AND active=1 ORDER BY created_at, id",
            (peer_id, user_id),
        )

    async def deactivate_warning(self, warning_id: int, by: int | None) -> bool:
        cur = await self.db.execute(
            "UPDATE warnings SET active=0, removed_by=?, removed_at=? WHERE id=? AND active=1",
            (by, now(), warning_id),
        )
        return cur.rowcount > 0

    async def deactivate_all_warnings(self, peer_id: int, user_id: int, by: int | None) -> int:
        cur = await self.db.execute(
            "UPDATE warnings SET active=0, removed_by=?, removed_at=? WHERE conversation_id=? AND user_id=? AND active=1",
            (by, now(), peer_id, user_id),
        )
        return cur.rowcount

    async def list_warnings(self, peer_id: int, user_id: int | None, offset: int, limit: int) -> tuple[list[Row], int]:
        cond, params = ("AND user_id=?", (peer_id, user_id)) if user_id else ("", (peer_id,))
        total = await self.db.fetchval(
            f"SELECT COUNT(*) FROM warnings WHERE conversation_id=? AND active=1 {cond}", params, 0
        )
        rows = await self.db.fetchall(
            f"""SELECT * FROM warnings WHERE conversation_id=? AND active=1 {cond}
                ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return rows, total

    # ======================================================================= муты
    async def active_mute(self, peer_id: int, user_id: int) -> Row | None:
        return await self.db.fetchone(
            """SELECT * FROM mutes WHERE conversation_id=? AND user_id=? AND active=1 AND expires_at>?
               ORDER BY expires_at DESC LIMIT 1""",
            (peer_id, user_id, now()),
        )

    async def upsert_mute(
        self, peer_id: int, user_id: int, moderator_id: int, reason: str | None, expires_at: int
    ) -> tuple[int, bool]:
        """Идемпотентно: при активном муте обновляет его, а не создаёт новый. Возвращает (id, created)."""
        async with self.db.tx():
            row = await self.db.fetchone(
                "SELECT id FROM mutes WHERE conversation_id=? AND user_id=? AND active=1 ORDER BY id DESC LIMIT 1",
                (peer_id, user_id),
            )
            if row:
                await self.db.execute(
                    "UPDATE mutes SET expires_at=?, moderator_id=?, reason=? WHERE id=?",
                    (expires_at, moderator_id, reason, row["id"]),
                )
                return int(row["id"]), False
            cur = await self.db.execute(
                """INSERT INTO mutes(conversation_id, user_id, moderator_id, reason, created_at, expires_at)
                   VALUES (?,?,?,?,?,?)""",
                (peer_id, user_id, moderator_id, reason, now(), expires_at),
            )
            return int(cur.lastrowid), True

    async def set_mute_vk_applied(self, mute_id: int, applied: bool) -> None:
        await self.db.execute("UPDATE mutes SET vk_applied=? WHERE id=?", (1 if applied else 0, mute_id))

    async def deactivate_mutes(self, peer_id: int, user_id: int, by: int | None) -> list[Row]:
        async with self.db.tx():
            rows = await self.db.fetchall(
                "SELECT * FROM mutes WHERE conversation_id=? AND user_id=? AND active=1", (peer_id, user_id)
            )
            await self.db.execute(
                "UPDATE mutes SET active=0, removed_by=?, removed_at=? WHERE conversation_id=? AND user_id=? AND active=1",
                (by, now(), peer_id, user_id),
            )
        return rows

    async def expired_mutes(self) -> list[Row]:
        return await self.db.fetchall("SELECT * FROM mutes WHERE active=1 AND expires_at<=?", (now(),))

    async def expire_mute(self, mute_id: int) -> bool:
        cur = await self.db.execute(
            "UPDATE mutes SET active=0, removed_at=? WHERE id=? AND active=1", (now(), mute_id)
        )
        return cur.rowcount > 0

    async def list_mutes(self, peer_id: int, offset: int, limit: int) -> tuple[list[Row], int]:
        params = (peer_id, now())
        total = await self.db.fetchval(
            "SELECT COUNT(*) FROM mutes WHERE conversation_id=? AND active=1 AND expires_at>?", params, 0
        )
        rows = await self.db.fetchall(
            """SELECT * FROM mutes WHERE conversation_id=? AND active=1 AND expires_at>?
               ORDER BY expires_at LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return rows, total

    # ======================================================================= баны / кики
    async def active_ban(self, peer_id: int, user_id: int) -> Row | None:
        return await self.db.fetchone(
            """SELECT * FROM bans WHERE conversation_id=? AND user_id=? AND active=1
               AND (expires_at IS NULL OR expires_at>?) LIMIT 1""",
            (peer_id, user_id, now()),
        )

    async def add_ban(
        self, peer_id: int, user_id: int, moderator_id: int, reason: str | None, expires_at: int | None = None,
    ) -> tuple[int, bool]:
        async with self.db.tx():
            row = await self.active_ban(peer_id, user_id)
            if row:
                await self.db.execute(
                    "UPDATE bans SET expires_at=?, moderator_id=?, reason=COALESCE(?, reason) WHERE id=?",
                    (expires_at, moderator_id, reason, row["id"]),
                )
                return int(row["id"]), False
            cur = await self.db.execute(
                """INSERT INTO bans(conversation_id, user_id, moderator_id, reason, created_at, expires_at)
                   VALUES (?,?,?,?,?,?)""",
                (peer_id, user_id, moderator_id, reason, now(), expires_at),
            )
            return int(cur.lastrowid), True

    async def expired_bans(self) -> list[Row]:
        return await self.db.fetchall(
            "SELECT * FROM bans WHERE active=1 AND expires_at IS NOT NULL AND expires_at<=?", (now(),)
        )

    async def expire_ban(self, ban_id: int) -> bool:
        cur = await self.db.execute("UPDATE bans SET active=0, removed_at=? WHERE id=? AND active=1", (now(), ban_id))
        return cur.rowcount > 0

    async def deactivate_ban(self, peer_id: int, user_id: int, by: int | None) -> bool:
        cur = await self.db.execute(
            "UPDATE bans SET active=0, removed_by=?, removed_at=? WHERE conversation_id=? AND user_id=? AND active=1",
            (by, now(), peer_id, user_id),
        )
        return cur.rowcount > 0

    async def list_bans(self, peer_id: int, offset: int, limit: int) -> tuple[list[Row], int]:
        cond = "conversation_id=? AND active=1 AND (expires_at IS NULL OR expires_at>?)"
        total = await self.db.fetchval(f"SELECT COUNT(*) FROM bans WHERE {cond}", (peer_id, now()), 0)
        rows = await self.db.fetchall(
            f"SELECT * FROM bans WHERE {cond} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (peer_id, now(), limit, offset),
        )
        return rows, total

    async def add_kick(self, peer_id: int, user_id: int, moderator_id: int | None, reason: str | None) -> None:
        await self.db.execute(
            "INSERT INTO kicks(conversation_id, user_id, moderator_id, reason, created_at) VALUES (?,?,?,?,?)",
            (peer_id, user_id, moderator_id, reason, now()),
        )

    # ======================================================================= настройки
    async def get_setting(self, peer_id: int, key: str) -> str | None:
        return await self.db.fetchval(
            "SELECT value FROM settings WHERE conversation_id=? AND key=?", (peer_id, key)
        )

    async def all_settings(self, peer_id: int) -> dict[str, str]:
        rows = await self.db.fetchall("SELECT key, value FROM settings WHERE conversation_id=?", (peer_id,))
        return {r["key"]: r["value"] for r in rows}

    async def set_setting(self, peer_id: int, key: str, value: str, by: int | None) -> None:
        await self.db.execute(
            """INSERT INTO settings(conversation_id, key, value, updated_by, updated_at) VALUES (?,?,?,?,?)
               ON CONFLICT(conversation_id, key) DO UPDATE SET
                 value=excluded.value, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
            (peer_id, key, value, by, now()),
        )

    async def delete_setting(self, peer_id: int, key: str) -> None:
        await self.db.execute("DELETE FROM settings WHERE conversation_id=? AND key=?", (peer_id, key))

    # ======================================================================= проекты
    async def list_projects(self, peer_id: int) -> list[Row]:
        return await self.db.fetchall("SELECT * FROM projects WHERE conversation_id=? ORDER BY key", (peer_id,))

    async def get_project(self, peer_id: int, key: str) -> Row | None:
        # Сравнение без учёта регистра в Python: lower() в SQLite не понимает кириллицу.
        wanted = " ".join(key.split()).casefold()
        for row in await self.list_projects(peer_id):
            if " ".join(row["key"].split()).casefold() == wanted:
                return row
        return None

    async def set_project(self, peer_id: int, key: str, url: str, by: int) -> bool:
        existing = await self.get_project(peer_id, key)
        if existing:
            await self.db.execute(
                "UPDATE projects SET url=?, updated_by=?, updated_at=? WHERE conversation_id=? AND key=?",
                (url, by, now(), peer_id, existing["key"]),
            )
            return False
        await self.db.execute(
            "INSERT INTO projects(conversation_id, key, url, updated_by, updated_at) VALUES (?,?,?,?,?)",
            (peer_id, key, url, by, now()),
        )
        return True

    async def set_project_color(self, peer_id: int, key: str, color: str) -> bool:
        existing = await self.get_project(peer_id, key)
        if existing is None:
            return False
        await self.db.execute(
            "UPDATE projects SET color=? WHERE conversation_id=? AND key=?", (color, peer_id, existing["key"])
        )
        return True

    async def delete_project(self, peer_id: int, key: str) -> bool:
        existing = await self.get_project(peer_id, key)
        if existing is None:
            return False
        cur = await self.db.execute(
            "DELETE FROM projects WHERE conversation_id=? AND key=?", (peer_id, existing["key"])
        )
        return cur.rowcount > 0

    # ======================================================================= сетки
    async def create_network(self, name: str, owner_id: int) -> int:
        cur = await self.db.execute(
            "INSERT INTO global_networks(name, name_norm, owner_user_id, created_at) VALUES (?,?,?,?)",
            (name, name.casefold(), owner_id, now()),
        )
        return int(cur.lastrowid)

    async def get_network_by_name(self, name: str) -> Row | None:
        return await self.db.fetchone("SELECT * FROM global_networks WHERE name_norm=?", (name.casefold(),))

    async def get_network(self, network_id: int) -> Row | None:
        return await self.db.fetchone("SELECT * FROM global_networks WHERE id=?", (network_id,))

    async def delete_network(self, network_id: int) -> int:
        async with self.db.tx():
            count = await self.db.fetchval(
                "SELECT COUNT(*) FROM network_conversations WHERE network_id=?", (network_id,), 0
            )
            await self.db.execute("DELETE FROM network_conversations WHERE network_id=?", (network_id,))
            await self.db.execute("DELETE FROM global_networks WHERE id=?", (network_id,))
        return count

    async def network_of(self, peer_id: int) -> Row | None:
        return await self.db.fetchone(
            """SELECT g.* FROM network_conversations nc JOIN global_networks g ON g.id = nc.network_id
               WHERE nc.conversation_id=?""",
            (peer_id,),
        )

    async def join_network(self, network_id: int, peer_id: int) -> None:
        await self.db.execute(
            "INSERT INTO network_conversations(network_id, conversation_id, joined_at) VALUES (?,?,?)",
            (network_id, peer_id, now()),
        )

    async def leave_network(self, peer_id: int) -> bool:
        cur = await self.db.execute("DELETE FROM network_conversations WHERE conversation_id=?", (peer_id,))
        return cur.rowcount > 0

    async def list_networks(self) -> list[Row]:
        return await self.db.fetchall(
            """SELECT g.*, (SELECT COUNT(*) FROM network_conversations nc WHERE nc.network_id=g.id) AS conv_count
               FROM global_networks g ORDER BY g.name_norm"""
        )

    async def network_conversations(self, network_id: int) -> list[Row]:
        return await self.db.fetchall(
            """SELECT c.* FROM network_conversations nc JOIN conversations c ON c.id = nc.conversation_id
               WHERE nc.network_id=? ORDER BY c.id""",
            (network_id,),
        )

    # ======================================================================= журнал
    async def log_action(
        self, peer_id: int | None, actor_id: int | None, target_id: int | None, command: str,
        args: Any = None, result: str = "ok",
    ) -> None:
        await self.db.execute(
            """INSERT INTO action_logs(conversation_id, actor_id, target_id, command, args_json, result, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (peer_id, actor_id, target_id, command,
             json.dumps(args, ensure_ascii=False, default=str) if args is not None else None, result[:500], now()),
        )

    # ======================================================================= подтверждения
    async def create_confirmation(self, peer_id: int, user_id: int, action: str, payload: dict, ttl: int) -> int:
        ts = now()
        cur = await self.db.execute(
            """INSERT INTO confirmations(conversation_id, user_id, action, payload_json, created_at, expires_at)
               VALUES (?,?,?,?,?,?)""",
            (peer_id, user_id, action, json.dumps(payload, ensure_ascii=False), ts, ts + ttl),
        )
        return int(cur.lastrowid)

    async def get_confirmation(self, conf_id: int) -> Row | None:
        return await self.db.fetchone("SELECT * FROM confirmations WHERE id=?", (conf_id,))

    async def use_confirmation(self, conf_id: int) -> bool:
        cur = await self.db.execute("UPDATE confirmations SET used=1 WHERE id=? AND used=0", (conf_id,))
        return cur.rowcount > 0

    async def cleanup_confirmations(self) -> None:
        await self.db.execute("DELETE FROM confirmations WHERE expires_at < ?", (now() - 86400,))
        await self.db.execute("UPDATE confirmations SET used=1 WHERE used=0 AND expires_at < ?", (now(),))

    # ======================================================================= реестр команд
    async def sync_registry(self, entries: list[dict]) -> dict[str, Row]:
        async with self.db.tx():
            for e in entries:
                await self.db.execute(
                    """INSERT INTO command_registry(command, aliases_json, permission_node, enabled, cooldown_seconds, scope, description)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(command) DO UPDATE SET aliases_json=excluded.aliases_json,
                           permission_node=excluded.permission_node, scope=excluded.scope, description=excluded.description""",
                    (e["command"], json.dumps(e["aliases"], ensure_ascii=False), e["permission"], 1,
                     e["cooldown"], e["scope"], e["description"]),
                )
        rows = await self.db.fetchall("SELECT * FROM command_registry")
        return {r["command"]: r for r in rows}

    async def get_override(self, peer_id: int, command: str) -> Row | None:
        return await self.db.fetchone(
            "SELECT * FROM command_overrides WHERE conversation_id=? AND command=?", (peer_id, command)
        )

    async def list_overrides(self, peer_id: int) -> list[Row]:
        return await self.db.fetchall(
            "SELECT * FROM command_overrides WHERE conversation_id=? ORDER BY command", (peer_id,)
        )

    async def command_by_alias(self, peer_id: int, alias: str) -> str | None:
        return await self.db.fetchval(
            "SELECT command FROM command_overrides WHERE conversation_id=? AND alias=?", (peer_id, alias)
        )

    async def list_aliases(self, peer_id: int) -> list[Row]:
        return await self.db.fetchall(
            "SELECT command, alias FROM command_overrides WHERE conversation_id=? AND alias IS NOT NULL ORDER BY alias",
            (peer_id,),
        )

    async def set_override(self, peer_id: int, command: str, field: str, value: Any, by: int) -> None:
        if field not in ("enabled", "permission_node", "cooldown_seconds", "alias"):
            raise ValueError(field)
        await self.db.execute(
            f"""INSERT INTO command_overrides(conversation_id, command, {field}, updated_by, updated_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(conversation_id, command) DO UPDATE SET
                  {field}=excluded.{field}, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
            (peer_id, command, value, by, now()),
        )

    async def clear_override(self, peer_id: int, command: str) -> None:
        await self.db.execute(
            "DELETE FROM command_overrides WHERE conversation_id=? AND command=?", (peer_id, command)
        )

    # ======================================================================= служебное
    async def mark_processed(self, key: str) -> bool:
        cur = await self.db.execute(
            "INSERT OR IGNORE INTO processed_events(event_key, created_at) VALUES (?,?)", (key, now())
        )
        return cur.rowcount > 0

    async def cleanup_processed(self, older_than: int = 3 * 86400) -> None:
        await self.db.execute("DELETE FROM processed_events WHERE created_at < ?", (now() - older_than,))

    async def get_state(self, key: str) -> str | None:
        return await self.db.fetchval("SELECT value FROM bot_state WHERE key=?", (key,))

    async def set_state(self, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO bot_state(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
