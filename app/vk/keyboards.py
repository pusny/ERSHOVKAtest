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
