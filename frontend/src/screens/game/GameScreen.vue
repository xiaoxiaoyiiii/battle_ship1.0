<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import BoardPanel from './BoardPanel.vue'
import BoardTargetWindow from './BoardTargetWindow.vue'
import { createBoardTargetPositions, type BoardTargetSide } from './boardTargetPosition'
import MobileCardReader from './MobileCardReader.vue'
import AppOverlay from '../../components/AppOverlay.vue'
import MutationList from '../../components/MutationList.vue'
import StatusMonitor from './StatusMonitor.vue'
import EffectMonitor from './EffectMonitor.vue'
import MysteryTechBadges from './MysteryTechBadges.vue'
import { useAdaptiveGameLayout } from './useAdaptiveGameLayout'
import { useHandFan } from './useHandFan'
import { useFloatingDrag } from './useFloatingDrag'
import PlayerCardDialog from './PlayerCardDialog.vue'
import PapalDiscardPicker from './PapalDiscardPicker.vue'
import AvatarStack from '../../components/AvatarStack.vue'
import MagicPlacementPanel from './MagicPlacementPanel.vue'
import { useMagicPlacement } from './useMagicPlacement'
import { useMysteryTechTargeting } from './useMysteryTechTargeting'
import MagicChoicePanel from './MagicChoicePanel.vue'
import MagicDiscardPanel from './MagicDiscardPanel.vue'
import PhasePriorityPrompt from './PhasePriorityPrompt.vue'
import ChainAnimationOverlay from './ChainAnimationOverlay.vue'
import CardDrawAnimation from './CardDrawAnimation.vue'
import CardEffectOverlay from './CardEffectOverlay.vue'
import CommanderHudBar from '../../components/commander/CommanderHudBar.vue'
import CommanderSkillCard from '../../components/commander/CommanderSkillCard.vue'
import CommanderSkillIcon from '../../components/commander/CommanderSkillIcon.vue'
import { useCommanderBattleCues } from './useCommanderBattleCues'
import { useCommandersStore } from '../../stores/commanders'
import { useCardEffectsStore } from '../../stores/cardEffects'
import { useCardDrawStore } from '../../stores/cardDraw'
import { useChainAnimationStore } from '../../stores/chainAnimation'
import { CARDS } from '../../cards/cardData'
import { usePlayerCards } from './usePlayerCards'
import { acquireBattleChannel, battleActionPending, getBattleSocket, refreshMagicState, sendBattleEvent, syncHand } from '../../realtime/battle'
import { acquireMatchChannel } from '../../realtime/match'
import { normalizeSkinId, resolveCardArtUrl } from '../../cards/skinArt'
import CardFaceArt from '../../cards/CardFaceArt.vue'
import { useCollectionStore } from '../../stores/collection'
import { masteryClass } from '../collection/model'

const cardCollection = useCollectionStore()
onMounted(() => { void cardCollection.load() })
const ownMastery = (name:string):string => masteryClass(cardCollection.data?.cards.find(c=>c.name===name)?.selected_tier)
const ownSkinId = (name:string):string | null => normalizeSkinId(cardCollection.data?.cards.find(c=>c.name===name)?.selected_skin)
const ownCardArt = (name:string):string | null => resolveCardArtUrl(name, ownSkinId(name))
const chainArt = (item:{ name: string; skinId?: string | null }):string | null => resolveCardArtUrl(item.name, item.skinId)
import { useAuthStore } from '../../stores/auth'
import { useGameStore } from '../../stores/game'
import { useMatchStore, type ChainWindowState } from '../../stores/match'
import { useResultStore } from '../../stores/result'
import { useUiStore } from '../../stores/ui'
import { useAudioStore } from '../../stores/audio'
import { mergeChatTimeline } from './chatTimeline'
import { turnClockView } from './turnClock'
import {
  areaFromAnchor,
  areaCells,
  areaSelectionLabel,
  actionWaitReason,
  buildOpponentBoard,
  buildSelfBoard,
  cardDisabledReason,
  cardSpeed,
  cardTestId,
  cardIdentity,
  chainCardTestId,
  chainItems,
  continuousLine,
  effectBadgeList,
  frozenAreaCells,
  hitCount,
  isMyTurn,
  lineFromCell,
  modeLabel,
  opponentId,
  phaseLabel,
  playRefusalReason,
  remainingShipText,
  speedGems,
  targetDescriptor,
  turnText,
  type CardLike,
  type PublicChainPreview,
  type Point,
  type TargetDescriptor,
  type PendingPickLike,
  type PlayabilityContext,
  type FrozenAreaLike,
} from './view'

/**
 * Ticket #47: the game HUD.
 *
 * One main board (the opponent sea — the only place a turn is spent), a status
 * band carrying the server-owned turn clock, a readable hand with an explicit
 * detail / use / cancel loop, one target banner, one chain overlay, and
 * drawers for the log, chat and piles. Refusals go through the global notice
 * queue so every click says why in player language.
 *
 * The screen still formats server values only: it never recomputes attack
 * counts, ship survival or card legality.
 */
const router = useRouter()
const auth = useAuthStore()
const game = useGameStore()
const match = useMatchStore()
const result = useResultStore()
const ui = useUiStore()
const commanders = useCommandersStore()
const chainAnimation = useChainAnimationStore()
const cardEffects = useCardEffectsStore()
const {
  request: placementRequest, active: placementOpen, kind: placementKind, title: placementTitle,
  hint: placementHint, selected: placementSelected, selectedKeys: placementSelectedKeys,
  legalKeys: placementLegalKeys, busy: placementBusy, error: placementError,
  choose: choosePlacement, submit: submitPlacement,
} = useMagicPlacement()

// 神秘科技结算瞄准：直接在下方真实战斗棋盘上点格 / 选舰，与魔法卡共用 BoardPanel 点击通路。
const mysteryTarget = useMysteryTechTargeting()
const {
  active: mtActive, board: mtBoard, title: mtTitle, hint: mtHint, progress: mtProgress,
  legalKeys: mtLegalKeys, selectedKeys: mtSelectedKeys, previewKeys: mtPreviewKeys,
  selectionKind: mtSelectionKind, selectionTone: mtSelectionTone, ships: mtShips,
  canConfirm: mtCanConfirm, submitting: mtSubmitting, error: mtError, seconds: mtSeconds, urgent: mtUrgent,
  techName: mtTechName,
} = mysteryTarget

let releaseChannel: (() => void) | null = null
let releaseMatchChannel: (() => void) | null = null
let ticker: number | null = null
const now = ref(Date.now())
const liveText = ref('')
/** Last refusal, rendered in a stable receipt element for 6s (#50 hook). */

const state = computed(() => game.state)
const cardDraw = useCardDrawStore()
const hand = computed<CardLike[]>(() => {
  const cards = Array.isArray(state.value.hand) ? state.value.hand as unknown as CardLike[] : []
  const arrivals = cardDraw.queue.filter(item => item.room === state.value.room_id && item.player === state.value.player_id && !item.discard)
  return arrivals.length ? cards.slice(0, Math.min(cards.length, ...arrivals.map(item => item.index))) : cards
})
const selfName = computed(() => state.value.player_name || '你')
const opponentName = computed(() => state.value.opponent_name || '对手')
const myTurn = computed(() => isMyTurn(state.value))
const phaseText = computed(() => phaseLabel(state.value.current_phase))
const modeText = computed(() => modeLabel(Boolean(state.value.ranked), state.value.mode))
const fieldMagic = computed(() => state.value.field_magic || '无')
const hasRoom = computed(() => Boolean(state.value.room_id))
const turnLabel = computed(() => turnText(state.value, selfName.value, opponentName.value))

// ---- status band -----------------------------------------------------------
const clock = computed(() =>
  turnClockView(state.value.turn_deadline, state.value.turn_timeout_seconds, now.value),
)
const turnOrderText = computed(() => {
  const order = Array.isArray(state.value.attack_order) ? state.value.attack_order : []
  if (!order.length) return ''
  if (order[0] === state.value.player_id) return '你先手'
  return '对手先手'
})
const connectionText = computed(() => (ui.connection === 'online' ? '已连接' : '重连中…'))

// ---- hand selection --------------------------------------------------------
const selectedCardIndex = ref(-1)
const hoveredCardIndex = ref(-1)
const hoveredCard = computed(() => hoveredCardIndex.value >= 0 ? hand.value[hoveredCardIndex.value] ?? null : null)
let hoverCloseTimer = 0
function showCardPreview(index: number): void { window.clearTimeout(hoverCloseTimer); hoveredCardIndex.value = index }
function hideCardPreview(): void { window.clearTimeout(hoverCloseTimer); hoverCloseTimer = window.setTimeout(() => { hoveredCardIndex.value = -1 }, 90) }
const selectedCardKey = ref('')
const detailOpen = computed(() => selectedCardIndex.value >= 0)

const shieldPicks = ref<number[]>([])
const shieldSubmitting = ref(false)
const shieldError = ref('')
const shieldOpen = computed(() => Boolean(match.shieldChoice) && !match.pickRequest && !placementOpen.value)
const shieldSelectedKeys = computed<string[]>(() => {
  const ships = Array.isArray(state.value.ships) ? state.value.ships : []
  const keys: string[] = []
  for (const index of shieldPicks.value) {
    const ship = ships[index]
    for (const position of Array.isArray(ship?.positions) ? ship.positions : []) {
      keys.push(position.x + '-' + position.y)
    }
  }
  return keys
})

interface SelectionState {
  chainWindow?: ChainWindowState
  priorityToken?: number
  card: CardLike
  index: number
  descriptor: TargetDescriptor
  board: 'self' | 'opponent' | null
  anchor: Point | null
  lineDir: 'row' | 'col'
  picks: Point[]
  effectChoice: number | null
  error: string
}

const selection = ref<SelectionState | null>(null)

type CommanderSkillOpportunity =
  | { kind: 'active'; phase: string | null; round: number }
  | { kind: 'priority'; token: number }
  | { kind: 'chain'; window: ChainWindowState }

const commanderSacrifice = ref<{
  opportunity: CommanderSkillOpportunity
  roomId: string
  playerId: string
  point: Point | null
  error: string
} | null>(null)
const commanderSacrificeLabel = '弃舰筹谋'
const commanderSacrificeHint = '在自己的海域选择一艘存活战舰。确认后立即牺牲，结算成功才摸两张牌；被无效时战舰也不会退还。'
const commanderLivingShips = computed(() => state.value.ships.filter(ship => ship.alive && ship.positions.length > 0))
const selectedSacrificeShip = computed(() => {
  const point = commanderSacrifice.value?.point
  return point ? commanderLivingShips.value.find(ship => ship.positions.some(cell => cell.x === point.x && cell.y === point.y)) : undefined
})
const commanderSacrificeKeys = computed(() => selectedSacrificeShip.value?.positions.map(point => point.x + '-' + point.y) ?? [])

const mutationDiscard = ref<{ card: CardLike; targets: Record<string, unknown>; isChain: boolean; priorityToken?: number; castIndex: number } | null>(null)
const mutationInfoOpen = ref<'entries' | 'hand' | null>(null)
const mutationHandSignature = computed(() => JSON.stringify(state.value.hand))
watch([mutationHandSignature, () => state.value.room_id, () => state.value.mutations?.extra_discard_required], () => { mutationDiscard.value = null })
watch([() => match.chainWindow?.openedAt, () => state.value.priority_waiting?.token, () => state.value.current_phase], () => {
  const pending = mutationDiscard.value
  if (pending?.isChain || pending?.priorityToken !== undefined || (pending && state.value.current_phase !== 'preparation')) mutationDiscard.value = null
})

function cancelMutationDiscard(): void { mutationDiscard.value = null }
async function chooseMutationDiscard(index: number): Promise<void> {
  const pending = mutationDiscard.value
  if (!pending || index === pending.castIndex || !state.value.hand[index] || busy.value) return
  mutationDiscard.value = null
  await dispatchCard(pending.card, { ...pending.targets, mutation_discard_index: index }, pending.isChain, pending.priorityToken)
}
const priorityError = ref('')
const priorityCollapsed = ref(false)
const priorityRequest = computed(() =>
  state.value.state === 'attacking' && state.value.priority_waiting?.role === 'responder'
    ? state.value.priority_waiting : null,
)
const priorityRemaining = computed(() => Math.max(0, Math.ceil((Number(priorityRequest.value?.deadline ?? 0) - now.value) / 1000)))
const chainBusy = computed(
  () => Boolean(state.value.chain_waiting) || chainItems(state.value.chain).length > 0 || cardEffects.busy,
)
const pendingPick = computed<PendingPickLike | null>(() => {
  if (match.pickRequest) {
    return { reason: match.pickRequest.reason, message: match.pickRequest.message }
  }
  const fallback = state.value.pending_sacrifice
  if (fallback && typeof fallback === 'object') {
    const record = fallback as Record<string, unknown>
    return { reason: String(record.reason ?? ''), message: String(record.message ?? '') }
  }
  return null
})
const playCtx = computed<PlayabilityContext>(() => ({
  lastAttack: match.lastAttack,
  pendingPick: pendingPick.value,
  chainBusy: chainBusy.value || Boolean(match.chainWindow),
  pending: battleActionPending.value,
  interactionReason: pendingPick.value?.message || (match.shieldChoice ? '请先完成仁王之盾的选船' : ''),
}))
const writeWaitReason = computed(() => actionWaitReason(state.value, 'attack', playCtx.value))

const selfCells = computed(() =>
  buildSelfBoard(state.value, { shieldBroken: match.shieldBrokenSelf, revived: match.revivedSelf }),
)
const opponentCells = computed(() =>
  buildOpponentBoard(state.value, {
    revealed: match.revealed,
    shieldBroken: match.shieldBrokenOpponent,
    revived: match.revivedOpponent,
    actionPending: Boolean(writeWaitReason.value),
  }),
)

/**
 * 紧凑档一次只显示一块棋盘：选目标时必须把可见棋盘切到目标那一侧，
 * 否则用户看得到格子但点的是另一块（原 main 双棋盘不存在这个问题）。
 */
const hoveredTarget = ref<{ x: number; y: number } | null>(null)
function previewTarget(board: 'self' | 'opponent', point: { x: number; y: number } | null) {
  if (mtActive.value) { mysteryTarget.onHover(board, point); return }
  const sel = selection.value
  const expected = sel?.descriptor.kind === 'shenwei' ? sel.board : sel?.descriptor.board ?? 'opponent'
  hoveredTarget.value = sel && board === expected ? point : null
}
watch(() => [selection.value, selection.value?.board], () => { hoveredTarget.value = null })
const previewKeys = computed<string[]>(() => {
  const sel = selection.value
  if (!sel) return []
  const anchor = hoveredTarget.value ?? sel.anchor
  if (!anchor) return []
  const descriptor = sel.descriptor
  if (descriptor.kind === 'area' || descriptor.kind === 'shenwei') {
    return areaCells(areaFromAnchor(anchor.x, anchor.y, descriptor.size ?? 3))
  }
  if (descriptor.kind === 'line') {
    return areaCells(lineFromCell(anchor.x, anchor.y, sel.lineDir))
  }
  return []
})

/** Every cell the open target banner would accept (#47 legal-range highlight). */
const legalKeys = computed<string[]>(() => {
  if (mtActive.value) return mtLegalKeys.value
  if (placementOpen.value) return placementLegalKeys.value
  if (commanderSacrifice.value) return commanderLivingShips.value.flatMap(ship => ship.positions.map(point => point.x + '-' + point.y))
  const sel = selection.value
  if (!sel) {
    return match.pickRequest || shieldOpen.value
      ? selfCells.value.filter(cell => cell.ship && !cell.sunk).map(cell => cell.key)
      : []
  }
  const kind = sel.descriptor.kind
  const mine = selfCells.value
  const theirs = opponentCells.value
  if (kind === 'own_sunken') return mine.filter(cell => cell.sunk || (!cell.ship && cell.hit)).map(cell => cell.key)
  if (kind === 'shenwei') return [...mine, ...theirs].map((cell) => cell.key)
  if (kind === 'single' || kind === 'own_ships') {
    return mine.filter((cell) => cell.ship && !cell.sunk).map((cell) => cell.key)
  }
  const board = sel.descriptor.board === 'self' ? mine : theirs
  return board.filter((cell) => !cell.hole).map((cell) => cell.key)
})

const selectedKeys = computed<string[]>(() =>
  selection.value ? selection.value.picks.map((pick) => pick.x + '-' + pick.y) : [],
)

const canConfirm = computed(() => {
  const sel = selection.value
  if (!sel) return false
  if (sel.error) return false
  const kind = sel.descriptor.kind
  if (kind === 'area' || kind === 'line') return sel.anchor !== null
  if (kind === 'continuous') return continuousLine(sel.picks) !== null
  if (kind === 'single') return sel.picks.length === 1
  if (kind === 'own_ships') return sel.picks.length === (sel.descriptor.count ?? 2) && (sel.card.name !== '神之宣告' || sel.effectChoice !== null)
  if (kind === 'own_sunken') return sel.picks.length >= 1 && sel.picks.length <= (sel.descriptor.count ?? 2)
  if (kind === 'shenwei') return sel.board !== null && sel.anchor !== null
  return false
})

const pickCountText = computed(() => {
  const sel = selection.value
  if (!sel) return '尚未选中'
  const kind = sel.descriptor.kind
  if (kind === 'continuous') return String(sel.picks.length) + ' / ' + String(sel.descriptor.length ?? 6)
  if (kind === 'own_ships' || kind === 'own_sunken') return String(sel.picks.length) + ' / ' + String(sel.descriptor.count ?? 2)
  if (kind === 'single') return sel.picks.length ? '已选中 1 格' : '尚未选中'
  if (kind === 'area' || kind === 'line' || kind === 'shenwei') {
    if (!sel.anchor) return '尚未选中'
    if (kind === 'line') {
      return '第 ' + String((sel.lineDir === 'row' ? sel.anchor.y : sel.anchor.x) + 1) + (sel.lineDir === 'row' ? ' 行' : ' 列')
    }
    return areaSelectionLabel(areaFromAnchor(sel.anchor.x, sel.anchor.y, sel.descriptor.size ?? 3))
  }
  return '尚未选中'
})

const targetTitle = computed(() => {
  const sel = selection.value
  return sel ? '使用「' + sel.card.name + '」：请选择目标' : ''
})

