<script setup lang="ts">
/**
 * 潮汐连战局间流程：暗选限制 / 亮出 / 换将 / 系列结束。
 * 挂在 App，入座玩家在 start/placement/rps/game/game-over 路由可见。
 * 「已点未确认」会立刻 emit select；确认另发 confirm。超时由服务端按最后一次 select 结算。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useGameStore } from '../../stores/game'
import { useTideSeriesStore } from '../../stores/tideSeries'
import { useCommandersStore } from '../../stores/commanders'
import { useUiStore } from '../../stores/ui'
import { getSettlementSocket } from '../../realtime/settlement'
import {
  emitTideConfirmCommander,
  emitTideConfirmRestriction,
  emitTideSelectCommander,
  emitTideSelectRestriction,
} from '../../realtime/tideSeries'
import type { TideRestrictionId } from '../../stores/tideSeriesTypes'
import {
  formatCountdown,
  phaseTitle,
  remainingMsUntil,
  scoreText,
  tideSeriesReducedMotion,
} from './tideSeriesView'
import './tideSeries.css'

const game = useGameStore()
const tide = useTideSeriesStore()
const commanders = useCommandersStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()

const now = ref(Date.now())
const localRestriction = ref<TideRestrictionId | null>(null)
const localCommanderId = ref<string | null>(null)
const keepPreviousCommander = ref(true)
let tick: number | null = null

const seated = computed(() => {
  const name = String(route.name || '')
  return (name === 'game' || name === 'placement' || name === 'rps' || name === 'start' || name === 'game-over')
    && Boolean(game.state.room_id && game.state.player_id)
})

const reduced = computed(() => tideSeriesReducedMotion(ui.motion))
const snapshot = computed(() => tide.state)
const phase = computed(() => snapshot.value.phase)

const overlayOpen = computed(() => {
  if (!seated.value || !snapshot.value.enabled) return false
  return phase.value === 'pick_restriction'
    || phase.value === 'reveal_restriction'
    || phase.value === 'pick_commander'
    || phase.value === 'series_over'
})

const deadlineMs = computed(() =>
  remainingMsUntil(snapshot.value.deadline_ts, snapshot.value.remaining_ms, tide.receivedAt, now.value),
)
const seconds = computed(() => formatCountdown(deadlineMs.value))
const title = computed(() => phaseTitle(phase.value, snapshot.value.game_index))
const scoreLabel = computed(() => scoreText(snapshot.value.score))

const selectedRestriction = computed(
  () => localRestriction.value || snapshot.value.my_restriction_selected,
)
const canPickRestriction = computed(
  () => phase.value === 'pick_restriction' && !snapshot.value.my_restriction_confirmed && !tide.pending,
)
const canConfirmRestriction = computed(
  () => canPickRestriction.value && Boolean(selectedRestriction.value),
)

const selectedCommanderId = computed(() => {
  if (keepPreviousCommander.value) return null
  return localCommanderId.value ?? snapshot.value.my_commander?.commander_id ?? null
})

const canPickCommander = computed(
  () => phase.value === 'pick_commander' && !snapshot.value.my_commander?.confirmed && !tide.pending,
)

const unlockedCommanders = computed(() =>
  commanders.commanders.filter((item) => item.owned || item.id === commanders.selectedCommanderId),
)

watch(
  () => snapshot.value.my_restriction_selected,
  (id) => {
    if (id) localRestriction.value = id
  },
  { immediate: true },
)

watch(
  () => snapshot.value.phase,
  (next) => {
    if (next === 'pick_restriction') {
      localRestriction.value = snapshot.value.my_restriction_selected
    }
    if (next === 'pick_commander') {
      keepPreviousCommander.value = true
      localCommanderId.value = snapshot.value.my_commander?.commander_id ?? commanders.selectedCommanderId
      void commanders.load()
    }
  },
)

onMounted(() => {
  tick = window.setInterval(() => {
    now.value = Date.now()
  }, 200)
  void commanders.load()
})

onBeforeUnmount(() => {
  if (tick) window.clearInterval(tick)
})

async function pickRestriction(id: TideRestrictionId): Promise<void> {
  if (!canPickRestriction.value) return
  localRestriction.value = id
  const socket = getSettlementSocket()
  if (!socket) {
    tide.setError('还没有连上对局连接')
    return
  }
  await emitTideSelectRestriction(socket, id)
}

async function confirmRestriction(): Promise<void> {
  if (!canConfirmRestriction.value) return
  const socket = getSettlementSocket()
  if (!socket) {
    tide.setError('还没有连上对局连接')
    return
  }
  // 若只点了本地卡还没成功 select，先补一次 select 再 confirm。
  if (selectedRestriction.value && selectedRestriction.value !== snapshot.value.my_restriction_selected) {
    await emitTideSelectRestriction(socket, selectedRestriction.value)
  }
  await emitTideConfirmRestriction(socket)
}

async function chooseKeepCommander(): Promise<void> {
  if (!canPickCommander.value) return
  keepPreviousCommander.value = true
  localCommanderId.value = null
  const socket = getSettlementSocket()
  if (!socket) {
    tide.setError('还没有连上对局连接')
    return
  }
  await emitTideSelectCommander(socket, null, '')
}

async function chooseCommander(id: string, name: string): Promise<void> {
  if (!canPickCommander.value) return
  keepPreviousCommander.value = false
  localCommanderId.value = id
  const socket = getSettlementSocket()
  if (!socket) {
    tide.setError('还没有连上对局连接')
    return
  }
  await emitTideSelectCommander(socket, id, name)
}

async function confirmCommander(): Promise<void> {
  if (!canPickCommander.value) return
  const socket = getSettlementSocket()
  if (!socket) {
    tide.setError('还没有连上对局连接')
    return
  }
  if (keepPreviousCommander.value) {
    await emitTideSelectCommander(socket, null, '')
  } else if (localCommanderId.value) {
    const cmd = unlockedCommanders.value.find((item) => item.id === localCommanderId.value)
    await emitTideSelectCommander(socket, localCommanderId.value, cmd?.name || '')
  }
  await emitTideConfirmCommander(socket)
}

function leaveSeriesOver(): void {
  void router.push({ name: 'start' })
}

function restrictionName(id: TideRestrictionId | null | undefined): string {
  if (!id) return '未选择'
  const hit = snapshot.value.available_restrictions.find((item) => item.id === id)
  return hit?.name || id
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="overlayOpen"
      class="ts-overlay"
      :class="{ 'is-reduced': reduced }"
      data-testid="tide-series-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="tide-series-title"
    >
      <section class="ts-panel">
        <header class="ts-panel__head">
          <div>
            <p class="ts-panel__context">潮汐连战 · 先胜两局</p>
            <h2 id="tide-series-title" class="ts-panel__title">{{ title }}</h2>
            <p class="ts-panel__lead">
              系列比分 {{ scoreLabel }} · 同条限制只生效一次 · 每局只用本轮新选的限制
            </p>
          </div>
          <div
            v-if="phase === 'pick_restriction' || phase === 'pick_commander'"
            class="ts-panel__timer"
            data-testid="tide-series-timer"
            aria-live="polite"
          >
            {{ seconds }}
          </div>
        </header>

        <div class="ts-score" data-testid="tide-series-score">
          <span>我</span>
          <b>{{ snapshot.score.self }}</b>
          <span>:</span>
          <b>{{ snapshot.score.opponent }}</b>
          <span>对手</span>
        </div>

        <p v-if="tide.error" class="ts-error" data-testid="tide-series-error">{{ tide.error }}</p>

        <template v-if="phase === 'pick_restriction'">
          <div class="ts-grid" data-testid="tide-series-restriction-grid">
            <button
              v-for="item in snapshot.available_restrictions"
              :key="item.id"
              type="button"
              class="ts-card"
              :class="{ 'is-selected': selectedRestriction === item.id }"
              :data-testid="'tide-series-restriction-' + item.id"
              :disabled="!canPickRestriction || snapshot.my_restriction_confirmed"
              @click="pickRestriction(item.id)"
            >
              <span class="ts-card__name">{{ item.name }}</span>
              <span class="ts-card__summary">{{ item.summary }}</span>
            </button>
          </div>
          <p v-if="snapshot.my_restriction_confirmed" class="ts-note" data-testid="tide-series-restriction-waiting">
            已确认「{{ restrictionName(snapshot.my_restriction_selected) }}」，等待对方或超时同时亮出。
          </p>
          <p v-else-if="selectedRestriction" class="ts-note">
            已选择「{{ restrictionName(selectedRestriction) }}」（未确认也会在超时后按此生效）。
          </p>
          <div class="ts-actions">
            <button
              type="button"
              class="button"
              data-testid="tide-series-confirm-restriction"
              :disabled="!canConfirmRestriction"
              @click="confirmRestriction"
            >
              {{ tide.pending === 'confirm_restriction' ? '确认中…' : '确认限制' }}
            </button>
          </div>
        </template>

        <template v-else-if="phase === 'reveal_restriction'">
          <div class="ts-reveal" data-testid="tide-series-reveal">
            <div class="ts-reveal__row">
              <span>我方限制</span>
              <b>{{ restrictionName(snapshot.my_restriction_selected || snapshot.restrictions_revealed[0]) }}</b>
            </div>
            <div class="ts-reveal__row">
              <span>对方限制</span>
              <b>{{ restrictionName(snapshot.opponent_restriction_selected || snapshot.restrictions_revealed[1] || snapshot.restrictions_revealed[0]) }}</b>
            </div>
            <div class="ts-reveal__row">
              <span>本局生效（去重）</span>
              <b>{{ snapshot.restrictions_in_effect.map((item) => item.name).join('、') || '无' }}</b>
            </div>
          </div>
          <p class="ts-note">限制已亮出，即将进入换将。</p>
        </template>

        <template v-else-if="phase === 'pick_commander'">
          <div class="ts-cmd-list" data-testid="tide-series-commander-list">
            <button
              type="button"
              class="ts-cmd"
              :class="{ 'is-selected': keepPreviousCommander }"
              data-testid="tide-series-commander-keep"
              :disabled="!canPickCommander"
              @click="chooseKeepCommander"
            >
              <b>沿用上一局</b>
              <small style="display:block;opacity:.8;margin-top:4px;">可不换指挥官</small>
            </button>
            <button
              v-for="cmd in unlockedCommanders"
              :key="cmd.id"
              type="button"
              class="ts-cmd"
              :class="{ 'is-selected': !keepPreviousCommander && selectedCommanderId === cmd.id }"
              :data-testid="'tide-series-commander-' + cmd.id"
              :disabled="!canPickCommander"
              @click="chooseCommander(cmd.id, cmd.name)"
            >
              <b>{{ cmd.name }}</b>
              <small style="display:block;opacity:.8;margin-top:4px;">Lv.{{ cmd.progress?.level || 1 }}</small>
            </button>
          </div>
          <p v-if="snapshot.my_commander?.confirmed" class="ts-note" data-testid="tide-series-commander-waiting">
            已确认指挥官，等待对方或超时后开下一局。
          </p>
          <div class="ts-actions">
            <button
              type="button"
              class="button"
              data-testid="tide-series-confirm-commander"
              :disabled="!canPickCommander"
              @click="confirmCommander"
            >
              {{ tide.pending === 'confirm_commander' ? '确认中…' : '确认指挥官' }}
            </button>
          </div>
        </template>

        <template v-else-if="phase === 'series_over'">
          <div class="ts-series-over" data-testid="tide-series-over">
            <p>系列比分</p>
            <div class="ts-series-over__score">{{ scoreLabel }}</div>
            <p v-if="snapshot.series_reward">
              系列奖励：额外 {{ snapshot.series_reward.badges_awarded }} 徽记
              <span v-if="snapshot.series_reward.badges_capped">（日帽截断）</span>
              <span v-if="snapshot.series_reward.note"> · {{ snapshot.series_reward.note }}</span>
            </p>
            <p v-else>系列已结束。额外 8 徽记是否发放以服务端结算为准。</p>
            <div class="ts-actions" style="justify-content:center;">
              <button type="button" class="button" data-testid="tide-series-over-home" @click="leaveSeriesOver">
                返回首页
              </button>
            </div>
          </div>
        </template>
      </section>
    </div>
  </Teleport>
</template>
