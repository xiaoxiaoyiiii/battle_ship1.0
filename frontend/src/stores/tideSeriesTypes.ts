/** 潮汐连战前端类型，字段与 bridge CONTRACT.md 对齐。 */

export type TideSeriesPhase =
  | 'idle'
  | 'playing'
  | 'pick_restriction'
  | 'reveal_restriction'
  | 'pick_commander'
  | 'series_over'

export type TideRestrictionId =
  | 'reduced_draw'
  | 'commander_lock'
  | 'no_malfunction'
  | 'shallow_chain'
  | 'no_ship_return'
  | 'opening_reveal'

export interface TideRestrictionInfo {
  id: TideRestrictionId
  name: string
  summary: string
}

/** 协议稳定的 6 条限制；服务端 available_restrictions 可覆盖文案。 */
export const TIDE_RESTRICTION_CATALOG: readonly TideRestrictionInfo[] = [
  { id: 'reduced_draw', name: '减员补给', summary: '双方准备阶段抽牌数 -1，最低 0。' },
  { id: 'commander_lock', name: '将令搁置', summary: '本局不能发动指挥官主动技能；被动仍生效。' },
  { id: 'no_malfunction', name: '失灵禁令', summary: '本局牌堆移除全部「失灵！」，无法获得或使用。' },
  { id: 'shallow_chain', name: '浅层连锁', summary: '一条连锁最多 2 环，第 3 环不能入链。' },
  { id: 'no_ship_return', name: '停航回港', summary: '击沉舰回场结算无效，已付代价不退。' },
  { id: 'opening_reveal', name: '开局暴露', summary: '布船后猜拳前，双方各随机公开一艘隐藏己舰。' },
] as const

export const TIDE_RESTRICTION_IDS: readonly TideRestrictionId[] = TIDE_RESTRICTION_CATALOG.map(
  (item) => item.id,
) as TideRestrictionId[]

export interface TideSeriesScore {
  self: number
  opponent: number
}

export interface TideSeriesCommanderSide {
  commander_id: string | null
  commander_name: string
  confirmed?: boolean
  /** 亮出前可能对对方隐藏 */
  hidden?: boolean
}

export interface TideSeriesReward {
  badges_awarded: number
  badges_capped: boolean
  note: string
}

export interface TideSeriesState {
  enabled: boolean
  series_id: string
  game_index: number
  phase: TideSeriesPhase
  score: TideSeriesScore
  deadline_ts: number | null
  remaining_ms: number | null
  available_restrictions: TideRestrictionInfo[]
  my_restriction_selected: TideRestrictionId | null
  my_restriction_confirmed: boolean
  opponent_restriction_selected: TideRestrictionId | null
  opponent_restriction_confirmed: boolean
  restrictions_revealed: TideRestrictionId[]
  restrictions_in_effect: TideRestrictionInfo[]
  my_commander: TideSeriesCommanderSide | null
  opponent_commander: TideSeriesCommanderSide | null
  winner_seat: string | null
  winner_player_id: string | null
  series_reward: TideSeriesReward | null
}

export const EMPTY_TIDE_SERIES_STATE: TideSeriesState = {
  enabled: false,
  series_id: '',
  game_index: 1,
  phase: 'idle',
  score: { self: 0, opponent: 0 },
  deadline_ts: null,
  remaining_ms: null,
  available_restrictions: [...TIDE_RESTRICTION_CATALOG],
  my_restriction_selected: null,
  my_restriction_confirmed: false,
  opponent_restriction_selected: null,
  opponent_restriction_confirmed: false,
  restrictions_revealed: [],
  restrictions_in_effect: [],
  my_commander: null,
  opponent_commander: null,
  winner_seat: null,
  winner_player_id: null,
  series_reward: null,
}
