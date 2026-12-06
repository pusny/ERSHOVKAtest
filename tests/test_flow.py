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
    assert "Недостаточно прав" in bot.vk.last()  # участнику ник недоступен — только ЗГА и выше
    run(bot, message("/роль 20 зга", from_id=INVITER))
    run(bot, message("/роль 30 зга", from_id=INVITER))
    run(bot, message("/nick Вася", from_id=MEMBER))
    assert "Ваш ник установлен: Вася" in bot.vk.last()
    run(bot, message("/nick вася", from_id=MOD))  # ник уникален без учёта регистра
    assert "уже занят" in bot.vk.last()
    # strict без авто-роли: пользователь без роли может только /help и /q
    run(bot, message("/settings auto_member_role off", from_id=INVITER))
    run(bot, message("/stats", from_id=40))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/help", from_id=40))
    assert "Команды, доступные вам" in bot.vk.last()


def test_roles_hierarchy_and_warn_sanction(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("привет", from_id=MEMBER))
    run(bot, message("/role 30 гтс", from_id=INVITER))
    assert "получает роль «ГТС»" in bot.vk.last()
    # ГТС не может модерировать владельца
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
    assert "Нажмите на проект" in bot.vk.last()
    _press(bot, INVITER, bot.vk.sent[-1][2], "site")
    assert "• site — https://example.com" in bot.vk.edits[-1][2]
    run(bot, message("/help", from_id=MEMBER))  # без роли (strict) help всё равно доступен
    assert "Команды, доступные вам" in bot.vk.last()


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
    run(bot, message("/роль создать хелпер 65", from_id=INVITER))  # занято системной ролью
    assert "создана" not in bot.vk.last()
    run(bot, message("/роль создать помощник 65 Помощник модераторов", from_id=INVITER))
    assert "Роль «помощник» создана (приоритет 65" in bot.vk.last()
    role = bot.loop.run_until_complete(bot.repo.get_role(PEER, "помощник"))
    assert role["priority"] == 65 and role["description"] == "Помощник модераторов"
    run(bot, message("/роль создать стажёр", from_id=INVITER))
    assert "приоритет 20" in bot.vk.last()
    run(bot, message("/роль создать босс 100", from_id=INVITER))  # владелец беседы — уровень 100
    assert "от 1 до 99" in bot.vk.last()
    run(bot, message("/роль создать 65", from_id=INVITER))
    assert "не только цифры" in bot.vk.last()


def test_help_list_by_roles(bot):
    invite_bot(bot)
    grant_admin(bot)
    # владелец видит все разделы, без кнопок и без английских названий
    run(bot, message("/хелп", from_id=INVITER))
    text, kb = bot.vk.sent[-1][1], bot.vk.sent[-1][2]
    assert kb is None or kb.get("inline") is False  # только нижняя клавиатура, кнопок справки нет
    order = ["\n📋 Основное\n", "\n🔗 Проекты\n", "\n🏷 Никнеймы\n", "\n🚨 Модерация\n",
             "\n🎭 Роли\n", "\n⚙️ Настройки\n", "\n🌐 Сетки\n"]
    positions = [text.index(t) for t in order]
    assert positions == sorted(positions)
    assert "Пользователь:" not in text and "Руководитель:" not in text
    assert "/help" not in text and "/mute" not in text and "алиас" not in text
    assert "/панель" not in text and "_" not in text and "📌 Другое" not in text
    mod_part = text.split("🚨 Модерация")[1].split("🎭 Роли")[0]
    assert "\n/мут — " in mod_part and "\n/очистить — " in mod_part
    assert "\n/проект <название> <ссылка> — " in text  # владельцу видны подсказки изменения проектов
    assert text.count("\n/мут ") == 1 and text.count("/списокправ") == 1
    # участник с ролью ГА видит только доступные ему команды
    run(bot, message("/роль 20 га", from_id=INVITER))
    run(bot, message("/хелп", from_id=MEMBER))
    text = bot.vk.last()
    assert "\n/очистить — " in text and "\n/мут — " in text
    assert "\n/кик — " not in text and "/списокправ" not in text and "⚙️ Настройки" not in text
    # пользователь — только свои команды, без разделов, где ему ничего не доступно
    run(bot, message("/хелп", from_id=MOD))
    text = bot.vk.last()
    assert "\n/топ — " in text and "🚨 Модерация" not in text and "<ссылка>" not in text
    # подробная справка по команде — с полным названием роли
    run(bot, message("/хелп мут", from_id=INVITER))
    assert "Как писать: /мут" in bot.vk.last() and "Доступна с роли: Администратор" in bot.vk.last()
    run(bot, message("/хелп очистить", from_id=INVITER))
    assert "Как писать: /очистить" in bot.vk.last() and "Доступна с роли: Главный администратор" in bot.vk.last()


