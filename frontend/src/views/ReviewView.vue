<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import Pagination from '../components/Pagination.vue'
import QuestionList from '../components/QuestionList.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import QuestionText from '../components/QuestionText.vue'
import ScopePicker from '../components/ScopePicker.vue'
import { api, getToken } from '../api.js'
import { STUDY_FILTERS, TYPE_LABELS, stateBadges, todayBreakdown } from '../lib/quiz.js'
import { currentPhase, currentSubject, isAdmin, scopeReady, store } from '../store'

const PAGE_SIZE = 20
const CARD_BATCH = 100

const tab = ref('cards')

/* ---------- 范围盘点 ---------- */
const overview = ref(null)
const overviewError = ref('')

async function loadOverview() {
  overview.value = null
  overviewError.value = ''
  if (!scopeReady.value) return
  try {
    overview.value = await api.overview(store.scope)
  } catch (err) {
    if (!getToken()) store.token = ''
    overviewError.value = err.message
  }
}

function filterCount(key) {
  const data = overview.value
  if (!data) return ''
  const value = {
    today: data.today,
    unreviewed: data.unreviewed,
    unknown: data.unknown,
    flagged: data.flagged,
    sequential: data.total,
  }[key]
  return value === undefined ? '' : value
}

/* ---------- 卡片流 ---------- */
const filter = ref('today')
const cards = ref([])
const available = ref(0)
const cardIndex = ref(0)
const revealed = ref(false)
const cardLoading = ref(false)
const cardError = ref('')
const marking = ref(false)
const finished = ref(false)
const marks = ref({ known: 0, unknown: 0 })
let cardVersion = 0

const card = computed(() => cards.value[cardIndex.value] || null)
const remaining = computed(() => Math.max(0, available.value - cards.value.length))
const progressPercent = computed(() =>
  cards.value.length ? Math.round(((cardIndex.value + 1) / cards.value.length) * 100) : 0,
)
const filterLabel = computed(
  () => STUDY_FILTERS.find((item) => item.key === filter.value)?.label || '',
)

async function loadCards() {
  const version = ++cardVersion
  cards.value = []
  available.value = 0
  cardIndex.value = 0
  revealed.value = false
  finished.value = false
  cardError.value = ''
  marks.value = { known: 0, unknown: 0 }
  if (!scopeReady.value) return
  cardLoading.value = true
  try {
    const data = await api.quiz({ ...store.scope, mode: filter.value, count: CARD_BATCH })
    if (version !== cardVersion) return
    cards.value = data.items
    available.value = data.available
    finished.value = !data.items.length
  } catch (err) {
    if (version !== cardVersion) return
    if (!getToken()) store.token = ''
    cardError.value = err.message
  } finally {
    if (version === cardVersion) cardLoading.value = false
  }
}

function go(delta) {
  const next = cardIndex.value + delta
  if (next < 0 || next >= cards.value.length) return
  cardIndex.value = next
  revealed.value = false
}

function reveal() {
  revealed.value = true
}

async function mark(known) {
  if (!card.value || !revealed.value || marking.value) return
  marking.value = true
  cardError.value = ''
  try {
    const { progress } = await api.review(card.value.id, known)
    cards.value[cardIndex.value].state = progress
    marks.value[known ? 'known' : 'unknown'] += 1
    loadOverview()
    if (cardIndex.value + 1 < cards.value.length) {
      cardIndex.value += 1
      revealed.value = false
    } else {
      finished.value = true
    }
  } catch (err) {
    cardError.value = err.message
  } finally {
    marking.value = false
  }
}

async function toggleFlag() {
  if (!card.value) return
  cardError.value = ''
  try {
    const { progress } = await api.flag(card.value.id, !card.value.state?.flagged)
    cards.value[cardIndex.value].state = progress
    loadOverview()
  } catch (err) {
    cardError.value = err.message
  }
}

function onKey(event) {
  if (tab.value !== 'cards' || !card.value || finished.value) return
  const tag = event.target?.tagName
  if (['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON', 'A'].includes(tag)) return
  if (event.key === ' ' || event.key === 'Enter') {
    event.preventDefault()
    reveal()
  } else if (event.key === 'ArrowRight') {
    go(1)
  } else if (event.key === 'ArrowLeft') {
    go(-1)
  } else if (event.key === '1') {
    mark(true)
  } else if (event.key === '2') {
    mark(false)
  }
}

/* ---------- 查找 ---------- */
const keyword = ref('')
const appliedKeyword = ref('')
const typeFilter = ref('')
const items = ref([])
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const error = ref('')
const hideAnswers = ref(false)
const composing = ref(false)
const searchInput = ref(null)
const resultsHeading = ref(null)
let requestVersion = 0

const types = [
  { value: '', label: '全部题型' },
  { value: 'qa', label: '问答' },
  { value: 'single', label: '单选' },
  { value: 'multiple', label: '多选' },
  { value: 'judgment', label: '判断' },
]

const busy = computed(() => loading.value)

