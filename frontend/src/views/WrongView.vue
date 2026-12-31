<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Pagination from '../components/Pagination.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import QuestionText from '../components/QuestionText.vue'
import ScopePicker from '../components/ScopePicker.vue'
import { api } from '../api.js'
import {
  MAIN_TYPES,
  TYPE_LABELS,
  getAllowedSubtypes,
  getLanguageLabel,
  getSubtypeLabel,
  isValidSubtypeForType,
  normalizeSubtype,
} from '../lib/questionTypes.js'
import { imagesAt, tablesAt } from '../lib/questionMedia.js'
import { formatWorkbenchAnswerForDisplay } from '../lib/workbench.js'
import { currentBranch, currentPhase, scopeReady, store } from '../store'
import { branchLabel } from '../lib/scope.js'

const PAGE_SIZE = 20
const route = useRoute()
const router = useRouter()
const items = ref([])
const total = ref(0)
const offset = ref(0)
const type = ref(TYPE_LABELS[route.query.type] ? String(route.query.type) : '')
const subtype = ref(
  type.value && typeof route.query.subtype === 'string' && isValidSubtypeForType(type.value, route.query.subtype)
    ? route.query.subtype
    : '',
)
const mastered = ref(route.query.mastered === '1')
const summary = ref(null)
const error = ref('')
const loading = ref(false)
const busyId = ref(null)

const allowedSubtypes = computed(() => getAllowedSubtypes(type.value))

let requestVersion = 0

function saveQuery() {
  const query = {}
  if (type.value) query.type = type.value
  if (subtype.value) query.subtype = subtype.value
  if (mastered.value) query.mastered = '1'
  router.replace({ query }).catch(() => {})
}

