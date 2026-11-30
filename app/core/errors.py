class UserError(Exception):
    """Ошибка, текст которой можно показать пользователю в чате."""


class BotNotAdmin(UserError):
    def __init__(self) -> None:
        super().__init__("Выдайте мне права администратора в беседе, иначе я не смогу выполнить это действие.")
