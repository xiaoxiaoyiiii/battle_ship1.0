"""潮汐连战限制效果钩子（纯函数）。"""

from __future__ import annotations

from typing import Any, Iterable

from ..magic.cards import DECK_CARDS, MagicCard
from ..room import PlayerShip, Position, Room, alive_ships
from .state import ensure_series_state

SERIES_BONUS_TIDE = 8

# 把已击沉舰移回战场的卡（停航回港清单真源；详见桥目录 RETURN_TO_FIELD_CARDS.md）。
RETURN_TO_FIELD_CARD_NAMES: frozenset[str] = frozenset({
    "疗愈",
    "死者苏生",
    "命运骰子",
})


def active_restrictions(room: Room | None) -> list[str]:
    if room is None or not getattr(room, "tide_series", False):
        return []
    state = ensure_series_state(room)
    values = state.get("restrictions_in_effect") or []
    return [str(item) for item in values]


def has_restriction(room: Room | None, restriction_id: str) -> bool:
    return restriction_id in active_restrictions(room)


def apply_reduced_draw(room: Room | None, base: int) -> int:
    amount = max(0, int(base))
    if has_restriction(room, "reduced_draw"):
        amount = max(0, amount - 1)
    return amount


def commander_locked(room: Room | None) -> bool:
    return has_restriction(room, "commander_lock")


def filter_deck_cards(room: Room | None, cards: Iterable[MagicCard] | None = None) -> list[MagicCard]:
    source = list(cards if cards is not None else DECK_CARDS)
    if has_restriction(room, "no_malfunction"):
        source = [card for card in source if card.name != "失灵！"]
    return source


def shallow_chain_blocks(room: Room | None, current_chain_size: int) -> bool:
    """True 表示当前不能再追加一环（已满 2 环时阻止第 3 环）。"""
    if not has_restriction(room, "shallow_chain"):
        return False
    return int(current_chain_size) >= 2


def ship_return_blocked(room: Room | None) -> bool:
    return has_restriction(room, "no_ship_return")


def opening_reveal_ships(room: Room, *, rng: Any) -> dict[str, PlayerShip | None]:
    """布船完成后猜拳前：各方各随机公开一艘仍对对方隐藏的己舰。"""
    result: dict[str, PlayerShip | None] = {}
    if not has_restriction(room, "opening_reveal"):
        return {pid: None for pid in room.players}
    for pid, player in room.players.items():
        opponent_id = room.opponent_of(pid)
        opponent = room.players.get(opponent_id) if opponent_id else None
        revealed = {
            (pos.x, pos.y)
            for pos in (getattr(opponent, "revealed_positions", None) or [])
        } if opponent is not None else set()
        hidden: list[PlayerShip] = []
        for ship in alive_ships(player):
            cells = {(pos.x, pos.y) for pos in ship.positions}
            if cells and not (cells <= revealed):
                hidden.append(ship)
        if not hidden:
            result[pid] = None
            continue
        ship = rng.choice(hidden)
        result[pid] = ship
        if opponent is not None:
            for pos in ship.positions:
                if not any(p.x == pos.x and p.y == pos.y for p in opponent.revealed_positions):
                    opponent.revealed_positions.append(Position(x=pos.x, y=pos.y))
    return result


__all__ = [
    "RETURN_TO_FIELD_CARD_NAMES",
    "SERIES_BONUS_TIDE",
    "active_restrictions",
    "apply_reduced_draw",
    "commander_locked",
    "filter_deck_cards",
    "has_restriction",
    "opening_reveal_ships",
    "ship_return_blocked",
    "shallow_chain_blocks",
]
