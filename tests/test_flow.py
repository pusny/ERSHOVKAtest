"""Сквозные сценарии с фейковым VK."""
from tests.conftest import GROUP_ID, OWNER_ID, PEER, message, run

INVITER = 10
MEMBER = 20
MOD = 30


def invite_bot(bot):
    run(bot, message(from_id=INVITER, action={"type": "chat_invite_user", "member_id": -GROUP_ID}))


def grant_admin(bot):
    bot.vk.is_admin = True
    bot.vk.members = {INVITER: {"is_owner": True}, MEMBER: {}, MOD: {}}
    return bot.loop.run_until_complete(bot.admin.check(PEER))


def test_invite_assigns_owner_and_greets(bot):
    invite_bot(bot)
    conv = bot.loop.run_until_complete(bot.repo.get_conversation(PEER))
    assert conv["bot_owner_user_id"] == INVITER
    assert "Я назначил владельцем чата в боте пользователя [id10|" in bot.vk.texts()
    assert "Выдайте мне права администратора" in bot.vk.texts()
    # повторное приглашение не перезаписывает владельца
    run(bot, message(from_id=MEMBER, action={"type": "chat_invite_user", "member_id": -GROUP_ID}))
    conv = bot.loop.run_until_complete(bot.repo.get_conversation(PEER))
    assert conv["bot_owner_user_id"] == INVITER


def test_moderation_requires_bot_admin_then_works(bot):
    invite_bot(bot)
    run(bot, message("/kick 20 спам", from_id=INVITER))
    assert bot.vk.last() == "Выдайте мне права администратора в беседе, иначе я не смогу выполнить это действие."
    assert grant_admin(bot) is True
    assert "Права администратора получены. Модерация включена." in bot.vk.texts()
    run(bot, message("/kick 20 спам", from_id=INVITER))
    assert (PEER, MEMBER) in bot.vk.kicked
    assert "исключён" in bot.vk.last()


def test_strict_access_member_and_denied(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("привет", from_id=MEMBER))  # авто-роль member
    run(bot, message("/kick 30", from_id=MEMBER))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/nick Вася", from_id=MEMBER))
    assert "Ваш ник установлен: Вася" in bot.vk.last()
    run(bot, message("/nick вася", from_id=MOD))  # MOD получил member автоматически; ник уникален без учёта регистра
    assert "уже занят" in bot.vk.last()
    # strict без авто-роли: пользователь без роли может только /help и /q
    run(bot, message("/settings auto_member_role off", from_id=INVITER))
    run(bot, message("/stats", from_id=40))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/help", from_id=40))
    assert "Справка бота" in bot.vk.last()


def test_roles_hierarchy_and_warn_sanction(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("привет", from_id=MEMBER))
    run(bot, message("/role 30 moderator", from_id=INVITER))
    assert "получает роль «модератор»" in bot.vk.last()
    # модератор не может модерировать владельца
    run(bot, message("/warn 10", from_id=MOD))
    assert "выше или равной" in bot.vk.last()
    # три варна -> мут по умолчанию
    for _ in range(3):
        run(bot, message("/warn флуд", from_id=MOD, reply_from=MEMBER))
    assert "замучен" in bot.vk.last() and "сброшены" in bot.vk.last()
    assert (PEER, MEMBER, True) in bot.vk.restricted
    mute = bot.loop.run_until_complete(bot.repo.active_mute(PEER, MEMBER))
    assert mute is not None
    # сообщения замученного удаляются
    before = len(bot.vk.deleted)
    run(bot, message("я молчу?", from_id=MEMBER))
    assert len(bot.vk.deleted) == before + 1
    # истечение мута планировщиком
    bot.loop.run_until_complete(bot.db.execute("UPDATE mutes SET expires_at=0"))
    bot.loop.run_until_complete(bot.scheduler.expire_mutes())
    assert "истёк" in bot.vk.last()
    assert (PEER, MEMBER, False) in bot.vk.restricted


def test_ban_autokick_and_confirmation(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("/ban 20 реклама", from_id=INVITER))
    assert "забанен" in bot.vk.last()
    bot.vk.kicked.clear()
    run(bot, message(from_id=MOD, action={"type": "chat_invite_user", "member_id": MEMBER}))
    assert (PEER, MEMBER) in bot.vk.kicked

    # подтверждение массового сброса ников
    run(bot, message("/nick Петя", from_id=INVITER))
    run(bot, message("/-niki", from_id=INVITER))
    kb = bot.vk.sent[-1][2]
    import json
    payload = json.loads(kb["buttons"][0][0]["action"]["payload"])
    event = {"type": "message_event", "event_id": "cb1", "object": {
        "peer_id": PEER, "user_id": MOD, "event_id": "x", "payload": payload, "conversation_message_id": 5}}
    run(bot, event)  # чужое нажатие игнорируется
    assert not bot.vk.edits
    event = {"type": "message_event", "event_id": "cb2", "object": {
        "peer_id": PEER, "user_id": INVITER, "event_id": "y", "payload": payload, "conversation_message_id": 5}}
    run(bot, event)
    assert "Удалено: 1" in bot.vk.edits[-1][2]


