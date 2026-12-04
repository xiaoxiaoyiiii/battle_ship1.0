"""Shared deck / hand / discard-pile rules (ticket #10).

The deck is **one shared pile for both seats** (legacy `GameRoom.magic_deck`);
each player only owns their hand. Drawing is deterministic under a seeded RNG
so tests and headless simulations are reproducible.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Iterable

from .cards import DECK_CARDS, HIDDEN_CARD_NAMES, MagicCard, card_by_name
from ..room import PlayerShip, Position, Room
from .. import bans


@dataclass(frozen=True)
class DrawResult:
    """Outcome of one draw; `card is None` means nothing entered the hand."""

    card: MagicCard | None
    duplicate: MagicCard | None = None
    empty: bool = False
    no_draw: bool = False

    @property
    def added(self) -> bool:
        return self.card is not None


def init_shared_deck(
    room: Room,
    cards: Iterable[MagicCard] | None = None,
    *,
    rng: Any | None = None,
) -> None:
    """Create and shuffle the shared deck exactly once per room.

    Hidden cards never enter the deck, so nobody can draw them (they remain in
    the card table / effect registry / front-end codex).
    """

    if room.magic_deck or (room.ban_enabled and room.magic_deck_initialized):
        return
    source = list(cards if cards is not None else DECK_CARDS)
    if cards is None and getattr(room, "tide_series", False):
        from ..tide_series.effects import filter_deck_cards
        source = filter_deck_cards(room, source)
    deck = [card for card in bans.filter_cards(room, source) if card.name not in HIDDEN_CARD_NAMES]
    (rng or random).shuffle(deck)
    room.magic_deck = deck
    room.magic_deck_initialized = True


def draw_card(room: Room, player_id: str, *, rng: Any | None = None) -> DrawResult:
    """Draw the top card, applying the frozen duplicate rule.

    A duplicate (same name AND speed, except 「失灵！」) is discarded instead of
    entering the hand; the caller still gets `None` like the legacy method.
    """

    player = room.players.get(player_id)
    if player is None:
        return DrawResult(card=None, empty=True)
    if getattr(player.effect_flags, "no_draw", False):
        return DrawResult(card=None, no_draw=True)
    bans.prune_piles(room)
    if not room.magic_deck:
        return DrawResult(card=None, empty=True)

    card = room.magic_deck.pop(0)
    if card.name != "失灵！" and any(
        existing.name == card.name and existing.speed == card.speed
        for existing in player.magic_hand
    ):
        room.magic_discard.append(card)
        return DrawResult(card=None, duplicate=card)

    player.magic_hand.append(card)
    return DrawResult(card=card)


def draw_to_hand(room: Room, player_id: str, card: MagicCard) -> None:
    """Test/debug helper: append a canonical card to a hand."""

    room.players[player_id].magic_hand.append(card)


def unique_discard_pile(cards: Iterable[MagicCard]) -> list[MagicCard]:
    """The client-facing discard-pile view: one row per name, except 失灵！."""

    seen: set[str] = set()
    result: list[MagicCard] = []
    for card in cards:
        if card.name == "失灵！":
            result.append(card)
            continue
        if card.name in seen:
            continue
        seen.add(card.name)
        result.append(card)
    return result


def revive_sunken_ships(
    room: Room,
    owner_id: str,
    count: int = 2,
    *,
    reveal_to: str | None = None,
    selected_ships: Iterable[PlayerShip] | None = None,
) -> int:
    """Revive up to `count` sunk ships in place (疗愈, ticket #10 batch A).

    Legacy invariants:
    * dead ships normally stay in `player.ships`; a ship recorded in
      `sunken_ships` is dead even when its hits were already cleared;
    * clear `hits` and remove the registered attack on those cells from the
      **opponent's** history (otherwise that ship can never be hit again);
    * never revive a duplicate/ghost entry;
    * thaw the ship (a sunk frozen ship keeps its marker in the old stack).
    """

    player = room.players.get(owner_id)
    if player is None or count <= 0:
        return 0
    from ..tide_series.effects import ship_return_blocked
    if ship_return_blocked(room):
        return 0
    revived = 0
    capacity = int(player.max_ships or 6)
    candidates = (
        list(selected_ships)
        if selected_ships is not None
        else list(reversed(player.sunken_ships))
    )
    for ship in candidates:
        if revived >= int(count):
            break
        if not any(sunken is ship for sunken in player.sunken_ships):
            continue
        # 沉船按对象身份登记，避免同格同属性的旧沉船误伤重布后的新舰。
        sunken_ids = {id(sunken) for sunken in player.sunken_ships}
        living = [
            existing for existing in player.ships
            if id(existing) not in sunken_ids
            and len(existing.hits or []) < len(existing.positions or [])
        ]
        if max(int(player.remaining_ships or 0), len(living)) >= capacity:
            break
        cells = {(position.x, position.y) for position in ship.positions}
        if (
            not cells
            or len(cells) != len(ship.positions)
            or any(not (0 <= x < 6 and 0 <= y < 6) for x, y in cells)
        ):
            continue
        occupied = {
            (position.x, position.y)
            for existing in living for position in existing.positions
        }
        if cells & occupied:
            # 原位已被活舰占用时保留沉船记录，继续寻找其他可复活战舰。
            continue
        player.sunken_ships = [sunken for sunken in player.sunken_ships if sunken is not ship]
        if not any(existing is ship for existing in player.ships):
            player.ships.append(ship)
        ship.hits = []
        for position in ship.positions:
            position.hit = False
        ship.frozen = None
        ship.shield = False
        ship.invincible = False
        _clear_attacks_on_cells(room, owner_id, ship.positions)
        if reveal_to:
            _reveal(room, reveal_to, ship.positions, kind="heal")
        player.remaining_ships += 1
        from ..mystery_tech.effects import protect_new_ship
        protect_new_ship(room, owner_id, ship)
        revived += 1
    return revived


def _clear_attacks_on_cells(room: Room, owner_id: str, positions: Iterable[Position]) -> None:
    """Remove the opponent's shots at those cells (same coordinate space)."""

    cells = {(pos.x, pos.y) for pos in positions}
    if not cells:
        return
    opponent_id = next((pid for pid in room.players if pid != owner_id), None)
    if not opponent_id:
        return
    opponent = room.players[opponent_id]
    opponent.attacks = [
        attack for attack in (opponent.attacks or [])
        if (attack.x, attack.y) not in cells
    ]


def _reveal(room: Room, player_id: str, positions: Iterable[Position], *, kind: str | None = None) -> None:
    """Add cells to a player's revealed set; the service emits the frame."""

    player = room.players.get(player_id)
    if player is None:
        return
    for position in positions:
        if not any(p.x == position.x and p.y == position.y for p in player.revealed_positions):
            player.revealed_positions.append(Position(x=position.x, y=position.y))


__all__ = [
    "DrawResult",
    "draw_card",
    "draw_to_hand",
    "init_shared_deck",
    "revive_sunken_ships",
    "unique_discard_pile",
]