const targetHint = computed(() => {
  const sel = selection.value
  if (!sel) return ''
  const kind = sel.descriptor.kind
  if (kind === 'area') return '在对手海域点击一个格子，确定 ' + String(sel.descriptor.size ?? 3) + '×' + String(sel.descriptor.size ?? 3) + ' 区域的左上角'
  if (kind === 'line') return '选择行或列，再在对手海域点击一个格子'
  if (kind === 'continuous') return '选择 6 个四邻接连通格，可以转弯；再次点击可撤销'
  if (kind === 'single') return '在自己海域点击一艘还活着的战舰'
  if (kind === 'own_ships') return sel.card.name === '神之宣告' ? '在自己海域选择两艘战舰，然后选择要发出的效果' : '在自己海域选择一艘要主动牺牲的战舰，其余战舰将获得无敌'
  if (kind === 'own_sunken') return '选择一艘或两艘仍有残骸的己方沉船原地复活；轰炸或硫磺火焰会摧毁残骸，使战舰永久死亡，无法复活；再次点击可取消选择'
  if (kind === 'shenwei') return '先选择作用棋盘，再点击 3×3 区域的左上角'
  return ''
})

/** A＋D 区域预览：卡牌主题色档位（不引入新视觉体系，只借用既有主题色）。 */
const TARGET_TONES: Record<string, 'freeze' | 'fire' | 'divine' | 'radar'> = {
  '冻结': 'freeze',
  '硫磺火焰': 'fire',
  '轰炸': 'fire',
  '神威！': 'divine',
  '探测雷达': 'radar',
}

const selectionTone = computed(() => {
  const sel = selection.value
  if (!sel) return 'default' as const
  return TARGET_TONES[sel.card.name] ?? ('default' as const)
})

/** 区域类目标画整片轮廓；点船/加盾类保持逐格轻量标记。 */
const selectionKind = computed<'area' | 'line' | 'continuous' | 'ships' | null>(() => {
  if (placementOpen.value || commanderSacrifice.value) return 'ships'
  const sel = selection.value
  if (!sel) {
    if (match.pickRequest || shieldOpen.value) return 'ships'
    return null
  }
  const kind = sel.descriptor.kind
  if (kind === 'area' || kind === 'line' || kind === 'continuous') return kind
  if (kind === 'shenwei') return 'area'
  return 'ships'
})

/** 角落标记：3×3 / 2×2 / 行 6 格 / 已选 n 格。 */
const selectionBadge = computed(() => {
  const sel = selection.value
  if (!sel || !sel.anchor) return ''
  const kind = sel.descriptor.kind
  if (kind === 'area' || kind === 'shenwei') {
    const size = sel.descriptor.size ?? 3
    return String(size) + '×' + String(size)
  }
  if (kind === 'line') return sel.lineDir === 'row' ? '行 6 格' : '列 6 格'
  if (kind === 'continuous') return String(sel.picks.length) + ' 格'
  return ''
})

const chainList = computed(() => chainItems(state.value.chain))
const {
  active: commanderCue, board: commanderBoardCue, skillMatches, attackBuff, extraDraw,
} = useCommanderBattleCues()
const fieldEffectCard = computed(() => {
  const stored = state.value.effect_badges?.field
  if (stored && typeof stored === 'object') return stored as unknown as { name: string; speed?: number; type?: string; description?: string }
  const name = fieldMagic.value && fieldMagic.value !== '无' ? fieldMagic.value : ''
  if (!name) return null
  return CARDS.find((card) => card.name === name) ?? { name }
})
const fieldEffectOwner = computed(() => state.value.effect_badges?.field_owner ?? null)
const canPapalDiscard = computed(() => fieldEffectCard.value?.name === '教皇旨意' && myTurn.value && state.value.current_phase === 'battle')
const selfEffects = computed(() => effectBadgeList(state.value.effect_badges?.self).filter((item) => !item.key.startsWith('mystery_tech:')))
const opponentEffects = computed(() => effectBadgeList(state.value.effect_badges?.opponent).filter((item) => !item.key.startsWith('mystery_tech:')))
const selfMysteryTechs = computed(() => state.value.effect_badges?.self ?? [])
const opponentMysteryTechs = computed(() => state.value.effect_badges?.opponent ?? [])
const frozenMine = computed(() =>
  frozenAreaCells(state.value.frozen_area as unknown as FrozenAreaLike | null, state.value.player_id),
)
const frozenTheirs = computed(() =>
  frozenAreaCells(state.value.frozen_area as unknown as FrozenAreaLike | null, opponentId(state.value)),
)

const hits = computed(() => hitCount(Array.isArray(state.value.attacks) ? state.value.attacks : []))
const shots = computed(() => (Array.isArray(state.value.attacks) ? state.value.attacks.length : 0))
const shipsText = computed(() => remainingShipText(state.value))
const moveOrderLabel = computed(() => {
  const order = Array.isArray(state.value.attack_order) ? state.value.attack_order : []
  if (!state.value.player_id || order.length < 2) return ''
  return order[0] === state.value.player_id ? '先手' : '后手'
})

const chainWindow = computed(() => match.chainWindow)
const remoteTargetPreview = computed<{
  card: string
  board: 'self' | 'opponent'
  shape: PublicChainPreview['shape']
  cells: Point[]
} | null>(() => {
  const chainItem = chainList.value[chainList.value.length - 1]
  const candidate = chainItem?.preview ?? chainWindow.value?.targetPreview ?? null
  if (!candidate) return null
  const caster = chainItem?.caster || chainWindow.value?.caster || ''
  const mine = new Set([state.value.player_id, state.value.player_seat])
  if (!caster || mine.has(caster)) return null

  const card = candidate.card || chainItem?.name || chainWindow.value?.card?.name || ''
  // 轰炸/冻结/硫磺火焰只公开对手（也就是我方）棋盘上的范围；
  // 神威！是唯一例外，选择对方自己的棋盘也公开，便于判断是否失灵。
  if (card === '神威！') {
    return { ...candidate, card, board: candidate.board === 'opponent' ? 'self' : 'opponent' }
  }
  if (!['轰炸', '冻结', '硫磺火焰', '探测雷达'].includes(card) || candidate.board !== 'opponent') return null
  return { ...candidate, card, board: 'self' }
})
const remotePreviewKeys = computed(() => remoteTargetPreview.value?.cells.map((cell) => `${cell.x}-${cell.y}`) ?? [])
const remotePreviewKind = computed<'area' | 'line' | 'continuous' | null>(() => {
  const preview = remoteTargetPreview.value
  if (!preview) return null
  if (preview.shape === 'area') return 'area'
  if (preview.shape === 'line') return 'line'
  if (preview.shape === 'cells' && preview.cells.length > 1) return 'continuous'
  return null
})
const remotePreviewTone = computed<'freeze' | 'fire' | 'divine' | 'radar' | 'default'>(() => {
  const card = remoteTargetPreview.value?.card
  if (card === '冻结') return 'freeze'
  if (card === '轰炸' || card === '硫磺火焰') return 'fire'
  if (card === '神威！') return 'divine'
  if (card === '探测雷达') return 'radar'
  return 'default'
})
const remotePreviewBadge = computed(() => remoteTargetPreview.value ? '对方选择 · ' + remoteTargetPreview.value.card : '')
const boardPreviewKind = computed(() => mtActive.value ? mtSelectionKind.value : selectionKind.value ?? remotePreviewKind.value)
const boardPreviewTone = computed(() => mtActive.value ? mtSelectionTone.value : placementOpen.value || commanderSacrifice.value ? 'default' : selection.value ? selectionTone.value : remotePreviewTone.value)
const boardPreviewBadge = computed(() => mtActive.value ? (mtSelectionKind.value === 'area' ? '神秘科技 · ' + mtTechName.value : '') : placementOpen.value || commanderSacrifice.value ? '' : selection.value ? selectionBadge.value : remotePreviewBadge.value)
/** 两块海域各自的「已选」与选择所属海域；神秘科技瞄准优先，其余沿用魔法卡逻辑。 */
const boardSelectionSide = computed(() => mtActive.value ? mtBoard.value : selection.value ? (selection.value.board || selection.value.descriptor.board || (selection.value.descriptor.kind === 'own_ships' ? 'self' : null)) : 'self')
const selfSelectedKeys = computed(() => {
  if (mtActive.value) return mtBoard.value === 'self' ? mtSelectedKeys.value : []
  if (commanderSacrifice.value) return commanderSacrificeKeys.value
  return placementOpen.value ? placementSelectedKeys.value : (selection.value?.descriptor.board === 'opponent' ? [] : selectedKeys.value).concat(shieldSelectedKeys.value)
})
const opponentSelectedKeys = computed(() => {
  if (mtActive.value) return mtBoard.value === 'opponent' ? mtSelectedKeys.value : []
  return selection.value?.descriptor.board === 'self' ? [] : selectedKeys.value
})
const selfBoardPreviewKeys = computed(() => {
  if (mtActive.value) return mtBoard.value === 'self' ? mtPreviewKeys.value : []
  if (placementOpen.value || commanderSacrifice.value) return []
  if (selection.value) return selection.value.board === 'self' ? previewKeys.value : []
  return remoteTargetPreview.value?.board === 'self' ? remotePreviewKeys.value : []
})
const opponentBoardPreviewKeys = computed(() => {
  if (mtActive.value) return mtBoard.value === 'opponent' ? mtPreviewKeys.value : []
  if (placementOpen.value || commanderSacrifice.value) return []
  if (selection.value) return selection.value.board === 'self' ? [] : previewKeys.value
  return remoteTargetPreview.value?.board === 'opponent' ? remotePreviewKeys.value : []
})
/** 面板被收起（请求还在，倒计时还在跑） */
const chainCollapsed = computed(() => match.chainWindowCollapsed)
// 只有待响应请求使用弹窗；结算中的卡牌始终只展示在右侧竖栏。
const chainHasContent = computed(() => !!chainWindow.value)
const chainPanelOpen = computed(() => chainHasContent.value && !chainCollapsed.value && !commanderSacrifice.value)
const speed3Hand = computed<CardLike[]>(() => chainWindow.value?.speed3Cards ?? [])
const chainRemaining = computed(() => {
  const window = chainWindow.value
  if (!window) return 0
  return Math.max(0, Math.ceil(window.countdown - (now.value - window.openedAt) / 1000))
})
// 连锁里「看效果」：悬停/键盘聚焦直接显示；触屏没有 hover，第一次点只看、第二次点才打出。
const canHover = typeof window.matchMedia !== 'function' || window.matchMedia('(hover: hover)').matches
const chainInspect = ref<CardLike | null>(null)
const chainPreviewSource = ref('')
const chainTouchArmed = ref('')
function fullCard(card: { name: string; speed?: number | string; type?: string; description?: string } | null | undefined): CardLike | null {
  if (!card) return null
  const known = CARDS.find((item) => item.name === card.name)
  return {
    ...card,
    speed: card.speed === '' || card.speed === undefined ? (known?.speed ?? '') : card.speed,
    type: card.type || known?.type || '',
    description: card.description || known?.description || '',
  }
}
function inspectChain(card: { name: string; speed?: number | string; type?: string; description?: string } | null | undefined, source = ''): void {
  chainInspect.value = fullCard(card ? { speed: '', type: '', ...card } : null)
  chainPreviewSource.value = source
  if (window.innerHeight <= 520) void nextTick(() => { if (chainBodyEl.value) chainBodyEl.value.scrollTop = 0 })
}
function onChainCardClick(card: CardLike): void {
  if (compact.value || (!canHover && chainTouchArmed.value !== card.name)) {
    chainTouchArmed.value = card.name
    inspectChain(card)
    return
  }
  void respondChain(card)
}
const mobileChainCard = computed(() => fullCard(speed3Hand.value.find(card => card.name === chainTouchArmed.value)))
const mobileChainRead = computed(() => chainPreviewSource.value === 'trigger' ? chainInspect.value : mobileChainCard.value)
watch(
  () => chainWindow.value?.openedAt,
  () => {
    chainInspect.value = null
    chainPreviewSource.value = ''
    chainTouchArmed.value = ''
  },
)
const chainOrderText = computed(() => '第 ' + String(chainList.value.length) + ' 张')
/** 0..1 remaining share of the response window, for the ring (#52). */
const chainProgress = computed(() => {
  const window = chainWindow.value
  if (!window || !(window.countdown > 0)) return 0
  return Math.max(0, Math.min(1, chainRemaining.value / window.countdown))
})

const logs = computed(() => match.logs.slice().reverse())

// 左列日志：main 的日志窗是常驻的，这里取最近十几条，完整历史仍在日志抽屉里。
const gameLogLines = computed(() => match.logs.slice(-14))

const discardCountText = computed(() => (discardCards.value.length ? String(discardCards.value.length) : '—'))
const chatLogEl = ref<HTMLOListElement | null>(null)
/** 手打与快捷语合成一条时间线；两路仍分别入库，这里只负责展示。 */
const chatTimeline = computed(() =>
  mergeChatTimeline(match.chat, match.quickChat, selfName.value, state.value.player_id || ''),
)

// ---- drawers and overlays --------------------------------------------------
const quickChatOpen = ref(false)
/** 快捷语目录按需展开（原 main 的 #quick-chat-btn 在输入行里），默认只留消息与输入。 */
const quickPhrasesOpen = ref(false)
/** 宽屏的聊天浮窗默认常驻；用户点 × 收起后由 HUD 的「聊天」重新打开。 */
const chatDismissed = ref(false)
const logOpen = ref(false)
const moreOpen = ref(false)
const discardOpen = ref(false)
const zoomOpen = ref(false)
const papalChoosing = ref(false)
const papalError = ref('')
const quickChatCatalog = ref<Array<{ id: string; text: string }>>([])
const chatDraft = ref('')
const chatError = ref('')
const CHAT_MAX_LENGTH = 100
const surrenderArmed = ref(false)
const surrenderError = ref('')
const busy = ref(false)

interface QuickChatItem {
  id: string
  text: string
}

// ---- self minimap, ship slots and piles ------------------------------------
// 布局判据移植自原 main 的 static/adaptive_layout.js（宽 >=1200 且高 >=700 才算宽屏）。
const layout = useAdaptiveGameLayout()
const compact = layout.compact

watch(
  () => [chatTimeline.value.length, quickChatOpen.value, chatDismissed.value, compact.value],
  () => {
    void nextTick(() => {
      const node = chatLogEl.value
      if (node) node.scrollTop = node.scrollHeight
    })
  },
)

// 目标海域优先；使用标量依赖，普通 room_sync 不会把手动切换的海域抢回去。
const targetBoard = computed<BoardTargetSide | null>(() => {
  if (mtActive.value) return mtBoard.value
  if (placementOpen.value || commanderSacrifice.value) return 'self'
  const sel = selection.value
  return sel ? sel.descriptor.kind === 'own_ships' ? 'self' : sel.board ?? sel.descriptor.board ?? 'opponent' : null
})
const picking = computed(() => mtActive.value || placementOpen.value || !!commanderSacrifice.value || !!selection.value || !!match.pickRequest || !!match.shieldChoice)
const boardMode = layout.mode
const tight = layout.tight
const dense = layout.dense
const boardSize = layout.boardSize
const gameEl = ref<HTMLElement | null>(null)
const boardTargetPositions = createBoardTargetPositions()
const handWrapEl = ref<HTMLElement | null>(null)
const chatPanelEl = ref<HTMLElement | null>(null)
const chatHeadEl = ref<HTMLElement | null>(null)
// 宽屏保留原 main 的浮动聊天窗（可拖），紧凑档仍用底部抽屉。
// 默认位置对齐原 main：聊天在左上、日志在其下方。
const chatDrag = useFloatingDrag({
  handle: chatHeadEl,
  panel: chatPanelEl,
  initial: { x: 20, y: Math.max(256, Math.round(window.innerHeight * 0.27)) },
  minY: 252,
  storageKey: 'in_game_chat_pos',
})

// 宽屏卡牌详情恢复原 main 的可拖动窗；手机仍是底部 sheet，不挂拖动。
const detailPanelEl = ref<HTMLElement | null>(null)
const detailHeadEl = ref<HTMLElement | null>(null)
const detailDrag = useFloatingDrag({
  handle: detailHeadEl,
  panel: detailPanelEl,
  // 放在左侧聊天/日志栏旁，避开右侧阶段操作，也不压住左侧左上角指挥官窗。
  initial: { x: Math.max(260, Math.min(320, window.innerWidth * .17 + 16)), y: 244 },
  minY: 72,
})

const mtPanelEl = ref<HTMLElement | null>(null)
const mtHeadEl = ref<HTMLElement | null>(null)
const mtDrag = useFloatingDrag({ handle: mtHeadEl, panel: mtPanelEl, initial: { x: 20, y: 252 }, minY: 80 })
const mtPanelStyle = computed(() => ({ left: mtDrag.state.value.x + 'px', top: mtDrag.state.value.y + 'px', maxHeight: compact.value ? undefined : `calc(100dvh - ${mtDrag.state.value.y + 12}px)` }))
// 进入神秘科技瞄准时收起可能残留的魔法卡选格，棋盘只服务一个选择。
watch(mtActive, (on) => { if (on && selection.value) cancelSelection() })
// 宽屏双棋盘：提示条居中盖在「非目标」那块海域上，不遮挡要点的海域；紧凑档停靠在手牌区，不用摆位。
watch([mtActive, mtBoard, compact], async ([on, side, isCompact]) => {
  if (!on || isCompact) return
  await nextTick()
  const other = gameEl.value?.querySelector<HTMLElement>(side === 'self' ? '[data-testid="game-board-opponent"]' : '[data-testid="game-board-self"]')
  const rect = other?.getBoundingClientRect()
  if (!rect || !rect.width) { mtDrag.reset(); return }
  const width = mtPanelEl.value?.offsetWidth ?? 460
  mtDrag.reset({ x: Math.round(rect.left + rect.width / 2 - width / 2), y: 104 })
})
const targetStatus = computed(() => {
  if (canConfirm.value) return '目标已就绪，可以确认使用。'
  if (selection.value?.card.name === '神之宣告') return selection.value.picks.length < 2 ? '先选择两艘己方战舰作为代价。' : '已选好战舰，请再选择一种效果。'
  return '请按提示在高亮的海域中选择目标。'
})
const chainPanelEl = ref<HTMLElement | null>(null)
const chainBodyEl = ref<HTMLElement | null>(null)
const chainHeadEl = ref<HTMLElement | null>(null)
const chainDrag = useFloatingDrag({ handle: chainHeadEl, panel: chainPanelEl, initial: { x: Math.max(12, (window.innerWidth - 600) / 2), y: Math.max(80, (window.innerHeight - 560) / 2) }, minY: 12 })
const chainPanelStyle = computed(() => ({ left: chainDrag.state.value.x + 'px', top: chainDrag.state.value.y + 'px', maxHeight: `calc(100dvh - ${chainDrag.state.value.y + 12}px)` }))