def test_levels_roles(bot):
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("привет", from_id=MEMBER))
    run(bot, message("привет", from_id=MOD))
    run(bot, message("/роль 30 спец администратор", from_id=INVITER))
    assert "получает роль «СА»" in bot.vk.last()
    # СА (85) выдаёт ГА (55) участнику
    run(bot, message("/роль 20 га", from_id=MOD))
    assert "получает роль «ГА»" in bot.vk.last()
    # ГА может мутить, но не кикать
    run(bot, message("/кик 10", from_id=MEMBER))
    assert "требуется право «кик»" in bot.vk.last()
    # СА не может выдать руководителя (95 > 85)
    run(bot, message("/роль 20 руководитель", from_id=MOD))
    assert "не ниже вашей" in bot.vk.last()
    run(bot, message("/роль 20 -га", from_id=MOD))
    assert "снята" in bot.vk.last()
    # /роль сброс превращает созданную вручную роль в уровень
    bot.loop.run_until_complete(bot.db.execute(
        "UPDATE roles SET priority=5, is_system=0 WHERE conversation_id=? AND name='руководитель'", (PEER,)))
    bot.loop.run_until_complete(bot.db.execute(
        "DELETE FROM role_permissions WHERE role_id=(SELECT id FROM roles WHERE conversation_id=? AND name='руководитель')",
        (PEER,)))
    run(bot, message("/роль сброс руководитель", from_id=INVITER))
    role = bot.loop.run_until_complete(bot.repo.get_role(PEER, "руководитель"))
    assert role["priority"] == 95 and role["is_system"] == 1
    run(bot, message("/роли", from_id=INVITER))
    roles_list = bot.vk.last()
    assert "🛡️СА — приоритет 85" in roles_list and "🎖ЗГА — приоритет 45" in roles_list
    assert "🔱Владелец проекта — приоритет 100" in roles_list and "🚩Лидер фракции — приоритет 12" in roles_list
    assert "ЗГТС" not in roles_list
    assert "Права:" not in roles_list  # короткий список без прав
    run(bot, message("/роли га", from_id=INVITER))
    assert "🔰ГА — приоритет 55" in bot.vk.last() and "мут" in bot.vk.last()
    run(bot, message("/роли зам спец администратора", from_id=INVITER))
    assert "ЗСА — приоритет 80" in bot.vk.last()
    run(bot, message("/роли главный следящий", from_id=INVITER))
    assert "👁ГС — приоритет 65" in bot.vk.last()


def test_interface_is_russian(bot):
    import re

    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("/хелп", from_id=INVITER))
    help_text = bot.vk.last()
    assert not re.search(r"^/[a-z]", help_text, re.M), "в справке не должно быть английских команд"
    run(bot, message("/роли", from_id=INVITER))
    roles_text = bot.vk.last()
    assert "Владелец" in roles_text and "Руководитель" in roles_text and "Пользователь" in roles_text
    assert "Модератор" not in roles_text and "Старший администратор" in roles_text
    assert "moderation." not in roles_text and "admin" not in roles_text
    run(bot, message("/роли гтс", from_id=INVITER))
    assert "кик" in bot.vk.last() and "moderation." not in bot.vk.last()
    run(bot, message("/роли владелец", from_id=INVITER))
    assert "Права: все" in bot.vk.last()
    # русский ввод ролей и прав
    run(bot, message("/роль 30 гтс", from_id=INVITER))
    assert "получает роль «ГТС»" in bot.vk.last()
    run(bot, message("/роль право гтс +рассылка -варн", from_id=INVITER))
    assert "Добавлены: рассылка" in bot.vk.last() and "Удалены: варн" in bot.vk.last()
    # русские настройки
    run(bot, message("/настройки наказание за варны бан", from_id=INVITER))
    assert "«наказание за варны» = бан" in bot.vk.last()
    run(bot, message("/настройки наказание_за_варны кик", from_id=INVITER))  # старый вариант тоже работает
    assert "«наказание за варны» = кик" in bot.vk.last()
    run(bot, message("/настройки", from_id=INVITER))
    assert "порог варнов" in bot.vk.last() and "_" not in bot.vk.last() and "warn_threshold" not in bot.vk.last()
    run(bot, message("/настройки правила Не спамить и не флудить", from_id=INVITER))
    run(bot, message("/правила", from_id=INVITER))  # /правила — с роли ГА
    assert "Не спамить и не флудить" in bot.vk.last()
    # права из нескольких слов
    run(bot, message("/роль право гтс +выдача ролей +сброс всех ников -кик", from_id=INVITER))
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


