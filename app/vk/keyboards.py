"""Inline-клавиатуры VK."""
from __future__ import annotations

import json
from typing import Any

EMPTY_INLINE: dict = {"inline": True, "buttons": []}


def callback(label: str, payload: dict[str, Any], color: str = "secondary") -> dict:
    return {
        "action": {
            "type": "callback",
            "label": label[:40],
            "payload": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        },
        "color": color,
    }


def link(label: str, url: str) -> dict:
    return {"action": {"type": "open_link", "label": label[:40], "link": url}}


def inline(rows: list[list[dict]]) -> dict:
    return {"inline": True, "buttons": [row for row in rows if row]}


def text_button(label: str, color: str = "secondary") -> dict:
    """Обычная кнопка: по нажатию отправляет в чат свой текст (например, «/хелп»)."""
    return {"action": {"type": "text", "label": label[:40], "payload": "{}"}, "color": color}


def reply_keyboard(rows: list[list[dict]]) -> dict:
    """Постоянная клавиатура внизу чата (не inline)."""
    return {"one_time": False, "inline": False, "buttons": [row for row in rows if row]}