async function load(reset = true) {
  const version = ++requestVersion
  if (reset) offset.value = 0
  items.value = []
  total.value = 0
  error.value = ''
  summary.value = null
  loading.value = false
  if (!scopeReady.value) return
  loading.value = true
  try {
    const [data, progress] = await Promise.all([api.wrongQuestions({
      ...store.scope,
      type: type.value,
      subtype: subtype.value,
      mastered: mastered.value,
      limit: PAGE_SIZE,
      offset: offset.value,
    }), api.progressSummary(store.scope)])
    if (version !== requestVersion) return
    if (data.total > 0 && offset.value >= data.total) {
      offset.value = Math.floor((data.total - 1) / PAGE_SIZE) * PAGE_SIZE
      return load(false)
    }
    summary.value = progress.overall
    items.value = data.items
    total.value = data.total
  } catch (err) {
    if (version === requestVersion) error.value = err.message
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

async function master(id) {
  busyId.value = id
  try {
    await api.setMastered(id, !mastered.value)
    await load(false)
  } catch (err) {
    error.value = err.message
  } finally {
    busyId.value = null
  }
}

function formatLastGiven(item) {
  if (!item?.last_given_text) return ''
  const subtype = item.type === 'fill' ? 'fill' : normalizeSubtype(item.type, item.subtype) || 'general'
  return formatWorkbenchAnswerForDisplay(subtype, item.last_given_text)
}

watch(type, (nextType) => {
  if (!getAllowedSubtypes(nextType).includes(subtype.value)) subtype.value = ''
})
watch([type, subtype, mastered], () => {
  saveQuery()
  load()
})
watch(
  () => [store.scope.branch_id, store.scope.year_id, store.scope.phase_id],
  () => load(),
)
onMounted(() => load())
</script>

<template>
  <div class="view">
    <ScopePicker />
    <div v-if="summary" class="score-grid panel">
      <div><strong>{{ summary.attempts }}</strong><span>作答次数</span></div>
      <div><strong>{{ summary.accuracy }}%</strong><span>正确率</span></div>
      <div><strong>{{ summary.answered }}</strong><span>已练题数</span></div>
      <div><strong>{{ summary.mastered }}</strong><span>已掌握</span></div>
    </div>

    <section class="results" :aria-busy="loading">
      <div class="results-heading">
        <div>
          <h2>错题本 <span class="result-count">{{ total }} 题</span></h2>
          <p class="scope-caption">{{ currentBranch ? branchLabel(currentBranch) : '' }} · {{ currentPhase?.name }} · 答错后自动收录，标记「已掌握」后移出</p>
        </div>
        <div class="heading-actions">
          <select v-model="mastered" class="filter-select" aria-label="掌握状态">
            <option :value="false">待复习</option><option :value="true">已掌握</option>
          </select>
          <select v-model="type" class="filter-select" aria-label="题型过滤">
            <option value="">全部题型</option>
            <option v-for="value in MAIN_TYPES" :key="value" :value="value">{{ TYPE_LABELS[value] }}</option>
          </select>
          <select v-if="allowedSubtypes.length" v-model="subtype" class="filter-select" aria-label="细分题型过滤">
            <option value="">全部子型</option>
            <option v-for="value in allowedSubtypes" :key="value" :value="value">{{ getSubtypeLabel(value, type) }}</option>
          </select>
          <router-link
            v-if="!mastered"
            class="secondary-button"
            :to="{
              path: '/quiz',
              query: {
                mode: 'wrong',
                ...(type ? { types: type } : {}),
                ...(subtype ? { subtypes: subtype } : {}),
              },
            }"
          >
            开始错题练习
          </router-link>
        </div>
      </div>

      <div v-if="error" class="message error" role="alert">
        <p>{{ error }}</p>
        <button class="secondary-button" @click="load(false)">重试</button>
      </div>
      <p v-else-if="loading" class="state-message">正在加载错题…</p>
      <p v-else-if="!items.length" class="state-message">当前范围没有{{ mastered ? '已掌握的题目' : '待复习的错题' }}。可以前往刷题页开始练习。</p>

      <div v-else class="question-list">
        <article v-for="item in items" :key="item.id" class="question-item">
          <div class="question-heading">
            <h3 class="question-number">
              <span class="type-chip">{{ TYPE_LABELS[item.type] }}</span>
              <span v-if="item.subtype" class="state-badge">{{ getSubtypeLabel(item.subtype, item.type) }}</span>
              <span v-if="item.language && item.language !== 'text'" class="state-badge">{{ getLanguageLabel(item.language) }}</span>
              错 {{ item.wrong_count }} 次
            </h3>
            <button class="answer-toggle" :disabled="busyId === item.id" @click="master(item.id)">
              {{ busyId === item.id ? '处理中…' : mastered ? '取消掌握' : '标记已掌握' }}
            </button>
          </div>
          <QuestionText class="question-text" :text="item.stem" :images="imagesAt(item.images, 'stem')" :tables="tablesAt(item.tables, 'stem')" />
          <QuestionOptions
            v-if="item.options.length"
            mode="review"
            :question="item"
            :model-value="[]"
          />
          <div
            v-if="!item.options.length || item.explanation || imagesAt(item.images, 'answer').length || tablesAt(item.tables, 'answer').length"
            class="answer"
          >
            <span class="answer-label">答案</span>
            <div>
              <QuestionText :text="item.options.length ? '' : item.answer" :images="imagesAt(item.images, 'answer')" :tables="tablesAt(item.tables, 'answer')" />
              <QuestionText v-if="item.explanation" :text="item.explanation" :images="imagesAt(item.images, 'explanation')" :tables="tablesAt(item.tables, 'explanation')" />
            </div>
          </div>
          <div v-if="item.last_given_text" class="answer">
            <span class="answer-label">上次作答</span>
            <div>
              <div class="readable-text">{{ formatLastGiven(item) }}</div>
            </div>
          </div>
          <p class="search-help">最近作答：{{ item.last_answered_at || '—' }}</p>
        </article>
      </div>

      <Pagination
        :total="total"
        :limit="PAGE_SIZE"
        :offset="offset"
        :busy="loading"
        @change="(delta) => { offset = Math.max(0, offset + delta * PAGE_SIZE); load(false) }"
      />
    </section>
  </div>
</template>
