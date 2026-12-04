"""潮汐连战系列状态机（纯数据）。"""

from __future__ import annotations

import secrets
from typing import Any

from .catalog import RESTRICTION_IDS, is_known_restriction

PHASE_PLAYING = "playing"
PHASE_PICK_RESTRICTION = "pick_restriction"
PHASE_REVEAL_RESTRICTION = "reveal_restriction"
PHASE_PICK_COMMANDER = "pick_commander"
PHASE_SERIES_OVER = "series_over"

PICK_TIMEOUT_SECONDS = 30
WINS_TO_TAKE_SERIES = 2


def empty_series_state(*, seat_ids: list[str] | tuple[str, ...]) -> dict[str, Any]:
    seats = [str(pid) for pid in seat_ids]
    return {
        "series_id": secrets.token_hex(8),
        "game_index": 1,
        "score": {pid: 0 for pid in seats},
        "phase": PHASE_PLAYING,
        "deadline_ts": None,
        "picks": {
            pid: {
                "restriction_id": None,
                "restriction_confirmed": False,
                "commander_id": None,
                "commander_confirmed": False,
            }
            for pid in seats
        },
        "revealed_restrictions": {},
        "restrictions_in_effect": [],
        "series_winner_id": None,
        "series_reward": None,
        "rewards_blocked": False,
        "seat_ids": seats,
    }


def ensure_series_state(room: Any) -> dict[str, Any]:
    state = getattr(room, "tide_series_state", None)
    if not isinstance(state, dict) or not state.get("series_id"):
        seats = list(getattr(room, "players", {}) or {})
        state = empty_series_state(seat_ids=seats)
        room.tide_series_state = state
    return state


def series_winner_id(state: dict[str, Any]) -> str | None:
    score = state.get("score") or {}
    for pid, value in score.items():
        if int(value or 0) >= WINS_TO_TAKE_SERIES:
            return str(pid)
    return None


def normalize_restriction_id(value: Any) -> str | None:
    if not is_known_restriction(value):
        return None
    return str(value)


def random_restriction_id(rng: Any) -> str:
    return str(rng.choice(list(RESTRICTION_IDS)))


__all__ = [
    "PHASE_PICK_COMMANDER",
    "PHASE_PICK_RESTRICTION",
    "PHASE_PLAYING",
    "PHASE_REVEAL_RESTRICTION",
    "PHASE_SERIES_OVER",
    "PICK_TIMEOUT_SECONDS",
    "WINS_TO_TAKE_SERIES",
    "empty_series_state",
    "ensure_series_state",
    "normalize_restriction_id",
    "random_restriction_id",
    "series_winner_id",
]
