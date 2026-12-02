"""Модель доступа: роли, права, уровни."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..bot import Bot

BOT_OWNER_LEVEL = 1000
DEFAULT_CUSTOM_PRIORITY = 20

# Права, которые без явной роли доступны всем даже при STRICT_ACCESS=true.
PUBLIC_NODES = {"help.view", "q.self"}
# В личных сообщениях бота.
DM_NODES = {"help.view", "rights.view", "global.list"}

MEMBER_PERMS = [
    "help.view", "stats.self", "top.view", "online.view", "search.use", "q.self",
    "project.view", "nick.self", "nick.reset.self", "nick.list", "roles.view", "rights.view",
    "staff.view", "rules.view", "report.use", "global.list", "global.info",
]
MODERATOR_PERMS = MEMBER_PERMS + [
    "stats.other", "rights.other", "nick.nonick",
    "moderation.kick", "moderation.mute", "moderation.unmute", "moderation.mutlist",
    "moderation.warn", "moderation.unwarn", "moderation.warnlist", "moderation.banlist",
]
ADMIN_PERMS = MODERATOR_PERMS + [
    "moderation.ban", "moderation.unban",
    "nick.other", "nick.reset.other", "nick.reset.all",
    "roles.manage", "roles.edit", "settings.view", "settings.edit", "project.manage",
    "mailing.use", "global.create", "global.delete", "global.join", "global.leave",
    "cmd.manage", "pin.use", "say.use",
]

# Уровни администрации проекта (от младшего к старшему). Каждый следующий
# получает всё, что есть у предыдущего, плюс новые права.
ZGA_PERMS = MEMBER_PERMS + [
    "stats.other", "rights.other", "nick.nonick",
    "moderation.warn", "moderation.warnlist", "moderation.mutlist", "moderation.banlist",
]
GA_PERMS = ZGA_PERMS + ["moderation.mute", "moderation.unmute", "moderation.unwarn"]
GTS_PERMS = GA_PERMS + ["moderation.kick", "nick.other", "nick.reset.other", "pin.use"]
ZGTS_PERMS = GTS_PERMS + ["moderation.ban", "moderation.unban"]
SPEC_PERMS = ZGTS_PERMS + ["roles.manage", "project.manage", "settings.view", "say.use"]
ZAMSPEC_PERMS = SPEC_PERMS + ["settings.edit", "nick.reset.all", "mailing.use", "global.join", "global.leave"]
HEAD_PERMS = ZAMSPEC_PERMS + ["roles.edit", "cmd.manage", "global.create", "global.delete"]

SYSTEM_ROLES: dict[str, tuple[int, str, list[str]]] = {
    "owner": (100, "Владелец беседы — все права", ["*"]),
    "руководитель": (90, "Руководитель: роли, команды, сетки", HEAD_PERMS),
    "admin": (80, "Администратор (выдаётся админам ВК): модерация, настройки, роли", ADMIN_PERMS),
    "замспецадмин": (70, "ЗСА (зам спец администратора): настройки, рассылка, сетки", ZAMSPEC_PERMS),
    "спецадмин": (60, "СА (спец администратор): выдача ролей, проекты", SPEC_PERMS),
    "moderator": (50, "Модератор: кик, мут, варны, списки", MODERATOR_PERMS),
    "згтс": (45, "ЗГТС: баны", ZGTS_PERMS),
    "гтс": (40, "ГТС: кики, ники участникам, закреп", GTS_PERMS),
    "га": (30, "ГА: муты, снятие варнов", GA_PERMS),
    "зга": (20, "ЗГА: варны, списки нарушений", ZGA_PERMS),
    "member": (10, "Участник: безопасные пользовательские команды", MEMBER_PERMS),
}

# Порядок уровней в справке (/хелп), от младшего к старшему.
HELP_LEVELS = ["member", "зга", "га", "гтс", "згтс", "спецадмин", "замспецадмин", "руководитель", "owner"]

ALL_KNOWN_NODES = sorted(set(ADMIN_PERMS) | {"botowner.conversations"})


def node_matches(granted: str, required: str) -> bool:
    if granted == "*" or granted == required:
        return True
    if granted.endswith(".*"):
        return required.startswith(granted[:-1])
    return False


@dataclass
class Access:
    user_id: int
    is_bot_owner: bool = False
    is_conv_owner: bool = False
    is_vk_admin: bool = False
    role_names: list[str] = field(default_factory=list)
    explicit_roles: bool = False
    perms: set[str] = field(default_factory=set)
    level: int = 0

    def can(self, node: str) -> bool:
        if self.is_bot_owner:
            return True
        if node.startswith("botowner."):
            return False
        if any(node_matches(p, node) for p in self.perms):
            return True
        return node in PUBLIC_NODES and not self.explicit_roles


class AccessService:
    def __init__(self, bot: "Bot"):
        self.bot = bot

    async def ensure_system_roles(self, peer_id: int) -> None:
        repo = self.bot.repo
        for name, (priority, description, perms) in SYSTEM_ROLES.items():
            existing = await repo.get_role(peer_id, name)
            if existing is not None:
                # Описания системных ролей обновляются вместе с ботом (права не трогаем).
                if existing["is_system"] and existing["description"] != description:
                    await repo.set_role_description(existing["id"], description)
                continue
            if existing is None:
                try:
                    await repo.create_role(peer_id, name, description, priority, None, perms, is_system=True)
                except Exception:  # гонка с параллельным созданием — роль уже есть
                    if await repo.get_role(peer_id, name) is None:
                        raise

    async def compute(self, peer_id: int | None, user_id: int) -> Access:
        cfg = self.bot.config
        access = Access(user_id=user_id, is_bot_owner=user_id in cfg.bot_owner_ids)
        if access.is_bot_owner:
            access.level = BOT_OWNER_LEVEL
        if peer_id is None:
            access.perms = set(DM_NODES)
            return access

        repo = self.bot.repo
        conv = await repo.get_conversation(peer_id)
        roles = list(await repo.user_roles(peer_id, user_id))
        access.explicit_roles = bool(roles)
        names = {r["name"] for r in roles}

        if conv is not None and conv["bot_owner_user_id"] == user_id:
            access.is_conv_owner = True
            if "owner" not in names:
                role = await repo.get_role(peer_id, "owner")
                if role:
                    roles.append(role)
                    names.add("owner")

        member = await repo.member(peer_id, user_id)
        access.is_vk_admin = bool(member and member["is_vk_admin"])
        if access.is_vk_admin and await self.bot.settings.get(peer_id, "vk_admin_has_admin_role") and "admin" not in names:
            role = await repo.get_role(peer_id, "admin")
            if role:
                roles.append(role)
                names.add("admin")

        if not roles and not await self.bot.settings.get(peer_id, "strict_access"):
            role = await repo.get_role(peer_id, "member")
            if role:
                roles.append(role)

        perms_by_role = await repo.role_perms([r["id"] for r in roles])
        for perms in perms_by_role.values():
            access.perms |= perms
        access.role_names = [r["name"] for r in sorted(roles, key=lambda r: -r["priority"])]
        role_level = max((r["priority"] for r in roles), default=0)
        access.level = max(access.level, role_level)
        if access.is_vk_admin or access.is_conv_owner:
            access.explicit_roles = True
        return access

    async def level_of(self, peer_id: int, user_id: int) -> int:
        return (await self.compute(peer_id, user_id)).level
