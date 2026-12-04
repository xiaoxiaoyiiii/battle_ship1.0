import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useMatchStore } from './match'
import { useChainAnimationStore } from './chainAnimation'
import { useCardDrawStore } from './cardDraw'
import { useCardEffectsStore } from './cardEffects'
import { useMysteryTechStore } from './mysteryTech'
import { useTideSeriesStore } from './tideSeries'
import {
  GAME_STATE_SCHEMA,
  defaultGameState,
  isKnownGameStateField,
  type GameState,
} from './gameStateSchema'

/**
 * The single owner of mirrored server state (ticket #21).
 *
 * Screens read `store.state` and call `applyServerState` for game_state /
 * room_sync payloads. There is deliberately no `window.gameState`: the legacy
 * bare global let any module write any field without a schema, which is the
 * class of bug the rewrite is removing.
 */
export const useGameStore = defineStore('game', () => {
  const state = ref<GameState>(defaultGameState())
  const unknownFields = ref<string[]>([])
  const revision = ref(0)

  /**
   * Merge a server snapshot. Only schema fields are adopted; unknown keys are
   * reported (the external gate and dev console surface them) instead of being
   * silently written into application state.
   */
  function applyServerState(payload: Record<string, unknown> | null | undefined): string[] {
    if (!payload || typeof payload !== 'object') return []
    const next: Record<string, unknown> = {}
    const unknown: string[] = []
    for (const [key, value] of Object.entries(payload)) {
      if (isKnownGameStateField(key)) next[key] = value
      else unknown.push(key)
    }
    // 在接收新房间的第一帧时清理，不能依赖尚未挂载的对局页 watcher。
    const newRoom = typeof next.room_id === 'string' && next.room_id !== state.value.room_id
    const restarted = state.value.state === 'game_over' && next.state === 'placing_ships' && !next.needs_reset
    if (newRoom || restarted) {
      useMatchStore().reset()
      useCardDrawStore().reset()
      useCardEffectsStore().reset(true)
      useMysteryTechStore().reset()
      // 新房间才清潮汐连战；同一系列进入下一局（restarted）保留比分与限制状态。
      if (newRoom) useTideSeriesStore().reset()
      state.value = defaultGameState()
    }
    if ('opponent_name' in next && !('opponent_registered' in next)) next.opponent_registered = false
    // `active_effects` and `room_sync` are two valid sources for the same
    // monitor. Keep a complete shape when an older snapshot omits the public
    // field keys, so a reconnect frame cannot hide a still-active long effect
    // or field card that was just rendered from the live event.
    if ('effect_badges' in next && next.effect_badges && typeof next.effect_badges === 'object') {
      const incoming = next.effect_badges as Record<string, unknown>
      const current = state.value.effect_badges
      next.effect_badges = {
        self: Array.isArray(incoming.self) ? incoming.self : current.self,
        opponent: Array.isArray(incoming.opponent) ? incoming.opponent : current.opponent,
        field: Object.prototype.hasOwnProperty.call(incoming, 'field') ? incoming.field : (current.field ?? null),
        field_owner: Object.prototype.hasOwnProperty.call(incoming, 'field_owner')
          ? incoming.field_owner
          : (current.field_owner ?? null),
      }
    }
    const discardSourceChanged = 'dice_discard_card' in next && next.dice_discard_card !== state.value.dice_discard_card
    Object.assign(state.value, next)
    if ('chain' in next) useChainAnimationStore().hydrate(next.chain)
    // 完整快照也恢复事件展示态；显式 null/空数组必须清除旧对局痕迹。
    const match = useMatchStore()
    if (discardSourceChanged || state.value.dice_discard_pending === false) match.diceDiscardMessage = ''
    if ('last_attack' in next) {
      const attack = state.value.last_attack
      match.lastAttack = attack ? {
        attacker: attack.attacker, x: attack.x, y: attack.y,
        hit: Boolean(attack.hit), shipSunk: Boolean(attack.ship_sunk),
      } : null
    }
    if ('revealed_positions' in next) match.revealed = state.value.revealed_positions.map(point => ({ ...point }))
    if ('mystery_tech_state' in next || 'mystery_tech' in next) {
      useMysteryTechStore().hydrateFromSync(next.mystery_tech_state, next.mystery_tech)
    }
    if ('tide_series_state' in next || 'tide_series' in next) {
      const selfId = state.value.player_id || (typeof next.player_id === 'string' ? next.player_id : '')
      useTideSeriesStore().hydrateFromSync(next.tide_series_state, next.tide_series, selfId)
    }
    unknownFields.value = unknown
    revision.value += 1
    if (unknown.length && import.meta.env.DEV) {
      console.warn('[game-store] unknown game_state fields', unknown)
    }
    return unknown
  }

  function reset(): void {
    useMatchStore().reset()
    useCardDrawStore().reset()
    useCardEffectsStore().reset(true)
    useMysteryTechStore().reset()
    useTideSeriesStore().reset()
    state.value = defaultGameState()
    unknownFields.value = []
    revision.value += 1
  }

  return { state, unknownFields, revision, applyServerState, reset }
})

export { GAME_STATE_SCHEMA }
export type { GameState }
