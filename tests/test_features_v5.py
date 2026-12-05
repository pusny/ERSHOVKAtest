"""Роль по приоритету и по сетке, временный бан, наказания по сетке, /скажи, /очистить,
защита (ссылки, спам, рейд), анрег, удаление по реакции, /панель, форматы списков."""
import json

from tests.conftest import GROUP_ID, PEER, message, run

INVITER, MEMBER, MOD = 10, 20, 30
OTHER = PEER + 1


def invite(bot, peer=PEER):
    run(bot, message(from_id=INVITER, peer_id=peer, action={"type": "chat_invite_user", "member_id": -GROUP_ID}))


def admin(bot):
    bot.vk.is_admin = True
    bot.vk.members = {INVITER: {"is_owner": True}, MEMBER: {}, MOD: {}}
    for peer in (PEER, OTHER):
        if bot.loop.run_until_complete(bot.repo.get_conversation(peer)):
            bot.loop.run_until_complete(bot.admin.check(peer))


def press(bot, user_id, keyboard, label, peer=PEER, n=[0]):
    n[0] += 1
    button = next(b for row in keyboard["buttons"] for b in row if b["action"]["label"] == label)
    payload = json.loads(button["action"]["payload"])
    run(bot, {"type": "message_event", "event_id": f"v5_{n[0]}", "object": {
        "peer_id": peer, "user_id": user_id, "event_id": f"x{n[0]}", "payload": payload,
        "conversation_message_id": 500 + n[0]}})


def two_chats_network(bot):
    invite(bot, PEER)
    invite(bot, OTHER)
    admin(bot)
    run(bot, message("/+глобал ершовка", from_id=INVITER))
    run(bot, message("/сетка вход ершовка", from_id=INVITER, peer_id=OTHER))
    for peer in (PEER, OTHER):
        run(bot, message("привет", from_id=MEMBER, peer_id=peer))
        run(bot, message("привет", from_id=MOD, peer_id=peer))


def test_role_by_priority(bot):
    invite(bot)
    run(bot, message("/роль 20 55", from_id=INVITER))
    assert "получает роль «ГА»" in bot.vk.last()
    run(bot, message("/роль 20 -55", from_id=INVITER))
    assert "Роль «ГА» снята" in bot.vk.last()
    run(bot, message("/роль 20 33", from_id=INVITER))
    assert "Нет роли с приоритетом 33" in bot.vk.last()


def test_role_switch_replaces_previous(bot):
    invite(bot)
    # ответом на сообщение: новая роль заменяет прежнюю, а не добавляется к ней
    run(bot, message("/роль 55", from_id=INVITER, reply_from=MEMBER))
    assert "получает роль «ГА»" in bot.vk.last()
    run(bot, message("/роль 95", from_id=INVITER, reply_from=MEMBER))
    assert "⬆️ [id20|User20] повышен(а): 🔰ГА → ⚜️Руководитель." in bot.vk.last()
    names = [r["name"] for r in bot.loop.run_until_complete(bot.repo.user_roles(PEER, MEMBER))]
    assert names == ["руководитель"]
    run(bot, message("/роль 55", from_id=INVITER, reply_from=MEMBER))
    assert "⬇️ [id20|User20] понижен(а): ⚜️Руководитель → 🔰ГА." in bot.vk.last()
    run(bot, message("/роль 55", from_id=INVITER, reply_from=MEMBER))
    assert "уже есть роль «ГА»" in bot.vk.last()
    run(bot, message("/роль -55", from_id=INVITER, reply_from=MEMBER))
    assert "Роль «ГА» снята" in bot.vk.last() and "Теперь: ♨️Пользователь" in bot.vk.last()
    assert bot.loop.run_until_complete(bot.repo.user_roles(PEER, MEMBER)) == []


def test_role_by_network_notifies_other_chats(bot):
    two_chats_network(bot)
    run(bot, message("/роль 20 55 ершовка", from_id=INVITER))
    other = [text for peer, text, _ in bot.vk.sent if peer == OTHER][-1]
    assert other.startswith("🌐 По сетке «ершовка»:")
    assert "[id20|User20] получает роль «ГА»." in other and "Выдал(а): [id10|" in other
    run(bot, message("/роль 20 95 ершовка", from_id=INVITER))
    other = [text for peer, text, _ in bot.vk.sent if peer == OTHER][-1]
    assert "повышен(а): 🔰ГА → ⚜️Руководитель" in other
    for peer in (PEER, OTHER):
        names = [r["name"] for r in bot.loop.run_until_complete(bot.repo.user_roles(peer, MEMBER))]
        assert names == ["руководитель"]
    run(bot, message("/роль 20 -95 ершовка", from_id=INVITER))
    other = [text for peer, text, _ in bot.vk.sent if peer == OTHER][-1]
    assert "снята" in other and "Снял(а): [id10|" in other