const logPanelEl = ref<HTMLElement | null>(null)
const logHeadEl = ref<HTMLElement | null>(null)
const logCollapsed = ref(false)
const logDrag = useFloatingDrag({
  handle: logHeadEl,
  panel: logPanelEl,
  initial: { x: 20, y: Math.max(520, Math.round(window.innerHeight * 0.56)) },
  minY: 252,
  storageKey: 'game_log_pos',
})

/** 头像来自 /user_stats 的公开资料；拿不到（游客、人机）就退回名字首字，不编造。 */
const selfInitial = computed(() => (selfName.value || '你').slice(0, 1))
const opponentInitial = computed(() => (opponentName.value || '对').slice(0, 1))
const playerCards = usePlayerCards({
  // 局内昵称可能是大厅里随手填的；公开资料只认登录账号的用户名，游客没有
  selfName: computed(() => auth.user?.username || ''),
  opponentName: computed(() => state.value.opponent_name || ''),
  opponentIsAi: computed(() => Boolean(state.value.is_ai_room)),
  opponentRegistered: computed(() => state.value.opponent_registered === true),
})
const brokenAvatars = ref({ self: '', opponent: '' })
const selfAvatarUrl = computed(() =>
  playerCards.selfAvatar.value && brokenAvatars.value.self !== playerCards.selfAvatar.value ? playerCards.selfAvatar.value : '',
)
const opponentAvatarUrl = computed(() =>
  playerCards.opponentAvatar.value && brokenAvatars.value.opponent !== playerCards.opponentAvatar.value
    ? playerCards.opponentAvatar.value
    : '',
)
const selfFrame = computed(() => {
  const value = playerCards.self.value.stats?.frame_id
  return typeof value === 'string' && value ? value : 'none'
})
const opponentFrame = computed(() => {
  const value = playerCards.opponent.value.stats?.frame_id
  return typeof value === 'string' && value ? value : 'none'
})
const playerCardSide = ref<'self' | 'opponent' | null>(null)
const handFan = useHandFan({
  target: handWrapEl,
  count: computed(() => hand.value.length),
  selectedIndex: selectedCardIndex,
  // 只有宽屏才排扇形；紧凑档由 CSS 的 64×92 小卡接管
  enabled: computed(() => !compact.value),
})

/** 标签档只显示一块棋盘；并排/叠放档两块都常驻。 */
const showSelfBoard = computed(() => boardMode.value !== 'tabs' || zoomOpen.value)
const showOpponentBoard = computed(() => !(boardMode.value === 'tabs' && zoomOpen.value))

/** 选格/选船优先，其次跟随正在作用的海域；没有明确目标时按攻击方向展示。 */
function focusBoard(side: 'self' | 'opponent' = myTurn.value ? 'opponent' : 'self'): void {
  if (boardMode.value !== 'tabs') return
  const target = targetBoard.value
    ?? (match.pickRequest || shieldOpen.value || state.value.needs_reset ? 'self' : side)
  zoomOpen.value = target === 'self'
}

// 首帧可能在 RPS 页就已收到攻击者；进入标签档和开始战斗阶段也要重新对准海域。
// 只监听标量，不让普通 room_sync 抢走手动选盘。
watch([
  () => state.value.current_attacker,
  () => state.value.player_id,
  () => state.value.current_phase,
  () => state.value.round,
  boardMode,
], () => {
  if (state.value.current_attacker && state.value.player_id) focusBoard()
}, { immediate: true })
// boardMode 也要监听：瞄准开始于宽屏、随后缩到标签档时，仍要切到目标海域。
watch([targetBoard, () => Boolean(match.pickRequest), shieldOpen, () => state.value.needs_reset, boardMode],
  () => focusBoard(), { immediate: true, flush: 'sync' })
watch(() => match.boardFocus, request => {
  if (request) focusBoard(request.side)
})

watch([detailOpen, quickChatOpen, logOpen, discardOpen, moreOpen], (value, previous) => {
  if (!compact.value) return
  const opened = value.findIndex((open, index) => open && !previous?.[index])
  if (opened < 0) return
  if (opened !== 0) clearCardSelection()
  if (opened !== 1) quickChatOpen.value = false
  if (opened !== 2) logOpen.value = false
  if (opened !== 3) { discardOpen.value = false; discardDetail.value = null }
  if (opened !== 4) moreOpen.value = false
})
watch(picking, active => {
  if (!active || !compact.value) return
  clearCardSelection()
  quickChatOpen.value = logOpen.value = discardOpen.value = moreOpen.value = false
})
watch([() => match.chainWindow, priorityRequest], ([chain, priority]) => {
  if ((!chain && !priority) || !compact.value) return
  clearCardSelection()
  quickChatOpen.value = logOpen.value = discardOpen.value = moreOpen.value = false
})

const shipSlots = computed(() => {
  const ships = Array.isArray(state.value.ships) ? state.value.ships : []
  return ships.slice(0, 6).map((ship, index) => ({
    index,
    alive: ship?.alive !== false,
    frozen: Boolean(ship?.frozen),
    shielded: Boolean(ship?.shield),
  }))
})

const miniMapCells = computed(() => {
  const ships = new Map<string, boolean>()
  for (const ship of Array.isArray(state.value.ships) ? state.value.ships : []) {
    for (const position of Array.isArray(ship?.positions) ? ship.positions : []) {
      ships.set(position.x + '-' + position.y, ship?.alive !== false)
    }
  }
  const shots = new Map<string, boolean>()
  for (const cell of Array.isArray(state.value.opponent_attacks) ? state.value.opponent_attacks : []) {
    if (cell) shots.set(cell.x + '-' + cell.y, Boolean(cell.hit))
  }
  const cells: Array<{ key: string; ship: boolean; hit: boolean; miss: boolean }> = []
  for (let y = 0; y < 6; y += 1) {
    for (let x = 0; x < 6; x += 1) {
      const key = x + '-' + y
      cells.push({ key, ship: ships.get(key) === true, hit: shots.get(key) === true, miss: shots.get(key) === false })
    }
  }
  return cells
})

interface DiscardCard {
  name: string
  speed: number | string
  type: string
  /** 弃牌堆公开条目冻结的皮肤；默认卡面没有该键。 */
  skinId?: string | null
}
const discardCards = ref<DiscardCard[]>([])
const discardError = ref('')
const discardLoading = ref(false)
// 弃牌堆里的悬停预览复用普通手牌的预览层，点击再打开效果详情。
const discardHover = ref<DiscardCard | null>(null)
const discardDetail = ref<DiscardCard | null>(null)
type PreviewCard = { name: string; speed: number | string; type: string; description?: string }
const previewCard = computed<PreviewCard | null>(() => {
  if (discardDetail.value) return null
  const hovered = discardHover.value
  if (hovered) {
    const known = CARDS.find((item) => item.name === hovered.name)
    return {
      name: hovered.name,
      speed: known?.speed ?? hovered.speed ?? 0,
      type: known?.type ?? hovered.type ?? '普通',
      description: known?.description ?? '',
    }
  }
  const card = hoveredCard.value
  if (!card) return null
  return { name: card.name, speed: card.speed, type: card.type, description: card.description }
})
const discardDetailInfo = computed(() => (discardDetail.value ? CARDS.find((item) => item.name === discardDetail.value?.name) ?? null : null))
function showDiscardPreview(card: DiscardCard): void {
  discardHover.value = card
}
function hideDiscardPreview(): void {
  discardHover.value = null
}
function openDiscardDetail(card: DiscardCard): void {
  discardDetail.value = card
}
function closeDiscardDrawer(): void {
  discardOpen.value = false
  discardHover.value = null
  discardDetail.value = null
}

// ---- feedback helpers ------------------------------------------------------
function say(code: string, message: string, next = '', tone: 'info' | 'warning' = 'warning'): void {
  if (['game-not-your-turn', 'game-wrong-phase', 'game-no-attacks', 'game-cannot-fire', 'game-primary-disabled', 'game-card-refused'].includes(code)) {
    ui.notify({ code, message, next, tone, ttl: 2000 })
  }
}

function announce(text: string): void {
  liveText.value = ''
  window.setTimeout(() => {
    liveText.value = text
  }, 30)
}

/** Why a click on the main board cannot fire. Empty string = it can. */
function fireRefusal(): string {
  if (writeWaitReason.value) return writeWaitReason.value
  if (!state.value.player_id) return '对局数据还没到，请稍候。'
  if (state.value.state !== 'attacking') return '对局还没进入战斗。'
  if (state.value.current_phase !== 'battle') return '现在不是战斗阶段，先点主行动进入战斗阶段。'
  if (!myTurn.value) return '还没轮到你，等对手结束这个回合。'
  if (!(state.value.attacks_remaining > 0)) return '本回合没有剩余攻击次数，点主行动进入结束阶段。'
  return ''
}

function refuseFire(reason: string): void {
  const code = !myTurn.value
    ? 'game-not-your-turn'
    : state.value.current_phase !== 'battle'
      ? 'game-wrong-phase'
      : !(state.value.attacks_remaining > 0)
        ? 'game-no-attacks'
        : 'game-cannot-fire'
  say(code, reason, '看状态带里的回合与剩余攻击数。')
}

// ---- the card loop: select -> detail -> use / second click -> target ---------
function clearCardSelection(): void {
  selectedCardIndex.value = -1
  selectedCardKey.value = ''
}

/** The ONE reason function: the card face and the click guard both call it. */
function cardDisabled(card: CardLike): string {
  if (selection.value || commanderSacrifice.value) return '正在选目标：先完成或取消当前选择'
  return cardDisabledReason(card, state.value, playCtx.value)
}

function cardTestIdFor(card: CardLike, index: number): string {
  return cardTestId(card, index, hand.value)
}

function typeLabel(card: CardLike): string {
  return '速阶 ' + String(card.speed) + ' · ' + String(card.type)
}

function onCardClick(index: number): void {
  const card = hand.value[index]
  if (!card) return
  if (selection.value || commanderSacrifice.value) {
    say('game-target-open', '先完成或取消当前的目标选择，再打出另一张卡。')
    return
  }
  const key = cardTestId(card, index, hand.value)
  if (!compact.value && selectedCardIndex.value === index && selectedCardKey.value === key) {
    void playCard(index)
    return
  }
  selectedCardIndex.value = index
  selectedCardKey.value = key
  const disabled = cardDisabledReason(card, state.value, playCtx.value)
  if (disabled) {
    say('game-card-disabled', disabled, '点卡片看限制条件，换个阶段或用别的卡。')
  } else {
    announce('已选中' + card.name + '。点「使用此卡」出牌。')
  }
}

function useSelectedCard(): void {
  const index = selectedCardIndex.value
  if (index < 0) return
  clearCardSelection()
  void playCard(index)
}

async function discardSelectedForAttacks(): Promise<void> {
  if (selectedCardIndex.value < 0) return
  await submitPapalDiscard([selectedCardIndex.value])
}

async function submitPapalDiscard(indices: number[]): Promise<void> {
  if (!canPapalDiscard.value || !indices.length || busy.value || writeWaitReason.value) return
  papalError.value = ''
  busy.value = true
  try {
    const ack = await sendBattleEvent('papal_discard', {
      room_id: state.value.room_id, player_id: state.value.player_id,
      discard_card_indices: indices,
    })
    if (ack.status === 'success') { clearCardSelection(); papalChoosing.value = false }
    else { papalError.value = ack.message || '弃牌失败'; ui.notifyError('game-papal-discard', papalError.value) }
  } catch {
    papalError.value = '连接不稳定，请稍后重试'
    ui.notifyError('game-papal-discard', papalError.value)
  } finally { busy.value = false }
}

function openPapalDiscard(): void {
  if (!canPapalDiscard.value || busy.value || writeWaitReason.value || !hand.value.length) return
  clearCardSelection()
  moreOpen.value = false
  papalError.value = ''
  papalChoosing.value = true
}
watch([canPapalDiscard, writeWaitReason], ([allowed, reason]) => {
  if (!allowed || reason) papalChoosing.value = false
})

function cancelCardSelection(): void {
  if (!detailOpen.value) return
  clearCardSelection()
}

async function playCard(index: number): Promise<void> {
  const card = hand.value[index]
  if (!card) return
  const refusal = playRefusalReason(card, state.value, playCtx.value)
  if (refusal) {
    say('game-card-refused', refusal, '看卡面上的限制说明。')
    clearCardSelection()
    return
  }
  const descriptor = targetDescriptor(card.name)
  if (!descriptor) {
    await dispatchCard(card, {})
    clearCardSelection()
    return
  }
  selection.value = {
    card,
    index,
    descriptor,
    board: descriptor.board ?? null,
    anchor: null,
    lineDir: 'row',
    picks: [],
    effectChoice: null,
    error: '',
  }
  announce('使用' + card.name + '：请选择目标')
  clearCardSelection()
}

async function dispatchCard(card: CardLike, targets: Record<string, unknown>, isChain = false, priorityToken?: number): Promise<void> {
  if (busy.value) return
  const event = priorityToken !== undefined ? 'priority_response' : isChain ? 'chain_response' : 'use_magic_card'
  const refusal = cardDisabledReason(card, state.value, { ...playCtx.value, event })
  if (refusal) { setSelectionError(refusal); say('game-card-refused', refusal); return }
  if (state.value.mutations?.extra_discard_required && !Number.isInteger(targets.mutation_discard_index)) {
    // 服务端以首张同名同速手牌定位发动副本，额外成本不能选中该副本。
    const castIndex = state.value.hand.findIndex(item => item.name === card.name && String(item.speed) === String(card.speed))
    if (castIndex < 0 || state.value.hand.length < 2) { say('game-card-refused', '弃潮祭：至少需要 2 张手牌，才能额外弃置 1 张发动。'); return }
    mutationDiscard.value = { card, targets: { ...targets }, isChain, priorityToken, castIndex }
    return
  }
  // 服务端可能在本次回执前就交回响应权，只能关闭这次实际回答的窗口。
  const answeredWindow = isChain ? match.chainWindow : null
  busy.value = true
  try {
    const ack = await sendBattleEvent(event, {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
      card: { name: card.name, speed: card.speed, type: card.type, description: card.description ?? '' },
      targets,
      ...(isChain ? { chain: true } : {}),
      ...(priorityToken !== undefined ? { respond: true, token: priorityToken } : {}),
    })
    if (ack.status !== 'success') {
      const message = '使用魔法卡失败：' + (ack.message || '未知错误')
      if (selection.value) selection.value.error = ack.message || '服务端未接受目标，请调整后重试'
      if (priorityToken !== undefined) priorityError.value = ack.message || '出牌失败，可在剩余时间内重新选择'
      ui.notifyError('game-card-failed', message)
      return
    }
    selection.value = null
    if (priorityToken !== undefined && state.value.priority_waiting?.token === priorityToken) {
      game.applyServerState({ priority_waiting: null })
    }
    if (isChain && match.chainWindow === answeredWindow) match.closeChainWindow()
    announce('已使用' + card.name)
    if (hand.value.some((item) => cardIdentity(item) === cardIdentity(card))) {
      // Self-healing like the legacy client: the server is authoritative.
      await sendBattleEvent('request_hand_sync', {
        room_id: state.value.room_id,
        player_id: state.value.player_id,
      })
    }
  } catch (error) {
    const message = '使用魔法卡失败：' + String(error)
    ui.notifyError('game-card-failed', message)
  } finally {
    busy.value = false
  }
}

function setSelectionError(message: string): void {
  const sel = selection.value
  if (!sel) return
  sel.error = message
  say('game-target-invalid', message, '按横幅里的提示重新点。')
}

function pickCell(board: 'self' | 'opponent', x: number, y: number): void {
  const sel = selection.value
  if (!sel) return
  const kind = sel.descriptor.kind
  if (kind === 'area' || kind === 'shenwei') {
    if (kind === 'shenwei' && !sel.board) {
      setSelectionError('请先选择目标棋盘（自己或对方）')
      return
    }
    const targetBoard = kind === 'shenwei' ? sel.board : sel.descriptor.board
    const expected = targetBoard === 'self' ? 'self' : 'opponent'
    if (board !== expected) {
      setSelectionError(expected === 'self' ? '请在自己海域选择区域' : '请在对手海域选择区域')
      return
    }
    sel.anchor = { x, y }
    sel.error = ''
    return
  }
  if (kind === 'line') {
    if (board !== 'opponent') {
      setSelectionError('请在对手海域选择行列')
      return
    }
    sel.anchor = { x, y }
    sel.error = ''
    return
  }
  if (kind === 'continuous') {
    if (board !== 'opponent') {
      setSelectionError('请在对手海域选择格子')
      return
    }
    const existing = sel.picks.findIndex((cell) => cell.x === x && cell.y === y)
    if (existing >= 0) sel.picks.splice(existing, 1)
    else if (sel.picks.length < (sel.descriptor.length ?? 6)) sel.picks.push({ x, y })
    sel.error = ''
    return
  }
  if (kind === 'single' || kind === 'own_ships' || kind === 'own_sunken') {
    if (board !== 'self') {
      setSelectionError('请在自己海域选择战舰')
      return
    }
    const cell = selfCells.value.find((item) => item.x === x && item.y === y)
    const valid = cell && (kind === 'own_sunken' ? cell.sunk || (!cell.ship && cell.hit) : cell.ship && !cell.sunk)
    if (!valid) {
      setSelectionError(kind === 'own_sunken' ? '请选择自己已经沉没的战舰' : '请选择一艘还活着的战舰所在的格子')
      return
    }
    if (kind === 'single') {
      sel.picks = [{ x, y }]
      sel.error = ''
      return
    }
    const existing = sel.picks.findIndex((item) => item.x === x && item.y === y)
    if (existing >= 0) sel.picks.splice(existing, 1)
    else if (sel.picks.length < (sel.descriptor.count ?? 2)) sel.picks.push({ x, y })
    sel.error = ''
    return
  }
}

function setLineDir(direction: 'row' | 'col'): void {
  const sel = selection.value
  if (!sel) return
  sel.lineDir = direction
  sel.error = ''
}

function setBoardSide(side: 'self' | 'opponent'): void {
  const sel = selection.value
  if (!sel) return
  sel.board = side
  sel.anchor = null
  sel.error = ''
}

function setEffectChoice(choice: number): void {
  const sel = selection.value
  if (!sel) return
  sel.effectChoice = choice
  sel.error = ''
}

