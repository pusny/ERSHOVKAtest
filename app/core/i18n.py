"""Русские названия прав, ролей и статусов.

В базе хранятся технические идентификаторы (moderation.kick, admin), а пользователь
везде видит и может вводить русские названия (кик, администратор). Английские
идентификаторы тоже принимаются при вводе.
"""
from __future__ import annotations

# (технический узел, русский код для ввода/вывода, описание)
PERMISSIONS: list[tuple[str, str, str]] = [
    ("help.view", "помощь", "список команд"),
    ("stats.self", "статистика", "своя статистика"),
    ("stats.other", "статистика других", "статистика других участников"),
    ("top.view", "топ", "топ беседы"),
    ("online.view", "онлайн", "кто онлайн"),
    ("search.use", "поиск", "поиск участников"),
    ("q.self", "выход", "выйти из беседы"),
    ("rules.view", "правила", "просмотр правил"),
    ("project.view", "проекты", "просмотр ссылок проектов"),
    ("project.manage", "управление проектами", "добавление и удаление ссылок проектов"),
    ("nick.self", "ник", "свой ник"),
    ("nick.other", "ник другим", "ники другим участникам"),
    ("nick.reset.self", "снять ник", "снять свой ник"),
    ("nick.reset.other", "снять ник другим", "снять ник другому"),
    ("nick.list", "список ников", "список ников"),
    ("nick.reset.all", "сброс всех ников", "сбросить все ники"),
    ("nick.nonick", "без ника", "участники без ника"),
    ("roles.view", "роли", "просмотр ролей"),
    ("roles.manage", "выдача ролей", "выдача и снятие ролей"),
    ("roles.edit", "настройка ролей", "создание ролей и изменение их прав"),
    ("rights.view", "права", "свои роли"),
    ("rights.other", "права других", "роли других участников"),
    ("staff.view", "администрация", "список администрации"),
    ("settings.view", "настройки", "просмотр настроек"),
    ("settings.edit", "изменение настроек", "изменение настроек"),
    ("cmd.manage", "управление командами", "включение, отключение и права команд"),
    ("pin.use", "закреп", "закрепление сообщений"),
    ("say.use", "от имени бота", "сообщения от имени бота"),
    ("mailing.use", "рассылка", "рассылка и зов по сетке"),
    ("call.chat", "зов", "зов всех участников беседы"),
    ("chat.clean", "очистка", "удаление сообщений (/очистить)"),
    ("panel.use", "панель", "личная панель: анрег и удаление по реакции"),
    ("global.create", "создание сеток", "создание сеток"),
    ("global.delete", "удаление сеток", "удаление сеток"),
    ("global.join", "вход в сетку", "подключение беседы к сетке"),
    ("global.leave", "выход из сетки", "отключение беседы от сетки"),
    ("global.list", "список сеток", "список сеток"),
    ("global.info", "инфо сетки", "информация о сетке"),
    ("moderation.kick", "кик", "исключение участников"),
    ("moderation.mute", "мут", "мут"),
    ("moderation.unmute", "размут", "снятие мута"),
    ("moderation.mutlist", "список мутов", "список мутов"),
    ("moderation.warn", "варн", "предупреждения"),
    ("moderation.unwarn", "разварн", "снятие предупреждений"),
    ("moderation.warnlist", "список варнов", "список предупреждений"),
    ("moderation.ban", "бан", "бан"),
    ("moderation.unban", "разбан", "разбан"),
    ("moderation.banlist", "список банов", "список банов"),
    ("botowner.conversations", "беседы бота", "управление всеми беседами (только владелец бота)"),
]

# Группы для масок вида «модерация.*».
GROUPS: dict[str, str] = {
    "модерация": "moderation",
    "ники": "nick",
    "роли": "roles",
    "права": "rights",
    "сетки": "global",
    "проекты": "project",
    "настройки": "settings",
    "статистика": "stats",
}

NODE_TO_CODE = {node: code for node, code, _ in PERMISSIONS}
CODE_TO_NODE = {code: node for node, code, _ in PERMISSIONS}
NODE_TITLE = {node: title for node, _, title in PERMISSIONS}
_GROUP_TO_RU = {v: k for k, v in GROUPS.items()}