def test_role_by_network(bot):
    two_chats_network(bot)
    run(bot, message("/роль 20 55 сетка ершовка", from_id=INVITER))
    assert "выполнено в 2 из 2" in bot.vk.last()
    for peer in (PEER, OTHER):
        names = [r["name"] for r in bot.loop.run_until_complete(bot.repo.user_roles(peer, MEMBER))]
        assert "га" in names
    run(bot, message("/роль 20 -га сетка ершовка", from_id=INVITER))
    assert "снята" in bot.vk.last() and "выполнено в 2 из 2" in bot.vk.last()
    # короткая форма: /роль <цель> <приоритет> <сетка>
    run(bot, message("/роль 20 55 ершовка", from_id=INVITER))
    assert "выполнено в 2 из 2" in bot.vk.last()
    for peer in (PEER, OTHER):
        names = [r["name"] for r in bot.loop.run_until_complete(bot.repo.user_roles(peer, MEMBER))]
        assert "га" in names
    run(bot, message("/роль 20 -55 ершовка", from_id=INVITER))
    assert "снята" in bot.vk.last() and "выполнено в 2 из 2" in bot.vk.last()
    run(bot, message("/роль 20 главный следящий ершовка", from_id=INVITER))  # название из нескольких слов
    assert "выполнено в 2 из 2" in bot.vk.last()
    # без сетки с таким названием — обычная выдача в этой беседе
    run(bot, message("/роль 20 главный следящий", from_id=INVITER))
    assert "уже есть роль «ГС»" in bot.vk.last()
    run(bot, message("/роль 20 55 нетакой", from_id=INVITER))
    assert "не найдена" in bot.vk.last()


def test_temp_ban_and_expiry(bot):
    invite(bot)
    admin(bot)
    run(bot, message("/бан 20 1д реклама", from_id=INVITER))
    assert "забанен(а) на 1 д" in bot.vk.last() and "реклама" in bot.vk.last()
    run(bot, message("/банлист", from_id=INVITER))
    assert "до " in bot.vk.last()
    bot.loop.run_until_complete(bot.db.execute("UPDATE bans SET expires_at=1"))
    bot.loop.run_until_complete(bot.scheduler.expire_bans())
    assert bot.loop.run_until_complete(bot.repo.active_ban(PEER, MEMBER)) is None
    assert "Срок бана" in bot.vk.last()


def test_network_ban_and_mute(bot):
    two_chats_network(bot)
    run(bot, message("/бан 30 7д сетка ершовка спам", from_id=INVITER))
    assert "Бан" in bot.vk.last() and "выполнено в 2 из 2" in bot.vk.last()
    assert any(p == OTHER and t.startswith("🌐 По сетке «ершовка»") for p, t, _ in bot.vk.sent)
    for peer in (PEER, OTHER):
        assert bot.loop.run_until_complete(bot.repo.active_ban(peer, MOD)) is not None
    run(bot, message("/мут 20 1ч сетка ершовка флуд", from_id=INVITER))
    assert "выполнено в 2 из 2" in bot.vk.last()
    # обычный участник наказывать по сетке не может
    run(bot, message("привет", from_id=40))
    run(bot, message("/мут 30 сетка ершовка", from_id=40))
    assert "Недостаточно прав" in bot.vk.last()


def test_real_names_instead_of_nicks(bot):
    invite(bot)
    admin(bot)
    run(bot, message("/ник 20 dfgdfg", from_id=INVITER))
    run(bot, message("/мут 20 10мин", from_id=INVITER))
    run(bot, message("/размут 20", from_id=INVITER))
    assert bot.vk.last() == "Мут с [id20|User20] снят."