async function load(reset = true) {
  if (reset) offset.value = 0
  const version = ++requestVersion
  items.value = []
  total.value = 0
  error.value = ''
  if (!scopeReady.value) return
  loading.value = true
  try {
    const result = await api.search({
      ...store.scope,
      q: appliedKeyword.value,
      type: typeFilter.value,
      limit: PAGE_SIZE,
      offset: offset.value,
    })
    if (version !== requestVersion) return
    items.value = result.items
    total.value = result.total
  } catch (err) {
    if (version !== requestVersion) return
    if (!getToken()) store.token = ''
    error.value = err.message
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function submitSearch() {
  if (composing.value) return
  appliedKeyword.value = keyword.value.trim()
  hideAnswers.value = false
  load()
}

function clearSearch() {
  keyword.value = ''
  appliedKeyword.value = ''
  typeFilter.value = ''
  load()
  searchInput.value?.focus()
}

async function changePage(delta) {
  if (busy.value) return
  const next = offset.value + delta * PAGE_SIZE
  if (next < 0 || next >= total.value) return
  offset.value = next
  const pending = load(false)
  await nextTick()
  resultsHeading.value?.scrollIntoView({ block: 'start' })
  resultsHeading.value?.focus({ preventScroll: true })
  await pending
}

function switchTab(next) {
  tab.value = next
  if (next === 'list' && !items.value.length && !loading.value) load()
  if (next === 'cards') loadOverview()
}

watch(filter, () => loadCards())
watch(typeFilter, () => load())
watch(
  () => [store.scope.subject_id, store.scope.term_id, store.scope.phase_id],
  () => {
    loadOverview()
    if (tab.value === 'cards') loadCards()
    else load()
  },
)

onMounted(() => {
  window.addEventListener('keydown', onKey)
  if (!scopeReady.value) return
  loadOverview()
  loadCards()
})

onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <div class="view">
    <ScopePicker />

    <section v-if="overview" class="panel overview-panel" aria-label="本范围学习进度">
      <div class="score-grid">
        <div><strong>{{ overview.today }}</strong><span>今日任务</span></div>
        <div><strong>{{ overview.unreviewed }}</strong><span>没背过</span></div>
        <div><strong>{{ overview.unknown }}</strong><span>背过不会</span></div>
        <div><strong>{{ overview.wrong_open }}</strong><span>错题未掌握</span></div>
        <div><strong>{{ overview.flagged }}</strong><span>有疑问</span></div>
        <div><strong>{{ overview.accuracy }}%</strong><span>正确率</span></div>
      </div>
      <p class="overview-foot">
        今日任务 = {{ todayBreakdown(overview) }} · 本范围共 {{ overview.total }} 题 · 已作答
        {{ overview.attempts }} 次
      </p>
    </section>
    <p v-else-if="overviewError" class="message error" role="alert">{{ overviewError }}</p>

    <div class="tab-bar" role="tablist">
      <button
        class="tab-button" role="tab" :class="{ active: tab === 'cards' }" :aria-selected="tab === 'cards'"
        @click="switchTab('cards')"
      >卡片背题</button>
      <button
        class="tab-button" role="tab" :class="{ active: tab === 'list' }" :aria-selected="tab === 'list'"
        @click="switchTab('list')"
      >查找题目</button>
    </div>

    <section v-if="tab === 'cards'" class="study-deck" aria-label="背题卡片">
      <div class="chip-row" role="group" aria-label="背题范围">
        <button
          v-for="item in STUDY_FILTERS"
          :key="item.key"
          class="chip"
          :class="{ active: filter === item.key }"
          :aria-pressed="filter === item.key"
          @click="filter = item.key"
        >
          {{ item.label }} <span class="chip-count">{{ filterCount(item.key) }}</span>
        </button>
      </div>

      <p v-if="cardError" class="message error" role="alert">{{ cardError }}</p>
      <p v-else-if="cardLoading" class="state-message">正在抽题…</p>

      <div v-else-if="finished" class="panel deck-done">
        <template v-if="cards.length">
          <h2>这一批背完了</h2>
          <div class="score-grid">
            <div><strong>{{ marks.known }}</strong><span>标了会</span></div>
            <div><strong>{{ marks.unknown }}</strong><span>标了不会</span></div>
            <div><strong>{{ overview?.unknown ?? 0 }}</strong><span>本范围还不会</span></div>
          </div>
          <p class="scope-caption">
            {{ remaining ? `还有 ${remaining} 题没加载` : '本范围这一批已全部过完' }}
          </p>
          <div class="quick-links">
            <button class="btn-primary" @click="loadCards">再来一批</button>
            <router-link class="secondary-button" to="/quiz?mode=today">用今日任务刷题</router-link>
            <router-link class="secondary-button" to="/wrong">去错题本</router-link>
          </div>
        </template>
        <template v-else>
          <h2>「{{ filterLabel }}」里没有题目</h2>
          <p class="scope-caption">换个范围，或者直接按顺序把全部题目过一遍。</p>
          <div class="quick-links">
            <button class="btn-primary" @click="filter = 'sequential'">背全部题目</button>
            <router-link v-if="isAdmin" class="secondary-button" to="/manage">去导入题库</router-link>
          </div>
        </template>
      </div>

      <template v-else-if="card">
        <div class="progress-bar" role="presentation"><span :style="{ width: progressPercent + '%' }"></span></div>
        <article class="study-card">
          <div class="study-card-head">
            <span class="study-position">第 {{ cardIndex + 1 }} / {{ cards.length }} 题</span>
            <span v-if="card.type !== 'qa'" class="type-chip">{{ TYPE_LABELS[card.type] }}</span>
            <span class="state-badges">
              <span
                v-for="badge in stateBadges(card.state)"
                :key="badge.key"
                class="state-badge"
                :class="badge.key"
              >{{ badge.label }}</span>
            </span>
            <button
              class="btn-text flag-button"
              :aria-pressed="Boolean(card.state?.flagged)"
              @click="toggleFlag"
            >{{ card.state?.flagged ? '取消疑问' : '标为疑问' }}</button>
          </div>

          <QuestionText class="study-stem" :text="card.stem" />
          <QuestionOptions
            v-if="card.options.length && !revealed"
            :question="card"
            :model-value="[]"
            disabled
          />

          <div v-if="revealed" class="study-answer">
            <strong>答案</strong>
            <QuestionOptions
              v-if="card.options.length"
              mode="review"
              :question="card"
              :model-value="[]"
            />
            <QuestionText :text="card.answer" />
          </div>

          <div class="study-actions">
            <button v-if="!revealed" class="btn-primary reveal-button" @click="reveal">看答案</button>
            <template v-else>
              <button class="mark-known" :disabled="marking" @click="mark(true)">会了</button>
              <button class="mark-unknown" :disabled="marking" @click="mark(false)">不会</button>
            </template>
          </div>

          <div class="study-nav">
            <button class="btn-text" :disabled="cardIndex === 0" @click="go(-1)">← 上一题</button>
            <span class="study-hint">空格看答案 · 1 会了 · 2 不会</span>
            <button class="btn-text" :disabled="cardIndex + 1 >= cards.length" @click="go(1)">下一题 →</button>
          </div>
        </article>
      </template>
    </section>

    <template v-else>
      <section class="lookup-toolbar" aria-label="搜索题目">
        <form class="search-form" role="search" @submit.prevent="submitSearch">
          <label class="sr-only" for="keyword">搜索题目、答案或选项</label>
          <input
            id="keyword"
            ref="searchInput"
            v-model="keyword"
            type="search"
            maxlength="500"
            placeholder="输入题目、答案或选项关键词"
            enterkeyhint="search"
            autocomplete="off"
            :disabled="!scopeReady"
            @compositionstart="composing = true"
            @compositionend="composing = false"
          />
          <select v-model="typeFilter" aria-label="题型过滤" :disabled="!scopeReady">
            <option v-for="type in types" :key="type.value" :value="type.value">{{ type.label }}</option>
          </select>
          <button class="search-button" :disabled="!scopeReady">搜索</button>
        </form>
        <div class="search-options">
          <p class="search-help">多个关键词用空格分开，同时包含才算命中</p>
          <label class="reveal-control"><input v-model="hideAnswers" type="checkbox" /><span>隐藏答案</span></label>
        </div>
      </section>

      <section class="results" :aria-busy="busy" aria-label="题目与答案">
        <div ref="resultsHeading" class="results-heading" tabindex="-1">
          <div>
            <h2>
              {{ appliedKeyword ? '搜索结果' : '全部题目' }}
              <span v-if="!busy && !error" class="result-count">{{ total }} 题</span>
            </h2>
            <p v-if="scopeReady" class="scope-caption">
              {{ currentSubject?.name }} · {{ currentPhase?.name }}
              <template v-if="appliedKeyword"> · “{{ appliedKeyword }}”</template>
            </p>
          </div>
          <button v-if="keyword || appliedKeyword || typeFilter" class="text-button" @click="clearSearch">清空筛选</button>
        </div>

        <div v-if="error" class="message error" role="alert">
          <p>{{ error }}</p>
          <button class="secondary-button" @click="load(false)">重试</button>
        </div>
        <p v-else-if="busy" class="state-message">正在加载题目…</p>
        <template v-else>
          <QuestionList :items="items" :hide-answers="hideAnswers" :query="appliedKeyword" :offset="offset" />
          <div v-if="!items.length" class="empty-state">
            <h3>{{ appliedKeyword || typeFilter ? '没有找到匹配题目' : '当前范围暂无题目' }}</h3>
            <p>{{ appliedKeyword || typeFilter ? '试试更短的片段，或切换科目、范围和题型。' : '导入题库后，即可在这里复习和查找。' }}</p>
            <button v-if="appliedKeyword || typeFilter" class="secondary-button" @click="clearSearch">查看全部题目</button>
            <router-link v-if="isAdmin" class="search-button" to="/manage">去导入题库</router-link>
            <p v-else class="muted">题库由管理员导入。</p>
          </div>
        </template>
        <Pagination :total="total" :limit="PAGE_SIZE" :offset="offset" :busy="busy" @change="changePage" />
      </section>
    </template>
  </div>
</template>