def test_nick_list_format(bot):
    invite_bot(bot)
    run(bot, message("/ники", from_id=INVITER))
    assert bot.vk.last() == "Не найдено пользователей с никами."
    run(bot, message("/ник Менеджер", from_id=INVITER))
    run(bot, message("/ники", from_id=INVITER))
    text = bot.vk.last()
    assert "[id10|User10] - Менеджер" in text
    assert "ID 10" not in text and "1." not in text


def test_staff_list_with_emoji(bot):
    invite_bot(bot)
    run(bot, message("привет", from_id=MEMBER))
    run(bot, message("/роль 20 руководитель", from_id=INVITER))
    run(bot, message("/роль 30 зга", from_id=INVITER))
    run(bot, message("/админы", from_id=MEMBER))
    text = bot.vk.last()
    assert text.startswith("Админы беседы")
    lines = text.splitlines()
    assert lines[2] == "[id10|User10] - 🔱Владелец проекта"
    assert lines[3] == "[id20|User20] - ⚜️Руководитель"
    assert lines[4] == "[id30|User30] - 🎖ЗГА"


def test_main_keyboard(bot):
    from app.core.main_keyboard import main_keyboard

    invite_bot(bot)
    greet_kb = bot.vk.sent[-1][2]
    assert greet_kb == main_keyboard() and greet_kb["inline"] is False
    labels = [[b["action"]["label"] for b in row] for row in greet_kb["buttons"]]
    assert labels == [["/админы", "/статс", "/хелп"]]
    # после приветствия обычные ответы клавиатуру повторно не шлют
    run(bot, message("/топ", from_id=INVITER))
    assert bot.vk.sent[-1][2] is None
    # беседа, где клавиатуры ещё не было (бот добавлен до обновления), получает её с первым ответом
    bot.loop.run_until_complete(bot.repo.set_state(f"main_kb:{PEER}", "old"))
    run(bot, message("/статс", from_id=INVITER))
    assert bot.vk.sent[-1][2] == main_keyboard()
    assert bot.vk.edit_attachments[-1].startswith("photo")  # статистика картинкой
    run(bot, message("/кнопки", from_id=INVITER))
    assert bot.vk.sent[-1][2] == main_keyboard()


def test_stats_card(bot):
    invite_bot(bot)
    grant_admin(bot)  # ВК сообщает, что беседу создал INVITER
    # участника 20 пригласил владелец беседы (10)
    run(bot, message(from_id=INVITER, action={"type": "chat_invite_user", "member_id": MEMBER}))
    run(bot, message("/ник 20 Менеджер", from_id=INVITER))
    run(bot, message("/статс", from_id=MEMBER))
    # сначала «Загружаю…» ответом на команду, затем это сообщение меняется на картинку
    assert bot.vk.sent[-1][1] == "⏳ Загружаю статистику…"
    assert bot.vk.edit_attachments[-1] == "photo-100_1" and bot.vk.edits[-1][2] == ""
    png = bot.vk.uploads[-1]
    assert png[:2] == b"\xff\xd8" and len(png) > 10_000
    # если загрузка не удалась — то же сообщение меняется на текст
    bot.vk.fail_upload = True
    run(bot, message("/статс", from_id=MEMBER))
    text = bot.vk.edits[-1][2]
    lines = text.splitlines()
    assert lines[0] == "Статистика 📊"
    assert lines[2] == "[id20|User20]"
    assert "Роль: ♨️Пользователь" in text
    assert "Кто пригласил: @user10" in text
    assert "Никнейм: Менеджер" in text
    assert "Сообщения: 2 (место в топе: #1 из 2)" in text
    assert "Предупреждения: 0 из 3" in text
    # создатель беседы: «Кто пригласил» не показывается, статус — создатель
    run(bot, message("/статс", from_id=INVITER))
    text = bot.vk.edits[-1][2]
    assert "Роль: 🔱Владелец" in text and "Статус: Создатель беседы" in text and "пригласил" not in text
    # вход по ссылке
    run(bot, message(from_id=MOD, action={"type": "chat_invite_user_by_link"}))
    run(bot, message("/статс 30", from_id=INVITER))
    assert "Вступил: по ссылке" in bot.vk.edits[-1][2]
    # ВК может считать создателя пригласившим самого себя — такое не показываем
    bot.loop.run_until_complete(bot.db.execute(
        "UPDATE conversation_users SET invited_by=user_id, joined_via=NULL WHERE user_id=?", (MOD,)))
    run(bot, message("/статс 30", from_id=INVITER))
    assert "пригласил" not in bot.vk.edits[-1][2].lower() and "Вступил" not in bot.vk.edits[-1][2]

