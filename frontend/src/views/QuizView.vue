<script setup>
import { ref, computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { api } from '../api.js'
import { store, scopeReady, notify } from '../store.js'
import ScopePicker from '../components/ScopePicker.vue'
import QuestionText from '../components/QuestionText.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import QuestionWorkbench from '../components/QuestionWorkbench.vue'
import TypePicker from '../components/TypePicker.vue'
import { TYPE_LABELS, hasOptions, formatDuration, accuracy, stateBadges } from '../lib/quiz.js'
import { getSubtypeLabel, normalizeSubtype, SUBTYPE_LABELS } from '../lib/questionTypes.js'
import { formatWorkbenchAnswerForDisplay } from '../lib/workbench.js'
import { imagesAt, tablesAt } from '../lib/questionMedia.js'
import {
  buildPracticeSnapshot,
  clearPracticeSnapshot,
  practiceSnapshotMismatch,
  readPracticeSnapshot,
  removeLegacyPracticeSnapshot,
  savePracticeSnapshot,
} from '../lib/practiceRound.js'

const route = useRoute()
const router = useRouter()
const TYPE_KEYS = Object.keys(TYPE_LABELS)
const typeOptions = Object.entries(TYPE_LABELS).map(([value, label]) => ({ value, label }))
const COUNTS = [0, 10, 20, 50, 100]
const phase = ref('setup')
const types = ref([])
const subtypes = ref([])
const mode = ref('random')
const count = ref(20)
const questions = ref([])
const index = ref(0)
const answers = ref({})
const drafts = ref({})
const sheet = ref(null)
const results = ref({})
const shown = ref({})
const busy = ref(false)
const error = ref('')
const elapsed = ref(0)
const autoNext = ref(false)
const overview = ref(null)
const savedRound = ref(null)
const roundScope = ref(null)
const storageNotice = ref('')
const availableCount = ref(null)
const uncertain = ref({})
const pending = ref({})
const draftLimitError = ref('')
let timer, advanceTimer
let availableVersion = 0
let alive = true
const current = computed(() => questions.value[index.value])
const isChoice = computed(() => hasOptions(current.value))
const selected = computed(() => answers.value[current.value?.id] || [])
const result = computed(() => results.value[current.value?.id])
const answered = computed(() => Object.keys(results.value).length)
const correct = computed(() => Object.values(results.value).filter((r) => r.correct).length)
const reviewItems = computed(() => questions.value.filter((q) => results.value[q.id]?.correct === false))
const redrillItems = computed(() => questions.value.filter((q) => results.value[q.id]?.correct === false && !results.value[q.id]?.uncertain))

const MODES = [
  { value: 'wrong', label: '错题再练' },
  { value: 'random', label: '随机练习' },
  { value: 'sequential', label: '顺序练习' },
  { value: 'unseen', label: '没做过的题' },
]

function queryTypeList() {
  const picked = String(route.query.types || '')
    .split(',')
    .filter((value) => TYPE_KEYS.includes(value))
  return picked.length ? picked : [...TYPE_KEYS]
}

function querySubtypeList() {
  return String(route.query.subtypes || '')
    .split(',')
    .map((value) => value.trim())
    .filter((value) => Boolean(SUBTYPE_LABELS[value]))
}

function queryCount() {
  const value = Number(route.query.count)
  return COUNTS.includes(value) ? value : 20
}

// 旧书签里的 ?mode=today、没背过的题等已不存在，落到随机练习上
if (!MODES.some((item) => item.value === route.query.mode)) mode.value = 'random'
else mode.value = route.query.mode
types.value = queryTypeList()
subtypes.value = querySubtypeList()
count.value = queryCount()

function saveQuery() {
  const query = { mode: mode.value, count: String(count.value) }
  if (types.value.length && types.value.length < TYPE_KEYS.length) query.types = types.value.join(',')
  if (subtypes.value.length) query.subtypes = subtypes.value.join(',')
  router.replace({ query }).catch(() => {})
}

watch([mode, count, () => types.value.join(','), () => subtypes.value.join(',')], () => {
  if (phase.value === 'setup') saveQuery()
})

function modeLabel(item) {
  return item.label
}

function storage() {
  try { return window.localStorage } catch { return null }
}

function sameScope(left, right) {
  return ['school_id', 'year_id', 'course_id', 'branch_id', 'phase_id'].every((key) => left?.[key] === right?.[key])
}

async function loadOverview() {
  overview.value = null
  if (!scopeReady.value) return
  try {
    overview.value = await api.overview(store.scope)
  } catch {
    overview.value = null
  }
}

async function loadAvailable() {
  const version = ++availableVersion
  availableCount.value = null
  if (!scopeReady.value || !types.value.length) return
  try {
    const response = await api.quiz({
      ...store.scope,
      types: types.value.join(','),
      ...(subtypes.value.length ? { subtypes: subtypes.value.join(',') } : {}),
      mode: mode.value,
      available_only: 1,
    })
    if (version === availableVersion) availableCount.value = response.available
  } catch {
    if (version === availableVersion) availableCount.value = null
  }
}

async function start() {
  if (!scopeReady.value || !types.value.length || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const quantity = count.value === 0 ? { all_questions: true } : { count: count.value }
    const response = await api.quiz({
      ...store.scope,
      types: types.value.join(','),
      ...(subtypes.value.length ? { subtypes: subtypes.value.join(',') } : {}),
      mode: mode.value,
      ...quantity,
    })
    if (!response.items.length) {
      error.value = '所选范围没有符合条件的题目。试试更换题型或抽题方式。'
      return
    }
    if (response.items.length < count.value) notify(`符合条件的题目共 ${response.items.length} 道，本轮全部练习`)
    beginRound(response.items)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}

function beginRound(items, scope = store.scope) {
  clearTimeout(advanceTimer)
  clearInterval(timer)
  roundScope.value = { ...scope }
  questions.value = items
  answers.value = {}
  drafts.value = {}
  results.value = {}
  shown.value = {}
  uncertain.value = {}
  index.value = 0
  elapsed.value = 0
  error.value = ''
  phase.value = 'running'
  timer = setInterval(() => elapsed.value++, 1000)
  persistRound()
}

function persistRound() {
  if (phase.value !== 'running' || !questions.value.length || !roundScope.value) return
  const snapshot = buildPracticeSnapshot({
    scope: roundScope.value, mode: mode.value, count: count.value, types: [...types.value], subtypes: [...subtypes.value],
    questions: questions.value, answers: answers.value, drafts: drafts.value,
    results: results.value, pending: pending.value, shown: shown.value, index: index.value, elapsed: elapsed.value,
  })
  const target = storage()
  if (!snapshot || !savePracticeSnapshot(target, store.user?.id, snapshot)) {
    storageNotice.value = '浏览器无法保存本轮草稿，刷新或离开后无法续做；你仍可正常练习。'
  }
}

function readSavedRound() {
  return readPracticeSnapshot(storage(), store.user?.id, store.scope)
}

function clearRoundSnapshot(scope = store.scope) {
  clearPracticeSnapshot(storage(), store.user?.id, scope)
}

function discardSavedRound() {
  clearRoundSnapshot()
  savedRound.value = null
}

async function resumeRound() {
  const saved = savedRound.value
  if (!saved || busy.value) return
  if (!storage()) {
    storageNotice.value = '浏览器本地存储不可用，无法恢复上一轮；你仍可重新开始练习。'
    return
  }
  const userId = store.user?.id
  busy.value = true
  error.value = ''
  try {
    const ids = saved.questions.map((item) => item.id)
    const items = []
    for (let offset = 0; offset < ids.length; offset += 150) {
      const response = await api.quiz({
        ...saved.scope, question_ids: ids.slice(offset, offset + 150).join(','),
      })
      if (!alive || store.user?.id !== userId || !sameScope(store.scope, saved.scope)) return
      items.push(...response.items)
    }
    const mismatch = practiceSnapshotMismatch(saved, items)
    if (mismatch) {
      clearRoundSnapshot(saved.scope)
      savedRound.value = null
      error.value = `上一轮无法继续：${mismatch}。已保留累计统计，请重新开始。`
      return
    }
    const currentById = new Map(items.map((item) => [item.id, item]))
    clearTimeout(advanceTimer)
    clearInterval(timer)
    roundScope.value = { ...saved.scope }
    mode.value = saved.mode
    count.value = saved.count
    types.value = saved.types.length ? saved.types : [...TYPE_KEYS]
    subtypes.value = Array.isArray(saved.subtypes) ? saved.subtypes : []
    questions.value = saved.questions.map((item) => currentById.get(item.id))
    answers.value = saved.answers
    drafts.value = saved.drafts
    results.value = saved.results
    pending.value = saved.pending
    shown.value = saved.shown
    uncertain.value = Object.fromEntries(Object.entries(saved.pending).map(([id, item]) => [id, item]))
    index.value = Math.min(saved.index, questions.value.length - 1)
    elapsed.value = saved.elapsed
    phase.value = 'running'
    savedRound.value = null
    timer = setInterval(() => elapsed.value++, 1000)
    notify('已重新校验题目并恢复上一轮练习')
  } catch (e) {
    if (alive) error.value = `暂时无法校验上一轮题目：${e.message}。草稿仍保留，请稍后重试。`
  } finally {
    busy.value = false
  }
}

function skipUncertain(id) {
  const item = uncertain.value[id]
  if (!item) return
  results.value[id] = { correct: false, selected: item.given, uncertain: true }
  delete pending.value[id]
  delete uncertain.value[id]
  error.value = ''
  persistRound()
}

function retryUncertain(id) {
  const item = uncertain.value[id]
  if (!item || busy.value || current.value?.id !== id) return
  delete uncertain.value[id]
  submit(item.selfCorrect)
}

function redrillWrong() {
  if (redrillItems.value.length) beginRound(redrillItems.value.map((item) => ({ ...item })), roundScope.value || store.scope)
}

function backToSetup() {
  clearRoundSnapshot(roundScope.value || store.scope)
  savedRound.value = null
  error.value = ''
  phase.value = 'setup'
  loadOverview()
  loadAvailable()
}

function onDraftInput(id, value) {
  drafts.value[id] = value
}

function onLimitError(state) {
  draftLimitError.value = state?.exceedsLimit ? state.error : ''
}

function displayDraft(question) {
  if (!question) return ''
  const subtype = question.type === 'fill' ? 'fill' : normalizeSubtype(question.type, question.subtype) || 'general'
  return formatWorkbenchAnswerForDisplay(subtype, drafts.value[question.id] || '')
}

function questionSubtypeLabel(question) {
  if (!question) return ''
  return getSubtypeLabel(question.subtype, question.type)
}

function go(next) {
  if (busy.value) return
  clearTimeout(advanceTimer)
  index.value = Math.max(0, Math.min(next, questions.value.length - 1))
  error.value = ''
  draftLimitError.value = ''
}

function choose(ids) {
  if (busy.value || result.value) return
  answers.value[current.value.id] = ids
  if (current.value.type !== 'multiple') submit()
}

async function submit(selfCorrect) {
  if (!current.value || busy.value || result.value) return
  if (isChoice.value && !selected.value.length) return
  const question = current.value
  const pendingItem = pending.value[question.id] || {
    given: [...selected.value],
    ...(!hasOptions(question) ? { selfCorrect, givenText: String(drafts.value[question.id] || '') } : {}),
  }
  pending.value[question.id] = pendingItem
  persistRound()
  busy.value = true; error.value = ''
  try {
    const payload = {
      question_id: question.id,
      answer_ids: pendingItem.given,
      ...(!hasOptions(question) ? { is_correct: pendingItem.selfCorrect } : {}),
    }
    if (!hasOptions(question) && typeof pendingItem.givenText === 'string' && pendingItem.givenText.length <= 20000) {
      payload.given_text = pendingItem.givenText
    }
    const response = await api.recordProgress(payload)
    results.value[question.id] = { correct: response.is_correct, selected: pendingItem.given }
    delete pending.value[question.id]
    delete uncertain.value[question.id]
    const target = questions.value.find((item) => item.id === question.id)
    if (target) target.state = response.progress
    if (autoNext.value && response.is_correct && ['single', 'judgment'].includes(question.type)) {
      advanceTimer = setTimeout(() => {
        if (phase.value !== 'running' || current.value?.id !== question.id) return
        if (index.value < questions.value.length - 1) go(index.value + 1)
        else if (answered.value === questions.value.length) finish()
      }, 1200)
    }
  } catch (e) {
    const rejected = e.status >= 400 && e.status < 500 && ![408, 429].includes(e.status)
    if (rejected) {
      delete pending.value[question.id]
      error.value = `本次作答未被接受：${e.message}。未记入统计，可修正后重试。`
    } else {
      uncertain.value[question.id] = pendingItem
      error.value = `提交结果暂未确认：${e.message}。服务器可能已记录；可先到错题本核对，或跳过此题。直接重试可能重复增加作答次数。`
    }
    persistRound()
  }
  finally { busy.value = false }
}

function finish() {
  if (busy.value) return
  if (answered.value < questions.value.length && !window.confirm(`还有 ${questions.value.length - answered.value} 道未作答，结束本轮？`)) return
  clearInterval(timer); clearTimeout(advanceTimer); clearRoundSnapshot(roundScope.value || store.scope); savedRound.value = null; phase.value = 'done'
}

function onKey(e) {
  if (phase.value !== 'running' || busy.value || /INPUT|TEXTAREA|SELECT|BUTTON/.test(e.target?.tagName) || e.target?.isContentEditable) return
  if (e.key === 'ArrowLeft') { e.preventDefault(); go(index.value - 1); return }
  if (e.key === 'ArrowRight') { e.preventDefault(); go(index.value + 1); return }
  if (e.key === 'Enter' && !result.value && current.value.type === 'multiple') { e.preventDefault(); submit(); return }
  if (result.value || !isChoice.value) return
  const n = /^[1-8]$/.test(e.key) ? Number(e.key) - 1 : e.key.toUpperCase().charCodeAt(0) - 65
  const option = current.value.options[n]
  if (!option || e.key.length !== 1) return
  e.preventDefault()
  choose(current.value.type === 'multiple' ? selected.value.includes(option.id) ? selected.value.filter((id) => id !== option.id) : [...selected.value, option.id] : [option.id])
}
function onBeforeUnload(event) {
  if (phase.value !== 'running') return
  event.preventDefault()
  event.returnValue = ''
}
onBeforeRouteLeave(() => {
  persistRound()
  return true
})
window.addEventListener('keydown', onKey)
window.addEventListener('beforeunload', onBeforeUnload)
onBeforeUnmount(() => {
  clearInterval(timer)
  clearTimeout(advanceTimer)
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('beforeunload', onBeforeUnload)
  persistRound()
})
onMounted(() => {
  if (!storage()) storageNotice.value = '浏览器本地存储不可用，本轮无法在刷新后继续；你仍可正常练习。'
  else if (removeLegacyPracticeSnapshot(storage())) notify('旧版全局练习草稿未恢复，请按当前账号和范围重新开始')
  savedRound.value = readSavedRound()
  loadOverview()
  loadAvailable()
})
watch([answers, drafts, results, pending, shown, index, elapsed, questions], persistRound, { deep: true })
watch(index, () => {
  const button = sheet.value?.children[index.value]
  if (!button) return
  const top = button.offsetTop - sheet.value.scrollTop
  const bottom = top + button.offsetHeight
  if (top < 4) sheet.value.scrollTop += top - 4
  else if (bottom > sheet.value.clientHeight - 4) sheet.value.scrollTop += bottom - sheet.value.clientHeight + 4
  const left = button.offsetLeft - sheet.value.scrollLeft
  const right = left + button.offsetWidth
  if (left < 4) sheet.value.scrollLeft += left - 4
  else if (right > sheet.value.clientWidth - 4) sheet.value.scrollLeft += right - sheet.value.clientWidth + 4
}, { flush: 'post' })
watch(
  () => [store.scope.school_id, store.scope.year_id, store.scope.course_id, store.scope.branch_id, store.scope.phase_id],
  () => {
    if (phase.value !== 'setup') return
    savedRound.value = readSavedRound()
    error.value = ''
    loadOverview()
    loadAvailable()
  },
)
watch([mode, () => types.value.join(','), () => subtypes.value.join(','), () => store.scope.branch_id, () => store.scope.year_id, () => store.scope.phase_id], () => {
  if (phase.value === 'setup') loadAvailable()
})
const singleTypeQuery = computed(() =>
  types.value.length === 1 ? { type: types.value[0] } : {},
)
</script>

<template>
  <section v-if="phase === 'setup'">
    <ScopePicker />
    <div v-if="overview" class="panel overview-panel">
      <div class="score-grid">
        <div><strong>{{ overview.wrong_open }}</strong><span>错题未掌握</span></div>
        <div><strong>{{ overview.accuracy }}%</strong><span>正确率</span></div>
        <div><strong>{{ overview.total }}</strong><span>本范围题量</span></div>
      </div>
      <p class="overview-foot">本范围共 {{ overview.total }} 题 · 已作答 {{ overview.attempts }} 次</p>
    </div>
    <div class="panel setup-panel">
      <p class="eyebrow">PRACTICE</p><h1>自己挑题练</h1>
      <p class="muted">单选、多选和判断由系统判分。填空、问答及编程与操作题可先写下答案，再对照参考答案自评。</p>
      <div v-if="savedRound" class="message ok" role="status">
        有一轮未完成的练习：已答 {{ Object.keys(savedRound.results || {}).length }} / {{ savedRound.questions.length }}，停在练习第 {{ (savedRound.index || 0) + 1 }} 题。
        <button type="button" class="btn-primary" :disabled="busy" @click="resumeRound">{{ busy ? '正在校验…' : '继续上次练习' }}</button>
        <button type="button" :disabled="busy" @click="discardSavedRound()">放弃并重新开始</button>
      </div>
      <p v-if="storageNotice" class="error-text" role="status">{{ storageNotice }}</p>
      <div class="setup-grid">
        <TypePicker v-model="types" v-model:selected-subtypes="subtypes" :types="typeOptions" multiple show-subtypes class="field-wide" />
        <label class="field">抽题方式<select v-model="mode"><option v-for="item in MODES" :key="item.value" :value="item.value">{{ modeLabel(item) }}</option></select></label>
        <label class="field">本轮题量<select v-model.number="count"><option v-for="n in [10, 20, 50, 100]" :key="n" :value="n">{{ n }} 题</option><option :value="0">全部</option></select></label>
      </div>
      <p v-if="scopeReady && !types.length" class="muted">请至少选择一种题型。</p>
      <p v-else-if="scopeReady" class="muted">
        {{ availableCount === null ? '正在统计当前筛选的可练题目…' : availableCount ? `当前筛选可练 ${availableCount} 题` : '当前筛选没有可练题目，请更换范围或题型。' }}
      </p>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
      <button class="btn-primary" :disabled="busy || !scopeReady || !types.length || availableCount === 0" @click="start">{{ busy ? '正在抽题…' : '开始练习' }}</button>
    </div>
  </section>
  <section v-else-if="phase === 'running' && current" class="panel quiz-panel">
    <div class="quiz-head"><span class="eyebrow">第 {{ index + 1 }} / {{ questions.length }} 题</span><span class="muted">{{ formatDuration(elapsed) }} · 已答 {{ answered }} · 正确 {{ correct }}</span></div>
    <p v-if="isChoice && storageNotice" class="error-text" role="status">{{ storageNotice }}</p>
    <div class="progress-bar"><span :style="{ width: answered / questions.length * 100 + '%' }" /></div>
    <nav ref="sheet" class="answer-sheet" aria-label="练习答题卡"><button v-for="(q, i) in questions" :key="q.id" :class="{ current: i === index, correct: results[q.id]?.correct === true, wrong: results[q.id]?.correct === false }" :aria-label="`第 ${i + 1} 题，${results[q.id] ? results[q.id].correct ? '答对' : '答错' : '未答'}`" :aria-current="i === index ? 'step' : undefined" :disabled="busy" @click="go(i)">{{ i + 1 }}</button></nav>
    <div class="quiz-tags">
      <span class="type-chip">{{ TYPE_LABELS[current.type] }}</span>
      <span v-if="questionSubtypeLabel(current)" class="type-chip">{{ questionSubtypeLabel(current) }}</span>
      <span class="state-badges">
        <span v-for="badge in stateBadges(current.state)" :key="badge.key" class="state-badge" :class="badge.key">{{ badge.label }}</span>
      </span>
    </div>
    <QuestionText
      :text="current.stem"
      :images="imagesAt(current.images, 'stem')"
      :tables="tablesAt(current.tables, 'stem')"
      class="quiz-stem"
    />
    <QuestionOptions v-if="isChoice" :question="current" :model-value="selected" :mode="result ? 'review' : 'select'" :disabled="busy" @update:model-value="choose" />
    <div v-else class="field">
      <span>我的答案</span>
      <QuestionWorkbench
        :key="`${current.id}-${current.revision || ''}`"
        :question="current"
        :model-value="drafts[current.id] || ''"
        :readonly="Boolean(shown[current.id] || result)"
        :revealed="Boolean(shown[current.id] || result)"
        :show-storage-warning="Boolean(storageNotice)"
        :storage-warning-text="storageNotice"
        @update:model-value="onDraftInput(current.id, $event)"
        @limit-error="onLimitError"
      />
    </div>
    <div v-if="!isChoice && (shown[current.id] || result)" class="answer-box"><strong>参考答案</strong><QuestionText :text="current.answer" :images="imagesAt(current.images, 'answer')" :tables="tablesAt(current.tables, 'answer')" /></div>
    <div v-if="result" class="feedback" :class="result.correct ? 'is-correct' : 'is-wrong'" aria-live="polite"><strong>{{ result.correct ? '答对了' : result.uncertain ? '提交结果未确认，已跳过此题' : '已加入错题本' }}</strong><QuestionText v-if="isChoice" :text="current.answer" :images="imagesAt(current.images, 'answer')" :tables="tablesAt(current.tables, 'answer')" /></div>
    <div v-if="(shown[current.id] || result) && current.explanation" class="answer-box">
      <strong>解析与来源</strong>
      <QuestionText :text="current.explanation" :images="imagesAt(current.images, 'explanation')" :tables="tablesAt(current.tables, 'explanation')" />
    </div>
    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    <div class="quiz-actions">
      <template v-if="!result">
        <template v-if="uncertain[current.id]"><button class="btn-primary" :disabled="busy" @click="retryUncertain(current.id)">重新提交（可能重复计数）</button><button :disabled="busy" @click="skipUncertain(current.id)">跳过此题</button></template>
        <template v-else-if="!isChoice"><button v-if="!shown[current.id]" class="btn-primary" :disabled="Boolean(draftLimitError)" @click="shown[current.id] = true">查看参考答案</button><template v-else><button class="btn-primary" :disabled="busy" @click="submit(true)">我答对了</button><button :disabled="busy" @click="submit(false)">我答错了</button></template></template>
        <button v-else class="btn-primary" :disabled="busy || !selected.length" @click="submit()">{{ busy ? '正在保存…' : '提交答案' }}</button>
      </template>
      <button :disabled="busy || index === 0" @click="go(index - 1)">上一题</button><button :disabled="busy || index === questions.length - 1" @click="go(index + 1)">下一题</button><button :disabled="busy" @click="finish">结束本轮</button>
    </div>
    <label class="pick setting"><input v-model="autoNext" type="checkbox"> 单选、判断答对后自动下一题</label><p class="muted keyboard-hint">数字 1–8 或 A–H 选答案 · ← → 翻题 · 多选按回车提交</p>
  </section>
  <section v-else class="panel result-panel"><p class="eyebrow">PRACTICE COMPLETE</p><h1>本轮练习完成</h1>
    <div class="score-grid"><div><strong>{{ answered }}</strong><span>已作答 / {{ questions.length }}</span></div><div><strong>{{ correct }}</strong><span>答对</span></div><div><strong>{{ answered - correct }}</strong><span>答错或未确认</span></div><div><strong>{{ accuracy(correct, answered) }}%</strong><span>正确率</span></div></div><p class="muted">用时 {{ formatDuration(elapsed) }}</p>
    <div v-if="reviewItems.length" class="review-list"><h2>本轮错题</h2><article v-for="q in reviewItems" :key="q.id" class="review-item"><span v-if="results[q.id].uncertain" class="state-badge wrong">未确认，已跳过</span><QuestionText :text="q.stem" :images="imagesAt(q.images, 'stem')" :tables="tablesAt(q.tables, 'stem')" /><QuestionOptions v-if="hasOptions(q)" :question="q" :model-value="results[q.id].selected" mode="review" />
      <div v-else-if="drafts[q.id]"><strong>我的答案</strong><QuestionText :text="displayDraft(q)" /></div>
      <div class="answer-box"><strong>参考答案</strong><QuestionText :text="q.answer" :images="imagesAt(q.images, 'answer')" :tables="tablesAt(q.tables, 'answer')" />
        <QuestionText v-if="q.explanation" :text="q.explanation" :images="imagesAt(q.images, 'explanation')" :tables="tablesAt(q.tables, 'explanation')" />
      </div></article></div>
    <div class="quiz-actions">
      <button v-if="redrillItems.length" class="btn-primary" :disabled="busy" @click="redrillWrong">重刷本轮错题（{{ redrillItems.length }}）</button>
      <button :class="redrillItems.length ? '' : 'btn-primary'" @click="backToSetup">再来一轮</button>
      <RouterLink class="button-link" :to="{ path: '/wrong', query: singleTypeQuery }">去错题本</RouterLink>
      <RouterLink class="button-link" :to="{ path: '/', query: singleTypeQuery }">去背题</RouterLink>
    </div>
  </section>
</template>
