import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  EMPTY_TIDE_SERIES_STATE,
  type TideRestrictionId,
  type TideSeriesState,
} from './tideSeriesTypes'
import { parseTideSeriesState } from '../screens/game/tideSeriesView'

/**
 * 潮汐连战局间状态：比分、暗选限制、换将、系列结束。
 * 主通道 tide_series_update；game_state.tide_series 也可能是 public_payload 对象。
 */
export const useTideSeriesStore = defineStore('tideSeries', () => {
  const state = ref<TideSeriesState>({
    ...EMPTY_TIDE_SERIES_STATE,
    available_restrictions: [...EMPTY_TIDE_SERIES_STATE.available_restrictions],
  })
  const receivedAt = ref(0)
  const error = ref('')
  const pending = ref<'select_restriction' | 'confirm_restriction' | 'select_commander' | 'confirm_commander' | null>(null)

  const active = computed(() => state.value.enabled && state.value.phase !== 'idle')
  const intermissionOpen = computed(() =>
    state.value.phase === 'pick_restriction'
    || state.value.phase === 'reveal_restriction'
    || state.value.phase === 'pick_commander'
    || state.value.phase === 'series_over',
  )
  const commanderLocked = computed(() =>
    state.value.restrictions_in_effect.some((item) => item.id === 'commander_lock'),
  )
  const seriesAlive = computed(() =>
    state.value.enabled && state.value.phase !== 'idle' && state.value.phase !== 'series_over',
  )

  function markReceived(): void {
    receivedAt.value = Date.now()
  }

  function applyUpdate(payload: unknown, selfPlayerId = ''): void {
    const parsed = parseTideSeriesState(payload, state.value, { selfPlayerId })
    if (!parsed) return
    state.value = parsed
    markReceived()
    error.value = ''
  }

  /**
   * room_sync / game_state：
   * - tide_series 为对象时即 Ash public_payload
   * - tide_series 为 true/false 时配合 tide_series_state
   * - 顶层 restrictions_in_effect 仅 id 列表时并入
   */
  function hydrateFromSync(payload: unknown, flag?: unknown, selfPlayerId = ''): void {
    if (flag && typeof flag === 'object' && !Array.isArray(flag)) {
      applyUpdate(flag, selfPlayerId)
      return
    }
    if (flag === true) {
      state.value = { ...state.value, enabled: true }
    }
    if (flag === false && payload == null) {
      reset()
      return
    }
    if (payload != null) applyUpdate(payload, selfPlayerId)
    else if (flag === false) reset()
  }

  function setPending(action: typeof pending.value): void {
    pending.value = action
  }

  function setError(message: string): void {
    error.value = message
  }

  function optimisticSelectRestriction(id: TideRestrictionId): void {
    state.value = {
      ...state.value,
      my_restriction_selected: id,
      my_restriction_confirmed: false,
    }
  }

  function optimisticConfirmRestriction(): void {
    state.value = {
      ...state.value,
      my_restriction_confirmed: Boolean(state.value.my_restriction_selected),
    }
  }

  function optimisticSelectCommander(commanderId: string | null, name = ''): void {
    state.value = {
      ...state.value,
      my_commander: {
        commander_id: commanderId,
        commander_name: name,
        confirmed: false,
        hidden: false,
      },
    }
  }

  function optimisticConfirmCommander(): void {
    if (!state.value.my_commander) return
    state.value = {
      ...state.value,
      my_commander: { ...state.value.my_commander, confirmed: true },
    }
  }

  function reset(): void {
    state.value = {
      ...EMPTY_TIDE_SERIES_STATE,
      available_restrictions: [...EMPTY_TIDE_SERIES_STATE.available_restrictions],
    }
    receivedAt.value = 0
    error.value = ''
    pending.value = null
  }

  return {
    state,
    receivedAt,
    error,
    pending,
    active,
    intermissionOpen,
    commanderLocked,
    seriesAlive,
    applyUpdate,
    hydrateFromSync,
    setPending,
    setError,
    optimisticSelectRestriction,
    optimisticConfirmRestriction,
    optimisticSelectCommander,
    optimisticConfirmCommander,
    reset,
  }
})