def test_say_network_and_clean(bot):
    two_chats_network(bot)
    run(bot, message("/скажи сетка ершовка Всем привет", from_id=INVITER))
    assert sum(1 for p, t, _ in bot.vk.sent if t == "Всем привет") == 2
    bot.vk.deleted.clear()
    upd = message("/очистить 5", from_id=INVITER)
    cmid = upd["object"]["message"]["conversation_message_id"]
    run(bot, upd)
    assert sorted(bot.vk.deleted) == list(range(cmid - 5, cmid + 1))
    assert bot.vk.last() == "🧹 Удалено сообщений: 5."
    # сообщение админа беседы ВК удалить не даёт — отчёт это показывает
    upd = message("/очистить 3", from_id=INVITER)
    cmid = upd["object"]["message"]["conversation_message_id"]
    bot.vk.undeletable.add(cmid - 1)
    run(bot, upd)
    assert "Не удалось удалить: 1, из них 1 — сообщения админов беседы" in bot.vk.last()
    run(bot, message("/очистить 5", from_id=MEMBER))
    assert "Недостаточно прав" in bot.vk.last()


def test_anti_links(bot):
    invite(bot)
    admin(bot)
    run(bot, message("/настройки запрет ссылок вкл", from_id=INVITER))
    bot.vk.deleted.clear()
    upd = message("смотри https://example.ru/x", from_id=MEMBER)
    run(bot, upd)
    assert upd["object"]["message"]["conversation_message_id"] in bot.vk.deleted
    assert "ссылки в беседе запрещены" in bot.vk.last()
    run(bot, message("наш сайт ershovka.online", from_id=INVITER))  # руководству можно
    assert len(bot.vk.deleted) == 1


def test_anti_spam(bot):
    invite(bot)
    admin(bot)
    run(bot, message("/настройки антиспам вкл", from_id=INVITER))
    for _ in range(3):
        run(bot, message("купи слона", from_id=MEMBER))
    assert bot.loop.run_until_complete(bot.repo.active_mute(PEER, MEMBER)) is not None
    assert "спам" in bot.vk.last()


def test_anti_raid(bot):
    invite(bot)
    admin(bot)
    run(bot, message("/настройки антирейд вкл", from_id=INVITER))
    run(bot, message("/настройки лимит входов 2", from_id=INVITER))
    bot.vk.kicked.clear()
    for uid in (101, 102, 103):
        run(bot, message(from_id=uid, action={"type": "chat_invite_user_by_link"}))
    assert (PEER, 103) in bot.vk.kicked and (PEER, 101) not in bot.vk.kicked
    assert any("Антирейд" in t for _, t, _ in bot.vk.sent)


def test_panel_unreg_and_reaction(bot):
    invite(bot)
    admin(bot)
    run(bot, message("привет", from_id=MEMBER))
    # /панель скрыта и недоступна пользователю
    run(bot, message("/панель", from_id=MEMBER))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/панель", from_id=INVITER))
    assert bot.vk.last().startswith("🎛 Панель")
    kb = bot.vk.sent[-1][2]
    press(bot, INVITER, kb, "Включить анрег")
    assert "Анрег: ✅ включён" in bot.vk.edits[-1][2]
    # упоминание владельца пользователем с меньшим приоритетом удаляется
    bot.vk.deleted.clear()
    upd = message("эй [id10|Никита]", from_id=MEMBER)
    run(bot, upd)
    assert upd["object"]["message"]["conversation_message_id"] in bot.vk.deleted
    # /зов не упоминает того, у кого анрег
    run(bot, message("/роль 20 гтс", from_id=INVITER))
    run(bot, message("/зов", from_id=MEMBER))
    assert "[id10|" not in bot.vk.last() and "[id30|" in bot.vk.last()
    # удаление по реакции 🔥
    press(bot, INVITER, kb, "Включить удаление 🔥")
    bot.vk.deleted.clear()
    run(bot, {"type": "message_reaction_event", "event_id": "react1",
              "object": {"peer_id": PEER, "reacted_id": INVITER, "cmid": 77, "reaction_id": 2}})
    assert bot.vk.deleted == [77]
    run(bot, {"type": "message_reaction_event", "event_id": "react2",
              "object": {"peer_id": PEER, "reacted_id": MEMBER, "cmid": 78, "reaction_id": 2}})
    assert bot.vk.deleted == [77]
    # сообщение админа беседы ВК удалить нельзя — бот предупреждает
    bot.vk.undeletable.add(79)
    run(bot, {"type": "message_reaction_event", "event_id": "react3",
              "object": {"peer_id": PEER, "reacted_id": INVITER, "cmid": 79, "reaction_id": 2}})
    assert 79 not in bot.vk.deleted
    assert bot.vk.last() == ("⚠️ Не удалось удалить сообщение: это сообщение админа беседы, "
                             "такие ВКонтакте разрешает удалять только создателю беседы.")


