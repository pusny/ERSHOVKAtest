import pytest

from app.config import Config  # noqa: F401  (импорт проверяет загрузку модулей)

# Все 42 команды из ТЗ: алиас -> имя команды в реестре.
SPEC_ALIASES = {
    "help": "help", "хелп": "help",
    "stats": "stats", "статс": "stats", "стата": "stats",
    "top": "top", "топ": "top",
    "online": "online", "онлайн": "online",
    "search": "search", "поиск": "search",
    "q": "q", "выход": "q", "выйти": "q",
    "project": "project", "проект": "project",
    "nick": "nick", "ник": "nick",
    "rnick": "rnick", "разник": "rnick", "снятьник": "rnick",
    "nlist": "nlist", "ники": "nlist", "никлист": "nlist",
    "-niki": "-niki", "оффники": "-niki", "сбросники": "-niki",
    "nonick": "nonick", "безника": "nonick", "ноник": "nonick",
    "conversations": "conversations", "беседы": "conversations", "чаты": "conversations",
    "conversations sync": "conversations.sync", "беседы синхрон": "conversations.sync", "чаты синхрон": "conversations.sync",
    "conversations sync all": "conversations.sync_all", "беседы синхрон все": "conversations.sync_all",
    "чаты синхрон все": "conversations.sync_all",
    "conversations test": "conversations.test", "беседы тест": "conversations.test", "чаты тест": "conversations.test",
    "conversations exit": "conversations.exit", "беседы выход": "conversations.exit", "чаты выход": "conversations.exit",
    "kick": "kick", "кик": "kick",
    "mute": "mute", "мут": "mute",
    "unmute": "unmute", "размут": "unmute", "унмут": "unmute",
    "mutlist": "mutlist", "муты": "mutlist", "мутлист": "mutlist",
    "warn": "warn", "варн": "warn",
    "unwarn": "unwarn", "разварн": "unwarn", "унварн": "unwarn",
    "warnlist": "warnlist", "варны": "warnlist", "варнлист": "warnlist",
    "ban": "ban", "бан": "ban",
    "unban": "unban", "разбан": "unban", "унбан": "unban",
    "banlist": "banlist", "бан-инфо": "banlist", "банлист": "banlist",
    "role": "role", "роль": "role",
    "roles": "roles", "роли": "roles",
    "rights": "rights", "права": "rights",
    "staff": "staff", "инфо админы": "staff", "стафф": "staff",
    "settings": "settings", "настройки": "settings", "сеттингс": "settings",
    "mailing": "mailing", "зов": "call", "рассылка": "mailing",
    "+global": "+global", "+глобал": "+global", "создатьсетку": "+global",
    "-global": "-global", "-глобал": "-global", "удалитьсетку": "-global",
    "global join": "global.join", "глобал вход": "global.join", "сетка вход": "global.join",
    "global leave": "global.leave", "глобал выход": "global.leave", "сетка выход": "global.leave",
    "global list": "global.list", "глобал список": "global.list", "сетка список": "global.list",
    "global info": "global.info", "глобал инфо": "global.info", "сетка инфо": "global.info",
}


@pytest.mark.parametrize("alias,name", SPEC_ALIASES.items())
def test_all_spec_aliases(bot, alias, name):
    m = bot.registry.match("/" + alias.upper() + " arg")
    assert m is not None and m.command.name == name
    assert m.args == ["arg"]


def test_bot_suffix_and_longest_match(bot):
    m = bot.registry.match("/kick@club100 [id5|Вася Пупкин] спам")
    assert m.command.name == "kick" and m.args == ["[id5|Вася Пупкин]", "спам"]
    assert bot.registry.match("/инфо админы").command.name == "staff"
    assert bot.registry.match("/статс [id2|x]").command.name == "stats"
    assert bot.registry.match("/инфо") is None  # /инфо убрана — есть /статс
    assert bot.registry.match("/беседы синхрон все").command.name == "conversations.sync_all"
    assert bot.registry.match("/unknowncmd") is None


def test_every_command_has_permission_and_registry_row(bot):
    for cmd in bot.registry.commands.values():
        assert cmd.permission
        assert cmd.name in bot._global_registry
