import type { Pinia } from 'pinia'
import { createTypedSocket, type TypedSocket } from '../socket/client'
import { useGameStore } from '../stores/game'
import { useUiStore } from '../stores/ui'
import { forgetSeat, readRememberedSeat, rememberSeat, restoreSeat } from './reconnect'
import { useResultStore } from '../stores/result'
import { useMatchStore } from '../stores/match'
import { useCardDrawStore } from '../stores/cardDraw'
import { useAudioStore } from '../stores/audio'
import { usePlacementStore } from '../stores/placement'
import { useLobbyStore } from '../stores/lobby'
import { useHomeStore } from '../stores/home'
import { useCommandersStore } from '../stores/commanders'
import { applyMysteryTechEvent, hydrateMysteryTechFromSync, type MysteryTechEventName } from './mysteryTech'
import { hydrateTideSeriesFromSync, installTideSeriesListener, maybeAdvanceTideSeriesToPlacement } from './tideSeries'
import { applyCustomRematchStarted, applyCustomRematchState, isRematchRoute, syncCustomRematch } from './customRematch'
import { useCustomRematchStore } from '../stores/customRematch'
import router from '../router'

/**
 * The settlement wire channel (ticket #22).
 *
 * One typed Socket.IO connection feeds the Pinia stores. It is acquired by the
 * game-over screen (and reused by the future game screen) instead of every
 * component opening its own connection. The listener bodies live in
 * applySettlementEvent so the test build can feed the same handler with a
 * frozen payload without bypassing production logic.
 */
export type SettlementEventName =
  | 'game_canceled'
  | 'match_queued'
  | 'match_canceled'
  | 'dice_rolled'
  | 'game_over'
  | 'game_state'
  | 'game_message'
  | 'room_sync'
  | 'xp_gained'
  | 'rank_changed'
  | 'achievements_unlocked'
  | 'ships_updated'
  | 'recent_opponent'
  | 'card_drawn'
  | 'mystery_tech_state'
  | 'mystery_tech_public'
  | 'commander_state_updated'
  | 'commander_skill_used'
  | 'commander_xp_settled'
  | 'custom_rematch_state'
  | 'custom_rematch_started'

// Typed listeners: only the frames that exist in the generated outbound union.
// recent_opponent is absent there (see the raw listener below).
const SETTLEMENT_EVENTS = [
  'game_canceled',
  'match_queued',
  'match_canceled',
  'dice_rolled',
  'game_over',
  'game_state',
  'game_message',
  'room_sync',
  'xp_gained',
  'rank_changed',
  'achievements_unlocked',
  'ships_updated',
  'card_drawn',
  'mystery_tech_state',
  'mystery_tech_public',
  'commander_state_updated',
  'commander_skill_used',
  'commander_xp_settled',
  'custom_rematch_state',
  'custom_rematch_started',
] as const

// 取消与重新配对可能在大厅挂载前连续抵达，由持久连接接住这次交接。
let banRequeuePending = false
let banEscapeAwaitingRank = false
let banRankBeforeCancellation: { roomId: string; delta: unknown } | null = null

function notifyBanEscapeRank(delta: unknown, pinia?: Pinia): void {
  const score = typeof delta === 'number' ? '，段位分 ' + (delta > 0 ? '+' : '') + delta : ''
  useUiStore(pinia).notify({ code: 'card-ban-escape-rank', message: '排位逃跑：本局判负' + score, tone: 'warning' })
}