function cancelSelection(): void {
  const sel = selection.value
  selection.value = null
  clearCardSelection()
  if (sel?.chainWindow && match.chainWindow === sel.chainWindow && chainRemaining.value > 0) match.expandChainWindow()
}

function buildTargets(sel: SelectionState): Record<string, unknown> {
  const descriptor = sel.descriptor
  const kind = descriptor.kind
  if (kind === 'area' && sel.anchor) {
    return { board: descriptor.board, target_area: areaFromAnchor(sel.anchor.x, sel.anchor.y, descriptor.size ?? 3) }
  }
  if (kind === 'line' && sel.anchor) {
    return { board: 'opponent', target_line: { type: sel.lineDir, index: sel.lineDir === 'row' ? sel.anchor.y : sel.anchor.x } }
  }
  if (kind === 'continuous') return { board: 'opponent', target_cells: sel.picks }
  if (kind === 'single' && sel.picks.length === 1) {
    const cell = sel.picks[0]
    return { board: 'self', target_area: { x1: cell.x, y1: cell.y, x2: cell.x, y2: cell.y } }
  }
  if (kind === 'own_ships') return { board: 'self', selected_cells: sel.picks, ...(sel.card.name === '神之宣告' ? { effect_choice: sel.effectChoice } : {}) }
  if (kind === 'own_sunken') return { board: 'self', selected_cells: sel.picks }
  if (kind === 'shenwei' && sel.anchor && sel.board) {
    return { board: sel.board, target_area: areaFromAnchor(sel.anchor.x, sel.anchor.y, 3) }
  }
  return {}
}

async function confirmSelection(): Promise<void> {
  const sel = selection.value
  if (!sel) return
  if (!canConfirm.value) {
    // Ticket #53: a native disabled button ate this click silently. The guard
    // now says what is missing instead of doing nothing.
    say('game-target-not-ready', '还不能确认：' + (sel.error || targetHint.value), '按横幅提示先选好目标。')
    return
  }
  if (sel.chainWindow && (match.chainWindow !== sel.chainWindow || Date.now() >= sel.chainWindow.openedAt + sel.chainWindow.countdown * 1000)) return
  if (sel.priorityToken !== undefined && (Number(priorityRequest.value?.token) !== sel.priorityToken || Date.now() >= Number(priorityRequest.value?.deadline))) return
  await dispatchCard(sel.card, buildTargets(sel), Boolean(sel.chainWindow), sel.priorityToken)
}

// ---- board clicks ----------------------------------------------------------
async function fire(x: number, y: number): Promise<void> {
  const refusal = fireRefusal()
  if (refusal) {
    refuseFire(refusal)
    return
  }
  const existing = (Array.isArray(state.value.attacks) ? state.value.attacks : []).some(
    (cell) => cell && cell.x === x && cell.y === y,
  )
  if (existing) {
    say('game-cell-already-shot', '这一格已经打过了，换一格试试。', '已经打过的格子不会再消耗攻击次数。')
    return
  }
  try {
    const ack = await sendBattleEvent('attack', {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
      x,
      y,
    })
    if (ack.status !== 'success') {
      ui.notifyError('game-attack-failed', ack.message || '')
    }
  } catch (error) {
    const message = '攻击失败：' + String(error)
    ui.notifyError('game-attack-failed', message)
  }
}

function onCell(board: 'self' | 'opponent', x: number, y: number): void {
  if (mtActive.value) {
    const before = mtSelectedKeys.value.join(',')
    mysteryTarget.onCell(board, x, y)
    if (mtError.value) useAudioStore().playUi('reject')
    else if (before !== mtSelectedKeys.value.join(',')) useAudioStore().playUi('select')
    return
  }
  if (placementOpen.value) {
    choosePlacement(board, x, y)
    return
  }
  if (commanderSacrifice.value) {
    pickCommanderSacrifice(board, x, y)
    return
  }
  if (selection.value) {
    const before = JSON.stringify([selection.value.anchor, selection.value.picks, selection.value.board])
    pickCell(board, x, y)
    const after = JSON.stringify([selection.value?.anchor, selection.value?.picks, selection.value?.board])
    if (selection.value?.error) useAudioStore().playUi('reject')
    else if (before !== after) useAudioStore().playUi('select')
    return
  }
  if (shieldOpen.value) {
    // 双棋盘常驻后点对方海域也会走到这里；护盾只能保护自己的战舰。
    if (board !== 'self') {
      shieldError.value = '请在自己海域点击高亮的战舰格（对方海域不能加盾）'
      return
    }
    toggleShieldShip(x, y)
    return
  }
  if (match.pickRequest) {
    void choosePickCell(board, x, y)
    return
  }
  if (board === 'self') {
    // 桌面双棋盘常驻：点己方海域不再需要放大浮层，只有手机档才切到己方格。
    // 标签档只显示一块棋盘：点己方格先切到己方棋盘；并排/叠放档两块都在，直接选。
    if (boardMode.value === 'tabs') openZoom()
    return
  }
  void fire(x, y)
}

// ---- minimap / zoom --------------------------------------------------------
function openZoom(): void {
  zoomOpen.value = true
  announce('已放大我自己的海域')
}

function closeZoom(): void {
  zoomOpen.value = false
}

// ---- one primary action per turn ------------------------------------------
interface PrimaryAction {
  label: string
  event: 'enter_battle_phase' | 'enter_end_phase' | 'end_turn'
  enabled: boolean
  reason: string
}

const primaryAction = computed<PrimaryAction>(() => {
  const phase = state.value.current_phase
  if (busy.value) return { label:'正在提交操作', event:'enter_battle_phase', enabled:false, reason:'请等待当前操作完成' }
  if (writeWaitReason.value) return { label:'等待当前操作完成', event:'enter_battle_phase', enabled:false, reason:writeWaitReason.value }
  if (phase === 'preparation') {
    return {
      label: '进入战斗阶段',
      event: 'enter_battle_phase',
      enabled: myTurn.value,
      reason: myTurn.value ? '' : '还没轮到你',
    }
  }
  if (phase === 'battle') {
    return {
      label: '进入结束阶段',
      event: 'enter_end_phase',
      enabled: myTurn.value,
      reason: myTurn.value ? '' : '还没轮到你',
    }
  }
  if (phase === 'end') {
    return {
      label: '结束回合',
      event: 'end_turn',
      enabled: myTurn.value,
      reason: myTurn.value ? '' : '还没轮到你',
    }
  }
  return { label: '等待开局', event: 'enter_battle_phase', enabled: false, reason: '对局还没开始' }
})

async function turnAction(event: 'enter_battle_phase' | 'enter_end_phase' | 'end_turn'): Promise<void> {
  if (busy.value) return
  if (writeWaitReason.value) { say('game-primary-disabled', writeWaitReason.value); return }
  try {
    const ack = await sendBattleEvent(event, {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
    })
    if (ack.status !== 'success') {
      ui.notifyError('game-phase-failed', ack.message || '')
    }
  } catch (error) {
    const message = '操作失败：' + String(error)
    ui.notifyError('game-phase-failed', message)
  }
}

function runPrimary(): void {
  const action = primaryAction.value
  if (!action.enabled) {
    say('game-primary-disabled', action.label + '现在还不能点：' + (action.reason || '条件不满足'))
    return
  }
  moreOpen.value = false
  void turnAction(action.event)
}

// ---- surrender: two clicks, consequence written out ------------------------
function armSurrender(): void {
  surrenderError.value = ''
  if (!surrenderArmed.value) {
    surrenderArmed.value = true
    window.setTimeout(() => {
      surrenderArmed.value = false
    }, 5000)
    return
  }
  surrenderArmed.value = false
  void sendSurrender()
}

const surrenderConsequence = computed(() => {
  const ranked = Boolean(state.value.ranked)
  return ranked
    ? '本局立即判负；排位赛会按失败结算并扣段位分。'
    : '本局立即判负；休闲对人机对局不计段位分。'
})

async function sendSurrender(): Promise<void> {
  try {
    const ack = await sendBattleEvent('surrender', {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
    })
    if (ack.status !== 'success') surrenderError.value = ack.message || '投降请求未被接受，请重试。'
  } catch {
    surrenderError.value = '连接不稳定，投降未确认，请重试。'
  }
}

// ---- shield choice / sacrifice pick (server-driven dialogs) ----------------
function toggleShieldShip(x: number, y: number): void {
  if (!match.shieldChoice) return
  const ships = Array.isArray(state.value.ships) ? state.value.ships : []
  const index = ships.findIndex((ship) => {
    if (!ship || ship.alive === false) return false
    return (Array.isArray(ship.positions) ? ship.positions : []).some(
      (position) => position.x === x && position.y === y,
    )
  })
  if (index < 0) {
    shieldError.value = '请在自己海域选择一艘还活着的战舰'
    return
  }
  const at = shieldPicks.value.indexOf(index)
  if (at >= 0) shieldPicks.value.splice(at, 1)
  else if (shieldPicks.value.length >= 3) {
    shieldError.value = '最多选择 3 艘战舰'
    return
  } else shieldPicks.value.push(index)
  shieldError.value = ''
}

async function confirmShieldChoice(): Promise<void> {
  if (!match.shieldChoice || !shieldPicks.value.length || shieldSubmitting.value) return
  shieldSubmitting.value = true
  const request = match.shieldChoice
  const picks = shieldPicks.value.slice(0, 3)
  try {
    const ack = await sendBattleEvent('confirm_magic_target', {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
      temp_data_id: 'shield_choice',
      target_data: { ship_indices: picks },
    })
    if (ack.status !== 'success') {
      shieldError.value = ack.message || '加盾失败，请重新选择'
      return
    }
    if (match.shieldChoice === request) match.clearShieldChoice()
    shieldPicks.value = []
    shieldError.value = ''
    await refreshMagicState()
  } catch (error) {
    shieldError.value = '加盾失败：' + String(error)
  } finally { shieldSubmitting.value = false }
}

async function cancelShieldChoice(): Promise<void> {
  try {
    const ack = await sendBattleEvent('cancel_magic_selection', {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
    })
    if (ack.status !== 'success') { shieldError.value = ack.message || '当前不能取消，请先处理待选效果'; return }
    match.clearShieldChoice()
    shieldPicks.value = []
    shieldError.value = ''
    await refreshMagicState()
  } catch (error) {
    shieldError.value = '取消失败：' + String(error)
  }
}

const pickSubmitting = ref(false)
async function choosePickCell(board: 'self' | 'opponent', x: number, y: number): Promise<void> {
  const pick = match.pickRequest
  if (!pick || board !== 'self' || pickSubmitting.value) return
  const offered = pick.ships.some((ship) => ship.positions.some((cell) => cell.x === x && cell.y === y))
  if (!offered) {
    say('game-pick-invalid', '请选择面板中列出的战舰格子')
    return
  }
  pickSubmitting.value = true
  try {
  const ack = await sendBattleEvent('confirm_sacrifice', {
    room_id: state.value.room_id,
    player_id: state.value.player_id,
    position: { x, y },
  })
  if (ack.status === 'success') {
    // 下一项可能先于旧确认的回执到达，不可把新请求一并清掉。
    if (match.pickRequest === pick) match.clearPickRequest()
  } else {
    say('game-pick-rejected', ack.message || '选舰未被接受，请重试')
  }
  } catch { say('game-pick-connection', '连接不稳定，选舰请求仍保留，请重试') }
  finally { pickSubmitting.value = false }
}

// ---- chain -----------------------------------------------------------------
async function respondPriority(card: CardLike): Promise<void> {
  const request = priorityRequest.value
  if (!request || busy.value || priorityRemaining.value <= 0) return
  priorityError.value = ''
  clearCardSelection()
  const token = Number(request.token)
  const descriptor = targetDescriptor(card.name)
  if (descriptor) {
    selection.value = { priorityToken: token, card, index: hand.value.findIndex(c => c.name === card.name), descriptor, board: descriptor.board ?? null, anchor: null, lineDir: 'row', picks: [], effectChoice: null, error: '' }
    return
  }
  await dispatchCard(card, {}, false, token)
}

function commanderOpportunityAvailable(opportunity: CommanderSkillOpportunity, at: number): boolean {
  if (state.value.state !== 'attacking' || mtActive.value || placementOpen.value || match.pickRequest || shieldOpen.value) return false
  switch (opportunity.kind) {
    case 'priority':
      return Number(priorityRequest.value?.token) === opportunity.token && at < Number(priorityRequest.value?.deadline)
    case 'chain':
      return match.chainWindow === opportunity.window && at < opportunity.window.openedAt + opportunity.window.countdown * 1000
    case 'active':
      return !match.chainWindow && !state.value.chain_waiting && !state.value.priority_waiting &&
        Boolean(state.value.commander_state?.can_use_skill) &&
        state.value.current_phase === opportunity.phase && state.value.round === opportunity.round
  }
}

function currentSacrifice(at: number) {
  const pick = commanderSacrifice.value
  if (pick?.roomId !== state.value.room_id || pick?.playerId !== state.value.player_id) return null
  return pick && commanderOpportunityAvailable(pick.opportunity, at) ? pick : null
}

watch(() => currentSacrifice(now.value), (current) => {
  if (!current) commanderSacrifice.value = null
})

function beginCommanderSacrifice(opportunity: CommanderSkillOpportunity): void {
  if (busy.value || selection.value || commanderSacrifice.value || !commanderOpportunityAvailable(opportunity, Date.now())) return
  clearCardSelection()
  commanderSacrifice.value = { opportunity, roomId: state.value.room_id, playerId: state.value.player_id, point: null, error: '' }
  if (opportunity.kind === 'chain') match.collapseChainWindow()
  announce('弃舰筹谋：请在自己海域选择一艘存活的战舰')
}

function pickCommanderSacrifice(board: BoardTargetSide, x: number, y: number): void {
  const pick = currentSacrifice(Date.now())
  if (!pick || busy.value) return
  const ship = board === 'self' ? commanderLivingShips.value.find(item => item.positions.some(point => point.x === x && point.y === y)) : undefined
  if (!ship) {
    pick.error = '请选择己方海域中一艘存活战舰的格子。'
    useAudioStore().playUi('reject')
    return
  }
  // 记录该舰的代表坐标；棋盘同时高亮这艘舰的全部格子。
  pick.point = ship.positions[0]
  pick.error = ''
  useAudioStore().playUi('select')
}

function cancelCommanderSacrifice(): void {
  const pick = commanderSacrifice.value
  if (!pick || busy.value) return
  commanderSacrifice.value = null
  const opportunity = pick.opportunity
  if (opportunity.kind === 'chain' && commanderOpportunityAvailable(opportunity, Date.now())) match.expandChainWindow()
}

async function confirmCommanderSacrifice(): Promise<void> {
  const pick = currentSacrifice(Date.now())
  const ship = selectedSacrificeShip.value
  if (!pick || !ship || busy.value) return
  await sendCommanderSkill(pick.opportunity, [{ x: ship.positions[0].x, y: ship.positions[0].y }])
}

function activateCommanderSkill(skillId?: string): void {
  if (busy.value || selection.value || commanderSacrifice.value) return
  if (skillId === 'sacrifice_gambit') {
    if (match.chainWindow?.commanderSkill?.id === skillId) {
      respondChainCommanderSkill()
    } else if ((priorityRequest.value?.commander_skill as { id?: string } | undefined)?.id === skillId) {
      respondPriorityCommanderSkill()
    } else {
      beginCommanderSacrifice({ kind: 'active', phase: state.value.current_phase, round: state.value.round })
    }
    return
  }
  void sendCommanderSkill({ kind: 'active', phase: state.value.current_phase, round: state.value.round })
}

function respondPriorityCommanderSkill(): void {
  const request = priorityRequest.value
  if (!request || busy.value || commanderSacrifice.value || Number(request.deadline) <= Date.now()) return
  const skill = request.commander_skill as { id?: string } | undefined
  if (!skill) return
  const opportunity = { kind: 'priority', token: Number(request.token) } as const
  priorityError.value = ''
  if (skill.id === 'sacrifice_gambit') beginCommanderSacrifice(opportunity)
  else void sendCommanderSkill(opportunity)
}

function respondChainCommanderSkill(): void {
  const window = match.chainWindow
  if (!window?.commanderSkill || busy.value || commanderSacrifice.value || Date.now() >= window.openedAt + window.countdown * 1000) return
  const opportunity = { kind: 'chain', window } as const
  if (window.commanderSkill.id === 'sacrifice_gambit') beginCommanderSacrifice(opportunity)
  else void sendCommanderSkill(opportunity)
}

async function sendCommanderSkill(opportunity: CommanderSkillOpportunity, selectedCells: Point[] = []): Promise<void> {
  if (busy.value) return
  const pick = commanderSacrifice.value
  const answeredWindow = match.chainWindow
  const isPriority = opportunity.kind === 'priority'
  const isChain = opportunity.kind === 'chain'
  const event = isPriority ? 'priority_response' : isChain ? 'chain_response' : 'use_commander_skill'
  const failure = (message: string) => {
    if (pick && commanderSacrifice.value === pick) pick.error = message
    if (opportunity.kind === 'priority' && Number(priorityRequest.value?.token) === opportunity.token) priorityError.value = message
    ui.notifyError('game-commander-skill-err', message)
  }
  busy.value = true
  try {
    const ack = await sendBattleEvent(event, {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
      ...(isPriority ? { token: opportunity.token, respond: true } : {}),
      ...(isChain ? { chain: true } : {}),
      ...(isPriority || isChain ? { use_commander_skill: true } : {}),
      selected_cells: selectedCells,
    })
    if (ack.status !== 'success') {
      failure(ack.message || '指挥官技能无法发动')
      return
    }
    if (commanderSacrifice.value === pick) commanderSacrifice.value = null
    if (isPriority && Number(priorityRequest.value?.token) === opportunity.token) {
      game.applyServerState({ priority_waiting: null })
    }
    if (!isPriority && answeredWindow && match.chainWindow === answeredWindow) match.closeChainWindow()
  } catch (error) {
    failure('发动失败：' + String(error))
  } finally {
    busy.value = false
  }
}

async function sendCommanderEmoji(text: string): Promise<void> {
  try {
    await sendBattleEvent('chat_message', {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
      message: text,
    })
  } catch {
    // 忽略发送波动
  }
}

async function passPriority(): Promise<void> {
  const request = priorityRequest.value
  if (!request || busy.value) return
  busy.value = true
  try {
    const ack = await sendBattleEvent('priority_response', {
      room_id: state.value.room_id, player_id: state.value.player_id,
      token: request.token, respond: false,
    })
    if (ack.status === 'success' && state.value.priority_waiting?.token === request.token) {
      game.applyServerState({ priority_waiting: null })
    } else if (ack.status !== 'success') priorityError.value = ack.message || '响应失败，请重试'
  } catch { priorityError.value = '连接不稳定，请重试；超时将自动放行' }
  finally { busy.value = false }
}

