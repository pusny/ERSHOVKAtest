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

# Пользователь: только /хелп, /статс, /топ, /онлайн, /выход, /проект — по решению владельца проекта.
MEMBER_PERMS = [
    "help.view", "stats.self", "top.view", "online.view", "q.self", "project.view",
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

# Роли проекта — как на форуме ershovka.online. Каждая следующая получает всё, что есть
# у предыдущей, плюс новые права (Лидер фракции и Тестировщик — не администрация).
LEADER_PERMS = MEMBER_PERMS + ["staff.view", "rules.view", "nick.self", "nick.reset.self"]
TESTER_PERMS = LEADER_PERMS + ["search.use"]
HELPER_PERMS = TESTER_PERMS + ["roles.view", "nick.list", "nick.nonick"]
JUNIOR_ADMIN_PERMS = HELPER_PERMS + ["moderation.warn", "moderation.unwarn"]
ADMIN_PERMS_V6 = JUNIOR_ADMIN_PERMS + ["moderation.mute", "moderation.unmute"]
SENIOR_ADMIN_PERMS = ADMIN_PERMS_V6 + ["moderation.ban", "moderation.unban"]
CURATOR_PERMS = SENIOR_ADMIN_PERMS + ["global.list", "moderation.mutlist", "moderation.warnlist"]
ZGA_PERMS = CURATOR_PERMS + ["moderation.banlist", "stats.other"]
OZGA_PERMS = ZGA_PERMS + ["rights.view", "rights.other", "global.info"]
GA_PERMS = OZGA_PERMS + ["chat.clean"]
ZGS_PERMS = GA_PERMS + ["moderation.kick", "pin.use"]
GS_PERMS = ZGS_PERMS + ["nick.other", "nick.reset.other", "call.chat"]
TS_PERMS = GS_PERMS + ["say.use", "settings.view"]
GTS_PERMS = TS_PERMS + ["project.manage"]
ZSA_PERMS = GTS_PERMS + ["roles.manage"]
SA_PERMS = ZSA_PERMS + ["settings.edit", "nick.reset.all", "mailing.use", "global.join", "global.leave"]
DEPUTY_HEAD_PERMS = SA_PERMS + ["roles.edit", "global.create"]
HEAD_PERMS = DEPUTY_HEAD_PERMS + ["cmd.manage", "global.delete", "panel.use"]

# Системные роли: имя -> (приоритет, описание, права). Порядок — от старших к младшим.
SYSTEM_ROLES: dict[str, tuple[int, str, list[str]]] = {
    "owner": (100, "Владелец проекта — все права", ["*"]),
    "руководитель": (95, "Руководитель: команды бота, удаление сеток, панель", HEAD_PERMS),
    "замрук": (90, "Зам. руководителя: создание ролей и их прав, создание сеток", DEPUTY_HEAD_PERMS),
    "спецадмин": (85, "СА: изменение настроек, рассылка, вход в сетки", SA_PERMS),
    "замспецадмин": (80, "ЗСА: выдача и снятие ролей", ZSA_PERMS),
    "гтс": (75, "ГТС: ссылки проектов", GTS_PERMS),
    "тс": (70, "ТС: сообщения от имени бота, просмотр настроек", TS_PERMS),
    "разработчик": (68, "Разработчик: как ТС", TS_PERMS),
    "гс": (65, "ГС: ники участникам, зов", GS_PERMS),
    "згс": (60, "ЗГС: кики, закреп", ZGS_PERMS),
    "га": (55, "ГА: очистка сообщений", GA_PERMS),
    "озга": (50, "ОЗГА: роли участников, информация о сетках", OZGA_PERMS),
    "зга": (45, "ЗГА: список банов, статистика участников", ZGA_PERMS),
    "куратор": (40, "Куратор администрации: списки мутов и варнов, список сеток", CURATOR_PERMS),
    "стадмин": (35, "Старший администратор: баны", SENIOR_ADMIN_PERMS),
    "администратор": (30, "Администратор: муты", ADMIN_PERMS_V6),
    "младмин": (25, "Младший администратор: варны", JUNIOR_ADMIN_PERMS),
    "хелпер": (20, "Хелпер: роли, ники, поиск", HELPER_PERMS),
    "тестировщик": (15, "Тестировщик: поиск, свой ник", TESTER_PERMS),
    "лидер": (12, "Лидер фракции: администрация, правила, свой ник", LEADER_PERMS),
    "member": (10, "Пользователь: безопасные пользовательские команды", MEMBER_PERMS),
}

# Роли прошлых версий: удаляются, если у них нет участников, иначе становятся обычными.
RETIRED_ROLES = ("admin", "moderator")
# Роли, которых больше нет: их участники переходят в новую роль, старая удаляется.
REPLACED_ROLES = {"згтс": "тс"}
# Какую роль получают админы беседы ВК (если включено «админы вк»).
VK_ADMIN_ROLE = "спецадмин"
# При смене версии системные роли в беседах приводятся к значениям выше (приоритет, описание, права).
ROLES_VERSION = "6"
# Версии, при переходе на которые права системных ролей сбрасываются к значениям по умолчанию
# (когда права убирались, а не только добавлялись).
FULL_RESET_VERSIONS = {"4", "6"}
# Права, добавленные в версиях ролей: при обновлении с прошлой версии они дописываются
# к системным ролям, у которых есть по умолчанию, — без сброса ручных правок прав.
ROLE_ADDITIONS: dict[str, list[str]] = {
    "3": ["call.chat"],
}
# Права, убранные у ролей в версиях: при обновлении снимаются только они, остальное не трогается.
ROLE_REMOVALS: dict[str, dict[str, list[str]]] = {
    "5": {"зга": ["chat.clean"]},
}

# Порядок уровней в справке (/хелп), от младшего к старшему.
HELP_LEVELS = sorted(SYSTEM_ROLES, key=lambda name: SYSTEM_ROLES[name][0])

ALL_KNOWN_NODES = sorted(set(ADMIN_PERMS) | set(HEAD_PERMS) | {"botowner.conversations"})
# Роль, начиная с которой доступна /панель (Руководитель и выше).
PANEL_MIN_PRIORITY = 95


def node_matches(granted: str, required: str) -> bool:
    if granted == "*" or granted == required:
        return True
    if granted.endswith(".*"):
        return required.startswith(granted[:-1])
    return False


def is_given_role(row) -> bool:
    """Роль выдана командой /роль. «Пользователь» без выдавшего бот ставит сам всем, кто пишет
    (настройка «авто роль пользователя»), — это не выданная роль."""
    return not (row["name"] == "member" and row["granted_by"] is None)


@dataclass
class Access:
    user_id: int
    is_bot_owner: bool = False
    is_conv_owner: bool = False
    is_vk_admin: bool = False
    role_names: list[str] = field(default_factory=list)
    explicit_roles: bool = False
    # Права СА выданы автоматически, потому что человек — админ беседы ВК (своей роли нет).
    vk_admin_role_implicit: bool = False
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
        self._synced: set[int] = set()

    async def _sync_roles_version(self, peer_id: int) -> None:
        """Приводит системные роли беседы к текущей версии (один раз на версию)."""
        repo = self.bot.repo
        key = f"roles_v:{peer_id}"
        stored = await repo.get_state(key)
        if stored == ROLES_VERSION:
            return
        upcoming = {str(v) for v in range(int(stored) + 1, int(ROLES_VERSION) + 1)} if (stored or "").isdigit() else set()
        if stored is not None and stored.isdigit() and int(stored) >= 2 and not (upcoming & FULL_RESET_VERSIONS):
            # Бережное обновление: только дописываем новые права.
            for version in range(int(stored) + 1, int(ROLES_VERSION) + 1):
                for node in ROLE_ADDITIONS.get(str(version), []):
                    for name, (_, _, perms) in SYSTEM_ROLES.items():
                        if node not in perms:
                            continue
                        role = await repo.get_role(peer_id, name)
                        if role is not None:
                            await repo.add_role_perm(role["id"], node)
                for name, nodes in ROLE_REMOVALS.get(str(version), {}).items():
                    role = await repo.get_role(peer_id, name)
                    if role is not None:
                        for node in nodes:
                            await repo.remove_role_perm(role["id"], node)
            await repo.set_state(key, ROLES_VERSION)
            return
        for name, (priority, description, perms) in SYSTEM_ROLES.items():
            role = await repo.get_role(peer_id, name)
            if role is None:
                await repo.create_role(peer_id, name, description, priority, None, perms, is_system=True)
            else:
                await repo.make_system_role(role["id"], priority, description)
                await repo.replace_role_perms(role["id"], perms)
        for old_name, new_name in REPLACED_ROLES.items():
            old = await repo.get_role(peer_id, old_name)
            new = await repo.get_role(peer_id, new_name)
            if old is not None and new is not None:
                await repo.move_role_holders(old["id"], new["id"])
                await repo.delete_role(old["id"])
        for name in RETIRED_ROLES:
            role = await repo.get_role(peer_id, name)
            if role is None:
                continue
            if await repo.role_has_holders(role["id"]):
                await repo.make_custom_role(role["id"])
            else:
                await repo.delete_role(role["id"])
        await repo.set_state(key, ROLES_VERSION)

    async def ensure_system_roles(self, peer_id: int) -> None:
        repo = self.bot.repo
        if peer_id not in self._synced:
            await self._sync_roles_version(peer_id)
            self._synced.add(peer_id)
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
        # Роль выдана командой (а не «Пользователь», который бот сам даёт всем пишущим).
        has_given_role = any(is_given_role(r) for r in roles)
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
        # Права СА от админки ВК — только тем, кому роль в боте не выдана: выданная роль
        # (даже «Пользователь») главнее, у участника одна роль.
        if (access.is_vk_admin and await self.bot.settings.get(peer_id, "vk_admin_has_admin_role")
                and not has_given_role and VK_ADMIN_ROLE not in names):
            role = await repo.get_role(peer_id, VK_ADMIN_ROLE)
            if role:
                roles.append(role)
                names.add(VK_ADMIN_ROLE)
                access.vk_admin_role_implicit = True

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