def test_stats_card_render():
    from app.render.stats_card import StatsCard, render_stats_card

    tiles = [("messages", "Сообщений", "11"), ("rank", "Место в топе", "#1 из 3"),
             ("calendar", "Посл. активность", "02.12.2026 17:49"), ("nick", "Никнейм", "Менеджер"),
             ("warn", "Предупреждения", "0 из 3"), ("crown", "Статус", "Создатель беседы")]
    png = render_stats_card(StatsCard("Никита Романов", "Владелец", "@user", tiles))
    assert png[:2] == b"\xff\xd8"
    long = render_stats_card(StatsCard("Очень " * 20, "Роль " * 10, "@" + "x" * 80,
                                       [("status", "Статус", "Очень длинный статус " * 5)] * 6, b"not an image"))
    assert long[:2] == b"\xff\xd8"

def test_command_aliases(bot):
    invite_bot(bot)
    run(bot, message("/cmd", from_id=INVITER))
    assert bot.vk.last().startswith("🔔 Здесь вы сможете устанавливать") and "Изменённых команд пока нет." in bot.vk.last()
    run(bot, message("/cmd help справка", from_id=INVITER))
    assert "можно вызвать как /справка" in bot.vk.last()
    run(bot, message("/справка", from_id=INVITER))
    assert "Команды, доступные вам" in bot.vk.last()
    run(bot, message("/cmd help помощь", from_id=INVITER))  # пример из описания: заменяет прежнюю
    assert "(вместо /справка)" in bot.vk.last()
    run(bot, message("/справка", from_id=INVITER))
    assert "Неизвестная команда" in bot.vk.last()
    run(bot, message("/cmd топ кик", from_id=INVITER))  # занято другой командой
    assert "занято командой /кик" in bot.vk.last()
    run(bot, message("/cmd сетка вход вход", from_id=INVITER))
    run(bot, message("/cmd", from_id=INVITER))
    assert "• /хелп → /помощь" in bot.vk.last() and "• /сетка вход → /вход" in bot.vk.last()
    run(bot, message("/cmd help", from_id=INVITER))
    assert "Ассоциация /помощь для команды /хелп удалена" in bot.vk.last()
    run(bot, message("/cmd выкл топ", from_id=INVITER))  # прежние подкоманды работают
    assert "отключена" in bot.vk.last()


def test_retired_roles_migration(bot):
    from app.core.permissions import ROLES_VERSION

    invite_bot(bot)
    repo = bot.repo
    loop = bot.loop
    # имитируем беседу со старой версией ролей: модератор с участником, админ без участников
    mod_id = loop.run_until_complete(repo.create_role(PEER, "moderator", "старый", 50, None, ["moderation.kick"], True))
    loop.run_until_complete(repo.create_role(PEER, "admin", "старый", 80, None, ["*"], True))
    loop.run_until_complete(repo.grant_role(PEER, MEMBER, mod_id, INVITER))
    loop.run_until_complete(repo.set_state(f"roles_v:{PEER}", "1"))
    bot.access._synced.clear()
    run(bot, message("привет", from_id=MOD))
    assert loop.run_until_complete(repo.get_role(PEER, "admin")) is None
    moderator = loop.run_until_complete(repo.get_role(PEER, "moderator"))
    assert moderator is not None and moderator["is_system"] == 0  # участник роль не потерял
    assert loop.run_until_complete(repo.get_role(PEER, "owner"))["priority"] == 100
    assert loop.run_until_complete(repo.get_state(f"roles_v:{PEER}")) == ROLES_VERSION