watch(() => state.value.priority_waiting?.token, () => {
  priorityCollapsed.value = false
  priorityError.value = ''
})
watch([priorityRequest, () => ui.phasePrompts], ([request, enabled]) => {
  if (request && !enabled) void passPriority()
}, { immediate: true })

async function respondChain(card: CardLike): Promise<void> {
  const refusal = chainResponseReason(card)
  if (refusal) { say('game-card-refused', refusal); return }
  const descriptor = targetDescriptor(card.name)
  if (descriptor) {
    const window = match.chainWindow
    if (!window || chainRemaining.value <= 0) return
    selection.value = { chainWindow:window, card, index:hand.value.findIndex(c => c.name === card.name), descriptor, board:descriptor.board ?? null, anchor:null, lineDir:'row', picks:[], effectChoice:null, error:'' }
    match.collapseChainWindow()
    return
  }
  await dispatchCard(card, {}, true)
}

function chainResponseReason(card: CardLike): string {
  return cardDisabledReason(card, state.value, { ...playCtx.value, event: 'chain_response' })
}

async function passChain(): Promise<void> {
  if (busy.value) return
  const answeredWindow = match.chainWindow
  busy.value = true
  try {
  const ack = await sendBattleEvent('chain_response', {
    room_id: state.value.room_id,
    player_id: state.value.player_id,
    chain: false,
  })
  if (ack.status === 'success') {
    if (match.chainWindow === answeredWindow) match.closeChainWindow()
  } else ui.notifyError('game-chain-failed', ack.message || '')
  } catch (error) {
    ui.notifyError('game-chain-failed', '连锁响应发送失败：' + String(error))
  } finally { busy.value = false }
}

// ---- chat / piles ----------------------------------------------------------
async function loadQuickChatCatalog(): Promise<void> {
  try {
    const response = await fetch('/api/quick_chat', {
      headers: { accept: 'application/json' },
      credentials: 'same-origin',
    })
    if (!response.ok) return
    const body = (await response.json()) as { items?: unknown }
    const items = Array.isArray(body.items) ? body.items : []
    quickChatCatalog.value = items
      .map((item) => {
        if (!item || typeof item !== 'object') return null
        const record = item as Record<string, unknown>
        const id = String(record.id ?? '')
        const text = String(record.text ?? '')
        return id && text ? { id, text } : null
      })
      .filter((item): item is QuickChatItem => item !== null)
  } catch {
    // The catalog is optional: a missing one only hides the phrase list.
  }
}

async function sendQuickChat(item: QuickChatItem): Promise<void> {
  const ack = await sendBattleEvent('quick_chat', {
    room_id: state.value.room_id,
    player_id: state.value.player_id,
    msg_id: item.id,
  })
  if (ack.status === 'success') {
    quickChatOpen.value = false
    quickPhrasesOpen.value = false
  } else ui.notifyError('game-chat-failed', ack.message || '')
}

async function sendChat(): Promise<void> {
  const message = chatDraft.value.trim()
  if (!message) {
    chatError.value = '说点什么再发送吧'
    return
  }
  if (Array.from(message).length > CHAT_MAX_LENGTH) {
    chatError.value = '消息太长了，最多 ' + CHAT_MAX_LENGTH + ' 个字'
    return
  }
  try {
    const ack = await sendBattleEvent('chat_message', {
      room_id: state.value.room_id,
      message,
    })
    if (ack?.status === 'success') {
      chatDraft.value = ''
      chatError.value = ''
    } else {
      chatError.value = ack?.message || '消息发送失败，请稍后再试'
    }
  } catch (error) {
    chatError.value = '消息发送失败：' + String(error)
  }
}

function installShotDiscardHook(): void {
  const boot = (window as unknown as { __BOOT__?: { build_id?: string } }).__BOOT__
  if (!boot?.build_id || !String(boot.build_id).includes('known-issues')) return
  ;(window as unknown as { __SHOT_OPEN_DISCARD__?: (cards: DiscardCard[]) => void }).__SHOT_OPEN_DISCARD__ = (cards) => {
    discardCards.value = cards
    discardOpen.value = true
    discardLoading.value = false
    discardError.value = ''
  }
}
installShotDiscardHook()

async function openDiscard(): Promise<void> {
  discardOpen.value = true
  discardLoading.value = true
  discardError.value = ''
  try {
    const ack = (await sendBattleEvent('get_discard_pile', {
      room_id: state.value.room_id,
      player_id: state.value.player_id,
    })) as { status?: string; discard_pile?: unknown }
    const list = Array.isArray(ack?.discard_pile) ? ack.discard_pile : []
    discardCards.value = list.map((item) => {
      const record = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>
      const skinId = normalizeSkinId(record.skin_id)
      const card: DiscardCard = {
        name: String(record.name ?? ''),
        speed: (record.speed as number | string) ?? 0,
        type: String(record.type ?? ''),
      }
      if (skinId) card.skinId = skinId
      return card
    }).filter((card) => Boolean(card.name))
    if (ack?.status !== 'success') discardError.value = '弃牌堆读取失败'
  } catch (error) {
    discardError.value = '弃牌堆读取失败：' + String(error)
  } finally {
    discardLoading.value = false
  }
}

// ---- keyboard: Esc closes the top layer (#47) ------------------------------
function closeTopLayer(): boolean {
  if (commanderSacrifice.value) {
    cancelCommanderSacrifice()
    return true
  }
  if (zoomOpen.value) {
    closeZoom()
    return true
  }
  if (playerCardSide.value) {
    playerCardSide.value = null
    return true
  }
  if (discardOpen.value) {
    discardOpen.value = false
    return true
  }
  if (quickPhrasesOpen.value) {
    quickPhrasesOpen.value = false
    return true
  }
  if (quickChatOpen.value) {
    quickChatOpen.value = false
    return true
  }
  if (logOpen.value) {
    logOpen.value = false
    return true
  }
  if (moreOpen.value) {
    moreOpen.value = false
    return true
  }
  if (selection.value) {
    cancelSelection()
    return true
  }
  if (detailOpen.value) {
    cancelCardSelection()
    return true
  }
  return false
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    if (closeTopLayer()) {
      event.preventDefault()
    }
  }
}

// ---- lifecycle -------------------------------------------------------------
let seenGameOverAt = 0
let seenRoom = ''
let navigating = false

// 后手结束后服务端进入新一轮猜拳；旧结束阶段视图必须随状态离开。
watch(
  () => [state.value.state, state.value.needs_reset],
  ([next, needsReset]) => {
    if (next === 'rock_paper_scissors') void router.replace({ name: 'rps' })
    if (next === 'placing_ships' && needsReset) void router.replace({ name: 'placement' })
  },
  { immediate: true },
)

watch(() => [state.value.pending_sacrifice, state.value.pending_sacrifice_ships], () => {
  const pick = state.value.pending_sacrifice
  if (pick && pick.reason !== 'shield_choice') match.setPickRequest({ ...pick, ships: state.value.pending_sacrifice_ships })
  else match.clearPickRequest()
}, { deep: true, immediate: true })
watch(() => state.value.magic_temp, (temp) => {
  if (temp?.type === 'shield_choice') match.openShieldChoice({ caster: state.value.player_id })
  else match.clearShieldChoice()
}, { immediate: true })
watch(placementOpen, active => {
  if (!active) return
  selection.value = null
  clearCardSelection()
}, { immediate: true })

function maybeGoToSettlement(): void {
  const record = result.gameOver
  if (!record || navigating) return
  if (chainBusy.value || chainAnimation.awaitingResults() || Date.now() < chainAnimation.until()) return
  if (record.receivedAt === seenGameOverAt) return
  seenGameOverAt = record.receivedAt
  navigating = true
  void router.push({ name: 'game-over' })
}

watch(
  () => result.gameOver?.receivedAt,
  () => maybeGoToSettlement(),
)

watch(
  () => state.value.room_id,
  (room) => {
    if (!room || room === seenRoom) return
    seenRoom = room
    commanders.clearSkillEvents()
    commanderSacrifice.value = null
    // 对局数据由 game store 在接收新房间首帧时清空。
    selection.value = null
    shieldPicks.value = []
    shieldError.value = ''
    zoomOpen.value = !myTurn.value
    focusBoard()
    quickChatOpen.value = false
    quickPhrasesOpen.value = false
    logOpen.value = false
    moreOpen.value = false
    discardOpen.value = false
    clearCardSelection()
  },
)

watch(
  () => state.value.current_attacker,
  (attacker) => {
    if (!attacker) return
    announce(myTurn.value ? '轮到你行动' : '轮到' + opponentName.value + '行动')
  },
)

watch(
  () => match.lastAttack,
  (attack) => {
    if (!attack) return
    const owner = attack.attacker === state.value.player_id ? '你的炮击' : '对手的炮击'
    const resultText = attack.shipSunk ? '击沉一艘战舰' : attack.hit ? '命中' : '未命中'
    announce(owner + '：第 ' + (attack.x + 1) + ' 列第 ' + (attack.y + 1) + ' 行，' + resultText)
  },
)

watch(
  () => match.chainWindow,
  (window) => {
    if (!window) return
    announce('连锁响应窗口：剩余 ' + String(window.countdown) + ' 秒，可以用速阶 3 的卡响应')
  },
)

watch([chainWindow, chainRemaining, priorityRequest, priorityRemaining], () => {
  const sel = selection.value
  if (!sel) return
  if (sel.chainWindow && (sel.chainWindow !== match.chainWindow || chainRemaining.value <= 0)) {
    selection.value = null
  } else if (sel.priorityToken !== undefined && (sel.priorityToken !== Number(priorityRequest.value?.token) || priorityRemaining.value <= 0)) {
    selection.value = null
  }
})

onMounted(() => {
  releaseMatchChannel = acquireMatchChannel()
  releaseChannel = acquireBattleChannel()
  // Ticket #53: the RPS draw frame was emitted before this channel existed;
  // ask for the authoritative hand once, so the screen never opens with 0 cards.
  void syncHand(getBattleSocket())
  void refreshMagicState()
  seenGameOverAt = result.gameOver ? result.gameOver.receivedAt : 0
  seenRoom = state.value.room_id
  ticker = window.setInterval(() => {
    now.value = Date.now()
    maybeGoToSettlement()
  }, 250)
  void loadQuickChatCatalog()
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  releaseChannel?.()
  releaseChannel = null
  releaseMatchChannel?.()
  releaseMatchChannel = null
  if (ticker !== null) window.clearInterval(ticker)
  ticker = null
  window.removeEventListener('keydown', onKeydown)
  commanders.clearSkillEvents()
})