function adoptBanRequeue(payload: Record<string, unknown>, pinia?: Pinia): void {
  if (!banRequeuePending || payload.state !== 'placing_ships') return
  banRequeuePending = false
  const lobby = useLobbyStore(pinia)
  lobby.recordGameFrame(payload)
  lobby.takeStartedRoom()
  lobby.clearMatchFound()
  useHomeStore(pinia).placementHandled()
  void router.replace({ name: 'placement' })
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** Apply one server frame to the stores. The single implementation the wire and the gate share. */
export function applySettlementEvent(
  event: SettlementEventName,
  payload: Record<string, unknown> | null | undefined,
  pinia?: Pinia,
): void {
  if (!payload || typeof payload !== 'object') return
  const game = useGameStore(pinia)
  const result = useResultStore(pinia)

  switch (event) {
    case 'game_canceled': {
      const reason = asString(payload.reason)
      const roomId = asString(payload.room_id)
      if (!['ranked_ban_escape', 'ban_canceled'].includes(reason) || !roomId || roomId !== game.state.room_id || router.currentRoute.value.name === 'spectate') break
      const lobby = useLobbyStore(pinia)
      const home = useHomeStore(pinia)
      banRequeuePending = payload.requeue === true
      banEscapeAwaitingRank = reason === 'ranked_ban_escape' && !banRequeuePending
      if (banEscapeAwaitingRank && banRankBeforeCancellation?.roomId === roomId) {
        notifyBanEscapeRank(banRankBeforeCancellation.delta, pinia)
        banEscapeAwaitingRank = false
      }
      banRankBeforeCancellation = null
      forgetSeat()
      game.reset()
      usePlacementStore(pinia).reset()
      lobby.clearOwnRoom()
      lobby.clearMatchFound()
      home.clearMatchFound()
      home.applyMatchCanceled()
      if (banRequeuePending) {
        lobby.recordQueued({ mode: 'ranked' })
        home.applyMatchQueued({ mode: 'ranked' })
      } else lobby.recordCanceled()
      const text = asString(payload.message) || (banRequeuePending ? '对手已离开，已返回排位队列。' : '本局已取消。')
      lobby.setNotice(text)
      useUiStore(pinia).notify({ code: 'card-ban-canceled', message: text, tone: banRequeuePending ? 'info' : 'warning' })
      void router.replace({ name: 'lobby' })
      break
    }
    case 'match_queued':
      if (banRequeuePending) {
        useLobbyStore(pinia).recordQueued(payload)
        useHomeStore(pinia).applyMatchQueued(payload)
      }
      break
    case 'match_canceled':
      if (banRequeuePending) {
        banRequeuePending = false
        useLobbyStore(pinia).recordCanceled(payload)
        useHomeStore(pinia).applyMatchCanceled()
      }
      break
    case 'card_drawn': {
      if (payload.room_id !== game.state.room_id) break
      game.applyServerState({ deck_count: payload.deck_count })
      useCardDrawStore(pinia).enqueue(payload)
      useAudioStore(pinia).playBattle(payload.destination === 'discard' ? 'discard' : 'draw')
      break
    }
    case 'dice_rolled': {
      useAudioStore(pinia).playBattle('dice')
      // 准备阶段判定可能早于战斗页挂载，必须由跨页面连接接收。
      useMatchStore(pinia).openDiceRoll(payload)
      break
    }
    case 'game_message': {
      // 重摆可能发生在布船页或查看名片期间，由跨页面连接清理旧棋盘标记。
      if (payload.type === 'board_marks_cleared' && payload.room_id === game.state.room_id
        && Array.isArray(payload.players)) {
        const match = useMatchStore(pinia)
        for (const owner of payload.players) {
          if (typeof owner !== 'string') continue
          if (owner === game.state.player_id || game.state.attack_order.includes(owner)) {
            match.clearBoardMarks(owner === game.state.player_id)
          }
        }
      }
      if (payload.type === 'magic_sfx' && payload.room_id === game.state.room_id) {
        useAudioStore(pinia).playCardEffect(payload)
      }
      // 重摆结束时仍可能停在布船页，由跨页面的共享连接接收最终效果。
      const message = asString(payload.message).trim()
      if (payload.type === 'magic_effect' && message) {
        useUiStore(pinia).notify({ code: `battle-effect:${message}`, message, tone: 'info', ttl: 2000 })
      }
      break
    }
    case 'game_over': {
      const winner = payload.winner
      game.applyServerState({
        state: 'game_over',
        winner: winner == null ? '' : String(winner),
        game_over_reason: asString(payload.reason) || null,
      })
      result.recordGameOver(payload)
      break
    }
    case 'mystery_tech_state':
    case 'mystery_tech_public':
      applyMysteryTechEvent(event as MysteryTechEventName, payload, pinia)
      break
    case 'game_state': {
      game.applyServerState(payload)
      hydrateTideSeriesFromSync(payload, pinia)
      adoptBanRequeue(payload, pinia)
      if (payload.state === 'game_over') result.recordGameOver(payload)
      else if (payload.state === 'placing_ships') {
        if (result.gameOver) useAudioStore(pinia).resetMatchAudio()
        result.beginMatch()
        maybeAdvanceTideSeriesToPlacement(pinia)
      }
      break
    }
    case 'room_sync': {
      game.applyServerState(payload)
      hydrateTideSeriesFromSync(payload, pinia)
      adoptBanRequeue(payload, pinia)
      if (payload.state === 'game_over') {
        result.recordGameOver({
          winner: payload.winner,
          game_over_reason: payload.game_over_reason,
        })
      } else if (payload.state === 'placing_ships') {
        maybeAdvanceTideSeriesToPlacement(pinia)
      }
      break
    }
    case 'xp_gained':
      result.recordXp(payload)
      break
    case 'rank_changed':
      result.recordRank(payload)
      if (banEscapeAwaitingRank) {
        banEscapeAwaitingRank = false
        notifyBanEscapeRank(payload.delta, pinia)
      } else if (game.state.state === 'placing_ships' && game.state.card_bans?.ranked && game.state.card_bans.phase === 'revealed') {
        banRankBeforeCancellation = { roomId: game.state.room_id, delta: payload.delta }
      }
      break
    case 'achievements_unlocked':
      result.recordAchievements(payload)
      break
    case 'recent_opponent':
      result.recordRecentOpponent(payload)
      break
    case 'ships_updated':
      game.applyServerState({
        remaining_ships: payload.player_remaining_ships,
        opponent_remaining_ships: payload.opponent_remaining_ships,
      })
      break
    case 'commander_state_updated':
      game.applyServerState({ commander_state: payload })
      break
    case 'commander_skill_used':
      useCommandersStore(pinia).recordSkillUsed(payload)
      break
    case 'commander_xp_settled':
      useCommandersStore(pinia).recordXpSettled(payload)
      break
    case 'custom_rematch_state':
      applyCustomRematchState(payload, pinia)
      break
    case 'custom_rematch_started':
      applyCustomRematchStarted(payload, pinia)
      break
  }
}

export function installSettlementListeners(socket: TypedSocket, pinia?: Pinia): () => void {
  const offs = SETTLEMENT_EVENTS.map((event) =>
    socket.on(event, (payload) => {
      applySettlementEvent(event, payload, pinia)
      // Keep a reconnect token warm while the seat is bound to this connection.
      if (event === 'game_state' || event === 'room_sync') void rememberSeat(socket, pinia)
    }),
  )
  // The server has pushed this private frame since the legacy settlement hook
  // (one per seat, only when both seats are accounts), but the frozen outbound
  // registry in events.gen.ts predates it. Listening on the raw client keeps the
  // typed union honest without regenerating (and re-hashing) the contract.
  const onRecent = (payload: Record<string, unknown>) => {
    applySettlementEvent('recent_opponent', payload, pinia)
  }
  const raw = socket.socket as unknown as {
    on: (event: string, listener: (payload: Record<string, unknown>) => void) => void
    off: (event: string, listener: (payload: Record<string, unknown>) => void) => void
  }
  raw.on('recent_opponent', onRecent)
  // tide_series_update 同样尚未进 events.gen.ts（等 Ash 登记后再生成）；先走 raw。
  const stopTide = installTideSeriesListener(socket, pinia)
  return () => {
    for (const off of offs) off()
    raw.off('recent_opponent', onRecent)
    stopTide()
  }
}

export interface SettlementChannelOptions {
  /**
   * Keep the socket connected when the last screen releases it. Both the
   * home -> placement (#26) and placement -> rps (#23) hand-offs need this: a
   * seat is bound to the connection's sid, so disconnecting between screens
   * would make every seat-bound emit fail the server's identity check (the
   * legacy app kept exactly one socket for the page lifetime for the same
   * reason).
   */
  keepAlive?: boolean
}

interface ActiveChannel {
  socket: TypedSocket
  stop: () => void
  refs: number
  keepAlive: boolean
}

let active: ActiveChannel | null = null

/**
 * Acquire the shared channel. The returned release function disconnects when
 * the last screen using it goes away (unless keepAlive is requested); Pinia
 * state survives, only the socket does not.
 */
export function acquireSettlementChannel(
  pinia?: Pinia,
  options: SettlementChannelOptions = {},
): () => void {
  if (!active) {
    const socket = createTypedSocket()
    const stopListeners = installSettlementListeners(socket, pinia)
    // One connection truth for the whole shell (spec §5, ticket #52): every
    // channel reuses this socket, so it reports here once.
    const ui = useUiStore(pinia)
    const onConnect = (): void => {
      ui.setConnection(true)
      const routeName = router.currentRoute.value.name
      const oldSeat = readRememberedSeat()
      const rematch = useCustomRematchStore(pinia).credential
      // 结算过的座位有独立恢复协议，不向旧房发出无效的普通重连。
      if (routeName === 'game-over' || (isRematchRoute(routeName) && rematch
        && (!oldSeat || oldSeat.roomId === rematch.room_id))) {
        void syncCustomRematch(socket, pinia).then(restored => {
          if (!restored && socket.socket.connected) void restoreSeat(socket, pinia)
        })
      } else {
        void restoreSeat(socket, pinia)
        void syncCustomRematch(socket, pinia)
      }
    }
    const onDisconnect = (): void => ui.setConnection(false)
    socket.socket.on('connect', onConnect)
    socket.socket.on('disconnect', onDisconnect)
    socket.connect()
    active = {
      socket,
      stop: () => {
        socket.socket.off('connect', onConnect)
        socket.socket.off('disconnect', onDisconnect)
        stopListeners()
        socket.disconnect()
      },
      refs: 0,
      keepAlive: options.keepAlive === true,
    }
  }
  const channel = active
  if (options.keepAlive) channel.keepAlive = true
  channel.refs += 1
  let released = false
  return () => {
    if (released) return
    released = true
    channel.refs -= 1
    if (channel.refs <= 0 && active === channel && !channel.keepAlive) {
      channel.stop()
      active = null
    }
  }
}

export function getSettlementSocket(): TypedSocket | null {
  return active?.socket ?? null
}

export function settlementSocketConnected(): boolean {
  return active?.socket.socket.connected ?? false
}

/** Test-build helper: drop the singleton between browser checks. */
export function resetSettlementChannelForTest(): void {
  if (!active) return
  active.stop()
  active = null
}
