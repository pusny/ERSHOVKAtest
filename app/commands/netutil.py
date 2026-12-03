"""Общие помощники для команд, которые можно применить ко всей сетке: «… сетка <название>»."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.context import Ctx
from ..core.errors import UserError

if TYPE_CHECKING:
    from ..bot import Bot

NETWORK_WORDS = {"сетка", "сетке", "сетку", "сеть", "network", "global"}


def split_network(args: list[str]) -> tuple[list[str], str | None]:
    """Ищет «сетка <название>» в аргументах. Возвращает (аргументы без этих двух слов, название)."""
    for i, word in enumerate(args[:-1]):
        if word.lower() in NETWORK_WORDS:
            return args[:i] + args[i + 2 :], args[i + 1]
    return args, None


async def network_targets(ctx: Ctx, name: str) -> tuple[dict, list[int]]:
    """Сетка по названию и её активные беседы. Действовать по сетке можно из её беседы
    или владельцу сетки (и владельцу бота)."""
    bot = ctx.bot
    network = await bot.repo.get_network_by_name(name)
    if network is None:
        raise UserError(f"Сетка «{name}» не найдена.")
    current = await bot.repo.network_of(ctx.peer_id)
    in_network = current is not None and current["id"] == network["id"]
    owner = network["owner_user_id"] == ctx.user_id or bool(ctx.access and ctx.access.is_bot_owner)
    if not in_network and not owner:
        raise UserError(f"Действовать по сетке «{network['name']}» можно из её беседы или её владельцу.")
    peers = [c["id"] for c in await bot.repo.network_conversations(network["id"]) if c["status"] == "active"]
    return network, peers


async def access_in(bot: "Bot", peer_id: int, user_id: int):
    """Права пользователя в другой беседе сетки."""
    await bot.access.ensure_system_roles(peer_id)
    return await bot.access.compute(peer_id, user_id)


def network_report(action: str, network_name: str, done: int, total: int, skipped: list[str]) -> str:
    text = f"{action} по сетке «{network_name}»: выполнено в {done} из {total} бесед."
    if skipped:
        text += "\nПропущено: " + "; ".join(skipped[:15])
    return text
