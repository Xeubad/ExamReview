<script setup>
import { computed, onMounted, ref } from 'vue'

import { api } from '../../api.js'
import { MAIN_TYPES, SUBTYPE_LABELS, TYPE_LABELS, getSubtypeLabel } from '../../lib/questionTypes.js'

const data = ref(null)
const error = ref('')
const loading = ref(false)

const maxActivity = computed(() =>
  Math.max(1, ...(data.value?.activity || []).map((day) => day.practice)),
)

const typeRows = computed(() =>
  MAIN_TYPES.map((type) => ({
    type,
    label: TYPE_LABELS[type],
    count: data.value?.questions?.by_type?.[type] || 0,
  })),
)

const subtypeRows = computed(() => {
  const raw = data.value?.questions?.by_subtype
  if (!raw || typeof raw !== 'object') return []
  return Object.keys(SUBTYPE_LABELS).map((subtype) => ({
    subtype,
    label: getSubtypeLabel(subtype),
    count: raw[subtype] || 0,
  })).filter((row) => row.count > 0 || raw[row.subtype] !== undefined)
})

const subtypeTotal = computed(() =>
  subtypeRows.value.reduce((sum, row) => sum + row.count, 0),
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.stats()
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="stats-panel">
    <p v-if="error" class="message error" role="alert">{{ error }}</p>
    <p v-else-if="loading || !data" class="state-message">正在统计…</p>
    <template v-else>
      <section class="score-grid">
        <div class="score-cell">
          <span class="score-value">{{ data.questions.total }}</span>
          <span class="score-label">题库总量</span>
        </div>
        <div class="score-cell">
          <span class="score-value">{{ data.practice.attempts }}</span>
          <span class="score-label">累计作答</span>
        </div>
        <div class="score-cell">
          <span class="score-value">{{ data.practice.accuracy }}%</span>
          <span class="score-label">作答正确率</span>
        </div>
        <div class="score-cell">
          <span class="score-value">{{ data.wrong_open }}</span>
          <span class="score-label">待复习错题</span>
        </div>
      </section>

      <section class="panel">
        <h2 class="panel-title">题型分布</h2>
        <ul class="bar-list">
          <li v-for="row in typeRows" :key="row.type" class="bar-row">
            <span class="bar-label">{{ row.label }}</span>
            <span class="bar-track">
              <span
                class="bar-fill"
                :style="{ width: `${data.questions.total ? (row.count / data.questions.total) * 100 : 0}%` }"
              />
            </span>
            <span class="bar-value">{{ row.count }}</span>
          </li>
        </ul>
      </section>

      <section v-if="subtypeRows.length" class="panel">
        <h2 class="panel-title">细分题型分布</h2>
        <ul class="bar-list">
          <li v-for="row in subtypeRows" :key="row.subtype" class="bar-row">
            <span class="bar-label">{{ row.label }}</span>
            <span class="bar-track">
              <span
                class="bar-fill"
                :style="{ width: `${subtypeTotal ? (row.count / subtypeTotal) * 100 : 0}%` }"
              />
            </span>
            <span class="bar-value">{{ row.count }}</span>
          </li>
        </ul>
      </section>

      <section class="panel">
        <h2 class="panel-title">模拟测试</h2>
        <p v-if="!data.simulations.count" class="state-message">还没有模拟记录。</p>
        <p v-else class="search-help">
          共 {{ data.simulations.count }} 次，平均 {{ data.simulations.average_score }} 分，最高
          {{ data.simulations.best_score }} 分。
        </p>
      </section>

      <section class="panel">
        <h2 class="panel-title">近 7 天作答</h2>
        <ul class="activity-list">
          <li v-for="day in data.activity" :key="day.date" class="activity-row">
            <span class="bar-label">{{ day.date.slice(5) }}</span>
            <span class="bar-track">
              <span class="bar-fill" :style="{ width: `${(day.practice / maxActivity) * 100}%` }" />
            </span>
            <span class="bar-value">{{ day.practice }}</span>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
