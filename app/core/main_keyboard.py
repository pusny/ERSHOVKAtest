"""Постоянные кнопки команд внизу чата беседы.

Нажатие на кнопку отправляет в чат её текст, и бот выполняет команду как обычно.
Чтобы поменять кнопки, отредактируйте MAIN_BUTTONS и увеличьте MAIN_KEYBOARD_VERSION —
бот сам заново пришлёт клавиатуру во все беседы.
"""
from __future__ import annotations

from ..vk.keyboards import reply_keyboard, text_button

MAIN_KEYBOARD_VERSION = "3"

# Ряды кнопок: (текст, цвет). Цвета ВК: primary — основной (синий в светлой теме, белый в тёмной),
# secondary — обычный серый, positive — зелёный, negative — красный.
MAIN_BUTTONS: list[list[tuple[str, str]]] = [
    [("/админы", "primary"), ("/статс", "primary"), ("/хелп", "primary")],
]


def main_keyboard() -> dict:
    return reply_keyboard([[text_button(label, color) for label, color in row] for row in MAIN_BUTTONS])