def test_stats_without_photo_scope(bot, caplog):
    import app.commands.user as user_mod
    from app.vk import VKAPIError

    async def no_scope(*a, **k):
        raise VKAPIError(15, "Access denied: no access to call this method", "photos.getMessagesUploadServer")

    invite_bot(bot)
    bot.vk.upload_message_photo = no_scope
    user_mod._photo_scope_retry_at = 0.0
    with caplog.at_level("WARNING"):
        run(bot, message("/статс", from_id=INVITER))
    assert bot.vk.edits[-1][2].startswith("Статистика 📊")  # «Загружаю…» заменён текстом
    assert any("нет права «фотографии»" in r.getMessage() for r in caplog.records)
    assert not any(r.exc_info for r in caplog.records)
    # следующие 10 минут картинку не пытаемся — сразу текст, без «Загружаю…»
    calls = []

    async def counting(*a, **k):
        calls.append(1)
        return "photo-1_1"

    bot.vk.upload_message_photo = counting
    run(bot, message("/статс", from_id=INVITER))
    assert not calls and bot.vk.last().startswith("Статистика 📊")
    user_mod._photo_scope_retry_at = 0.0


def test_projects_russian_names(bot):
    invite_bot(bot)
    run(bot, message("/проект Наш форум https://forum.ershovka.online", from_id=INVITER))
    assert "Ссылка проекта «Наш форум» добавлена" in bot.vk.last()
    run(bot, message("/проект ВК https://vk.com/ershovka", from_id=INVITER))
    run(bot, message("/проект вк https://vk.com/ershovka2", from_id=INVITER))  # без учёта регистра — обновление
    assert "«вк» обновлена" in bot.vk.last()
    run(bot, message("/проект", from_id=INVITER))
    labels = [b["action"]["label"] for row in bot.vk.sent[-1][2]["buttons"] for b in row]
    assert labels == ["ВК", "Наш форум"]
    _press(bot, INVITER, bot.vk.sent[-1][2], "Наш форум")
    assert "• Наш форум — https://forum.ershovka.online" in bot.vk.edits[-1][2]
    run(bot, message("/проект наш форум", from_id=INVITER))
    assert "https://forum.ershovka.online" in bot.vk.last()
    run(bot, message("/проект НАШ ФОРУМ -", from_id=INVITER))
    assert "удалена" in bot.vk.last()
    run(bot, message("/проект плохое#имя https://x.ru", from_id=INVITER))
    assert "Название проекта" in bot.vk.last()


def test_vk_admin_without_role_shown_as_chat_admin(bot):
    invite_bot(bot)
    grant_admin(bot)
    bot.vk.members[MOD] = {"is_admin": True}  # MOD — админ беседы ВК, своей роли нет
    bot.loop.run_until_complete(bot.admin.check(PEER))
    bot.vk.fail_upload = True  # проверяем текстовый вариант
    run(bot, message("/статс 30", from_id=INVITER))
    assert "Роль: 🛠Админ беседы" in bot.vk.edits[-1][2]
    run(bot, message("/админы", from_id=INVITER))
    assert "[id30|User30] - 🛠Админ беседы" in bot.vk.last()
    # права при этом как у СА: может выдавать роли ниже себя
    run(bot, message("/роль 20 га", from_id=MOD))
    assert "получает роль «ГА»" in bot.vk.last()
    # если выдать свою роль — показывается она
    run(bot, message("/роль 30 руководитель", from_id=INVITER))
    run(bot, message("/статс 30", from_id=INVITER))
    assert "Роль: ⚜️Руководитель" in bot.vk.edits[-1][2]


