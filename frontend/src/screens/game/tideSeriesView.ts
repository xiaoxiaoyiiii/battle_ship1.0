import {
  EMPTY_TIDE_SERIES_STATE,
  TIDE_RESTRICTION_CATALOG,
  TIDE_RESTRICTION_IDS,
  type TideRestrictionId,
  type TideRestrictionInfo,
  type TideSeriesCommanderSide,
  type TideSeriesPhase,
  type TideSeriesReward,
  type TideSeriesScore,
  type TideSeriesState,
} from '../../stores/tideSeriesTypes'

const PHASES = new Set<TideSeriesPhase>([
  'idle',
  'playing',
  'pick_restriction',
  'reveal_restriction',
  'pick_commander',
  'series_over',
])

const ID_SET = new Set<string>(TIDE_RESTRICTION_IDS)

function asObject(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function asNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function asBool(value: unknown): boolean {
  return value === true
}

export function catalogById(id: string): TideRestrictionInfo | null {
  return TIDE_RESTRICTION_CATALOG.find((item) => item.id === id) ?? null
}

export function normalizeRestrictionId(value: unknown): TideRestrictionId | null {
  const id = asString(value)
  return ID_SET.has(id) ? (id as TideRestrictionId) : null
}

export function parseRestrictionInfo(value: unknown): TideRestrictionInfo | null {
  const obj = asObject(value)
  if (!obj) {
    const id = normalizeRestrictionId(value)
    return id ? catalogById(id) : null
  }
  const id = normalizeRestrictionId(obj.id ?? obj.restriction_id)
  if (!id) return null
  const fallback = catalogById(id)!
  return {
    id,
    name: asString(obj.name) || fallback.name,
    summary: asString(obj.summary) || asString(obj.description) || fallback.summary,
  }
}

function parseRestrictionList(value: unknown): TideRestrictionInfo[] {
  if (!Array.isArray(value)) return [...TIDE_RESTRICTION_CATALOG]
  const out: TideRestrictionInfo[] = []
  for (const item of value) {
    const parsed = parseRestrictionInfo(item)
    if (parsed) out.push(parsed)
  }
  return out.length ? out : [...TIDE_RESTRICTION_CATALOG]
}

/** Ash: restrictions_in_effect 是去重后的 id 列表。 */
function parseEffectList(value: unknown): TideRestrictionInfo[] {
  if (!Array.isArray(value)) return []
  const out: TideRestrictionInfo[] = []
  for (const item of value) {
    const parsed = parseRestrictionInfo(item)
    if (parsed && !out.some((row) => row.id === parsed.id)) out.push(parsed)
  }
  return out
}

function parsePhase(value: unknown, fallback: TideSeriesPhase): TideSeriesPhase {
  const phase = asString(value) as TideSeriesPhase
  return PHASES.has(phase) ? phase : fallback
}

/**
 * Ash score 是 { [player_id]: number }。用 selfPlayerId 拆成 self/opponent。
 * 若已是 {self,opponent} 形状则直接用。
 */
export function parseScore(
  value: unknown,
  selfPlayerId: string,
  fallback: TideSeriesScore,
): TideSeriesScore {
  const obj = asObject(value)
  if (!obj) return { ...fallback }
  if ('self' in obj || 'opponent' in obj) {
    return {
      self: asNumber(obj.self) ?? fallback.self,
      opponent: asNumber(obj.opponent) ?? fallback.opponent,
    }
  }
  const entries = Object.entries(obj)
  if (!entries.length) return { ...fallback }
  if (selfPlayerId && selfPlayerId in obj) {
    const self = asNumber(obj[selfPlayerId]) ?? 0
    let opponent = 0
    for (const [key, raw] of entries) {
      if (key !== selfPlayerId) {
        opponent = asNumber(raw) ?? 0
        break
      }
    }
    return { self, opponent }
  }
  // 尚无本人 id：按插入顺序取前两个，避免把未知 mode 吞掉成 0:0 误导。
  const nums = entries.map(([, raw]) => asNumber(raw) ?? 0)
  return { self: nums[0] ?? fallback.self, opponent: nums[1] ?? fallback.opponent }
}

function parseReward(value: unknown): TideSeriesReward | null {
  const obj = asObject(value)
  if (!obj) return null
  const granted = asNumber(obj.granted ?? obj.badges_awarded ?? obj.extra_badges ?? obj.badges)
  const requested = asNumber(obj.requested)
  const capped = obj.capped === true || obj.badges_capped === true || obj.daily_cap_hit === true
    || (granted != null && requested != null && granted < requested)
  const skipped = asString(obj.skipped_reason)
  let note = asString(obj.note) || asString(obj.message)
  if (!note && skipped) note = skipped
  return {
    badges_awarded: granted ?? 0,
    badges_capped: capped,
    note,
  }
}

function parseCommanderSide(value: unknown): TideSeriesCommanderSide | null {
  if (value == null) return null
  if (typeof value === 'string') {
    return { commander_id: value || null, commander_name: '', confirmed: false, hidden: false }
  }
  const obj = asObject(value)
  if (!obj) return null
  return {
    commander_id: asString(obj.commander_id) || null,
    commander_name: asString(obj.commander_name) || asString(obj.name),
    confirmed: asBool(obj.confirmed),
    hidden: obj.commander_id == null && obj.hidden === true,
  }
}

/** revealed_restrictions: Ash 为 { [player_id]: restriction_id } */
export function parseRevealedMap(
  value: unknown,
  selfPlayerId: string,
): { mine: TideRestrictionId | null; opponent: TideRestrictionId | null; all: TideRestrictionId[] } {
  const obj = asObject(value)
  if (!obj) return { mine: null, opponent: null, all: [] }
  const all: TideRestrictionId[] = []
  let mine: TideRestrictionId | null = null
  let opponent: TideRestrictionId | null = null
  for (const [pid, raw] of Object.entries(obj)) {
    const id = normalizeRestrictionId(raw)
    if (!id) continue
    if (!all.includes(id)) all.push(id)
    if (selfPlayerId && pid === selfPlayerId) mine = id
    else if (!opponent) opponent = id
  }
  return { mine, opponent, all }
}

export interface ParseTideOptions {
  selfPlayerId?: string
}

/**
 * 解析 tide_series_update / game_state.tide_series（Ash public_payload）。
 */
export function parseTideSeriesState(
  payload: unknown,
  previous: TideSeriesState = EMPTY_TIDE_SERIES_STATE,
  options: ParseTideOptions = {},
): TideSeriesState | null {
  const obj = asObject(payload)
  if (!obj) return null

  const selfPlayerId = options.selfPlayerId || ''
  const available = 'available_restrictions' in obj
    ? parseRestrictionList(obj.available_restrictions)
    : previous.available_restrictions

  const revealed = parseRevealedMap(obj.revealed_restrictions, selfPlayerId)

  let inEffect: TideRestrictionInfo[]
  if ('restrictions_in_effect' in obj) {
    inEffect = Array.isArray(obj.restrictions_in_effect)
      ? parseEffectList(obj.restrictions_in_effect)
      : previous.restrictions_in_effect
  } else {
    inEffect = previous.restrictions_in_effect
  }

  const mySelected = 'my_restriction_selected' in obj
    ? normalizeRestrictionId(obj.my_restriction_selected)
    : previous.my_restriction_selected
  const myConfirmed = 'my_restriction_confirmed' in obj
    ? asBool(obj.my_restriction_confirmed)
    : previous.my_restriction_confirmed

  let myCommander = previous.my_commander
  if ('my_commander_selected' in obj || 'my_commander_confirmed' in obj) {
    myCommander = {
      commander_id: asString(obj.my_commander_selected) || null,
      commander_name: previous.my_commander?.commander_name || '',
      confirmed: 'my_commander_confirmed' in obj
        ? asBool(obj.my_commander_confirmed)
        : Boolean(previous.my_commander?.confirmed),
      hidden: false,
    }
  } else if ('my_commander' in obj) {
    myCommander = parseCommanderSide(obj.my_commander)
  }

  let oppCommander = previous.opponent_commander
  const commanders = asObject(obj.commanders)
  if (commanders && selfPlayerId) {
    for (const [pid, raw] of Object.entries(commanders)) {
      if (pid === selfPlayerId) {
        const side = parseCommanderSide(raw)
        if (side) {
          myCommander = {
            ...side,
            confirmed: myCommander?.confirmed || side.confirmed,
            commander_name: myCommander?.commander_name || side.commander_name,
          }
        }
      } else {
        oppCommander = parseCommanderSide(raw)
      }
    }
  } else if ('opponent_commander' in obj) {
    oppCommander = parseCommanderSide(obj.opponent_commander)
  }

  const deadline = asNumber(obj.deadline_ts ?? obj.deadline)
  let remaining = asNumber(obj.remaining_ms)
  if (remaining == null) {
    const seconds = asNumber(obj.seconds_remaining ?? obj.remaining_seconds)
    remaining = seconds == null ? null : seconds * 1000
  }

  const winnerId = asString(obj.series_winner_id ?? obj.winner_player_id) || null

  return {
    enabled: obj.enabled === false ? false : true,
    series_id: asString(obj.series_id) || previous.series_id,
    game_index: asNumber(obj.game_index) ?? previous.game_index,
    phase: parsePhase(obj.phase, previous.phase === 'idle' ? 'playing' : previous.phase),
    score: parseScore(obj.score, selfPlayerId, previous.score),
    deadline_ts: deadline,
    remaining_ms: remaining ?? previous.remaining_ms,
    available_restrictions: available,
    my_restriction_selected: mySelected ?? revealed.mine,
    my_restriction_confirmed: myConfirmed,
    opponent_restriction_selected: revealed.opponent,
    opponent_restriction_confirmed: Boolean(revealed.opponent),
    restrictions_revealed: revealed.all.length ? revealed.all : previous.restrictions_revealed,
    restrictions_in_effect: inEffect,
    my_commander: myCommander,
    opponent_commander: oppCommander,
    winner_seat: previous.winner_seat,
    winner_player_id: winnerId ?? previous.winner_player_id,
    series_reward: 'series_reward' in obj ? parseReward(obj.series_reward) : previous.series_reward,
  }
}

/** deadline_ts：Ash 用 time.time() 秒；>=1e12 当 ms。seconds_remaining / remaining_ms 作回退。 */
export function remainingMsUntil(
  deadlineTs: number | null | undefined,
  remainingMs: number | null | undefined,
  receivedAt: number,
  now: number,
): number {
  if (typeof deadlineTs === 'number' && Number.isFinite(deadlineTs) && deadlineTs > 0) {
    const abs = deadlineTs >= 1e12 ? deadlineTs : deadlineTs * 1000
    return Math.max(0, abs - now)
  }
  if (typeof remainingMs === 'number' && Number.isFinite(remainingMs) && receivedAt > 0) {
    return Math.max(0, remainingMs - (now - receivedAt))
  }
  return 0
}

export function formatCountdown(ms: number): string {
  return String(Math.max(0, Math.ceil(ms / 1000)))
}

export function scoreText(score: TideSeriesScore): string {
  return `${score.self} : ${score.opponent}`
}

/**
 * Ash: 局间 game_index 仍是刚结束局序号；_start_next_game 才 +1。
 * 局间文案应对齐「即将开始的下一局」。
 */
export function upcomingGameIndex(phase: TideSeriesPhase, gameIndex: number): number {
  const idx = Math.max(1, Number.isFinite(gameIndex) ? gameIndex : 1)
  if (
    phase === 'pick_restriction'
    || phase === 'reveal_restriction'
    || phase === 'pick_commander'
  ) {
    return idx + 1
  }
  return idx
}

export function phaseTitle(phase: TideSeriesPhase, gameIndex: number): string {
  const n = upcomingGameIndex(phase, gameIndex)

  switch (phase) {
    case 'pick_restriction':
      return `暗选限制 · 第 ${n} 局前`
    case 'reveal_restriction':
      return `限制亮出 · 第 ${n} 局`
    case 'pick_commander':
      return `更换指挥官 · 第 ${n} 局`
    case 'series_over':
      return '系列结束'
    case 'playing':
      return `潮汐连战 · 第 ${n} 局`
    default:
      return '潮汐连战'
  }
}

export function tideSeriesReducedMotion(uiMotion: string | undefined | null): boolean {
  if (uiMotion === 'reduced') return true
  if (typeof window !== 'undefined' && window.matchMedia) {
    try {
      return window.matchMedia('(prefers-reduced-motion: reduce)').matches
    } catch {
      return false
    }
  }
  return false
}
