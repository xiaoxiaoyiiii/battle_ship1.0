"""Attack / surrender / match-ending use cases (ticket #9).

The socket layer only translates frames; every rule lives in
battleship.domain.battle and persistence in SettlementService. This module owns
the wire frames that the legacy handler emitted, in the same order:

shield_absorbed -> player_ships_updated -> ships_updated -> game_log ->
attack_result -> game_over / attacks_updated

Magic-card effects (subsidy, trap, demon contract, vampire, battle spirit,
wuxian) are injected hooks so ticket #10 can extend the same sink path instead
of forking it.
"""

from __future__ import annotations

import asyncio
import inspect
import random
import time
from typing import Any, Awaitable, Callable

from ..domain import battle as battle_rules
from ..domain import bans
from ..domain import effects
from ..domain import placement as placement_rules
from ..domain import replay as replay_rules
from ..domain.magic import hooks
from ..domain.magic import temps as magic_temps
from ..domain.magic import interaction as interaction_rules
from ..domain.battle import AttackOutcome
from ..domain.room import Player, PlayerShip, Position, Room, RoomState
from ..domain.room.models import field_magic_name
from ..infra.logging import get_logger
from .rooms import Connection, EventPublisher, NullPublisher, RoomService
from .priority import guard_phase_write, room_action
from .settlement import SettlementResult, SettlementService
from .ban_escape import BanEscapeService

logger = get_logger("battle")

INVALID_SEAT = {"status": "error", "message": "无效的房间或玩家"}
FINISHED_GAME = {"status": "error", "message": "对局已结束"}

SinkHook = Callable[[Room, str, PlayerShip], Any]
DamageHook = Callable[[Room, str, AttackOutcome], Any]
ExhaustedHook = Callable[[Room, str], Any]