ALL = "все"


def perm_code(node: str) -> str:
    """Технический узел -> русский код для показа."""
    if node == "*":
        return ALL
    if node in NODE_TO_CODE:
        return NODE_TO_CODE[node]
    if node.endswith(".*") and node[:-2] in _GROUP_TO_RU:
        return _GROUP_TO_RU[node[:-2]] + ".*"
    return node


def perm_codes(nodes) -> list[str]:
    if "*" in nodes:
        return [ALL]
    return sorted(perm_code(n) for n in nodes)


def normalize(text: str) -> str:
    """«Выдача_ролей», «выдача  ролей» -> «выдача ролей»."""
    return " ".join(text.replace("_", " ").lower().split())


def perm_from_input(text: str) -> str:
    """Русское название (через пробел или _), русская маска или технический узел -> технический узел."""
    value = text.strip().lower()
    if value == ALL:
        return "*"
    if normalize(value) in CODE_TO_NODE:
        return CODE_TO_NODE[normalize(value)]
    if value.endswith(".*") and value[:-2] in GROUPS:
        return GROUPS[value[:-2]] + ".*"
    return value


ROLE_TITLES = {
    "owner": "владелец",
    "admin": "администратор",
    "moderator": "модератор",
    "member": "пользователь",
    "зга": "ЗГА",
    "га": "ГА",
    "гтс": "ГТС",
    "згтс": "ЗГТС",
    "спецадмин": "СА",
    "замспецадмин": "ЗСА",
    "руководитель": "Руководитель",
    # Не роль в боте, а подпись: админ беседы ВК без своей роли (права как у СА).
    "vk_admin": "Админ беседы",
}
ROLE_ALIASES = {
    "администратор": "admin",
    "админ": "admin",
    "модер": "moderator",
    "участник": "member",
    "спец": "спецадмин",
    "спец админ": "спецадмин",
    "замспец": "замспецадмин",
    "зам спец": "замспецадмин",
    "зам спец админ": "замспецадмин",
    "зам спец администратор": "замспецадмин",
    "спец администратор": "спецадмин",
    "зам спец администратора": "замспецадмин",
}
# Полные названия тоже принимаются при вводе: «спец администратор», «владелец».
ROLE_ALIASES.update({title.lower(): name for name, title in ROLE_TITLES.items() if title.lower() != name})


def role_title(name: str) -> str:
    return ROLE_TITLES.get(name, name)


ROLE_EMOJI = {
    "owner": "🔱",
    "vk_admin": "🛠",
    "руководитель": "⚜️",
    "admin": "🛠",
    "замспецадмин": "⭐",
    "спецадмин": "🛡️",
    "moderator": "👮",
    "згтс": "🛡",
    "гтс": "⚙️",
    "га": "🔰",
    "зга": "🎖",
    "member": "♨️",
}
CUSTOM_ROLE_EMOJI = "🔹"


def role_emoji(name: str) -> str:
    return ROLE_EMOJI.get(name, CUSTOM_ROLE_EMOJI)


# Полные названия ролей — для /хелп (в остальных местах — короткие: ЗГА, СА…).
ROLE_FULL_TITLES = {
    "member": "Пользователь",
    "зга": "Заместитель главного администратора",
    "га": "Главный администратор",
    "гтс": "Главный технический специалист",
    "згтс": "Заместитель главного технического специалиста",
    "замспецадмин": "Заместитель спец администратора",
    "спецадмин": "Спец администратор",
    "руководитель": "Руководитель",
    "owner": "Владелец",
}


def role_full_title(name: str) -> str:
    return ROLE_FULL_TITLES.get(name) or role_button(name)


def role_button(name: str) -> str:
    """Название с заглавной буквы — для кнопок и заголовков."""
    title = role_title(name)
    return title[:1].upper() + title[1:]


def role_from_input(text: str) -> str:
    raw = text.strip().lower()
    spaced = " ".join(raw.replace("_", " ").split())
    return ROLE_ALIASES.get(spaced) or ROLE_ALIASES.get(raw) or raw


STATUS_TITLES = {"active": "активна", "left": "бот вышел", "removed": "удалена"}


def status_title(status: str) -> str:
    return STATUS_TITLES.get(status, status)