def test_global_owner_and_networks_and_settings(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("/conversations", from_id=OWNER_ID))
    assert "Беседы бота (1)" in bot.vk.last()
    run(bot, message("/conversations", from_id=INVITER))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/+global ершовка", from_id=INVITER))
    run(bot, message("/global join ершовка", from_id=INVITER))
    assert "подключена" in bot.vk.last()
    run(bot, message("/settings warn_threshold 5", from_id=INVITER))
    assert "= 5" in bot.vk.last()
    run(bot, message("/cmd disable top", from_id=INVITER))
    run(bot, message("/top", from_id=INVITER))
    assert "отключена" in bot.vk.last()
    run(bot, message("/project site https://example.com", from_id=INVITER))
    run(bot, message("/project", from_id=INVITER))
    assert "site — https://example.com" in bot.vk.last()
    run(bot, message("/help", from_id=MEMBER))  # без роли (strict) help всё равно доступен
    assert "Справка бота" in bot.vk.last()


def test_works_without_global_owners(bot):
    import dataclasses

    bot.config = dataclasses.replace(bot.config, bot_owner_ids=frozenset())
    invite_bot(bot)
    conv = bot.loop.run_until_complete(bot.repo.get_conversation(PEER))
    assert conv["bot_owner_user_id"] == INVITER
    grant_admin(bot)
    run(bot, message("/kick 20", from_id=INVITER))
    assert (PEER, MEMBER) in bot.vk.kicked
    run(bot, message("/conversations", from_id=INVITER))
    assert "Недостаточно прав" in bot.vk.last()


def test_second_instance_uses_same_random_id(bot):
    """Вторая копия бота (своя БД) считает тот же dedup_key -> VK отправит ответ один раз."""
    from app.vk.adapter import stable_random_id

    invite_bot(bot)
    upd = message("/help", from_id=INVITER)
    run(bot, upd)
    first = bot.vk.keys[-1]
    # имитируем вторую копию: она не видела этого события
    bot.loop.run_until_complete(bot.db.execute("DELETE FROM processed_events"))
    run(bot, upd)
    second = bot.vk.keys[-1]
    assert first and first == second
    assert stable_random_id(first + ":0") == stable_random_id(second + ":0")
    # разные сообщения дают разные ключи
    run(bot, message("/help", from_id=INVITER))
    assert bot.vk.keys[-1] != first


def test_help_has_no_vk_link_markup(bot):
    """VK превращает [x|y] в ссылку — в справке такого быть не должно (кроме упоминаний [idN|...])."""
    import re

    for cmd in bot.registry.commands.values():
        assert not re.search(r"\[[^\]]*\|[^\]]*\]", cmd.usage + cmd.description), cmd.name
    invite_bot(bot)
    run(bot, message("/хелп топ", from_id=INVITER))
    assert "[сообщения/варны/муты/кики/баны]" in bot.vk.last()


def _press(bot, user_id, keyboard, label, n=[0]):
    import json

    n[0] += 1
    button = next(b for row in keyboard["buttons"] for b in row if b["action"]["label"] == label)
    payload = json.loads(button["action"]["payload"])
    run(bot, {"type": "message_event", "event_id": f"hp{n[0]}", "object": {
        "peer_id": PEER, "user_id": user_id, "event_id": f"e{n[0]}", "payload": payload,
        "conversation_message_id": 77}})


def test_role_create_with_priority(bot):
    invite_bot(bot)
    run(bot, message("/роль создать хелпер 65 Помощник модераторов", from_id=INVITER))
    assert "Роль «хелпер» создана (приоритет 65" in bot.vk.last()
    role = bot.loop.run_until_complete(bot.repo.get_role(PEER, "хелпер"))
    assert role["priority"] == 65 and role["description"] == "Помощник модераторов"
    run(bot, message("/роль создать стажёр", from_id=INVITER))
    assert "приоритет 20" in bot.vk.last()
    run(bot, message("/роль создать босс 100", from_id=INVITER))  # владелец беседы — уровень 100
    assert "от 1 до 99" in bot.vk.last()
    run(bot, message("/роль создать 65", from_id=INVITER))
    assert "не только цифры" in bot.vk.last()