def test_given_role_beats_chat_admin_label(bot):
    invite_bot(bot)
    grant_admin(bot)
    bot.vk.members[MOD] = {"is_admin": True}
    bot.loop.run_until_complete(bot.admin.check(PEER))
    run(bot, message("/роль 30 га", from_id=INVITER))  # роль младше СА
    bot.vk.fail_upload = True
    run(bot, message("/статс 30", from_id=INVITER))
    assert "Роль: 🔰ГА" in bot.vk.edits[-1][2]
    run(bot, message("/админы", from_id=INVITER))
    assert "[id30|User30] - 🔰ГА" in bot.vk.last()
    # выданная роль главнее админки ВК: права — как у ГА, выдавать роли нельзя
    run(bot, message("/роль 20 зга", from_id=MOD))
    assert "требуется право «выдача ролей»" in bot.vk.last()
    # выдали «Пользователя» (по приоритету 10) — он и показывается, не СА и не «Админ беседы»
    run(bot, message("/роль 30 10", from_id=INVITER))
    assert "понижен(а): 🔰ГА → ♨️Пользователь" in bot.vk.last()
    run(bot, message("/статс 30", from_id=INVITER))
    assert "Роль: ♨️Пользователь" in bot.vk.edits[-1][2]
    run(bot, message("/админы", from_id=INVITER))
    assert "User30" not in bot.vk.last()


def test_auto_member_role_keeps_chat_admin(bot):
    invite_bot(bot)
    grant_admin(bot)
    bot.vk.members[MOD] = {"is_admin": True}
    bot.loop.run_until_complete(bot.admin.check(PEER))
    # бот сам ставит «Пользователя» всем пишущим — это не отменяет админку беседы ВК
    run(bot, message("привет", from_id=MOD))
    run(bot, message("/роль 20 зга", from_id=MOD))
    assert "получает роль «ЗГА»" in bot.vk.last()
    # а «Пользователь», выданный командой, — отменяет
    run(bot, message("/роль 30 пользователь", from_id=INVITER))
    assert "получает роль «Пользователь»" in bot.vk.last()
    run(bot, message("/роль 20 га", from_id=MOD))
    assert "требуется право «выдача ролей»" in bot.vk.last()


def test_call_in_chat(bot):
    invite_bot(bot)
    grant_admin(bot)  # ВК отдаёт участников: 10 (создатель), 20, 30
    run(bot, message("/зов Сбор в 20:00", from_id=INVITER))
    text = bot.vk.last()
    assert text.startswith("📢 Зов от User10\nСбор в 20:00")
    assert "[id20|User20]" in text and "[id30|User30]" in text and "[id10|" not in text
    # обычный участник звать не может (право «зов» — с ГТС)
    run(bot, message("/зов", from_id=MEMBER))
    assert "требуется право «зов»" in bot.vk.last()
    run(bot, message("/роль 20 гтс", from_id=INVITER))
    run(bot, message("/зов", from_id=MEMBER))
    assert bot.vk.last().startswith("📢 Зов от User20")


def test_call_network_and_autojoin(bot):
    other = PEER + 1
    invite_bot(bot)
    grant_admin(bot)
    run(bot, message("/+глобал ершовка", from_id=INVITER))
    assert "Эта беседа уже подключена к ней" in bot.vk.last()
    # вторая беседа той же сети
    run(bot, message(from_id=INVITER, peer_id=other, action={"type": "chat_invite_user", "member_id": -GROUP_ID}))
    run(bot, message("привет", from_id=MOD, peer_id=other))
    run(bot, message("/сетка вход ершовка", from_id=INVITER, peer_id=other))
    assert "подключена" in bot.vk.last()
    sent_before = len(bot.vk.sent)
    run(bot, message("/зов сетка ершовка Общий сбор", from_id=INVITER))
    new = bot.vk.sent[sent_before:]
    peers = [p for p, _, _ in new]
    assert PEER in peers and other in peers
    other_text = next(t for p, t, _ in new if p == other)
    assert "Зов сетки «ершовка»" in other_text and "Общий сбор" in other_text and "[id30|" in other_text
    assert "доставлено в 2 из 2" in bot.vk.last()
    # чужая сетка: из беседы вне сетки и не владельцем — нельзя
    bot.loop.run_until_complete(bot.repo.create_network("другая", MOD))
    run(bot, message("/зов сетка другая", from_id=INVITER))
    assert "можно из её беседы или её владельцу" in bot.vk.last()


