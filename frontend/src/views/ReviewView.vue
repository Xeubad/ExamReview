<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import Pagination from '../components/Pagination.vue'
import QuestionList from '../components/QuestionList.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import QuestionText from '../components/QuestionText.vue'
import QuestionWorkbench from '../components/QuestionWorkbench.vue'
import ScopePicker from '../components/ScopePicker.vue'
import TypePicker from '../components/TypePicker.vue'
import { api, getToken } from '../api.js'
import { TYPE_LABELS, gradeAnswer } from '../lib/quiz.js'
import { matchesFillAnswer, reviewPresentation } from '../lib/reviewAnswers.js'
import { imagesAt, tablesAt } from '../lib/questionMedia.js'
import { buildStaticPreview, staticPreviewUnavailableReason } from '../lib/codePreview.js'
import { canStaticPreview, getSubtypeLabel, normalizeSubtype } from '../lib/questionTypes.js'
import {
  formatWorkbenchAnswerForDisplay,
  loadDraft,
  saveDraft,
} from '../lib/workbench.js'
import { currentBranch, currentPhase, isAdmin, scopeReady, store } from '../store'
import { branchLabel } from '../lib/scope.js'

const PAGE_SIZE = 20
const route = useRoute()
const router = useRouter()
const initialType = TYPE_LABELS[route.query.type] ? String(route.query.type) : ''

const tab = ref(route.query.tab === 'list' ? 'list' : 'cards')

/* ---------- 卡片流 ---------- */
const cardType = ref(initialType)
const cardSubtypes = ref([])
const cards = ref([])
const available = ref(0)
const cardIndex = ref(0)
const chosen = ref([])
const typedAnswer = ref('')
const revealed = ref(false)
const checked = ref(false)
const selfRating = ref(null)
const cardLoading = ref(false)
const cardError = ref('')
const finished = ref(false)
const storageNotice = ref('')
const draftLimitError = ref('')
let cardVersion = 0
let cardsStale = false

const card = computed(() => cards.value[cardIndex.value] || null)
const presentation = computed(() => reviewPresentation(card.value))
const writtenCard = computed(() => ['fill', 'open'].includes(presentation.value.kind))
const referenceOnly = computed(() => ['note', 'exercise'].includes(presentation.value.kind))
const cardSubtype = computed(() => {
  if (!card.value) return ''
  if (card.value.type === 'fill') return 'fill'
  return normalizeSubtype(card.value.type, card.value.subtype) || 'general'
})
const formattedTypedAnswer = computed(() =>
  formatWorkbenchAnswerForDisplay(cardSubtype.value, typedAnswer.value),
)
const staticPreview = computed(() =>
  canStaticPreview(card.value, revealed.value) ? buildStaticPreview(card.value?.answer || '') : null,
)
const staticPreviewHint = computed(() =>
  staticPreviewUnavailableReason(card.value, revealed.value, staticPreview.value),
)
const cardLabel = computed(() => {
  if (presentation.value.kind === 'note') return '知识点'
  if (presentation.value.kind === 'exercise') return '教材练习'
  const sub = getSubtypeLabel(card.value?.subtype, card.value?.type)
  return sub || TYPE_LABELS[card.value?.type]
})
const studyHint = computed(() => {
  if (referenceOnly.value || revealed.value) return ''
  if (writtenCard.value) return '先作答，再核对'
  return card.value?.type === 'multiple' ? '选完后对答案' : '点选项看结果'
})
const progressPercent = computed(() =>
  cards.value.length ? Math.round(((cardIndex.value + 1) / cards.value.length) * 100) : 0,
)
const verdict = computed(() => {
  if (!revealed.value || presentation.value.kind !== 'choice' || !chosen.value.length) return null
  return gradeAnswer(card.value, chosen.value)
})
const fillVerdict = computed(() => checked.value && presentation.value.kind === 'fill'
  ? matchesFillAnswer(typedAnswer.value, card.value.answer)
  : null)
const emptyTypeLabel = computed(() => TYPE_LABELS[cardType.value] || '全部题目')

function storage() {
  try { return window.localStorage } catch { return null }
}

function draftScopeFor(item) {
  if (!item) return null
  return {
    page: 'review',
    account: store.user?.id ?? '',
    questionId: item.id,
    revision: item.revision ?? '',
  }
}

