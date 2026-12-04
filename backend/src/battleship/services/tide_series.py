"""潮汐连战局间流程：选限制、换将、开下一局、系列奖励。"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from ..domain import effects as board_effects
from ..domain.commanders import COMMANDER_IDS, DEFAULT_COMMANDER_ID, commander_room_state
from ..domain.magic import temps as magic_temps
from ..domain.tide_ash import DAILY_MATCH_CAP, capped_grant
from ..domain.tide_series import (
    PHASE_PICK_COMMANDER,
    PHASE_PICK_RESTRICTION,
    PHASE_PLAYING,
    PHASE_REVEAL_RESTRICTION,
    PHASE_SERIES_OVER,
    PICK_TIMEOUT_SECONDS,
    SERIES_BONUS_TIDE,
    available_restrictions,
    empty_series_state,
    ensure_series_state,
    series_winner_id,
)
from ..domain.tide_series.catalog import is_known_restriction
from ..domain.tide_series.state import normalize_restriction_id, random_restriction_id
from ..domain.room import Room, RoomPhase, RoomState, rank_payload
from ..infra.logging import get_logger
from .rooms import Connection, EventPublisher, NullPublisher, RoomService

logger = get_logger("tide_series")

INVALID_SEAT = {"status": "error", "message": "无效的房间或玩家"}
WRONG_PHASE = {"status": "error", "message": "当前不在潮汐连战局间阶段"}


class TideSeriesFlow:
    def __init__(
        self,
        rooms: RoomService,
        *,
        database: Any | None = None,
        commanders: Any | None = None,
        rng: Any | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.rooms = rooms
        self.database = database
        self.commanders = commanders
        self.rng = rng
        self.clock = clock or (lambda: time.time())
        self._publisher: EventPublisher = NullPublisher()
        self._tasks: dict[str, asyncio.Task] = {}
        self._cleanup_tokens: dict[str, int] = {}
        self._transition_locks: dict[str, asyncio.Lock] = {}

    def bind(self, publisher: EventPublisher) -> None:
        self._publisher = publisher

    def _rng(self):
        return self.rng or __import__("random")

    # ------------------------------------------------------------------ payload

    def public_payload(self, room: Room, viewer_id: str | None = None) -> dict[str, Any]:
        state = ensure_series_state(room)
        score = {str(k): int(v or 0) for k, v in (state.get("score") or {}).items()}
        phase = str(state.get("phase") or PHASE_PLAYING)
        deadline = state.get("deadline_ts")
        remaining = None
        if deadline is not None:
            remaining = max(0, int(float(deadline) - self.clock()))
        picks = state.get("picks") or {}
        my = picks.get(str(viewer_id) or "", {}) if viewer_id else {}
        revealed = state.get("revealed_restrictions") or {}
        commanders: dict[str, Any] = {}
        for pid, player in room.players.items():
            hide = phase in {PHASE_PICK_COMMANDER} and pid != viewer_id and not (
                (picks.get(pid) or {}).get("commander_confirmed")
                and all((picks.get(other) or {}).get("commander_confirmed") for other in room.players)
            )
            # 换将阶段未同时公开前，只给自己看待选指挥官；限制亮出前不暴露限制选择。
            if phase == PHASE_PICK_COMMANDER and pid != viewer_id:
                pending = (picks.get(pid) or {}).get("commander_confirmed")
                commanders[pid] = {
                    "commander_id": player.commander_id if pending and self._both_commander_confirmed(state, room) else None,
                    "confirmed": bool((picks.get(pid) or {}).get("commander_confirmed")),
                }
            else:
                commanders[pid] = {
                    "commander_id": player.commander_id,
                    "confirmed": bool((picks.get(pid) or {}).get("commander_confirmed")),
                }
        payload = {
            "series_id": state.get("series_id"),
            "game_index": int(state.get("game_index") or 1),
            "score": score,
            "phase": phase,
            "deadline_ts": deadline,
            "seconds_remaining": remaining,
            "available_restrictions": available_restrictions(),
            "my_restriction_selected": my.get("restriction_id") if viewer_id else None,
            "my_restriction_confirmed": bool(my.get("restriction_confirmed")) if viewer_id else False,
            "my_commander_selected": my.get("commander_id") if viewer_id else None,
            "my_commander_confirmed": bool(my.get("commander_confirmed")) if viewer_id else False,
            "restrictions_in_effect": list(state.get("restrictions_in_effect") or []),
            "revealed_restrictions": dict(revealed) if phase not in {PHASE_PICK_RESTRICTION} else {},
            "commanders": commanders,
            "series_winner_id": state.get("series_winner_id"),
            "series_reward": state.get("series_reward"),
            "rewards_blocked": bool(state.get("rewards_blocked")),
        }
        return payload

    def _both_commander_confirmed(self, state: dict[str, Any], room: Room) -> bool:
        picks = state.get("picks") or {}
        return all(bool((picks.get(pid) or {}).get("commander_confirmed")) for pid in room.players)

    async def publish(self, room: Room) -> None:
        for pid, player in room.players.items():
            if not player.socket_id:
                continue
            await self._publisher.emit(
                "tide_series_update",
                self.public_payload(room, pid),
                to=player.socket_id,
            )

    # ------------------------------------------------------------------ match bootstrap

    def bootstrap_room(self, room: Room) -> None:
        room.tide_series = True
        room.tide_series_state = empty_series_state(seat_ids=list(room.players))
        ensure_series_state(room)["phase"] = PHASE_PLAYING
        ensure_series_state(room)["restrictions_in_effect"] = []

    # ------------------------------------------------------------------ after game

    async def after_game_over(
        self,
        room: Room,
        winner_id: str,
        loser_id: str,
        *,
        blocked: bool = False,
    ) -> None:
        if not getattr(room, "tide_series", False):
            return
        state = ensure_series_state(room)
        if state.get("phase") == PHASE_SERIES_OVER:
            return
        score = state.setdefault("score", {})
        score[str(winner_id)] = int(score.get(str(winner_id), 0) or 0) + 1
        if blocked:
            state["rewards_blocked"] = True
        winner = series_winner_id(state)
        if winner is not None:
            state["series_winner_id"] = winner
            state["phase"] = PHASE_SERIES_OVER
            state["deadline_ts"] = None
            state["restrictions_in_effect"] = []
            await self._grant_series_reward(room, winner)
            await self.publish(room)
            self._schedule_cleanup(room)
            return
        # 系列继续：回到局间，不拆房、不进自定义再战。
        self._cancel_cleanup(room.id)
        for player in room.players.values():
            if player.user_id:
                self.rooms.presence.set_in_game(player.user_id, True)
        room.state = RoomState.TIDE_SERIES_INTERMISSION
        state["phase"] = PHASE_PICK_RESTRICTION
        state["deadline_ts"] = self.clock() + PICK_TIMEOUT_SECONDS
        state["revealed_restrictions"] = {}
        state["restrictions_in_effect"] = []
        for pid in room.players:
            pick = state.setdefault("picks", {}).setdefault(pid, {})
            pick.update({
                "restriction_id": None,
                "restriction_confirmed": False,
                "commander_id": None,
                "commander_confirmed": False,
            })
        await self.publish(room)
        self._arm_deadline(room)

    async def forfeit_intermission(self, room: Room, leaver_id: str) -> None:
        """局间掉线/退出：判负即将进行的下一局，再决定系列是否结束。"""
        if not getattr(room, "tide_series", False):
            return
        state = ensure_series_state(room)
        if state.get("phase") in {PHASE_SERIES_OVER, PHASE_PLAYING}:
            return
        winner_id = room.opponent_of(leaver_id)
        if not winner_id:
            return
        # 局间未开战：只记系列分，不走单局休闲结算。
        room.state = RoomState.GAME_OVER
        room.winner = winner_id
        room.game_over_reason = "opponent_disconnected"
        room.settled = True
        await self.after_game_over(room, winner_id, leaver_id, blocked=False)

    # ------------------------------------------------------------------ inbound

    async def select_restriction(self, connection: Connection, data: dict[str, Any] | None = None) -> dict:
        room, pid = self._seat(connection, data)
        if room is None:
            return dict(INVALID_SEAT)
        state = ensure_series_state(room)
        if state.get("phase") != PHASE_PICK_RESTRICTION:
            return dict(WRONG_PHASE)
        rid = normalize_restriction_id((data or {}).get("restriction_id"))
        if rid is None:
            return {"status": "error", "message": "未知的限制"}
        pick = state.setdefault("picks", {}).setdefault(pid, {})
        if pick.get("restriction_confirmed"):
            return {"status": "error", "message": "已确认限制，不能再改"}
        pick["restriction_id"] = rid
        await self.publish(room)
        return {"status": "success"}

    async def confirm_restriction(self, connection: Connection, data: dict[str, Any] | None = None) -> dict:
        room, pid = self._seat(connection, data)
        if room is None:
            return dict(INVALID_SEAT)
        state = ensure_series_state(room)
        if state.get("phase") != PHASE_PICK_RESTRICTION:
            return dict(WRONG_PHASE)
        pick = state.setdefault("picks", {}).setdefault(pid, {})
        if not pick.get("restriction_id"):
            rid = normalize_restriction_id((data or {}).get("restriction_id"))
            if rid is None:
                return {"status": "error", "message": "请先选择限制"}
            pick["restriction_id"] = rid
        pick["restriction_confirmed"] = True
        await self.publish(room)
        if self._all_restriction_confirmed(state, room):
            await self._reveal_restrictions(room)
        return {"status": "success"}

    async def select_commander(self, connection: Connection, data: dict[str, Any] | None = None) -> dict:
        room, pid = self._seat(connection, data)
        if room is None:
            return dict(INVALID_SEAT)
        state = ensure_series_state(room)
        if state.get("phase") != PHASE_PICK_COMMANDER:
            return dict(WRONG_PHASE)
        pick = state.setdefault("picks", {}).setdefault(pid, {})
        if pick.get("commander_confirmed"):
            return {"status": "error", "message": "已确认指挥官，不能再改"}
        raw = (data or {}).get("commander_id")
        if raw in (None, "", "null"):
            pick["commander_id"] = None  # 沿用上一局
        else:
            cid = str(raw)
            if cid not in COMMANDER_IDS:
                return {"status": "error", "message": "未知的指挥官"}
            pick["commander_id"] = cid
        await self.publish(room)
        return {"status": "success"}

    async def confirm_commander(self, connection: Connection, data: dict[str, Any] | None = None) -> dict:
        room, pid = self._seat(connection, data)
        if room is None:
            return dict(INVALID_SEAT)
        state = ensure_series_state(room)
        if state.get("phase") != PHASE_PICK_COMMANDER:
            return dict(WRONG_PHASE)
        pick = state.setdefault("picks", {}).setdefault(pid, {})
        raw = (data or {}).get("commander_id")
        if raw not in (None, "", "null") and not pick.get("commander_confirmed"):
            cid = str(raw)
            if cid not in COMMANDER_IDS:
                return {"status": "error", "message": "未知的指挥官"}
            pick["commander_id"] = cid
        pick["commander_confirmed"] = True
        await self.publish(room)
        if self._both_commander_confirmed(state, room):
            await self._start_next_game(room)
        return {"status": "success"}

    # ------------------------------------------------------------------ timers

    def _cancel_deadline(self, room_id: str) -> None:
        existing = self._tasks.pop(room_id, None)
        if existing is not None:
            existing.cancel()

    def _arm_deadline(self, room: Room) -> None:
        self._cancel_deadline(room.id)
        state = ensure_series_state(room)
        deadline = state.get("deadline_ts")
        if deadline is None:
            return

        async def _wait() -> None:
            delay = max(0.0, float(deadline) - self.clock())
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                return
            live = self.rooms.get_room(room.id)
            if live is None or live is not room:
                return
            await self._on_deadline(room)

        self._tasks[room.id] = asyncio.get_running_loop().create_task(_wait())

    async def _on_deadline(self, room: Room) -> None:
        state = ensure_series_state(room)
        phase = state.get("phase")
        if phase == PHASE_PICK_RESTRICTION:
            for pid in room.players:
                pick = state.setdefault("picks", {}).setdefault(pid, {})
                if not pick.get("restriction_id"):
                    pick["restriction_id"] = random_restriction_id(self._rng())
                pick["restriction_confirmed"] = True
            await self._reveal_restrictions(room)
        elif phase == PHASE_PICK_COMMANDER:
            for pid in room.players:
                pick = state.setdefault("picks", {}).setdefault(pid, {})
                pick["commander_confirmed"] = True
            started = await self._start_next_game(room)
            if not started:
                return

    def _all_restriction_confirmed(self, state: dict[str, Any], room: Room) -> bool:
        picks = state.get("picks") or {}
        return all(bool((picks.get(pid) or {}).get("restriction_confirmed")) for pid in room.players)

    async def _reveal_restrictions(self, room: Room) -> None:
        state = ensure_series_state(room)
        picks = state.get("picks") or {}
        revealed: dict[str, str] = {}
        for pid in room.players:
            rid = (picks.get(pid) or {}).get("restriction_id")
            if not rid:
                rid = random_restriction_id(self._rng())
                picks.setdefault(pid, {})["restriction_id"] = rid
            revealed[pid] = str(rid)
        # 同条只生效一次、不叠加；本局只用本轮新选。
        ordered: list[str] = []
        for rid in revealed.values():
            if rid not in ordered:
                ordered.append(rid)
        state["revealed_restrictions"] = revealed
        state["restrictions_in_effect"] = ordered
        state["phase"] = PHASE_REVEAL_RESTRICTION
        state["deadline_ts"] = None
        await self.publish(room)
        # 短暂亮出后进入换将。
        state["phase"] = PHASE_PICK_COMMANDER
        state["deadline_ts"] = self.clock() + PICK_TIMEOUT_SECONDS
        for pid in room.players:
            pick = state.setdefault("picks", {}).setdefault(pid, {})
            pick["commander_id"] = None
            pick["commander_confirmed"] = False
        await self.publish(room)
        self._arm_deadline(room)

    async def _start_next_game(self, room: Room) -> bool:
        """从 pick_commander 进入下一局。幂等：并发/超时重复调用只生效一次。"""
        lock = self._transition_locks.setdefault(room.id, asyncio.Lock())
        async with lock:
            state = ensure_series_state(room)
            # 只允许从换将阶段进入；已 playing / series_over / 选限制 时直接忽略。
            if state.get("phase") != PHASE_PICK_COMMANDER:
                return False
            # 先掐断局间超时，避免确认成功后定时器再 +1。
            self._cancel_deadline(room.id)
            state["deadline_ts"] = None
            # 在任何 await 之前占用阶段，让并发二次调用在抢到锁后失败。
            state["phase"] = PHASE_PLAYING
            picks = state.get("picks") or {}
            # 应用指挥官：未选用则沿用上一局。
            for pid, player in room.players.items():
                chosen = (picks.get(pid) or {}).get("commander_id")
                if chosen:
                    if self.commanders is not None:
                        self.rooms._apply_commander(
                            room, pid, requested_commander_id=chosen, is_ai=False
                        )
                    else:
                        player.commander_id = chosen
            await self._reset_board_for_next_game(room)
            state["game_index"] = int(state.get("game_index") or 1) + 1
            # restrictions_in_effect 已在亮出时写入，本局生效。
            room.state = RoomState.PLACING_SHIPS
            room.settled = False
            room.settlement_result = None
            room.match_id = None
            room.winner = ""
            room.game_over_reason = None
            room.match_started_at = None
            room.ban_initial_placement_complete = False
            await self.publish(room)
            for pid, player in room.players.items():
                if not player.socket_id:
                    continue
                await self._publisher.emit(
                    "game_state",
                    {
                        "state": RoomState.PLACING_SHIPS.value,
                        "room_id": room.id,
                        "player_id": pid,
                        "commander_state": commander_room_state(room, pid),
                        "tide_series": self.public_payload(room, pid),
                        "restrictions_in_effect": list(
                            state.get("restrictions_in_effect") or []
                        ),
                        **rank_payload(room),
                    },
                    to=player.socket_id,
                )
            await self.rooms.push_room_sync(room)
            return True

    async def _reset_board_for_next_game(self, room: Room) -> None:
        room.attack_order = []
        room.current_attacker = ""
        room.attacks_remaining = 0
        room.current_phase = RoomPhase.PREPARATION
        room.round = 1
        room.field_magic = None
        room.field_magic_owner = None
        room.game_effects = {}
        room.last_attack = None
        magic_temps.clear(room)
        room.chain = []
        room.chain_waiting = False
        room.chain_window = None
        room.chain_passes = 0
        room.chain_display_token = None
        room.chain_display_deadline = None
        room.pending_dice_discard = {}
        room.pending_dice_discard_label = {}
        room.pending_ship_picks = []
        room.priority_pending = None
        room.priority_continue = None
        room.priority_token += 1
        room.huiguang_awaiting_placement = False
        room.lingqi_resurgence_applied = False
        room.lingqi_saved_state = None
        room.polar_reversal_applied = False
        room.decline_priority = {}
        room.turn_started_at = None
        room.turn_timer_attacker = None
        room.firepower_control_round = {}
        room.dauntless_round = {}
        room.delayed_locks = []
        room.commander_chain_uses = {}
        room.rps_choices = {}
        room.rps_processed = False
        room.magic_deck = []
        room.magic_deck_initialized = False
        room.magic_discard = []
        room.game_logs = []
        room.disconnected = {}
        for player in room.players.values():
            player.ships = []
            player.remaining_ships = 0
            player.attacks = []
            player.sunken_ships = []
            player.permanently_destroyed_ships = []
            player.revealed_positions = []
            player.magic_hand = []
            player.needs_reset = False
            player.commander_skill_used_count = 0
            player.commander_shots_used_this_round = 0
        # 重新初始化每位玩家魔法与效果投影。
        board_effects.reset_all(room)
        board_effects.project_effect_flags(room)
        for seat_id in room.players:
            room.init_player_magic(seat_id)

    # ------------------------------------------------------------------ reward

    async def _grant_series_reward(self, room: Room, winner_id: str) -> None:
        state = ensure_series_state(room)
        winner = room.players.get(winner_id)
        reward = {
            "winner_id": winner_id,
            "requested": SERIES_BONUS_TIDE,
            "granted": 0,
            "capped": False,
            "skipped_reason": None,
        }
        if state.get("rewards_blocked"):
            reward["skipped_reason"] = "anticheat_blocked"
            state["series_reward"] = reward
            return
        if winner is None or not winner.user_id or not winner.registered:
            reward["skipped_reason"] = "guest_or_missing"
            state["series_reward"] = reward
            return
        if self.database is None:
            reward["skipped_reason"] = "no_database"
            state["series_reward"] = reward
            return
        try:
            now = int(self.clock())
            series_id = str(state.get("series_id") or room.id)
            with self.database.unit_of_work() as uow:
                day_end = ((now // 86400) + 1) * 86400
                day_start = day_end - 86400
                # 日帽与对局徽记共用：已发 match_tide + tide_series_bonus。
                granted_match = uow.tide_ash.granted_between(
                    winner.user_id, "match_tide", day_start, day_end
                )
                granted_series = uow.tide_ash.granted_between(
                    winner.user_id, "tide_series_bonus", day_start, day_end
                )
                already = int(granted_match) + int(granted_series)
                amount = capped_grant(SERIES_BONUS_TIDE, already, DAILY_MATCH_CAP)
                uow.tide_ash.apply_once(
                    winner.user_id,
                    "tide_series_bonus",
                    series_id,
                    amount,
                    now=now,
                )
                reward["granted"] = amount
                reward["capped"] = amount < SERIES_BONUS_TIDE
        except Exception as error:  # noqa: BLE001
            logger.exception("tide series bonus failed", exc_info=error)
            reward["skipped_reason"] = "grant_failed"
        state["series_reward"] = reward

    # ------------------------------------------------------------------ cleanup

    def _cancel_cleanup(self, room_id: str) -> None:
        self._cleanup_tokens[room_id] = self._cleanup_tokens.get(room_id, 0) + 1

    def _schedule_cleanup(self, room: Room) -> None:
        token = self._cleanup_tokens.get(room.id, 0) + 1
        self._cleanup_tokens[room.id] = token
        delay = getattr(self.rooms, "ended_room_retention_seconds", 120)

        async def _clean() -> None:
            await asyncio.sleep(delay)
            if self._cleanup_tokens.get(room.id) != token:
                return
            live = self.rooms.get_room(room.id)
            if live is None:
                return
            state = ensure_series_state(live)
            if state.get("phase") != PHASE_SERIES_OVER:
                return
            self.rooms._drop_room(room.id, "潮汐连战已结束")

        asyncio.get_running_loop().create_task(_clean())

    # ------------------------------------------------------------------ helpers

    def _seat(self, connection: Connection, data: dict[str, Any] | None) -> tuple[Room | None, str]:
        data = data if isinstance(data, dict) else {}
        room = self.rooms.get_room(data.get("room_id"))
        if room is None:
            # 回退：按连接找潮汐连战房。
            for candidate in self.rooms.rooms.values():
                if not getattr(candidate, "tide_series", False):
                    continue
                for pid, player in candidate.players.items():
                    if player.socket_id == connection.sid:
                        return candidate, pid
            return None, ""
        player_id = data.get("player_id") or connection.user_id or connection.sid
        if player_id not in room.players:
            for pid, player in room.players.items():
                if player.socket_id == connection.sid:
                    player_id = pid
                    break
        if player_id not in room.players:
            return None, ""
        if not self.rooms.identity_ok(room, str(player_id), connection):
            return None, ""
        return room, str(player_id)


__all__ = ["TideSeriesFlow"]