class BattleService:
    def __init__(
        self,
        rooms: RoomService,
        settlement: SettlementService | None = None,
        *,
        clock: Callable[[], float] | None = None,
        touch_turn: Callable[[Room, str], None] | None = None,
        rng: Any | None = None,
    ) -> None:
        self.rooms = rooms
        self.settlement = settlement or SettlementService(None)
        self.ban_escape = BanEscapeService(self.settlement.database)
        self.rooms.bans.departure_hook = self.handle_ban_departure
        self.clock = clock or time.time
        self.touch_turn = touch_turn
        # Debug boards / random attacks follow random.seed(...) by default so
        # an E2E run stays reproducible (CLAUDE #17).
        self.rng = rng or random
        self._publisher: EventPublisher = NullPublisher()
        self.sink_hooks: list[SinkHook] = []
        self.damage_hooks: list[DamageHook] = []
        self.attacks_exhausted_hooks: list[ExhaustedHook] = []
        # Ticket #17: a card effect during an attack may clear/rebuild a board.
        # The spectator frame is flushed once the whole effect has settled, so a
        # spectator never ends on a half-applied frame (e.g. ship count 5 of 6).
        self.board_flush_hook: Any = None
        self.state_sync_hook: Any = None

    def bind(self, publisher: EventPublisher) -> None:
        self._publisher = publisher

    # ----------------------------------------------------------------- helpers

    def _seat(self, connection: Connection, data: dict[str, Any]):
        room = self.rooms.get_room(data.get("room_id"))
        player_id = data.get("player_id")
        if (
            room is None
            or not player_id
            or player_id not in room.players
            or not self.rooms.identity_ok(room, str(player_id), connection)
        ):
            return None, None
        return room, str(player_id)

    @staticmethod
    async def _maybe_await(value: Any) -> Any:
        if inspect.isawaitable(value):
            return await value
        return value

    @staticmethod
    def _name(room: Room, player_id: str) -> str:
        player = room.players.get(player_id)
        return (player.name or player_id) if player else player_id

    async def _add_log(self, room: Room, text: str, event_type: str = "info",
                       detail: dict | None = None) -> dict:
        entry = {
            "ts": int(self.clock()),
            "type": event_type,
            "text": text,
            "detail": detail,
        }
        room.game_logs.append(entry)
        # The recorder's single 38-point feed: every game log is also a replay
        # step (it never writes back to game_logs and never emits).
        replay_rules.note(room, entry)
        await self._publisher.emit("game_log", entry, room=room.id)
        return entry

    async def _emit_ships_updated(self, room: Room) -> None:
        for pid, player in room.players.items():
            opponent_id = room.opponent_of(pid)
            opponent = room.players.get(opponent_id) if opponent_id else None
            if not player.socket_id:
                continue
            await self._publisher.emit(
                "ships_updated",
                {
                    "player_remaining_ships": player.remaining_ships,
                    "opponent_remaining_ships": opponent.remaining_ships
                    if opponent
                    else 0,
                },
                to=player.socket_id,
            )

    async def _emit_player_ships(self, room: Room, player_id: str) -> None:
        player = room.players.get(player_id)
        if player is None or not player.socket_id:
            return
        await self._publisher.emit(
            "player_ships_updated",
            {"ships": battle_rules.player_ships_payload(player)},
            to=player.socket_id,
        )

    # ---------------------------------------------------------------- attacks

    @guard_phase_write
    async def attack(self, connection: Connection,
                     data: dict[str, Any] | None = None) -> dict:
        data = data if isinstance(data, dict) else {}
        # Legacy _require_live_room runs before the handler identity check: an
        # already-finished room always answers "对局已结束".
        existing = self.rooms.get_room(data.get("room_id"))
        if existing is not None and existing.state == RoomState.GAME_OVER:
            return dict(FINISHED_GAME)
        room, player_id = self._seat(connection, data)
        if room is None:
            return dict(INVALID_SEAT)
        if room.state == RoomState.GAME_OVER:
            return dict(FINISHED_GAME)
        frozen = self._frozen_reason(room, player_id)
        if frozen:
            return {"status": "error", "message": frozen}
        return await self._perform_attack(room, player_id, data.get("x"), data.get("y"))

    @guard_phase_write
    async def fire(self, room: Room, player_id: str, x: int, y: int) -> dict:
        """Turn-watchdog seam: same rules, no socket identity check."""

        if room.state == RoomState.GAME_OVER or player_id not in room.players:
            return dict(FINISHED_GAME)
        return await self._perform_attack(room, player_id, x, y)

    @staticmethod
    def _frozen_reason(room: Room, player_id: str) -> str | None:
        for pid in room.disconnected:
            if pid != player_id:
                return "对手已掉线，等待重连中"
        return None

    async def _perform_attack(self, room: Room, player_id: str,
                              raw_x: Any, raw_y: Any) -> dict:
        try:
            return await self._perform_attack_inner(room, player_id, raw_x, raw_y)
        finally:
            if self.state_sync_hook is not None:
                await self._maybe_await(self.state_sync_hook(room))
            if self.board_flush_hook is not None:
                await self._maybe_await(self.board_flush_hook(room))

    async def _perform_attack_inner(self, room: Room, player_id: str,
                                    raw_x: Any, raw_y: Any) -> dict:
        error = battle_rules.attack_error(room, player_id, raw_x, raw_y)
        if error:
            return {"status": "error", "message": error}
        # Ticket #8's _require_live_room reset the 90s clock on every effective
        # action by the current attacker; the battle handler bypasses that
        # decorator, so it must call the same seam explicitly.
        if self.touch_turn is not None:
            self.touch_turn(room, player_id)
        coords = battle_rules.normalize_attack_coords(raw_x, raw_y)
        assert not isinstance(coords, str)
        x, y = coords

        outcome = battle_rules.resolve_attack(room, player_id, x, y)
        defender_id = outcome.defender
        await self.rooms.viewing.attack(room, outcome)
        # Ticket #37: 命中/未命中都在这里广播一次（状态已落定）；总线只供
        # 卡牌与测试订阅，不产生任何出站帧，也不改变下面既有帧的顺序。
        await hooks.emit(
            room,
            hooks.ATTACK_HIT,
            {
                "room_id": room.id,
                "attacker_id": player_id,
                "defender_id": defender_id,
                "x": x,
                "y": y,
                "hit": outcome.hit,
                "ship_sunk": outcome.ship_sunk,
                "shield_blocked": outcome.shield_blocked,
                "damage_dealt": outcome.damage_dealt,
            },
        )

        if outcome.last_chance:
            await self._finish_game(
                room,
                player_id,
                defender_id,
                log_text=(
                    f"第{room.round}回合 · {self._name(room, defender_id)} "
                    f"触发回光返照失败并判负"
                ),
                log_detail={"winner": player_id, "loser": defender_id},
            )
            return {"status": "success", "game_over": True}

        if outcome.shield_blocked:
            # 公开事件只包含实际被炮击的一格，不泄露同舰其他位置。
            position_payload = [{"x": x, "y": y}]
            await self._publisher.emit(
                "shield_absorbed",
                {"player": defender_id, "positions": position_payload},
                room=room.id,
            )
            await self._emit_player_ships(room, defender_id)

        if outcome.sunk_ship is not None:
            await self._emit_player_ships(room, defender_id)
            # SHIP_SUNK 只在 MagicService.on_ship_sunk 里发一次：炮击经这里、
            # 卡牌效果经 ctx.on_ship_sunk，两路汇进同一个漏斗。这里再发就成双帧。
            for hook in self.sink_hooks:
                await self._maybe_await(hook(room, defender_id, outcome.sunk_ship))

        if outcome.damage_dealt:
            await self._emit_ships_updated(room)
            for hook in self.damage_hooks:
                await self._maybe_await(hook(room, player_id, outcome))
            # #37：伤害真正落到棋盘之后才发（护盾/免疫已经处理完）。
            await hooks.emit(
                room,
                hooks.DAMAGE_APPLIED,
                {
                    "room_id": room.id,
                    "attacker_id": player_id,
                    "defender_id": defender_id,
                    "x": x,
                    "y": y,
                    "hit": outcome.hit,
                    "damage_dealt": outcome.damage_dealt,
                    "ship_sunk": outcome.ship_sunk,
                    "remaining_ships": room.players[defender_id].remaining_ships,
                },
            )
            if outcome.last_stand_win:
                await self._finish_game(
                    room,
                    player_id,
                    defender_id,
                    log_text=(
                        f"第{room.round}回合 · {self._name(room, player_id)} "
                        f"绝处逢生击杀敌舰获胜"
                    ),
                    log_detail={"winner": player_id, "loser": defender_id},
                )
                return {"status": "success", "game_over": True}

        if outcome.dauntless_blocked and outcome.revealed_ship_positions:
            attacker_player = room.players.get(player_id)
            revealed_payload = [
                {"x": int(rx), "y": int(ry)}
                for rx, ry in outcome.revealed_ship_positions
            ]
            if attacker_player and attacker_player.socket_id:
                await self._publisher.emit(
                    "revealed_positions",
                    {"positions": revealed_payload, "kind": "dauntless"},
                    to=attacker_player.socket_id,
                )

        note = ""
        if outcome.dauntless_blocked:
            note = "，被无畏舰队抵消伤害并显形"
        elif outcome.shield_blocked:
            note = "，被护盾挡下"
        elif outcome.ship_sunk:
            note = "，击沉战舰"
        await self._add_log(
            room,
            f"第{room.round}回合 · {self._name(room, player_id)} 攻击 ({x},{y}) — "
            f"{'命中' if outcome.hit else '未命中'}{note}",
            "attack",
            {
                "attacker": player_id,
                "target": {"x": x, "y": y},
                "hit": outcome.hit,
                "ship_sunk": outcome.ship_sunk,
                "shield_blocked": outcome.shield_blocked,
            },
        )
        outcome.remaining_attacks = room.attacks_remaining
        await self._publisher.emit("attack_result", outcome.to_payload(), room=room.id)

        if outcome.defender_wiped_out:
            await self._finish_game(
                room,
                player_id,
                defender_id,
                log_text=(
                    f"第{room.round}回合 · {self._name(room, player_id)} 获胜，游戏结束"
                ),
            )
            return {"status": "success", "game_over": True}

        if room.attacks_remaining == 0:
            for hook in self.attacks_exhausted_hooks:
                await self._maybe_await(hook(room, player_id))
            if room.attacks_remaining == 0:
                await self._publisher.emit(
                    "attacks_updated",
                    {
                        "current_attacker": room.current_attacker,
                        "attacks_remaining": room.attacks_remaining,
                    },
                    room=room.id,
                )
        return {"status": "success"}

    # --------------------------------------------------------------- ending

    async def finish_game(self, room: Room, winner_id: str, loser_id: str,
                          *, reason: str | None = None,
                          log_text: str | None = None,
                          log_detail: dict | None = None) -> SettlementResult:
        """Public ending seam for magic cards (ticket #10).

        Magic wipes must enter the same idempotent funnel as attacks and
        surrender; otherwise a card that sinks the last ship would flip the
        room state without writing a match row.
        """

        if log_text is None:
            log_text = (
                f"第{room.round}回合 · {self._name(room, winner_id)} 获胜，游戏结束"
            )
        return await self._finish_game(
            room, winner_id, loser_id, log_text=log_text,
            log_detail=log_detail, reason=reason,
        )

    # --------------------------------------------------------------- ending

    async def _finish_game(
        self,
        room: Room,
        winner_id: str,
        loser_id: str,
        *,
        log_text: str | None = None,
        log_detail: dict | None = None,
        reason: str | None = None,
        pre_marked: bool = False,
    ) -> SettlementResult:
        # Idempotent like legacy _finish_game_win: an already-ended room never
        # records a second match. The disconnect path marks the room itself in
        # RoomService and enters through settle_forfeit(pre_marked=True), so it
        # still runs this single funnel (GAME_OVER + settlement + effect reset)
        # instead of keeping a second, drifting copy of the ending sequence.
        if pre_marked:
            if room.settled:
                return room.settlement_result or SettlementResult(ok=True, skipped=True)
        elif room.state == RoomState.GAME_OVER:
            return room.settlement_result or SettlementResult(ok=True, skipped=True)

        room.state = RoomState.GAME_OVER
        room.winner = winner_id
        if room.mystery_tech:
            from ..domain.mystery_tech.draft import enforce_mode
            enforce_mode(room)
            room.mystery_tech_state.update(stage='ended', target=None)
        # 先保存权威终局原因，供结算、反作弊、回放和事件读取同一事实。
        room.game_over_reason = reason or room.game_over_reason or "attacks"
        reason = room.game_over_reason
        # Clear every pending magic interaction in the same ending funnel.
        interaction_rules.clear_ship_picks(room)
        room.pending_dice_discard = {}
        room.pending_dice_discard_label = {}
        room.pending_wuyou_dreams = {}
        room.pending_bingliang = {}
        room.bingliang_skip_draw = {}
        magic_temps.clear(room)
        # #37：终局已落定、结算之前广播一次（订阅者看到 winner 与 GAME_OVER 状态）。
        await hooks.emit(
            room,
            hooks.GAME_OVER,
            {
                "room_id": room.id,
                "winner_id": winner_id,
                "loser_id": loser_id,
                "reason": reason,
            },
        )
        if log_text:
            await self._add_log(
                room,
                log_text,
                "result",
                log_detail or {"winner": winner_id, "loser": loser_id},
            )
        await self.rooms.viewing.commit(room, cause='game_over')
        result = await asyncio.to_thread(
            self.settlement.settle, room, winner_id, loser_id
        )
        # Legacy _finalize_match always released the presence "in a game" flag,
        # even when persistence failed, so friends can invite again immediately.
        self.rooms.release_presence(room)
        await self._emit_settlement_events(room, result, "before")
        await self._emit_game_over(room, winner_id, reason, result)
        await self._emit_settlement_events(room, result, "after")
        # 终局收尾：订阅与租约都不许活过这一局；投影回到默认值。
        effects.clear(room)
        effects.project_effect_flags(room)
        # 投降/掉线也走同一权威同步，让等待当前卡牌交互的连锁及时结束。
        if self.state_sync_hook is not None:
            await self._maybe_await(self.state_sync_hook(room))
        if getattr(room, "tide_series", False):
            flow = getattr(self, "tide_series", None)
            if flow is None:
                gameplay = getattr(self.rooms, "gameplay", None)
                flow = getattr(gameplay, "tide_series", None) if gameplay is not None else None
            if flow is not None:
                await flow.after_game_over(
                    room,
                    winner_id,
                    loser_id,
                    blocked=bool(getattr(result, "blocked", False)),
                )
        else:
            await self.rooms.rematches.publish_finished(room)
        return result

    async def _emit_settlement_events(self, room: Room, result: SettlementResult,
                                      phase: str) -> None:
        """Emit hook-produced frames in the legacy order around game_over."""

        for frame in getattr(result, "events", ()) or ():
            if frame.get("phase") != phase:
                continue
            target = frame.get("to")
            room_target = frame.get("room")
            # Never degrade a missing personal target into a broadcast: the
            # legacy xp/rank frames were always sent to one socket.
            if not target and not room_target:
                continue
            await self._publisher.emit(
                str(frame.get("event") or ""),
                frame.get("data") or {},
                to=target,
                room=room_target,
            )

    async def _emit_game_over(self, room: Room, winner_id: str,
                              reason: str | None,
                              result: SettlementResult) -> None:
        payload: dict[str, Any] = {"winner": winner_id}
        daily = room.daily_challenge
        payload['daily_challenge'] = ({'name': room.name, 'status': daily.get('status', 'failed'),
            'tide': 30 if daily.get('status') == 'completed' else 0,
            'xp': 40 if daily.get('status') == 'completed' else 0} if daily else None)
        if reason:
            payload["reason"] = reason
        # match_id is only present when it really was persisted; the client uses
        # its absence to hide the replay entry (legacy _game_over_payload).
        if result.match_id:
            payload["match_id"] = result.match_id
        await self._publisher.emit("game_over", payload, room=room.id)

    async def handle_ban_departure(self, room: Room, leaver_id: str) -> dict | None:
        """投降和掉线共用初始布船离开入口，锁内只认领和处理一次。"""
        async with room_action(room):
            if room.mystery_tech and len(room.players) == 2:
                if leaver_id not in room.players:
                    return dict(INVALID_SEAT)
                if room.state != RoomState.GAME_OVER:
                    reason = 'opponent_disconnected' if leaver_id in room.disconnected else 'surrender'
                    await self._finish_game(room, room.opponent_of(leaver_id), leaver_id, reason=reason)
                return {'status': 'success'}
            if room.ban_escape_settled:
                return {"status": "success"}
            if (
                not room.ban_enabled
                or room.state != RoomState.PLACING_SHIPS
                or room.ban_initial_placement_complete
            ):
                return None
            if self.rooms.get_room(room.id) is not room or leaver_id not in room.players:
                return dict(INVALID_SEAT)
            survivor_id = room.opponent_of(leaver_id)
            if survivor_id is None:
                return dict(INVALID_SEAT)
            requeue = self.rooms.bans.requeue_hook
            if room.ranked and requeue is None:
                return {"status": "error", "message": "匹配服务暂不可用，请重试"}

            result = SettlementResult(ok=True, skipped=True)
            canceled_request = None
            if bans.escape_eligible(room):
                transaction = asyncio.create_task(asyncio.to_thread(
                    self.ban_escape.settle, room, leaver_id,
                ))
                try:
                    result = await asyncio.shield(transaction)
                except asyncio.CancelledError as error:
                    # 取消请求不会取消 SQLite 线程，须等提交并收尾后才能释放房锁。
                    canceled_request = error
                    result = await transaction
                if not result.ok:
                    if canceled_request is not None:
                        raise canceled_request
                    return {"status": "error", "message": "逃跑结算失败，请重试"}
            room.ban_escape_settled = True
            room.settled = True
            room.state = RoomState.GAME_OVER
            room.winner = ""
            reason = 'ranked_ban_escape' if room.ranked else 'ban_canceled'
            message = (
                'Ban 亮牌后布船阶段退出，已按排位败局扣分'
                if not result.skipped else '对局已取消'
            )
            self.rooms._drop_room(room.id, message)
            # 幸存排位座位由回队列回调单独通知，避免重复取消事件。
            canceled_ids = (leaver_id,) if room.ranked else tuple(room.players)
            for player_id in canceled_ids:
                socket_id = room.players[player_id].socket_id
                if not socket_id:
                    continue
                await self._publisher.leave_room(socket_id, room.id)
                await self._publisher.emit('game_canceled', {
                    'reason': reason, 'room_id': room.id,
                    'message': message, 'requeue': False,
                }, to=socket_id)
            await self._emit_settlement_events(room, result, 'after')
            if room.ranked:
                await requeue(room, survivor_id)
            if canceled_request is not None:
                raise canceled_request
            return {"status": "success"}

    async def settle_forfeit(self, room: Room, winner_id: str, loser_id: str,
                             reason: str) -> SettlementResult:
        """Disconnect-timeout hook: room state is already set by RoomService.

        Routed through the single ending funnel so a disconnect forfeit also
        broadcasts GAME_OVER (exactly once) and clears leases/subscriptions.
        """

        return await self._finish_game(
            room, winner_id, loser_id, reason=reason, pre_marked=True
        )

    @guard_phase_write(allow_priority=True)
    async def surrender(self, connection: Connection,
                        data: dict[str, Any] | None = None) -> dict:
        data = data if isinstance(data, dict) else {}
        # Legacy surrender falls back to the session identity when player_id is
        # omitted (unlike attack, which always requires the explicit seat id).
        if not data.get("player_id"):
            data = dict(data)
            data["player_id"] = connection.user_id or connection.sid
        existing = self.rooms.get_room(data.get("room_id"))
        if existing is not None and existing.state == RoomState.GAME_OVER:
            return dict(FINISHED_GAME)
        room, player_id = self._seat(connection, data)
        if room is None:
            return {"status": "error", "message": "你不在这个房间"}
        if room.state == RoomState.GAME_OVER:
            return dict(FINISHED_GAME)
        ban_departure = await self.handle_ban_departure(room, player_id)
        if ban_departure is not None:
            return ban_departure
        opponent_id = room.opponent_of(player_id)
        if not opponent_id:
            return {"status": "error", "message": "你不在这个房间"}
        # Record the surrender step before settlement finalizes/resets the
        # recorder (legacy did exactly this, and the order is load-bearing).
        actor = self._name(room, player_id)
        replay_rules.note_action(
            room,
            "surrender",
            f"{actor} 投降了",
            {"player": player_id, "winner": opponent_id},
            actor,
        )
        await self._finish_game(
            room, opponent_id, player_id, reason="surrender"
        )
        return {"status": "success"}

    # --------------------------------------------------------------- debug

    async def debug_win(self, room_id: str | None, player_id: str | None) -> dict:
        """test_win_game parity: state/winner + emit only, never settlement."""

        room = self.rooms.get_room(room_id)
        if room is None or not player_id or player_id not in room.players:
            return {"status": "error", "message": "无效的房间或玩家"}
        room.state = RoomState.GAME_OVER
        room.winner = str(player_id)
        await self._publisher.emit(
            "game_over", {"winner": str(player_id)}, room=room.id
        )
        return {"status": "success", "message": "游戏胜利已设置"}

    async def debug_lose(self, room_id: str | None, player_id: str | None) -> dict:
        room = self.rooms.get_room(room_id)
        if room is None or not player_id or player_id not in room.players:
            return {"status": "error", "message": "无效的房间或玩家"}
        opponent_id = room.opponent_of(str(player_id))
        room.state = RoomState.GAME_OVER
        room.winner = opponent_id or ""
        await self._publisher.emit(
            "game_over", {"winner": room.winner}, room=room.id
        )
        return {"status": "success", "message": "游戏失败已设置"}

    async def debug_set_player_ships(self, room_id: str | None,
                                    player_id: str | None,
                                    ship_count: Any) -> dict:
        """test_set_player_ships: random board for the caller's own seat."""

        return await self._debug_set_ships(room_id, player_id, ship_count, own=True)

    async def debug_set_opponent_ships(self, room_id: str | None,
                                       player_id: str | None,
                                       ship_count: Any) -> dict:
        """test_set_opponent_ships: random board for the other seat."""

        return await self._debug_set_ships(room_id, player_id, ship_count, own=False)

    async def _debug_set_ships(self, room_id: str | None, player_id: str | None,
                               ship_count: Any, *, own: bool) -> dict:
        room = self.rooms.get_room(room_id)
        if room is None or not player_id or player_id not in room.players:
            return {"status": "error", "message": "无效的房间或玩家"}
        seat = str(player_id) if own else room.opponent_of(str(player_id))
        if not seat or seat not in room.players:
            return {"status": "error", "message": "无效的房间或玩家"}
        ships = placement_rules.random_board(self.rng, ship_count)
        placement_rules.apply_placement(room.players[seat], ships)
        # The legacy event re-published both frames, so the two clients agree
        # with the server about the new board without a reconnect.
        await self._emit_ships_updated(room)
        await self._emit_player_ships(room, seat)
        label = "玩家" if own else "对方"
        return {"status": "success", "message": f"已设置{label}船只数量为 {len(ships)}"}

    async def debug_auto_attack(self, room_id: str | None, player_id: str | None,
                                count: Any = 1) -> dict:
        """test_auto_attack: raw random shots, bypassing every attack guard.

        Legacy parity: this writes attacks directly (no hit/sink frames, no
        replay step) and only emits game_over when the last ship goes down; E2E
        reads the result through test_get_game_state or the ack.
        """

        room = self.rooms.get_room(room_id)
        if room is None or not player_id or player_id not in room.players:
            return {"status": "error", "message": "无效的房间或玩家"}
        attacker = room.players[str(player_id)]
        opponent_id = room.opponent_of(str(player_id))
        opponent = room.players.get(opponent_id) if opponent_id else None
        if opponent is None:
            return {"status": "error", "message": "无效的房间或玩家"}
        try:
            shots = int(count)
        except (TypeError, ValueError):
            shots = 1
        results: list[dict[str, Any]] = []
        for _ in range(max(0, shots)):
            if room.attacks_remaining <= 0:
                break
            cells = battle_rules.attackable_cells(attacker)
            if not cells:
                break
            x, y = self.rng.choice(cells)
            hit = False
            ship_sunk = False
            for ship in opponent.ships:
                if Position(x=x, y=y) not in ship.positions:
                    continue
                hit = True
                if ship.shield:
                    ship.shield = False
                elif not ship.invincible:
                    ship.hits.append(Position(x=x, y=y))
                    if len(ship.hits) == len(ship.positions):
                        ship_sunk = True
                        opponent.remaining_ships -= 1
                break
            attacker.attacks.append(
                Position(x=x, y=y, hit=hit, ship_sunk=ship_sunk)
            )
            room.attacks_remaining -= 1
            results.append(
                {"x": x, "y": y, "hit": hit, "ship_sunk": ship_sunk}
            )
            if opponent.remaining_ships <= 0:
                room.state = RoomState.GAME_OVER
                room.winner = str(player_id)
                await self._publisher.emit(
                    "game_over", {"winner": str(player_id)}, room=room.id
                )
                break
        return {
            "status": "success",
            "message": f"已执行 {len(results)} 次自动攻击",
            "attack_results": results,
        }

    def debug_get_game_state(self, room_id: str | None) -> dict:
        """test_get_game_state: the authoritative E2E snapshot of one room."""

        room = self.rooms.get_room(room_id)
        if room is None:
            return {"status": "error", "message": "无效的房间"}
        pending = room.priority_pending
        players: dict[str, Any] = {}
        for pid, player in room.players.items():
            players[pid] = {
                "remaining_ships": player.remaining_ships,
                "magic_hand_count": len(player.magic_hand),
                "attacks": [
                    {
                        "x": attack.x,
                        "y": attack.y,
                        "hit": bool(getattr(attack, "hit", False)),
                        "ship_sunk": bool(getattr(attack, "ship_sunk", False)),
                    }
                    for attack in (player.attacks or [])
                ],
                "magic_hand": [
                    getattr(card, "name", None) for card in player.magic_hand
                ],
                "effect_flags": (
                    vars(player.effect_flags)
                    if hasattr(player.effect_flags, "__dict__")
                    else {}
                ),
                "damage_dealt_this_turn": player.damage_dealt_this_turn,
                "ships": [
                    {
                        "positions": [(pos.x, pos.y) for pos in ship.positions],
                        "hits": [
                            (hit.x, hit.y) if not isinstance(hit, dict)
                            else (hit["x"], hit["y"])
                            for hit in ship.hits
                        ],
                        "invincible": bool(ship.invincible),
                        "shield": bool(ship.shield),
                    }
                    for ship in player.ships
                ],
            }
        # One implementation of "current field card name" for every caller.
        field = field_magic_name(room) or None
        return {
            "status": "success",
            "game_state": {
                "room_id": room.id,
                "state": getattr(room.state, "value", room.state),
                "current_attacker": room.current_attacker,
                "current_phase": getattr(
                    room.current_phase, "value", room.current_phase
                ),
                "attacks_remaining": room.attacks_remaining,
                "round": room.round,
                "field_magic": field,
                "game_effects": list(room.game_effects.keys()),
                "priority_pending": (
                    {
                        "actor": pending.get("actor"),
                        "responder": pending.get("responder"),
                        "action": pending.get("action"),
                    }
                    if isinstance(pending, dict)
                    else None
                ),
                "decline_priority": dict(getattr(room, "decline_priority", None) or {}),
                "chain": [
                    {
                        "card": getattr(item.card, "name", None),
                        "player": item.player_id,
                        "negated": bool(item.negated),
                    }
                    for item in (room.chain or [])
                ],
                "chain_window": room.chain_window,
                "players": players,
            },
        }