def test_help_inline_buttons(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("/хелп", from_id=INVITER))
    text, kb = bot.vk.sent[-1][1], bot.vk.sent[-1][2]
    labels = [b["action"]["label"] for row in kb["buttons"] for b in row]
    assert labels == ["Пользовательские", "Модерация", "Администрирование"]  # владельца бота нет
    assert len([b for row in kb["buttons"] for b in row]) <= 10
    # раздел «Модерация» -> страница с кнопками команд
    _press(bot, INVITER, kb, "Модерация")
    section = bot.vk.edits[-1][2]
    assert "Модерация" in section and "/кик" in section
    # кнопки раздела берём из «отправленного» edit — эмулируем: строим тот же вид
    from app.commands.help import _section, _visible

    access = bot.loop.run_until_complete(bot.access.compute(PEER, INVITER))
    groups = bot.loop.run_until_complete(_visible(bot, PEER, access))
    _, sec_kb = _section(groups, "mod", 1, INVITER)
    assert sum(len(r) for r in sec_kb["buttons"]) <= 10
    _press(bot, INVITER, sec_kb, "/мут")
    detail = bot.vk.edits[-1][2]
    assert "Как писать: /мут" in detail and "Нужное право: мут" in detail and "Примеры:" in detail
    # чужое нажатие не меняет справку
    n = len(bot.vk.edits)
    _press(bot, MEMBER, kb, "Модерация")
    assert len(bot.vk.edits) == n
    # участник видит только пользовательский раздел
    run(bot, message("/хелп", from_id=MEMBER))
    member_labels = [b["action"]["label"] for row in bot.vk.sent[-1][2]["buttons"] for b in row]
    assert member_labels == ["Пользовательские"]
    run(bot, message("/хелп кик", from_id=MEMBER))
    assert "недоступна" in bot.vk.last()
    run(bot, message("/хелп сетка вход", from_id=INVITER))
    assert "Как писать: /сетка вход" in bot.vk.last()


def test_interface_is_russian(bot):
    import re

    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("/хелп", from_id=INVITER))
    help_text = bot.vk.last()
    assert not re.search(r"^/[a-z]", help_text, re.M), "в справке не должно быть английских команд"
    run(bot, message("/роли", from_id=INVITER))
    roles_text = bot.vk.last()
    assert "Администратор" in roles_text and "Модератор" in roles_text
    assert "moderation." not in roles_text and "admin" not in roles_text
    assert "кик" in roles_text and "Права: все" in roles_text
    # русский ввод ролей и прав
    run(bot, message("/роль 30 модератор", from_id=INVITER))
    assert "получает роль «модератор»" in bot.vk.last()
    run(bot, message("/роль право модератор +бан -варн", from_id=INVITER))
    assert "Добавлены: бан" in bot.vk.last() and "Удалены: варн" in bot.vk.last()
    # русские настройки
    run(bot, message("/настройки наказание за варны бан", from_id=INVITER))
    assert "«наказание за варны» = бан" in bot.vk.last()
    run(bot, message("/настройки наказание_за_варны кик", from_id=INVITER))  # старый вариант тоже работает
    assert "«наказание за варны» = кик" in bot.vk.last()
    run(bot, message("/настройки", from_id=INVITER))
    assert "порог варнов" in bot.vk.last() and "_" not in bot.vk.last() and "warn_threshold" not in bot.vk.last()
    run(bot, message("/настройки правила Не спамить и не флудить", from_id=INVITER))
    run(bot, message("/правила", from_id=MEMBER))
    assert "Не спамить и не флудить" in bot.vk.last()
    # права из нескольких слов
    run(bot, message("/роль право модератор +выдача ролей +список банов -кик", from_id=INVITER))
    text = bot.vk.last()
    assert "Добавлены: выдача ролей" in text and "Удалены: кик" in text
    run(bot, message("/роли", from_id=INVITER))
    assert "_" not in bot.vk.last()
    run(bot, message("/списокправ", from_id=INVITER))
    assert "_" not in bot.vk.last()
    # команды из нескольких слов в /команда
    run(bot, message("/команда право сетка вход выдача ролей", from_id=INVITER))
    assert "/сетка вход теперь нужно право «выдача ролей»" in bot.vk.last()
    run(bot, message("/команда пауза сетка список 10", from_id=INVITER))
    assert "Пауза для /сетка список: 10 сек." in bot.vk.last()
    run(bot, message("/команда выкл топ", from_id=INVITER))
    assert "Команда /топ отключена" in bot.vk.last()
    run(bot, message("/кик 10", from_id=MEMBER))
    assert "требуется право «кик»" in bot.vk.last()
    run(bot, message("/списокправ", from_id=INVITER))
    assert "кик — исключение участников" in bot.vk.last()


def test_private_messages_denied_for_regular_users(bot):
    run(bot, message("/help", from_id=MEMBER, peer_id=MEMBER))
    assert "недостаточно прав" in bot.vk.last()
    n = len(bot.vk.sent)
    run(bot, message("привет", from_id=MEMBER, peer_id=MEMBER))  # кулдаун — без спама
    assert len(bot.vk.sent) == n
    # глобальный владелец бота пользуется командами в ЛС
    run(bot, message("/conversations", from_id=OWNER_ID, peer_id=OWNER_ID))
    assert "Беседы бота" in bot.vk.last()


def test_duplicate_event_ignored(bot):
    invite_bot(bot)
    upd = message("/help", from_id=INVITER)
    run(bot, upd)
    n = len(bot.vk.sent)
    run(bot, upd)
    assert len(bot.vk.sent) == n
