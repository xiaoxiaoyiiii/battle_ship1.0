import type { Pinia } from 'pinia'
import type { AckResponse, InboundEvent } from '../socket/events.gen'
import type { TypedSocket } from '../socket/client'
import { useGameStore } from '../stores/game'
import { useTideSeriesStore } from '../stores/tideSeries'
import { useHomeStore } from '../stores/home'
import { usePlacementStore } from '../stores/placement'
import router from '../router'
import type { TideRestrictionId } from '../stores/tideSeriesTypes'

/**
 * 潮汐连战实时层。事件名以 CONTRACT / events.gen.ts 为准。
 * 入站已登记后走 typed emitEvent；出站 tide_series_update 亦在 outbound 联合内。
 */
export const TIDE_SERIES_UPDATE_EVENT = 'tide_series_update' as const

export const TIDE_SERIES_INBOUND = {
  selectRestriction: 'tide_series_select_restriction',
  confirmRestriction: 'tide_series_confirm_restriction',
  selectCommander: 'tide_series_select_commander',
  confirmCommander: 'tide_series_confirm_commander',
} as const

type Ack = AckResponse & Record<string, unknown>

function asString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function identity(pinia?: Pinia): { room_id: string; player_id: string } {
  const game = useGameStore(pinia)
  return { room_id: game.state.room_id, player_id: game.state.player_id }
}

function asAck(value: unknown): Ack {
  return (value && typeof value === 'object' ? value : { status: 'error', message: '没有响应' }) as Ack
}

export function applyTideSeriesUpdate(
  payload: Record<string, unknown> | null | undefined,
  pinia?: Pinia,
): void {
  if (!payload || typeof payload !== 'object') return
  const selfId = useGameStore(pinia).state.player_id || ''
  useTideSeriesStore(pinia).applyUpdate(payload, selfId)
}

export function hydrateTideSeriesFromSync(
  payload: Record<string, unknown> | null | undefined,
  pinia?: Pinia,
): void {
  if (!payload || typeof payload !== 'object') return
  const flag = payload.tide_series
  const nested = payload.tide_series_state
  if (flag === undefined && nested === undefined && !('restrictions_in_effect' in payload)) return
  const store = useTideSeriesStore(pinia)
  const selfId = useGameStore(pinia).state.player_id || asString(payload.player_id)
  store.hydrateFromSync(nested, flag, selfId)
  // 下一局 game_state 可能只在顶层带 restrictions_in_effect（id 列表）
  if (Array.isArray(payload.restrictions_in_effect)) {
    store.applyUpdate({
      enabled: true,
      phase: store.state.phase === 'idle' ? 'playing' : store.state.phase,
      restrictions_in_effect: payload.restrictions_in_effect,
    }, selfId)
  }
}


/** 局间结束后服务端已 placing_ships，但结算页不会自己跳布船。 */
export function shouldAdvanceTideSeriesToPlacement(opts: {
  routeName: unknown
  gameState: string
  tideEnabled: boolean
}): boolean {
  if (!opts.tideEnabled) return false
  if (opts.gameState !== 'placing_ships') return false
  return opts.routeName === 'game-over'
}

/**
 * 潮汐连战下一局开始：若还停在 /game-over，统一 replace 到 placement。
 * 在 settlement game_state/room_sync 与 tide_series_update 后调用；幂等。
 */
export function maybeAdvanceTideSeriesToPlacement(pinia?: Pinia): boolean {
  const game = useGameStore(pinia)
  const tide = useTideSeriesStore(pinia)
  const routeName = router.currentRoute.value.name
  if (!shouldAdvanceTideSeriesToPlacement({
    routeName,
    gameState: String(game.state.state || ''),
    tideEnabled: Boolean(tide.state.enabled),
  })) {
    return false
  }
  usePlacementStore(pinia).reset()
  useHomeStore(pinia).placementHandled()
  useHomeStore(pinia).clearMatchFound()
  void router.replace({ name: 'placement' })
  return true
}