def test_roles_v4_full_reset(bot):
    invite_bot(bot)
    repo, loop = bot.repo, bot.loop
    member = loop.run_until_complete(repo.get_role(PEER, "member"))
    loop.run_until_complete(repo.add_role_perm(member["id"], "search.use"))  # было у участника раньше
    loop.run_until_complete(repo.set_state(f"roles_v:{PEER}", "3"))
    bot.access._synced.clear()
    run(bot, message("привет", from_id=MEMBER))
    perms = loop.run_until_complete(repo.role_perms([member["id"]]))[member["id"]]
    assert perms == {"help.view", "stats.self", "top.view", "online.view", "q.self", "project.view"}


def test_roles_v6_forum_roles(bot):
    invite_bot(bot)
    repo, loop = bot.repo, bot.loop
    # беседа на версии 5: была роль ЗГТС с участником, у ГА приоритет 30
    zgts = loop.run_until_complete(repo.create_role(PEER, "згтс", "ЗГТС", 50, None, ["say.use"], True))
    loop.run_until_complete(repo.grant_role(PEER, MEMBER, zgts, INVITER))
    ga = loop.run_until_complete(repo.get_role(PEER, "га"))
    loop.run_until_complete(repo.set_role_priority(ga["id"], 30))
    loop.run_until_complete(repo.set_state(f"roles_v:{PEER}", "5"))
    bot.access._synced.clear()
    run(bot, message("привет", from_id=MOD))
    assert loop.run_until_complete(repo.get_role(PEER, "згтс")) is None
    names = [r["name"] for r in loop.run_until_complete(repo.user_roles(PEER, MEMBER))]
    assert names == ["тс"]  # участник ЗГТС стал ТС
    assert loop.run_until_complete(repo.get_role(PEER, "га"))["priority"] == 55
    assert loop.run_until_complete(repo.get_role(PEER, "хелпер"))["priority"] == 20
    # права растут по лестнице: Мл. админ — варны, Администратор — муты, Ст. админ — баны
    grant_admin(bot)
    run(bot, message("/роль 20 -тс", from_id=INVITER))
    run(bot, message("/роль 20 младший администратор", from_id=INVITER))
    run(bot, message("/мут 30", from_id=MEMBER))
    assert "требуется право «мут»" in bot.vk.last()
    run(bot, message("/роль 20 админ", from_id=INVITER))
    assert "повышен(а): 🔹Младший администратор → 🔷Администратор" in bot.vk.last()
    run(bot, message("/мут 30 10мин", from_id=MEMBER))
    assert "в муте" in bot.vk.last()
    run(bot, message("/бан 30", from_id=MEMBER))
    assert "требуется право «бан»" in bot.vk.last()
    # /очистить — с ГА, не у ЗГА; /списокправ — с Зам. руководителя
    run(bot, message("/роль 20 зга", from_id=INVITER))
    run(bot, message("/очистить 3", from_id=MEMBER))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/роль 20 га", from_id=INVITER))
    run(bot, message("/очистить 3", from_id=MEMBER))
    assert "Удалено сообщений" in bot.vk.last()
    run(bot, message("/списокправ", from_id=MEMBER))
    assert "Недостаточно прав" in bot.vk.last()


def test_call_mixed_mode(bot):
    invite_bot(bot)
    grant_admin(bot)  # кроме зовущего (10) в беседе 20 и 30
    run(bot, message("/настройки порог зова 2", from_id=INVITER))
    run(bot, message("/зов", from_id=INVITER))
    assert "[id20|" in bot.vk.last() and "@all" not in bot.vk.last()  # 2 ≤ порога — каждого
    # участников больше порога -> один @all
    bot.vk.members[40] = {}
    run(bot, message("/настройки порог зова 2", from_id=INVITER))
    bot.cooldowns._last.clear()
    run(bot, message("/зов Сбор", from_id=INVITER))
    text = bot.vk.last()
    assert text.endswith("@all") and "[id20|" not in text and "Сбор" in text
    # режим «активные»: зовём только писавших за сутки
    run(bot, message("/настройки большой зов активные", from_id=INVITER))
    assert "= активные" in bot.vk.last()
    run(bot, message("привет", from_id=MOD))
    bot.cooldowns._last.clear()
    run(bot, message("/зов", from_id=INVITER))
    text = bot.vk.last()
    assert "(позваны писавшие за сутки: 1)" in text and "[id30|" in text and "[id40|" not in text
    run(bot, message("/настройки большой зов @all", from_id=INVITER))
    assert "= @all" in bot.vk.last()