function backToLobby(): void {
  void router.push({ name: 'lobby' })
}
</script>
<template>
  <section
    class="screen game"
    data-screen="game"
    data-testid="screen-game"
    :data-board-mode="boardMode"
    :data-layout="compact ? 'compact' : 'wide'"
    :data-boards="boardMode"
    :data-tight="tight ? 'true' : 'false'"
    :data-dense="dense ? 'true' : 'false'"
    :class="{ 'is-picking': picking, 'is-placing': placementOpen, 'is-mt-targeting': mtActive, 'is-commander-targeting': !!commanderSacrifice }"
    :data-mt-board="mtActive ? mtBoard : undefined"
    :style="boardSize ? { '--board-size': boardSize + 'px', '--mobile-rail-width': layout.mobile.value.railWidth + 'px', '--mobile-hand-height': layout.mobile.value.handHeight + 'px' } : undefined"
    aria-labelledby="screen-game-title"
    ref="gameEl"
  >
    <h1 id="screen-game-title" class="visually-hidden">对局</h1>

    <p class="visually-hidden" role="status" aria-live="polite" aria-atomic="true" data-testid="game-live">{{ liveText }}</p>

    <p v-if="!hasRoom" class="game-empty" data-testid="game-empty">
      还没有收到对局数据。进对局时会自动显示双方海域、手牌与本回合状态；刷新后请从大厅或布船重新进入。
    </p>

    <CommanderHudBar
      :commander-state="state.commander_state"
      :player-id="state.player_id"
      :busy="busy || Boolean(selection || commanderSacrifice)"
      :compact="compact"
      @activate="activateCommanderSkill"
      @send-emoji="sendCommanderEmoji"
    />

    <div class="game-main-container">
      <!-- 左列：对局日志（原 main 的浮动日志窗，常驻在左列；手机上收进日志抽屉） -->
      <!-- 游戏日志：原 main 的浮动日志窗（可拖、可收起），不再占一整根左列 -->
      <aside
        v-if="!compact"
        ref="logPanelEl"
        class="log-container game-float"
        :class="{ 'is-collapsed': logCollapsed }"
        :style="{ left: logDrag.state.value.x + 'px', top: logDrag.state.value.y + 'px' }"
        aria-label="游戏日志"
        data-testid="game-log-panel"
      >
        <header class="log-header game-float__head" ref="logHeadEl" @pointerdown="logDrag.onPointerDown($event)">
          <h3>游戏日志</h3>
          <span class="log-header__actions">
            <button
              type="button"
              class="hud-btn"
              data-testid="game-log-collapse"
              @click="logCollapsed = !logCollapsed"
            >{{ logCollapsed ? '展开' : '收起' }}</button>
            <button type="button" class="log-expand" data-testid="game-log-open" @click="logOpen = true">放大</button>
          </span>
        </header>
        <ol v-show="!logCollapsed" class="log-content" data-testid="game-log-lines">
          <li v-for="(line, index) in gameLogLines" :key="'log-' + index" class="log-line">{{ line.text }}</li>
        </ol>
        <p v-if="!logCollapsed && !gameLogLines.length" class="log-empty">还没有日志</p>
      </aside>

      <div class="game-content">
        <!-- 顶部状态条：回合 / 阶段 / 攻击 / 计时 / 连接 + 双方名（原 main 的 .turn-indicator + .arena-turn-chips） -->
        <header class="game-hud" data-testid="game-hud">
          <h2 class="hud-round">第<span class="hud-round__num" data-testid="game-round">{{ state.round }}</span>回合</h2>
          <div class="hud-chips">
            <div class="hud-primary-chips">
              <span class="hud-chip" data-testid="game-phase"><template v-if="compact">{{ state.round }}回 · {{ phaseText.replace('阶段', '') }}</template><template v-else>{{ phaseText }}</template></span>
              <span class="hud-chip hud-chip--turn" data-testid="game-attacker">{{ turnLabel }}</span>
              <span class="hud-chip" :class="{ 'hud-chip--commander-attack': attackBuff }" data-testid="game-attacks">攻击 <b>×{{ state.attacks_remaining }}</b></span>
              <span
                v-if="clock.visible"
                class="hud-chip hud-chip--clock"
                :class="{ 'is-warning': clock.warning, 'is-expired': clock.expired }"
                data-testid="game-turn-clock"
                :data-warning="clock.warning ? 'true' : 'false'"
                :data-remaining-ms="clock.remaining * 1000"
                :data-remaining="clock.remaining"
              >回合计时 {{ clock.label }}</span>
            </div>
            <span v-if="moveOrderLabel" class="hud-chip hud-chip--order" data-testid="game-move-order">{{ moveOrderLabel }}</span>
            <span v-if="turnOrderText" class="hud-chip hud-chip--muted" data-testid="game-turn-order">{{ turnOrderText }}</span>
            <span class="hud-chip hud-chip--muted" data-testid="game-mode">{{ modeText }}</span>
            <span
              class="hud-chip"
              :class="ui.connection === 'online' ? 'is-online' : 'is-offline'"
              data-testid="game-connection"
            >{{ connectionText }}</span>
          </div>
          <button
          type="button"
          class="button button--ghost hud-btn"
          data-testid="game-hud-chat"
          @click="chatDismissed = false; quickChatOpen = true"
        >聊天</button>
        <!-- 身份条（原 main 的 .players-info / arena-oppbar-bg）：头像 + 名称 + 剩余舰 + pips -->
        <div class="hud-players">
          <div class="arena-player arena-player--opponent" data-testid="game-opponent-card">
            <button
              type="button"
              class="arena-avatar arena-avatar--opponent arena-avatar--btn"
              data-testid="game-opponent-avatar"
              aria-label="查看对手战绩"
              @click="playerCardSide = 'opponent'"
            ><AvatarStack
              :src="opponentAvatarUrl"
              :frame="opponentFrame"
              :fallback="opponentInitial"
              size="sm"
              @error="brokenAvatars.opponent = opponentAvatarUrl"
            /></button>
            <div class="arena-player__meta">
              <b class="hud-name" data-testid="game-opponent-name">{{ opponentName }}</b>
              <span class="arena-player__line">
                <span class="hud-pips" data-testid="game-ships">{{ shipsText }}</span>
                <button type="button" class="arena-stats-btn" data-testid="game-opponent-stats-open" @click="playerCardSide = 'opponent'">战绩</button>
                <span class="arena-player__pips" aria-hidden="true">
                  <i
                    v-for="index in 6"
                    :key="'opp-pip-' + index"
                    :class="{ 'is-lost': index > state.opponent_remaining_ships }"
                  ></i>
                </span>
              </span>
              <StatusMonitor side="opponent" :badges="opponentEffects" />
              <MysteryTechBadges side="opponent" :effects="opponentMysteryTechs" />
            </div>
          </div>

          <span class="hud-vs" aria-hidden="true">VS</span>

          <div class="arena-player arena-player--self" data-testid="game-self-card">
            <button
              type="button"
              class="arena-avatar arena-avatar--self arena-avatar--btn"
              data-testid="game-self-avatar"
              aria-label="查看我的资料"
              @click="playerCardSide = 'self'"
            ><AvatarStack
              :src="selfAvatarUrl"
              :frame="selfFrame"
              :fallback="selfInitial"
              size="sm"
              @error="brokenAvatars.self = selfAvatarUrl"
            /></button>
            <div class="arena-player__meta">
              <b class="hud-name" data-testid="game-self-name">{{ selfName }}</b>
              <span class="arena-player__line">
                <span class="arena-player__ships">剩余 {{ state.remaining_ships }} 艘</span>
                <span class="arena-player__pips" aria-hidden="true">
                  <i
                    v-for="slot in shipSlots"
                    :key="'self-pip-' + slot.index"
                    :class="{ 'is-lost': !slot.alive, 'is-frozen': slot.frozen }"
                  ></i>
                </span>
              </span>
              <StatusMonitor side="self" :badges="selfEffects" />
              <MysteryTechBadges side="self" :effects="selfMysteryTechs" />
            </div>
          </div>
        </div>
        </header>

        <div class="mt-tech-hud-row" data-testid="mystery-tech-badges-row">
          <div class="mt-tech-hud-group mt-tech-hud-group--self" data-side="self">
            <span class="mt-tech-hud-label">己方</span>
            <MysteryTechBadges side="self" :effects="selfMysteryTechs" />
          </div>
          <div class="mt-tech-hud-group mt-tech-hud-group--opponent" data-side="opponent">
            <span class="mt-tech-hud-label">对方</span>
            <MysteryTechBadges side="opponent" :effects="opponentMysteryTechs" />
          </div>
        </div>

        <!-- 全宽场地魔法条（原 main 的 .field-magic-area） -->
        <div class="field-magic-area">
          <EffectMonitor
            :field="fieldEffectCard"
            :field-owner="fieldEffectOwner"
            :field-mine="!!fieldEffectOwner && fieldEffectOwner === state.player_id"
            :self-effects="selfEffects"
            :opponent-effects="opponentEffects"
          />
          <button v-if="state.mutations?.entries.length" type="button" class="game-mutations" data-testid="game-mutations" :title="state.mutations.entries.map(entry => entry.name).join('、')" @click="mutationInfoOpen = 'entries'">
            <b>本局突变 {{ state.mutations.entries.length }}<span v-if="state.mutations.storm_active"> · 暴雨</span></b><span>{{ state.mutations.entries.map(entry => entry.name).join('、') }}</span>
          </button>
          <button v-if="state.mutations?.ids.includes('E2')" type="button" class="game-mutations game-mutations--hand" data-testid="game-opponent-hand-names" aria-label="查看对手公开手牌牌名" @click="mutationInfoOpen = 'hand'"><b>公开手牌</b><span>{{ state.opponent_hand_names.length }} 张</span></button>
        </div>

        <!-- 手机档：单块棋盘 + 海域切换标签（标题与提交的棋盘同源） -->
        <div v-if="boardMode === 'tabs' && !selection && !commanderSacrifice" class="board-tabs" :class="{ 'has-chain-reminder': (priorityCollapsed && priorityRequest) || (chainCollapsed && chainHasContent) }" role="tablist" aria-label="切换棋盘">
          <button
            type="button"
            class="board-tab"
            role="tab"
            :aria-selected="!zoomOpen"
            data-testid="game-board-tab-opponent"
            @click="closeZoom"
          >对手海域</button>
          <button
            type="button"
            class="board-tab"
            role="tab"
            :aria-selected="zoomOpen"
            data-testid="game-board-tab-self"
            @click="openZoom"
          >你的海域</button>
        </div>

        <!-- 双棋盘：桌面并排常驻；手机档按标签只显示一块 -->
        <div class="boards-container" :data-board-mode="boardMode">
          <button
            v-if="priorityCollapsed && priorityRequest && ui.phasePrompts && !commanderSacrifice && (!compact || !selection)"
            type="button" class="game-chain-reopen"
            :class="{ 'is-counting': priorityRemaining > 0 }"
            data-testid="game-phase-reopen" @click="priorityCollapsed = false"
          >
            <span class="game-chain-reopen__dot" aria-hidden="true"></span>
            <template v-if="compact">阶段 · {{ priorityRemaining }} 秒 · 打开</template>
            <template v-else>阶段转换待响应 · 剩余 {{ priorityRemaining }} 秒 · 打开</template>
          </button>
          <button
            v-if="chainCollapsed && chainHasContent && !commanderSacrifice && !(priorityCollapsed && priorityRequest && ui.phasePrompts) && (!compact || !selection)"
            type="button"
            class="game-chain-reopen"
            :class="{ 'is-counting': !!chainWindow && chainRemaining > 0 }"
            data-testid="game-chain-reopen"
            @click="match.expandChainWindow()"
          >
            <span class="game-chain-reopen__dot" aria-hidden="true"></span>
            <template v-if="chainWindow">
              <template v-if="compact">连锁 · {{ chainRemaining }} 秒 · 打开</template>
              <template v-else>连锁待响应：{{ chainWindow.card ? chainWindow.card.name : '魔法卡' }} · 剩余 {{ chainRemaining }} 秒 · 打开</template>
            </template>
            <template v-else>展开连锁结算 · 打开</template>
          </button>
          <div v-show="showSelfBoard" class="board-wrapper">
            <BoardPanel
              board="self"
              board-testid="game-board-self"
              title-testid="game-board-title-self"
              :title="'你的海域 · ' + selfName"
              :subtitle="'存活 ' + state.remaining_ships + ' 艘' + (frozenMine.size ? ' · 你的 3×3 区域被冻结' : '')"
              :cells="selfCells"
              :commander-cue="commanderBoardCue?.side === 'self' ? commanderBoardCue : null"
              :show-cell-hints="!commanderSacrifice"
              :selected="selfSelectedKeys"
              :preview="selfBoardPreviewKeys"
              :legal="legalKeys"
              :selection-board="boardSelectionSide"
              :selection-label="mtActive ? mtTechName : placementOpen ? placementTitle : commanderSacrifice ? commanderSacrificeLabel : selection?.card.name || (shieldOpen ? '仁王之盾' : '')"
              :selection-hint="mtActive ? mtHint : placementOpen ? placementHint : commanderSacrifice ? commanderSacrificeHint : selection ? targetHint : (pendingPick?.message || '点击己方战舰选择目标。')"
              :selection-kind="boardPreviewKind"
              :selection-tone="boardPreviewTone"
              :selection-badge="boardPreviewBadge"
              :hidden="!showSelfBoard"
              :picking="picking"
              @hover="point => previewTarget('self', point)"
              @cell="(x: number, y: number) => onCell('self', x, y)"
            />
          </div>
          <div v-show="showOpponentBoard" class="board-wrapper">
            <BoardPanel
              board="opponent"
              board-testid="game-board-opponent"
              title-testid="game-board-title-opponent"
              :title="'对手海域 · ' + opponentName"
              :subtitle="'已探明 ' + shots + ' / 36 格 · 命中 ' + hits + (frozenTheirs.size ? ' · 对方 3×3 区域被冻结' : '')"
              :cells="opponentCells"
              :commander-cue="commanderBoardCue?.side === 'opponent' ? commanderBoardCue : null"
              :preview="opponentBoardPreviewKeys"
              :selected="opponentSelectedKeys"
              :legal="legalKeys"
              :selection-board="boardSelectionSide"
              :selection-label="mtActive ? mtTechName : selection?.card.name || (shieldOpen ? '仁王之盾' : '')"
              :selection-hint="mtActive ? mtHint : selection ? targetHint : (pendingPick?.message || '点击己方战舰选择目标。')"
              :selection-kind="boardPreviewKind"
              :selection-tone="boardPreviewTone"
              :selection-badge="boardPreviewBadge"
              :hidden="!showOpponentBoard"
              :picking="mtActive || placementOpen || !!commanderSacrifice || !!selection"
              @hover="point => previewTarget('opponent', point)"
              @cell="(x: number, y: number) => onCell('opponent', x, y)"
            />
          </div>
        </div>

      </div>

      <!-- 右列：连锁结算 / 卡牌详情 / 计数与主行动（原 main 的 .arena-rail + 详情列） -->
      <aside class="arena-rail" :class="{ 'arena-rail--compact-chain': compact && !picking && chainList.some(item => item.skillId) }" aria-label="连锁、卡牌与操作">
        <section class="arena-rail-panel arena-chain-slot" data-testid="game-chain-rail">
          <header class="arena-rail-head"><span>连锁结算</span><span v-if="chainList.length" class="arena-chain-count">{{ chainList.length }} 重</span></header>
          <!-- 原 main 的 .chain-stack：104×156 卡面竖向叠放，相邻压住约 1/3 -->
          <ol v-if="chainList.length" class="chain-stack" data-testid="game-chain-stack">
            <li
              v-for="(item, index) in chainList"
              :key="'chain-rail-' + index + '-' + item.caster + '-' + item.name"
              class="chain-stack__item"
              :class="[{ 'is-spent': item.negated }, masteryClass(item.masteryTier)]"
              :data-testid="'game-chain-item-' + index"
              :data-skin-id="item.skinId || undefined"
              :title="item.name"
            >
              <CommanderSkillCard
                v-if="item.skillId"
                :skill-id="item.skillId"
                :order="index + 1"
                :speed="item.speed"
                :negated="item.negated || (commanderCue?.stage === 'negated' && skillMatches(item.skillId, item.caster))"
                :entering="commanderCue?.stage === 'chain_enter' && skillMatches(item.skillId, item.caster)"
              />
              <span v-if="item.skillId" class="chain-stack__label">{{ item.name }}</span>
              <template v-else>
              <span class="chain-stack__order" aria-hidden="true">{{ index + 1 }}</span>
              <CardFaceArt
                v-if="chainArt(item)"
                :name="item.name"
                :skin-id="item.skinId"
                context="chain"
                fit="cover"
                :alt="item.name + ' 卡面'"
                loading="lazy"
              />
              <span v-else class="chain-stack__name" :data-testid="'game-chain-item-' + index + '-name'">{{ item.name }}</span>
              <span v-if="chainArt(item)" class="chain-stack__label">{{ item.name }}</span>
              <span v-if="item.negated" class="arena-chain-negated">已无效</span>
              </template>
            </li>
          </ol>
          <p v-else class="arena-rail-empty" data-testid="game-chain-empty">暂无连锁</p>
          <button
            v-if="chainHasContent && !chainCollapsed"
            type="button"
            class="button button--ghost arena-rail-wide"
            data-testid="game-chain-open"
            @click="match.collapseChainWindow()"
          >收起连锁窗口</button>
        </section>

        <!-- 卡牌详情 / 待使用：选中后原位展开，未选中时给出占位（原 main 的 .magic-preview-container） -->
        <section
          v-if="!compact && detailOpen && hand[selectedCardIndex]"
          ref="detailPanelEl"
          class="game-detail"
          :class="{ 'game-detail--float': !compact }"
          :style="compact ? undefined : { left: detailDrag.state.value.x + 'px', top: detailDrag.state.value.y + 'px', right: 'auto', bottom: 'auto', maxHeight: 'calc(100vh - ' + (detailDrag.state.value.y + 8) + 'px)' }"
          data-testid="game-card-detail"
          aria-label="卡牌详情"
        >
          <header
            ref="detailHeadEl"
            class="game-detail__head"
            :class="{ 'game-float__head': !compact }"
            :title="compact ? undefined : '拖动标题栏移动'"
            @pointerdown="compact ? undefined : detailDrag.onPointerDown($event)"
          >
            <h2 class="game-detail__name">{{ hand[selectedCardIndex].name }}</h2>
            <button type="button" class="game-close" data-testid="game-card-detail-close" aria-label="关闭卡牌详情" @click="cancelCardSelection">×</button>
          </header>
          <!-- 原 main 的三段式：卡名 → 完整卡面（156px 宽、2:3）→ 可读规则 -->
          <figure v-if="ownCardArt(hand[selectedCardIndex].name)" class="game-detail__face" :data-skin-id="ownSkinId(hand[selectedCardIndex].name) || undefined">
            <CardFaceArt
              class="game-detail__art"
              :name="hand[selectedCardIndex].name"
              :skin-id="ownSkinId(hand[selectedCardIndex].name)"
              context="hand"
              fit="cover"
              :alt="hand[selectedCardIndex].name + ' 卡面'"
              loading="eager"
            />
          </figure>
          <p class="game-detail__meta">{{ typeLabel(hand[selectedCardIndex]) }}</p>
          <p class="game-detail__desc">{{ hand[selectedCardIndex].description }}</p>
          <p v-if="cardDisabled(hand[selectedCardIndex])" class="game-detail__reason" data-testid="game-card-detail-reason">
            {{ cardDisabled(hand[selectedCardIndex]) }}
          </p>
          <div class="game-detail__actions">
            <button type="button" class="button game-detail__use" data-testid="game-card-detail-use" :disabled="!!cardDisabled(hand[selectedCardIndex])" @click="useSelectedCard">使用此卡</button>
            <button type="button" class="button button--ghost" data-testid="game-card-detail-cancel" @click="cancelCardSelection">取消选择</button>
          </div>
          <button v-if="canPapalDiscard" type="button" class="button button--ghost" data-testid="game-card-papal-discard" :disabled="busy || !!writeWaitReason" @click="discardSelectedForAttacks">弃置此卡 · 获得2次攻击</button>
        </section>
        <section v-else class="arena-rail-panel arena-card-placeholder" data-testid="game-card-placeholder">
          <header class="arena-rail-head">卡牌详情</header>
          <p class="arena-rail-empty">点击一张手牌查看效果；再点一次「使用此卡」出牌。</p>
        </section>

        <section class="arena-rail-panel" data-testid="game-counts">
          <div class="arena-counts">
            <div class="fields"><span>手牌</span><b data-testid="game-hand-count">{{ hand.length }}</b></div>
            <div class="fields"><span>弃牌堆</span><b data-testid="game-discard-count">{{ discardCountText }}</b></div>
            <div class="fields"><span>剩余舰</span><b data-testid="game-self-ships">{{ state.remaining_ships }}</b></div>
          </div>
          <button type="button" class="button button--ghost arena-rail-wide" data-testid="game-piles" @click="openDiscard">查看弃牌堆</button>
        </section>

        <div v-if="!compact" class="arena-actions" data-testid="game-actions">
          <p class="arena-turn-hint" data-testid="game-turn-hint">{{ turnLabel }} · {{ phaseText }}</p>
          <button v-if="canPapalDiscard" type="button" class="button button--ghost game-papal-open" data-testid="game-papal-open" :disabled="busy || !!writeWaitReason || !hand.length" @click="openPapalDiscard">弃牌换攻击 · 每张 +2</button>
          <button
            type="button"
            class="button game-primary"
            data-primary-action
            data-testid="game-primary"
            :disabled="!primaryAction.enabled"
            @click="runPrimary"
          >{{ primaryAction.label }}</button>
          <button
            type="button"
            class="button button--ghost"
            data-testid="game-more"
            :aria-expanded="moreOpen"
            aria-haspopup="true"
            @click="moreOpen = !moreOpen"
          >更多操作</button>
          <div v-show="moreOpen" class="game-more-menu" data-testid="game-more-menu" role="menu" aria-label="更多操作">
            <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-enter-battle" :disabled="!!writeWaitReason || !myTurn || state.current_phase !== 'preparation'" @click="turnAction('enter_battle_phase')">进入战斗阶段</button>
            <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-enter-end" :disabled="!!writeWaitReason || !myTurn || state.current_phase !== 'battle'" @click="turnAction('enter_end_phase')">进入结束阶段</button>
            <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-end-turn" :disabled="!!writeWaitReason || !myTurn || state.current_phase !== 'end'" @click="turnAction('end_turn')">结束回合</button>
            <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-log-toggle" @click="moreOpen = false; logOpen = true">对局日志</button>
            <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-more-opponent-stats" @click="moreOpen = false; playerCardSide = 'opponent'">对手战绩</button>
            <button
              type="button"
              class="button button--danger game-more__item"
              role="menuitem"
              data-testid="game-surrender"
              :class="{ 'is-armed': surrenderArmed }"
              @click="armSurrender"
            >{{ surrenderArmed ? '确认投降（判负）' : '投降' }}</button>
            <p class="game-more__note" data-testid="game-surrender-consequence">{{ surrenderConsequence }}</p>
            <p v-if="surrenderError" class="game-more__note" role="alert">{{ surrenderError }}</p>
          </div>
        </div>
      </aside>
    </div>

    <!-- 底部手牌条（原 main 的底部手牌） -->

    <section class="game-hand-wrap" aria-label="手牌" ref="handWrapEl">
      <div class="game-hand-head">
        <CardDrawAnimation />
        <span class="game-hand-stats" data-testid="game-stats">命中 {{ hits }} · 开火 {{ shots }}</span>
        <span class="game-hand-count" data-testid="game-hand-counter">
          手牌 {{ hand.length }} 张
          <span v-if="extraDraw" :key="extraDraw.id" class="commander-draw-note" data-testid="commander-draw-cue" role="status">
            <CommanderSkillIcon skill-id="sacrifice_gambit" />摸牌 +{{ extraDraw.count }}
          </span>
        </span>
      </div>
      <div
        class="game-hand"
        :class="{ 'game-hand--fan': handFan.layout.value.fan, 'game-hand--tight': handFan.layout.value.tight, 'game-hand--scrollable': handFan.layout.value.scrollable }"
        data-testid="game-hand"
        :style="{
          '--hand-card-w': handFan.layout.value.cardW + 'px',
          '--hand-card-h': handFan.layout.value.cardH + 'px',
          '--hand-desc-lines': String(handFan.layout.value.descLines),
        }"
      >
        <p v-if="!hand.length" class="game-hand-empty" data-testid="game-hand-empty">手上没有魔法卡</p>
        <button
          v-for="(card, index) in hand"
          :key="cardTestIdFor(card, index)"
          type="button"
          class="card"
          :data-mastery-tier="cardCollection.data?.cards.find(c=>c.name===card.name)?.selected_tier ?? 0"
          :data-skin-id="ownSkinId(card.name) || undefined"
          :class="[ownMastery(card.name), {
            'card--selected': selectedCardIndex === index,
            'card--disabled': !!cardDisabled(card),
            'card--art': !!ownCardArt(card.name),
          }]"
          :data-testid="cardTestIdFor(card, index)"
          :data-card-name="card.name"
          :data-card-speed="String(card.speed)"
          :data-type="String(card.type)"
          :aria-pressed="selectedCardIndex === index"
          :aria-label="card.name + '，' + typeLabel(card) + (cardDisabled(card) ? '，' + cardDisabled(card) : '，可以使用')"
          :title="cardDisabled(card) || card.description || card.name"
          :style="{
            marginLeft: handFan.layout.value.cards[index]?.marginLeft,
            '--fan-rot': handFan.layout.value.cards[index]?.rot,
            '--fan-drop': handFan.layout.value.cards[index]?.drop,
          }"
          @click="onCardClick(index)"
          @mouseenter="showCardPreview(index)"
          @mouseleave="hideCardPreview()"
          @focus="showCardPreview(index)"
          @blur="hideCardPreview()"
        >
          <CardFaceArt
            v-if="ownCardArt(card.name)"
            class="card__art"
            :name="card.name"
            :skin-id="ownSkinId(card.name)"
            context="hand"
            fit="cover"
            alt=""
            aria-hidden="true"
            loading="eager"
            decoding="async"
          />
          <span class="card__body">
            <span class="card__name">{{ card.name }}</span>
            <span class="card__gems" :title="'速阶 ' + String(card.speed)">
              {{ speedGems(cardSpeed(card)) }}<span class="card__speed">{{ card.speed }}</span>
            </span>
            <span class="card__type">{{ typeLabel(card) }}</span>
            <span class="card__desc">{{ card.description }}</span>
            <span v-if="cardDisabled(card)" class="card__reason">{{ cardDisabled(card) }}</span>
          </span>
        </button>
      </div>
      <Transition name="card-inspect-fade">
        <aside v-if="!compact && previewCard" class="game-card-inspect" data-testid="game-card-hover-preview" aria-live="polite" @mouseenter="showCardPreview(hoveredCardIndex)" @mouseleave="hideCardPreview()">
          <div class="game-card-inspect__art" :class="{ 'is-empty': !ownCardArt(previewCard.name) }" :data-skin-id="ownSkinId(previewCard.name) || undefined">
            <CardFaceArt v-if="ownCardArt(previewCard.name)" :key="previewCard.name" :name="previewCard.name" :skin-id="ownSkinId(previewCard.name)" context="hand" fit="cover" :alt="previewCard.name + ' 卡面预览'" />
            <span v-else>{{ previewCard.name }}</span>
          </div>
          <div class="game-card-inspect__body">
            <div class="game-card-inspect__head"><strong>{{ previewCard.name }}</strong><span>{{ typeLabel(previewCard) }}</span></div>
            <p>{{ previewCard.description || '暂无效果说明' }}</p>
            <small v-if="discardHover" class="game-card-inspect__hint">点击这张牌查看完整效果详情</small>
            <small v-else-if="cardDisabled(previewCard)" class="game-card-inspect__reason">{{ cardDisabled(previewCard) }}</small>
            <small v-else class="game-card-inspect__hint">再次点击使用 · 详情可用键盘 Enter 打开</small>
          </div>
        </aside>
      </Transition>
    </section>

    <!-- 手机档：底部操作条 + 工具入口 -->
    <div v-if="compact" class="game-compact-bar" data-testid="game-actions">
      <div class="game-compact-top">
        <p class="arena-turn-hint" data-testid="game-turn-hint">{{ turnLabel }} · {{ phaseText }}</p>
        <div class="compact-dock" aria-label="日志与弃牌">
          <button type="button" class="button button--ghost" data-testid="game-compact-log" @click="logOpen = true">日志</button>
          <button type="button" class="button button--ghost" data-testid="game-compact-chat" @click="quickChatOpen = true">聊天</button>
          <button type="button" class="button button--ghost" data-testid="game-compact-piles" @click="openDiscard">弃牌</button>
        </div>
      </div>
      <div class="game-actions__row">
        <button v-if="canPapalDiscard" type="button" class="button button--ghost game-papal-open" data-testid="game-papal-open" :disabled="busy || !!writeWaitReason || !hand.length" @click="openPapalDiscard">弃牌换攻击</button>
        <button
          type="button"
          class="button game-primary"
          data-primary-action
          data-testid="game-primary"
          :disabled="!primaryAction.enabled"
          @click="runPrimary"
        >{{ primaryAction.label }}</button>
        <button
          type="button"
          class="button button--ghost"
          data-testid="game-more"
          :aria-expanded="moreOpen"
          aria-haspopup="true"
          @click="moreOpen = !moreOpen"
        >更多操作</button>
      </div>
      <div v-show="moreOpen" class="game-more-menu" data-testid="game-more-menu" role="menu" aria-label="更多操作">
        <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-enter-battle" :disabled="!!writeWaitReason || !myTurn || state.current_phase !== 'preparation'" @click="turnAction('enter_battle_phase')">进入战斗阶段</button>
        <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-enter-end" :disabled="!!writeWaitReason || !myTurn || state.current_phase !== 'battle'" @click="turnAction('enter_end_phase')">进入结束阶段</button>
        <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-end-turn" :disabled="!!writeWaitReason || !myTurn || state.current_phase !== 'end'" @click="turnAction('end_turn')">结束回合</button>
        <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-log-toggle" @click="moreOpen = false; logOpen = true">对局日志</button>
        <button type="button" class="button button--ghost game-more__item" role="menuitem" data-testid="game-more-opponent-stats" @click="moreOpen = false; playerCardSide = 'opponent'">对手战绩</button>
        <button
          type="button"
          class="button button--danger game-more__item"
          role="menuitem"
          data-testid="game-surrender"
          :class="{ 'is-armed': surrenderArmed }"
          @click="armSurrender"
        >{{ surrenderArmed ? '确认投降（判负）' : '投降' }}</button>
        <p class="game-more__note" data-testid="game-surrender-consequence">{{ surrenderConsequence }}</p>
      </div>
    </div>

    <section
      v-if="mtActive"
      ref="mtPanelEl"
      :style="mtPanelStyle"
      class="game-target battle-prompt game-mt-target"
      :class="{ 'is-dragging': mtDrag.state.value.dragging }"
      data-testid="mystery-tech-target"
      :data-kind="mysteryTarget.target.value?.kind"
      aria-label="神秘科技瞄准"
      role="region"
    >
      <header ref="mtHeadEl" class="battle-prompt__head battle-prompt__handle" @pointerdown="!compact && mtDrag.onPointerDown($event)">
        <div>
          <p class="battle-prompt__context">神秘科技结算 · {{ mtBoard === 'self' ? '你的海域' : '对手海域' }}</p>
          <h2 class="game-target__title" data-testid="mystery-tech-target-title">{{ mtTitle }}</h2>
          <span class="battle-prompt__drag-note">拖动标题可移动</span>
        </div>
        <div class="game-mt-target__clock" :class="{ 'is-urgent': mtUrgent }" data-testid="mystery-tech-target-countdown" role="timer" :aria-label="'剩余 ' + mtSeconds + ' 秒'">
          <b>{{ mtSeconds }}</b><span>秒</span>
        </div>
      </header>
      <div class="game-target__main">
        <p class="game-target__hint" data-testid="mystery-tech-target-hint">{{ mtHint }}</p>
        <div v-if="mtShips.length" class="game-target__row game-target__choices game-mt-target__ships" :aria-label="mysteryTarget.target.value?.kind === 'revive' ? '选择残骸' : '选择目标舰'">
          <button
            v-for="ship in mtShips"
            :key="ship.shipIndex"
            type="button"
            class="button game-target__option"
            :class="{ 'game__action--active': ship.picked }"
            :aria-pressed="ship.picked"
            :disabled="mtSubmitting"
            :data-testid="'mystery-tech-ship-' + ship.shipIndex"
            @click="mysteryTarget.pickShip(ship.shipIndex)"
          >{{ ship.label }}</button>
        </div>
        <p class="game-target__selected battle-prompt__progress" data-testid="mystery-tech-target-selected" aria-live="polite">{{ mtProgress }}</p>
        <p v-if="mtError" class="game-target__error battle-prompt__error" data-testid="mystery-tech-error" role="alert">{{ mtError }}</p>
      </div>
      <div class="game-target__controls">
        <p class="battle-prompt__status" :class="{ 'is-ready': mtCanConfirm }" role="status">{{ mtSubmitting ? '正在提交…' : mtCanConfirm ? '目标已就绪，确认后立即结算。' : '超时由服务器按规则处理。' }}</p>
        <div class="game-target__row game-target__actions">
          <button type="button" class="button game-target__confirm" :class="{ 'is-disabled': !mtCanConfirm }" data-testid="mystery-tech-target-confirm" :aria-disabled="!mtCanConfirm" @click="mysteryTarget.confirm()">{{ mtSubmitting ? '提交中…' : '确认' }}</button>
          <button type="button" class="button button--ghost" data-testid="mystery-tech-target-clear" :disabled="mtSubmitting" @click="mysteryTarget.clearDraft()">重选</button>
        </div>
      </div>
    </section>

    <BoardTargetWindow v-if="selection" :side="targetBoard ?? 'opponent'" :arena="gameEl" :positions="boardTargetPositions" class="game-target battle-prompt" data-testid="game-target" aria-label="目标选择" role="region">
      <template #head>
        <div><p class="battle-prompt__context">卡牌目标选择</p><h2 class="game-target__title" data-testid="game-target-title">{{ targetTitle }}</h2><span class="battle-prompt__drag-note">拖动标题可移动</span></div>
        <CardFaceArt v-if="ownCardArt(selection.card.name)" class="battle-prompt__card-art" :name="selection.card.name" :skin-id="ownSkinId(selection.card.name)" context="hand" alt="" draggable="false" />
      </template>
      <div class="game-target__main">
        <ol v-if="selection.card.name === '神之宣告'" class="battle-prompt__steps" aria-label="施放步骤"><li :class="{ 'is-complete': selection.picks.length === 2 }">选两艘己方战舰</li><li :class="{ 'is-current': selection.picks.length === 2, 'is-complete': selection.effectChoice !== null }">选择一种效果</li></ol>
        <p class="game-target__hint" data-testid="game-target-hint">{{ targetHint }}</p>
        <p v-if="selection.priorityToken !== undefined" class="battle-prompt__deadline" data-testid="game-phase-target-countdown">阶段响应剩余 {{ priorityRemaining }} 秒，超时自动放行。</p>
        <p v-else-if="selection.chainWindow" class="battle-prompt__deadline">连锁响应剩余 {{ chainRemaining }} 秒，超时自动放行。</p>
        <p class="game-target__selected battle-prompt__progress" data-testid="game-target-selected" aria-live="polite">已选：{{ pickCountText }}</p>
        <p v-if="selection.error" class="game-target__error battle-prompt__error" data-testid="game-target-error" role="alert">{{ selection.error }}</p>
      </div>
      <div class="game-target__controls">
        <div v-if="selection.descriptor.kind === 'line'" class="game-target__row game-target__choices" aria-label="轰炸方向">
          <button type="button" class="button game-target__option" :class="{ 'game__action--active': selection.lineDir === 'row' }" :aria-pressed="selection.lineDir === 'row'" data-testid="game-target-line-row" @click="setLineDir('row')">整行</button>
          <button type="button" class="button game-target__option" :class="{ 'game__action--active': selection.lineDir === 'col' }" :aria-pressed="selection.lineDir === 'col'" data-testid="game-target-line-col" @click="setLineDir('col')">整列</button>
        </div>
        <div v-if="selection.descriptor.kind === 'shenwei'" class="game-target__row game-target__choices" aria-label="作用海域">
          <button type="button" class="button game-target__option" :class="{ 'game__action--active': selection.board === 'self' }" :aria-pressed="selection.board === 'self'" data-testid="game-target-board-self" @click="setBoardSide('self')">我的棋盘</button>
          <button type="button" class="button game-target__option" :class="{ 'game__action--active': selection.board === 'opponent' }" :aria-pressed="selection.board === 'opponent'" data-testid="game-target-board-opponent" @click="setBoardSide('opponent')">对手棋盘</button>
        </div>
        <div v-if="selection.card.name === '神之宣告'" class="game-target__effects" aria-label="选择神之宣告效果">
          <button type="button" class="button game-target__option game-target__effect" :class="{ 'game__action--active': selection.effectChoice === 1 }" :aria-pressed="selection.effectChoice === 1" data-testid="game-target-effect-destroy" @click="setEffectChoice(1)"><strong>摧毁对方一艘战舰</strong><span>选择此效果</span><b v-if="selection.effectChoice === 1" aria-hidden="true">✓</b></button>
          <button type="button" class="button game-target__option game-target__effect" :class="{ 'game__action--active': selection.effectChoice === 2 }" :aria-pressed="selection.effectChoice === 2" data-testid="game-target-effect-skip" @click="setEffectChoice(2)"><strong>跳过对方本回合</strong><span>选择此效果</span><b v-if="selection.effectChoice === 2" aria-hidden="true">✓</b></button>
        </div>
        <p class="battle-prompt__status" :class="{ 'is-ready': canConfirm }" role="status">{{ targetStatus }}</p>
        <div class="game-target__row game-target__actions">
          <button type="button" class="button game-target__confirm" :class="{ 'is-disabled': !canConfirm }" data-testid="game-target-confirm" :aria-disabled="!canConfirm" @click="confirmSelection">确认使用</button>
          <button type="button" class="button button--ghost" data-testid="game-target-cancel" @click="cancelSelection">取消</button>
        </div>
      </div>
    </BoardTargetWindow>

    <BoardTargetWindow v-if="commanderSacrifice" side="self" :arena="gameEl" :positions="boardTargetPositions" class="game-target battle-prompt" data-testid="commander-sacrifice-picker" aria-label="弃舰筹谋选择牺牲战舰" role="region">
      <template #head>
        <div><p class="battle-prompt__context">指挥官技能</p><h2>弃舰筹谋 · 选择战舰</h2><span class="battle-prompt__drag-note">拖动标题可移动</span></div>
      </template>
      <div class="game-target__main">
        <p class="game-target__hint">{{ commanderSacrificeHint }}</p>
        <p v-if="commanderSacrifice.opportunity.kind === 'priority'" class="battle-prompt__deadline" data-testid="commander-sacrifice-countdown">阶段响应剩余 {{ priorityRemaining }} 秒</p>
        <p v-else-if="commanderSacrifice.opportunity.kind === 'chain'" class="battle-prompt__deadline" data-testid="commander-sacrifice-countdown">连锁响应剩余 {{ chainRemaining }} 秒</p>
        <p class="game-target__selected battle-prompt__progress" data-testid="commander-sacrifice-selected" aria-live="polite">{{ selectedSacrificeShip ? '已选中 1 艘战舰，可点击另一艘更换。' : '尚未选中战舰' }}</p>
        <p v-if="commanderSacrifice.error" class="battle-prompt__error" role="alert">{{ commanderSacrifice.error }}</p>
      </div>
      <div class="game-target__row game-target__actions">
        <button type="button" class="button game-target__confirm" data-testid="commander-sacrifice-confirm" :disabled="!selectedSacrificeShip || busy" @click="confirmCommanderSacrifice">{{ busy ? '正在发动…' : '确认发动' }}</button>
        <button type="button" class="button button--ghost" data-testid="commander-sacrifice-cancel" :disabled="busy" @click="cancelCommanderSacrifice">取消</button>
      </div>
    </BoardTargetWindow>

    <Transition name="chain-fade">
    <div
      v-if="chainPanelOpen"
      class="game-chain-scrim"
      :class="{ 'game-chain-scrim--modal': !!chainWindow }"
      data-testid="game-chain-scrim"
    >
    <section
      ref="chainPanelEl"
      :style="chainPanelStyle"
      class="game-chain-panel battle-prompt"
      :class="{ 'is-dragging': chainDrag.state.value.dragging }"
      data-testid="game-chain-overlay"
      role="dialog"
      :aria-modal="chainWindow ? 'true' : undefined"
      aria-label="连锁"
    >
      <header ref="chainHeadEl" class="game-chain-panel__head battle-prompt__head battle-prompt__handle" @pointerdown="!compact && chainDrag.onPointerDown($event)">
        <div><p class="battle-prompt__context">连锁响应</p><h2 class="game-chain-panel__title">是否接续这次连锁？</h2><span class="battle-prompt__drag-note">拖动标题可移动</span></div>
      </header>
      <section v-if="chainWindow" class="game-chain-window" data-testid="game-chain-window">
        <div ref="chainBodyEl" class="game-chain-window__body" :class="{ 'is-reading': compact && mobileChainRead }">
        <p class="game-chain-window__card">
          {{ chainWindow.caster === state.player_id ? '你发动了' : '对方发动了' }}{{ chainWindow.triggerSkillId ? '指挥官技能' : '魔法卡' }}
          <span class="chain-preview-anchor" @mouseleave="!compact && (chainPreviewSource = '')">
            <button type="button" class="game-chain-ref" data-testid="game-chain-window-card" :aria-describedby="chainPreviewSource === 'trigger' ? 'chain-trigger-preview' : undefined"
              @mouseenter="canHover && !compact && inspectChain(chainWindow.card, 'trigger')" @focus="canHover && !compact && inspectChain(chainWindow.card, 'trigger')" @blur="!compact && (chainPreviewSource = '')" @click="inspectChain(chainWindow.card, 'trigger')"><CommanderSkillIcon v-if="chainWindow.triggerSkillId" :skill-id="chainWindow.triggerSkillId" />【{{ chainWindow.card?.name || '魔法卡' }}】</button>
            <span v-if="chainInspect && chainPreviewSource === 'trigger'" id="chain-trigger-preview" class="chain-effect-preview" data-testid="game-chain-inspect" role="tooltip">
              <b data-testid="game-chain-inspect-name">{{ chainInspect.name }}</b><small>速阶 {{ chainInspect.speed }}</small><span data-testid="game-chain-inspect-desc">{{ chainInspect.description || '暂无效果描述' }}</span>
            </span>
          </span>
        </p>
        <span class="visually-hidden" data-testid="game-chain-window-caster">{{ chainWindow.caster === state.player_id ? selfName : opponentName }}</span>
        <div class="game-chain-clock">
          <div class="game-chain-ring" :style="{ '--chain-progress': String(chainProgress) }" aria-hidden="true"></div>
          <p class="game-chain-countdown" data-testid="game-chain-window-countdown" :aria-label="'剩余 ' + chainRemaining + ' 秒'">{{ chainRemaining }}</p>
        </div>
        <p class="game-chain-window__hint" data-testid="game-chain-hint">{{ canHover && !compact ? '把鼠标移到卡上可以看效果，点一下即打出；上面的卡名也能看对方那张卡。' : '点卡牌阅读效果，确认后点击「接续此卡」；点上面的卡名可看触发卡。' }}不响应请点「不响应」。</p>
        <div class="game-chain-options">
          <div v-if="chainWindow.commanderSkill" class="chain-preview-anchor" style="grid-column:1/-1;">
            <div style="display:flex;flex-direction:column;gap:6px;padding:8px 10px;border-radius:10px;border:1px solid #facc15;background:rgb(234 179 84 / 12%);">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                <div>
                  <strong style="color:#fef08a;"><CommanderSkillIcon :skill-id="String(chainWindow.commanderSkill.id)" />【{{ chainWindow.commanderSkill.name }}】</strong>
                  <small style="color:#bae6fd;margin-left:6px;">{{ chainWindow.commanderSkill.commander_name }} · 速阶 {{ chainWindow.commanderSkill.speed || 3 }} 指挥官技能</small>
                </div>
                <button
                  type="button"
                  class="button button--primary"
                  data-testid="game-chain-commander-skill-btn"
                  :disabled="busy || chainRemaining <= 0"
                  @click="respondChainCommanderSkill"
                >{{ chainWindow.commanderSkill.id === 'sacrifice_gambit' ? '选择战舰' : '连锁发动指挥官技能' }}</button>
              </div>
              <small style="color:#dcebf7;">{{ chainWindow.commanderSkill.description }}</small>
            </div>
          </div>
          <div v-for="(card, index) in speed3Hand" :key="chainCardTestId(card, index, speed3Hand)" class="chain-preview-anchor" @mouseleave="!compact && (chainPreviewSource = '')">
            <button type="button" class="game-chain-option" :class="{ 'is-inspected': chainInspect?.name === card.name }" :data-testid="chainCardTestId(card, index, speed3Hand)"
              :disabled="!!chainResponseReason(card)" :title="chainResponseReason(card)"
              :aria-describedby="chainPreviewSource === 'hand-' + index ? 'chain-hand-preview-' + index : undefined"
              @mouseenter="canHover && !compact && inspectChain(card, 'hand-' + index)" @focus="canHover && !compact && inspectChain(card, 'hand-' + index)" @blur="!compact && (chainPreviewSource = '')" @click="onChainCardClick(card); if (!canHover) chainPreviewSource = 'hand-' + index">
              <CardFaceArt v-if="ownCardArt(card.name)" class="game-chain-option__art" :name="card.name" :skin-id="ownSkinId(card.name)" context="hand" alt="" draggable="false" /><b>{{ card.name }}</b><small>速阶 {{ fullCard(card)?.speed }}</small><span class="game-chain-option__desc">{{ fullCard(card)?.description || '暂无效果描述' }}</span>
            </button>
            <span v-if="chainInspect && chainPreviewSource === 'hand-' + index" :id="'chain-hand-preview-' + index" class="chain-effect-preview" data-testid="game-chain-inspect" role="tooltip"><b data-testid="game-chain-inspect-name">{{ chainInspect.name }}</b><small>速阶 {{ chainInspect.speed }}</small><span data-testid="game-chain-inspect-desc">{{ chainInspect.description || '暂无效果描述' }}</span></span>
          </div>
          <p v-if="!speed3Hand.length" class="game-chain-no-options">手中没有可响应的速阶 3 魔法卡。</p>
        </div>
        <div v-if="compact && mobileChainRead" class="game-chain-mobile-effect" data-testid="game-chain-mobile-effect">
          <strong>{{ mobileChainRead.name }}</strong><p>{{ mobileChainRead.description }}</p>
        </div>
        </div>
        <div class="game-chain-window__actions">
          <button v-if="compact && chainPreviewSource !== 'trigger' && mobileChainCard" type="button" class="button button--primary" data-testid="game-chain-confirm" :disabled="!!chainResponseReason(mobileChainCard)" :title="chainResponseReason(mobileChainCard)" @click="respondChain(mobileChainCard)">接续此卡</button>
          <button type="button" class="button button--ghost" data-testid="game-chain-collapse" @click="chainPreviewSource = ''; match.collapseChainWindow()">暂时收起 · 查看棋盘</button>
          <button type="button" class="button button--ghost" data-testid="game-chain-pass" @click="passChain">不响应</button>
        </div>
        <span class="visually-hidden" data-testid="game-chain-window-consequence">不响应将放弃本次连锁机会，对方卡牌继续结算。</span>
      </section>
    </section>
    </div>
    </Transition>

    <BoardTargetWindow v-if="shieldOpen && !cardEffects.busy && !shieldSubmitting" side="self" :arena="gameEl" :positions="boardTargetPositions" class="game-dialog game-shield-choice game-pick-float battle-prompt" data-testid="game-shield-choice" role="dialog" aria-label="仁王之盾选择">
      <template #head><div><p class="battle-prompt__context">选择保护目标</p><h2 class="game-dialog__title" data-testid="game-shield-choice-title">「仁王之盾」：请选择要保护的战舰</h2><span class="battle-prompt__drag-note">拖动标题可移动</span></div><CardFaceArt v-if="ownCardArt('仁王之盾')" class="battle-prompt__card-art" name="仁王之盾" :skin-id="ownSkinId('仁王之盾')" context="hand" alt="" draggable="false" /></template>
      <p class="game-dialog__hint" data-testid="game-shield-choice-hint">在自己海域点击高亮的战舰格；再点一次取消选择。</p>
      <p class="game-dialog__hint battle-prompt__progress" data-testid="game-shield-choice-count" aria-live="polite">已选 {{ shieldPicks.length }} / 3 艘</p>
      <p v-if="shieldError" class="game-dialog__error" data-testid="game-shield-choice-error">{{ shieldError }}</p>
      <p class="game-dialog__hint" data-testid="game-shield-choice-status">超过本局思考时限会自动选择；点「取消选择」可放弃本次加盾。</p>
      <div class="game-dialog__actions">
        <button type="button" class="button button--primary" data-testid="game-shield-choice-confirm" :disabled="shieldPicks.length === 0" @click="confirmShieldChoice">确认加盾</button>
        <button type="button" class="button button--ghost" data-testid="game-shield-choice-cancel" @click="cancelShieldChoice">取消选择</button>
      </div>
    </BoardTargetWindow>

    <BoardTargetWindow v-if="match.pickRequest && !cardEffects.busy && !placementOpen" side="self" :arena="gameEl" :positions="boardTargetPositions" class="game-dialog game-pick game-pick-float battle-prompt" data-testid="game-ship-pick" role="alertdialog" aria-label="选船">
      <template #head><div><p class="battle-prompt__context">等待你的选择</p><h2 class="game-dialog__title">请选择一艘自己的战舰</h2><span class="battle-prompt__drag-note">拖动标题可移动</span></div></template>
      <p class="game-dialog__hint" data-testid="game-ship-pick-message">{{ match.pickRequest.message }}</p>
      <p class="game-dialog__hint battle-prompt__status">{{ pickSubmitting ? '正在确认选择…' : '在己方海域点击高亮的战舰，即可确认选择。' }}</p>
    </BoardTargetWindow>


    <MobileCardReader
      v-if="compact && detailOpen && hand[selectedCardIndex] && !picking"
      :card="fullCard(hand[selectedCardIndex])!"
      :reason="cardDisabled(hand[selectedCardIndex])"
      :can-discard="canPapalDiscard"
      :discard-reason="writeWaitReason"
      :pending="busy"
      @close="cancelCardSelection" @use="useSelectedCard" @discard="discardSelectedForAttacks"
    />

    <AppOverlay v-if="mutationInfoOpen && state.mutations" id="game-mutation-info" :priority="120" labelledby="game-mutation-info-title" @close="mutationInfoOpen = null">
      <section class="game-mutation-info" data-testid="game-mutation-info-content">
        <h2 id="game-mutation-info-title">{{ mutationInfoOpen === 'entries' ? '本局生效突变' : '对手公开手牌' }}</h2>
        <MutationList v-if="mutationInfoOpen === 'entries'" :entries="state.mutations.entries" />
        <p v-else data-testid="game-opponent-hand-list">{{ state.opponent_hand_names.join('、') || '对手当前没有手牌' }}</p>
        <button type="button" class="button button--ghost" data-testid="game-mutation-info-close" @click="mutationInfoOpen = null">关闭</button>
      </section>
    </AppOverlay>

    <AppOverlay v-if="mutationDiscard" id="game-mutation-discard" :priority="160" labelledby="game-mutation-discard-title" @close="cancelMutationDiscard">
      <section class="game-papal-picker battle-prompt">
        <header><h2 id="game-mutation-discard-title">弃潮祭 · 选择额外弃牌</h2><button type="button" class="button button--ghost" data-testid="game-mutation-discard-cancel" @click="cancelMutationDiscard">取消出牌</button></header>
        <p>发动「{{ mutationDiscard.card.name }}」需要额外弃置另一张手牌。点击下方手牌后才会发送出牌；取消不会弃牌。</p>
        <div class="game-papal-cards">
          <button v-for="(card,index) in state.hand" :key="index" type="button" :data-testid="'game-mutation-discard-card-' + index" :disabled="index === mutationDiscard.castIndex || busy" @click="chooseMutationDiscard(index)">
            <CardFaceArt v-if="ownCardArt(String(card.name))" :name="String(card.name)" :skin-id="ownSkinId(String(card.name))" context="hand" alt="" /><span><strong>{{ card.name }}</strong><small>{{ index === mutationDiscard.castIndex ? '本次发动的牌，不能额外弃置' : '弃置此牌并发动' }}</small></span>
          </button>
        </div>
      </section>
    </AppOverlay>

    <AppOverlay v-if="papalChoosing" id="game-papal-picker" :priority="150" labelledby="game-papal-title" @close="!busy && (papalChoosing = false)">
      <PapalDiscardPicker :cards="hand" :attacks="state.attacks_remaining" :pending="busy" :error="papalError" @confirm="submitPapalDiscard" @close="papalChoosing = false" />
    </AppOverlay>

    <PlayerCardDialog
      v-if="playerCardSide"
      :side="playerCardSide"
      :name="playerCardSide === 'opponent' ? opponentName : selfName"
      :card="playerCardSide === 'opponent' ? playerCards.opponent.value : playerCards.self.value"
      :is-ai="Boolean(state.is_ai_room)"
      @close="playerCardSide = null"
    />

    <section v-if="logOpen" class="game-drawer game-drawer--log" data-testid="game-log-drawer" role="dialog" aria-label="对局日志">
      <header class="game-drawer__head">
        <h2 class="game-drawer__title">对局日志</h2>
        <button type="button" class="game-close" data-testid="game-log-drawer-close" aria-label="关闭日志" @click="logOpen = false">×</button>
      </header>
      <p v-if="!logs.length" class="game-drawer__empty" data-testid="game-log-empty">暂无记录</p>
      <ol v-else class="game-log" data-testid="game-log">
        <li v-for="(entry, index) in logs" :key="'log-' + index" class="game-log__entry" :data-testid="'game-log-entry-' + index">
          {{ entry.text }}
        </li>
      </ol>
    </section>

    <section
      v-if="quickChatOpen || (!compact && !chatDismissed)"
      class="game-drawer game-drawer--chat"
      :class="{ 'game-float': !compact }"
      :style="compact ? undefined : { left: chatDrag.state.value.x + 'px', top: chatDrag.state.value.y + 'px' }"
      data-testid="game-quick-chat"
      aria-label="局内聊天"
      ref="chatPanelEl"
    >
      <header
        class="game-drawer__head"
        :class="{ 'game-float__head': !compact }"
        @pointerdown="compact ? undefined : chatDrag.onPointerDown($event)"
      >
        <h2 class="game-drawer__title" ref="chatHeadEl">局内聊天{{ compact ? '' : '（可拖动）' }}</h2>
        <button
          type="button"
          class="game-close"
          data-testid="game-quick-chat-close"
          aria-label="关闭聊天"
          @click="quickPhrasesOpen = false; quickChatOpen = false; if (!compact) chatDismissed = true"
        >×</button>
      </header>
      <section class="game-chat-text" data-testid="game-chat" aria-label="文字聊天">
        <ol ref="chatLogEl" class="game-chat-log" data-testid="game-chat-messages" aria-live="polite">
          <li
            v-for="(message, index) in chatTimeline"
            :key="message.key"
            class="game-chat-line"
            :class="{ 'game-chat-line--mine': message.mine }"
            :data-testid="'game-chat-message-' + index"
          >
            <b>{{ message.name }}</b>：{{ message.text }}
          </li>
        </ol>
        <p v-if="!chatTimeline.length" class="game-drawer__empty" data-testid="game-chat-empty">还没有人说话</p>
        <p v-if="chatError" class="game-dialog__error" data-testid="game-chat-error">{{ chatError }}</p>
        <div class="game-chat-form">
          <input
            v-model="chatDraft"
            class="game-chat-input"
            type="text"
            :maxlength="CHAT_MAX_LENGTH"
            placeholder="说点什么…"
            aria-label="聊天内容"
            data-testid="game-chat-input"
            @keydown.enter.prevent="sendChat"
          />
          <button
            type="button"
            class="button button--ghost game-chat-quick-toggle"
            :class="{ 'is-open': quickPhrasesOpen }"
            :aria-expanded="quickPhrasesOpen ? 'true' : 'false'"
            aria-controls="game-quick-phrases"
            data-testid="game-quick-chat-toggle"
            @click="quickPhrasesOpen = !quickPhrasesOpen"
          >快捷语</button>
          <button type="button" class="button" data-testid="game-chat-send" @click="sendChat">发送</button>
        </div>
        <div v-if="quickPhrasesOpen" id="game-quick-phrases" class="game-chat-phrases" data-testid="game-quick-phrases">
          <ul class="game-chat-items">
            <li v-for="item in quickChatCatalog" :key="item.id">
              <button type="button" class="button button--ghost game-chat-item" :data-testid="'game-quick-chat-item-' + item.id" @click="sendQuickChat(item)">{{ item.text }}</button>
            </li>
          </ul>
          <p v-if="!quickChatCatalog.length" class="game-drawer__empty">快捷语目录暂不可用</p>
        </div>
      </section>

    </section>

    <Transition name="drawer">
      <section v-if="discardOpen" class="game-drawer game-drawer--discard" data-testid="game-discard-drawer" role="dialog" aria-label="弃牌堆">
        <header class="game-drawer__head">
          <h2 class="game-drawer__title">弃牌堆</h2>
          <button type="button" class="game-close" data-testid="game-discard-close" aria-label="关闭弃牌堆" @click="closeDiscardDrawer">×</button>
        </header>
        <p v-if="discardLoading" class="game-drawer__empty">正在读取弃牌堆…</p>
        <p v-if="discardError" class="game-dialog__error" data-testid="game-discard-error">{{ discardError }}</p>
        <p v-if="!discardLoading && !discardCards.length && !discardError" class="game-drawer__empty" data-testid="game-discard-empty">弃牌堆还是空的</p>
        <div class="game-discard-grid" data-testid="game-discard-grid">
          <button
            v-for="(card, index) in discardCards"
            :key="'discard-' + index + '-' + card.name"
            type="button"
            class="game-discard-card"
            :data-testid="'game-discard-card-' + index"
            :data-skin-id="card.skinId || undefined"
            :aria-label="card.name + '（查看效果详情）'"
            @mouseenter="showDiscardPreview(card)"
            @mouseleave="hideDiscardPreview()"
            @focus="showDiscardPreview(card)"
            @blur="hideDiscardPreview()"
            @click="openDiscardDetail(card)"
          >
            <img
              v-if="resolveCardArtUrl(card.name, card.skinId)"
              class="game-discard-card__art"
              :src="resolveCardArtUrl(card.name, card.skinId) || ''"
              :alt="card.name"
              :data-skin-id="card.skinId || undefined"
              draggable="false"
            />
            <span v-else class="game-discard-card__fallback">{{ card.name }}</span>
            <span class="game-discard-card__name">{{ card.name }}</span>
          </button>
        </div>
        <p class="game-drawer__empty">点牌查看效果详情。共享牌堆剩余 {{ state.deck_count }} 张。</p>
      </section>
    </Transition>
    <div v-if="discardDetail" class="game-discard-detail" data-testid="game-discard-detail" role="dialog" :aria-label="discardDetail.name + ' 效果详情'">
      <header class="game-discard-detail__head">
        <h3 class="game-discard-detail__title">{{ discardDetail.name }}</h3>
        <button type="button" class="game-close" data-testid="game-discard-detail-close" aria-label="关闭效果详情" @click="discardDetail = null">×</button>
      </header>
      <p class="game-discard-detail__meta">{{ typeLabel(discardDetail) }}</p>
      <p class="game-discard-detail__desc">{{ discardDetailInfo?.description || '服务端没有下发这张卡的效果描述。' }}</p>
    </div>
    <ChainAnimationOverlay :suspended="Boolean(placementRequest || selection || commanderSacrifice || match.pickRequest || match.shieldChoice || state.needs_reset)" />
    <CardEffectOverlay />
    <MagicPlacementPanel v-if="placementOpen && placementRequest" :request="placementRequest" :arena="gameEl" :positions="boardTargetPositions" :kind="placementKind" :title="placementTitle" :hint="placementHint" :selected="placementSelected" :busy="placementBusy" :error="placementError" :compact="compact" :tight="tight" @confirm="submitPlacement()" @cancel="submitPlacement(true)" />
    <MagicChoicePanel />
    <MagicDiscardPanel />
    <PhasePriorityPrompt :open="Boolean(priorityRequest && ui.phasePrompts && !priorityCollapsed && !commanderSacrifice && selection?.priorityToken === undefined)" :request="priorityRequest" :now="now" :busy="busy" :error="priorityError" @select="respondPriority" @select-commander-skill="respondPriorityCommanderSkill" @pass="passPriority" @collapse="priorityCollapsed = true" />

  </section>