export function installTideSeriesListener(socket: TypedSocket, pinia?: Pinia): () => void {
  return socket.on(TIDE_SERIES_UPDATE_EVENT, (payload) => {
    applyTideSeriesUpdate(payload, pinia)
    maybeAdvanceTideSeriesToPlacement(pinia)
  })
}

export async function emitTideSelectRestriction(
  socket: TypedSocket,
  restrictionId: TideRestrictionId,
  pinia?: Pinia,
): Promise<Ack> {
  const store = useTideSeriesStore(pinia)
  store.setPending('select_restriction')
  store.setError('')
  store.optimisticSelectRestriction(restrictionId)
  try {
    const ack = asAck(await socket.emitEvent(
      TIDE_SERIES_INBOUND.selectRestriction as InboundEvent,
      { ...identity(pinia), restriction_id: restrictionId },
    ))
    if (ack.status !== 'success') store.setError(ack.message || '选择限制失败')
    return ack
  } catch (error) {
    const message = error instanceof Error ? error.message : '选择限制失败'
    store.setError(message)
    return { status: 'error', message, data: null } as Ack
  } finally {
    store.setPending(null)
  }
}

export async function emitTideConfirmRestriction(
  socket: TypedSocket,
  pinia?: Pinia,
): Promise<Ack> {
  const store = useTideSeriesStore(pinia)
  store.setPending('confirm_restriction')
  store.setError('')
  store.optimisticConfirmRestriction()
  try {
    const payload: Record<string, unknown> = { ...identity(pinia) }
    if (store.state.my_restriction_selected) payload.restriction_id = store.state.my_restriction_selected
    const ack = asAck(await socket.emitEvent(
      TIDE_SERIES_INBOUND.confirmRestriction as InboundEvent,
      payload,
    ))
    if (ack.status !== 'success') store.setError(ack.message || '确认限制失败')
    return ack
  } catch (error) {
    const message = error instanceof Error ? error.message : '确认限制失败'
    store.setError(message)
    return { status: 'error', message, data: null } as Ack
  } finally {
    store.setPending(null)
  }
}

export async function emitTideSelectCommander(
  socket: TypedSocket,
  commanderId: string | null,
  commanderName = '',
  pinia?: Pinia,
): Promise<Ack> {
  const store = useTideSeriesStore(pinia)
  store.setPending('select_commander')
  store.setError('')
  store.optimisticSelectCommander(commanderId, commanderName)
  try {
    const payload: Record<string, unknown> = {
      ...identity(pinia),
      commander_id: commanderId,
    }
    const ack = asAck(await socket.emitEvent(
      TIDE_SERIES_INBOUND.selectCommander as InboundEvent,
      payload,
    ))
    if (ack.status !== 'success') store.setError(ack.message || '选择指挥官失败')
    return ack
  } catch (error) {
    const message = error instanceof Error ? error.message : '选择指挥官失败'
    store.setError(message)
    return { status: 'error', message, data: null } as Ack
  } finally {
    store.setPending(null)
  }
}

export async function emitTideConfirmCommander(
  socket: TypedSocket,
  pinia?: Pinia,
): Promise<Ack> {
  const store = useTideSeriesStore(pinia)
  store.setPending('confirm_commander')
  store.setError('')
  store.optimisticConfirmCommander()
  try {
    const payload: Record<string, unknown> = { ...identity(pinia) }
    const id = store.state.my_commander?.commander_id
    if (id) payload.commander_id = id
    const ack = asAck(await socket.emitEvent(
      TIDE_SERIES_INBOUND.confirmCommander as InboundEvent,
      payload,
    ))
    if (ack.status !== 'success') store.setError(ack.message || '确认指挥官失败')
    return ack
  } catch (error) {
    const message = error instanceof Error ? error.message : '确认指挥官失败'
    store.setError(message)
    return { status: 'error', message, data: null } as Ack
  } finally {
    store.setPending(null)
  }
}
