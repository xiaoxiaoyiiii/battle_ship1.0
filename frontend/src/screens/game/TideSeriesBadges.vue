<script setup lang="ts">
import { computed } from 'vue'
import { useTideSeriesStore } from '../../stores/tideSeries'
import './tideSeries.css'

const props = withDefaults(defineProps<{
  compact?: boolean
}>(), {
  compact: false,
})

const tide = useTideSeriesStore()
const items = computed(() => tide.state.restrictions_in_effect)
const visible = computed(() => tide.state.enabled && items.value.length > 0)
const score = computed(() => `${tide.state.score.self}:${tide.state.score.opponent}`)
</script>

<template>
  <div
    v-if="visible || tide.state.enabled"
    class="ts-badges"
    :data-compact="compact ? '1' : '0'"
    data-testid="tide-series-badges"
  >
    <span
      v-if="tide.state.enabled"
      class="ts-badge"
      data-testid="tide-series-score-chip"
      :title="'潮汐连战 ' + score"
    >
      连战 {{ score }} · 第 {{ tide.state.game_index }} 局
    </span>
    <span
      v-for="item in items"
      :key="item.id"
      class="ts-badge"
      :class="{ 'is-lock': item.id === 'commander_lock' }"
      :data-testid="'tide-series-badge-' + item.id"
      :title="item.summary"
    >
      {{ item.name }}
      <span v-if="item.id === 'commander_lock'">· 主动不可用</span>
    </span>
  </div>
</template>