</template>

<style scoped>
.game-mutations { display: flex; flex-direction: column; justify-content: center; flex: 0 1 180px; min-width: 70px; height: 100%; box-sizing: border-box; overflow: hidden; border: 1px solid var(--border-subtle); border-radius: 6px; background: var(--surface-chamber); padding: 2px 6px; color: var(--text-primary); font-size: 11px; cursor: pointer; text-align: left; line-height: 1.25; }
.game-mutations > b, .game-mutations > span { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.game-mutations > span { color: var(--text-secondary); }
.game-mutations--hand { flex-basis: 100px; white-space: nowrap; }
.game-mutation-info { padding: 20px; }
.game-mutation-info h2 { color: var(--text-primary); font-size: 18px; margin: 0 0 12px; }
.game-mutation-info > p { color: var(--text-secondary); line-height: 1.7; overflow-wrap: anywhere; }
:global(.app-overlay__panel[data-testid='game-mutation-info']) { width: min(640px, calc(100vw - 24px)); }
:global(.app-overlay__panel[data-testid='game-mutation-discard']) { width: min(560px, calc(100vw - 24px)); padding: 0; overflow: hidden; }
</style>

<style scoped src="./game-screen.css"></style>
<style src="./battle-prompt.css"></style>
<style scoped src="./card-inspect.css"></style>
<style scoped src="./game-mobile.css"></style>

<style scoped>
/* 只改变响应窗口的呈现，不改变连锁计时和响应状态。 */
.chain-fade-enter-active { transition:opacity 160ms ease-out; }
.chain-fade-leave-active { transition:opacity 120ms ease-in; pointer-events:none; }
.chain-fade-enter-from,.chain-fade-leave-to { opacity:0; }
@media(prefers-reduced-motion:reduce) {
  .chain-fade-enter-active,.chain-fade-leave-active { transition:none; }
}
</style>