def test_panel_hidden_from_help(bot):
    from app.commands.help import _level_commands

    invite(bot)
    by_level, _ = bot.loop.run_until_complete(_level_commands(bot, PEER))
    assert all(c.name != "panel" for cmds in by_level.values() for c in cmds)


def test_report_removed_and_list_formats(bot):
    invite(bot)
    admin(bot)
    run(bot, message("/жалоба", from_id=INVITER))
    assert "Неизвестная команда" in bot.vk.last()
    run(bot, message("/безника", from_id=INVITER))
    text = bot.vk.last()
    assert text.startswith("📉Участники без ника (3):") and "ID" not in text and "1. [id" in text
    run(bot, message("/ник 20 dfgdfg", from_id=INVITER))
    run(bot, message("/поиск dfg", from_id=INVITER))
    text = bot.vk.last()
    assert "1. [id20|User20] — ник: dfgdfg" in text and "ID" not in text


def test_project_colors(bot):
    invite(bot)
    run(bot, message("/проект Форум https://forum.ershovka.online", from_id=INVITER))
    run(bot, message("/проект Форум цвет зелёный", from_id=INVITER))
    assert "зелёный" in bot.vk.last()
    run(bot, message("/проект", from_id=INVITER))
    button = bot.vk.sent[-1][2]["buttons"][0][0]
    assert button["action"]["label"] == "Форум" and button["color"] == "positive"


def test_help_mentions_roles_not_levels(bot):
    invite(bot)
    run(bot, message("/хелп", from_id=INVITER))
    text = bot.vk.last()
    assert text.startswith("📖 Команды, доступные вам") and "уровень" not in text.lower()
    assert "Руководитель:" not in text and "\n/мут " in text

def test_commands_by_reply(bot):
    invite(bot)
    admin(bot)
    run(bot, message("привет", from_id=MEMBER))
    cases = [
        ("/роль СА", "получает роль «СА»"), ("/роль -СА", "Роль «СА» снята"), ("/роль 55", "получает роль «ГА»"),
        ("/мут 10мин флуд", "в муте на 10 мин"), ("/размут", "Мут с [id20|User20] снят"),
        ("/варн мат", "получает предупреждение"), ("/разварн", "снято"),
        ("/бан 1д реклама", "забанен(а) на 1 д"), ("/разбан", "разбанен(а)"),
        ("/ник Тестер", "установлен: Тестер"), ("/разник", "снят"), ("/права", "Роли [id20|User20]"),
    ]
    for text, expected in cases:
        run(bot, message(text, from_id=INVITER, reply_from=MEMBER))
        assert expected in bot.vk.last(), (text, bot.vk.last())


def test_target_by_screen_name(bot):
    from app.core.parsing import screen_name_of

    assert screen_name_of("@camelot_om") == "camelot_om"
    assert screen_name_of("https://vk.com/camelot_om") == "camelot_om"
    assert screen_name_of("@all") is None and screen_name_of("@id5") is None and screen_name_of("сайт") is None
    invite(bot)
    admin(bot)
    run(bot, message("/роль @user20 СА", from_id=INVITER))
    assert "[id20|User20] получает роль «СА»" in bot.vk.last()
    run(bot, message("/мут vk.com/user30 10мин", from_id=INVITER))
    assert "[id30|User30] в муте на 10 мин" in bot.vk.last()
    run(bot, message("/роль @нетакого СА", from_id=INVITER))
    assert "получает" not in bot.vk.last()


def test_project_help_hides_management_from_users(bot):
    invite(bot)
    admin(bot)
    run(bot, message("привет", from_id=MEMBER))
    run(bot, message("/хелп проект", from_id=MEMBER))
    assert "Управление" not in bot.vk.last() and "удалить" not in bot.vk.last()
    run(bot, message("/проект Форум https://x.ru", from_id=MEMBER))
    assert "Недостаточно прав" in bot.vk.last()
    run(bot, message("/хелп проект", from_id=INVITER))
    assert "Управление:" in bot.vk.last() and "— удалить" in bot.vk.last()