function restoreCardDraft() {
  draftLimitError.value = ''
  const scope = draftScopeFor(card.value)
  if (!scope || !writtenCard.value) return
  const res = loadDraft(storage(), scope)
  if (!res.ok) {
    storageNotice.value = '浏览器本地存储不可用，刷新后草稿不会保留；你仍可正常作答。'
    return
  }
  storageNotice.value = ''
  typedAnswer.value = res.value || ''
}

function onTypedAnswerUpdate(value) {
  typedAnswer.value = value
  const scope = draftScopeFor(card.value)
  if (!scope) return
  const res = saveDraft(storage(), scope, value)
  if (!res.ok) {
    storageNotice.value = res.error || '浏览器无法保存本题草稿，刷新后不会保留；你仍可正常作答。'
  } else {
    storageNotice.value = ''
  }
}

function onDraftLimitError(state) {
  draftLimitError.value = state?.exceedsLimit ? state.error : ''
}

function resetAnswer() {
  chosen.value = []
  typedAnswer.value = ''
  revealed.value = false
  checked.value = false
  selfRating.value = null
  draftLimitError.value = ''
}

async function loadCards() {
  const version = ++cardVersion
  cards.value = []
  available.value = 0
  cardIndex.value = 0
  resetAnswer()
  finished.value = false
  cardError.value = ''
  if (!scopeReady.value) return
  cardLoading.value = true
  try {
    const data = await api.quiz({
      ...store.scope,
      mode: 'random',
      all_questions: true,
      ...(cardType.value ? { types: cardType.value } : {}),
      ...(cardSubtypes.value.length ? { subtypes: cardSubtypes.value.join(',') } : {}),
    })
    if (version !== cardVersion) return
    cards.value = data.items
    available.value = data.available
    finished.value = !data.items.length
    restoreCardDraft()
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
  if (next < 0) return
  if (next >= cards.value.length) {
    finished.value = true
    return
  }
  cardIndex.value = next
  resetAnswer()
  restoreCardDraft()
}

function choose(ids) {
  chosen.value = ids
  if (card.value?.type !== 'multiple') reveal()
}

function reveal() {
  revealed.value = true
}

function checkWrittenAnswer() {
  if (!writtenCard.value || revealed.value || draftLimitError.value || !typedAnswer.value.trim()) return
  checked.value = true
  reveal()
}

function onFillEnter(event) {
  // Some IMEs report the committing key as 229 rather than setting isComposing.
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  checkWrittenAnswer()
}

function onKey(event) {
  if (event.defaultPrevented || event.isComposing || tab.value !== 'cards' || !card.value || finished.value) return
  const tag = event.target?.tagName
  if (['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON', 'A'].includes(tag)) return
  if (event.key === ' ' || event.key === 'Enter') {
    if (referenceOnly.value) return
    event.preventDefault()
    if (!revealed.value) reveal()
  } else if (event.key === 'ArrowRight') {
    go(1)
  } else if (event.key === 'ArrowLeft') {
    go(-1)
  }
}

/* ---------- 查找 ---------- */
const keyword = ref('')
const appliedKeyword = ref('')
const typeFilter = ref(initialType)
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
  ...Object.entries(TYPE_LABELS).map(([value, label]) => ({ value, label })),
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
  else if (next === 'cards' && (cardsStale || (!cards.value.length && !finished.value))) {
    cardsStale = false
    loadCards()
  }
}

function saveQuery() {
  const query = {}
  if (tab.value === 'list') query.tab = 'list'
  const activeType = tab.value === 'list' ? typeFilter.value : cardType.value
  if (activeType) query.type = activeType
  router.replace({ query }).catch(() => {})
}

watch(cardType, () => {
  if (tab.value === 'cards') saveQuery()
  loadCards()
})
watch(() => cardSubtypes.value.join(','), () => {
  if (tab.value === 'cards') loadCards()
})
watch(typeFilter, () => {
  if (tab.value === 'list') saveQuery()
  load()
})
watch(tab, saveQuery)
watch(
  () => [store.scope.branch_id, store.scope.year_id, store.scope.phase_id],
  () => {
    if (tab.value === 'cards') loadCards()
    else {
      cardsStale = true
      load()
    }
  },
)

onMounted(() => {
  window.addEventListener('keydown', onKey)
  if (!scopeReady.value) return
  if (tab.value === 'list') load()
  else loadCards()
})

onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <div class="view">
    <ScopePicker />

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
      <TypePicker v-model="cardType" v-model:selected-subtypes="cardSubtypes" :types="types" show-subtypes />

      <p v-if="cardError" class="message error" role="alert">{{ cardError }}</p>
      <p v-else-if="cardLoading" class="state-message">正在抽题…</p>

      <div v-else-if="finished" class="panel deck-done">
        <template v-if="cards.length">
          <h2>这一批过完了</h2>
          <p class="scope-caption">本范围共 {{ available }} 题，再来一批会重新随机抽。</p>
          <div class="quick-links">
            <button class="btn-primary" @click="loadCards">再来一批</button>
            <router-link
              class="secondary-button"
              :to="{ path: '/quiz', query: cardType ? { types: cardType } : {} }"
            >去刷题</router-link>
            <router-link
              class="secondary-button"
              :to="{ path: '/wrong', query: cardType ? { type: cardType } : {} }"
            >去错题本</router-link>
          </div>
        </template>
        <template v-else>
          <h2>「{{ emptyTypeLabel }}」里没有题目</h2>
          <p class="scope-caption">换个范围，或者改选题型。</p>
          <div class="quick-links">
            <button v-if="cardType" class="btn-primary" @click="cardType = ''">看全部题型</button>
            <router-link v-if="isAdmin" class="secondary-button" to="/manage">去导入题库</router-link>
          </div>
        </template>
      </div>

      <template v-else-if="card">
        <div class="progress-bar" role="presentation"><span :style="{ width: progressPercent + '%' }"></span></div>
        <article class="study-card">
          <div class="study-card-head">
            <span class="study-position">第 {{ cardIndex + 1 }} / {{ cards.length }} 题</span>
            <span class="type-chip">{{ cardLabel }}</span>
          </div>

          <QuestionText class="study-stem" :text="card.stem" :images="imagesAt(card.images, 'stem')" :tables="tablesAt(card.tables, 'stem')" />
          <div v-if="!revealed && writtenCard" class="study-entry">
            <span>你的作答</span>
            <input
              v-if="presentation.kind === 'fill'"
              :key="`${card.id}-${card.revision || ''}`"
              :value="typedAnswer"
              type="text"
              placeholder="填写答案"
              enterkeyhint="done"
              autocomplete="off"
              @input="onTypedAnswerUpdate($event.target.value)"
              @keydown.enter="onFillEnter"
            />
            <QuestionWorkbench
              v-else
              :key="`${card.id}-${card.revision || ''}`"
              :question="card"
              :model-value="typedAnswer"
              :revealed="false"
              :show-storage-warning="Boolean(storageNotice)"
              :storage-warning-text="storageNotice"
              @update:model-value="onTypedAnswerUpdate"
              @limit-error="onDraftLimitError"
            />
            <p v-if="presentation.kind === 'fill' && storageNotice" class="error-text" role="status">{{ storageNotice }}</p>
          </div>
          <QuestionOptions
            v-if="presentation.kind === 'choice' && !revealed"
            :question="card"
            :hint="card.type === 'multiple' ? '多选题：选完后点「对答案」。' : ''"
            :model-value="chosen"
            @update:model-value="choose"
          />

          <div v-else-if="referenceOnly" class="study-answer">
            <strong>{{ presentation.kind === 'note' ? '教材出处' : '练习指引' }}</strong>
            <QuestionText :text="card.answer" :images="imagesAt(card.images, 'answer')" :tables="tablesAt(card.tables, 'answer')" />
          </div>

          <div v-else-if="revealed" class="study-answer">
            <strong v-if="presentation.kind === 'choice'">答案与解析</strong>
            <p v-if="presentation.sourceNote" class="study-source-note">{{ presentation.sourceNote }}</p>
            <p v-if="verdict !== null" class="study-verdict" :class="verdict ? 'text-correct' : 'text-wrong'">
              {{ verdict ? '答对了' : '答错了' }}
            </p>
            <p v-if="fillVerdict !== null" class="study-verdict" :class="fillVerdict ? 'text-correct' : 'text-wrong'" role="status">
              {{ fillVerdict ? '与参考答案一致' : '与参考答案不一致' }}
            </p>
            <QuestionOptions
              v-if="presentation.kind === 'choice'"
              mode="review"
              :question="card"
              :model-value="chosen"
            />
            <template v-if="writtenCard">
              <div :class="{ 'study-comparison': formattedTypedAnswer.trim() }">
                <div v-if="formattedTypedAnswer.trim()" class="study-response">
                  <strong>你的作答</strong>
                  <div class="study-response-text" :class="{ 'study-code': card.type === 'code' }">{{ formattedTypedAnswer }}</div>
                </div>
                <div class="study-reference">
                  <strong>参考答案</strong>
                  <QuestionText v-if="presentation.kind === 'fill'" class="study-response-text" :text="card.answer" :images="imagesAt(card.images, 'answer')" :tables="tablesAt(card.tables, 'answer')" />
                  <QuestionText v-else :text="card.answer" :images="imagesAt(card.images, 'answer')" :tables="tablesAt(card.tables, 'answer')" />
                  <div v-if="staticPreview" class="study-preview-box">
                    <div class="study-preview-head">静态 HTML/CSS 预览（无脚本沙箱）</div>
                    <iframe class="study-preview-frame" sandbox="" title="HTML/CSS 静态预览" :srcdoc="staticPreview.srcdoc"></iframe>
                  </div>
                  <p v-else-if="staticPreviewHint" class="search-help preview-unavailable-hint">{{ staticPreviewHint }}</p>
                </div>
              </div>
            </template>
            <QuestionText v-else :text="card.answer" :images="imagesAt(card.images, 'answer')" :tables="tablesAt(card.tables, 'answer')" />
            <div v-if="presentation.explanation" class="study-explanation">
              <strong>解析</strong>
              <QuestionText :text="presentation.explanation" :images="imagesAt(card.images, 'explanation')" :tables="tablesAt(card.tables, 'explanation')" />
            </div>
            <div v-if="presentation.kind === 'open' && checked" class="study-self-rating" role="group" aria-label="本题自评">
              <span>对照后自评（不计成绩）</span>
              <button type="button" class="secondary-button" :aria-pressed="selfRating === 'correct'" @click="selfRating = 'correct'">答对了</button>
              <button type="button" class="secondary-button" :aria-pressed="selfRating === 'review'" @click="selfRating = 'review'">还需复习</button>
            </div>
          </div>

          <div v-if="!revealed && writtenCard" class="study-actions">
            <button type="button" class="btn-primary" :disabled="Boolean(draftLimitError) || !typedAnswer.trim()" @click="checkWrittenAnswer">核对答案</button>
            <button type="button" class="secondary-button" @click="reveal">直接看答案</button>
          </div>

          <div v-if="!revealed && presentation.kind === 'choice' && card.type === 'multiple'" class="study-actions">
            <button
              class="btn-primary reveal-button" :disabled="!chosen.length" @click="reveal"
            >对答案</button>
          </div>

          <div class="study-nav">
            <button class="btn-text" :disabled="cardIndex === 0" @click="go(-1)">← 上一题</button>
            <span class="study-hint">{{ studyHint ? studyHint + ' · ' : '' }}← → 翻题</span>
            <button class="btn-text" @click="go(1)">{{ cardIndex + 1 >= cards.length ? '过完这一批' : '下一题 →' }}</button>
          </div>
          <div v-if="!revealed && presentation.kind === 'choice'" class="study-reveal">
            <button class="secondary-button" @click="reveal">看答案</button>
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
          <select v-model="typeFilter" class="filter-select" aria-label="题型过滤" :disabled="!scopeReady">
            <option v-for="type in types" :key="type.value" :value="type.value">{{ type.label }}</option>
          </select>
          <button class="search-button" :disabled="!scopeReady">搜索</button>
        </form>
        <div class="search-options">
          <p class="search-help">多个关键词用空格分开，同时包含才算命中</p>
          <label class="pick setting"><input v-model="hideAnswers" type="checkbox" /><span>隐藏答案</span></label>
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
              {{ currentBranch ? branchLabel(currentBranch) : '' }} · {{ currentPhase?.name }}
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
            <p>{{ appliedKeyword || typeFilter ? '试试更短的片段，或切换课程、范围和题型。' : '导入题库后，即可在这里复习和查找。' }}</p>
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

<style scoped>
.study-preview-box { margin-top: 10px; border: 1px solid #dce5df; border-radius: 6px; overflow: hidden; background: #fff; }
.study-preview-head { padding: 6px 10px; font-size: 12px; color: var(--muted, #56675e); background: #f2f5f3; border-bottom: 1px solid #dce5df; }
.study-preview-frame { width: 100%; min-height: 220px; border: 0; background: #fff; display: block; }
</style>
