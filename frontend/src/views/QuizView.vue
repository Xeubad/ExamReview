<script setup>
import { ref, computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { api } from '../api.js'
import { store, scopeReady, notify } from '../store.js'
import ScopePicker from '../components/ScopePicker.vue'
import QuestionText from '../components/QuestionText.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import TypePicker from '../components/TypePicker.vue'
import { TYPE_LABELS, hasOptions, formatDuration, accuracy, stateBadges } from '../lib/quiz.js'
import { imagesAt, tablesAt } from '../lib/questionMedia.js'

const route = useRoute()
const router = useRouter()
const TYPE_KEYS = Object.keys(TYPE_LABELS)
const typeOptions = Object.entries(TYPE_LABELS).map(([value, label]) => ({ value, label }))
const COUNTS = [0, 10, 20, 50, 100]
const phase = ref('setup')
const types = ref([])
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
let timer, advanceTimer
const current = computed(() => questions.value[index.value])
const isChoice = computed(() => hasOptions(current.value))
const selected = computed(() => answers.value[current.value?.id] || [])
const result = computed(() => results.value[current.value?.id])
const answered = computed(() => Object.keys(results.value).length)
const correct = computed(() => Object.values(results.value).filter((r) => r.correct).length)
const wrongItems = computed(() => questions.value.filter((q) => results.value[q.id]?.correct === false))

const MODES = [
  { value: 'wrong', label: '错题再练', count: (o) => o.wrong_open },
  { value: 'random', label: '随机练习', count: (o) => o.total },
  { value: 'sequential', label: '顺序练习', count: (o) => o.total },
  { value: 'unseen', label: '没做过的题', count: () => null },
]

function queryTypeList() {
  const picked = String(route.query.types || '')
    .split(',')
    .filter((value) => TYPE_KEYS.includes(value))
  return picked.length ? picked : [...TYPE_KEYS]
}

function queryCount() {
  const value = Number(route.query.count)
  return COUNTS.includes(value) ? value : 20
}

// 旧书签里的 ?mode=today、没背过的题等已不存在，落到随机练习上
if (!MODES.some((item) => item.value === route.query.mode)) mode.value = 'random'
else mode.value = route.query.mode
types.value = queryTypeList()
count.value = queryCount()

function saveQuery() {
  const query = { mode: mode.value, count: String(count.value) }
  if (types.value.length && types.value.length < TYPE_KEYS.length) query.types = types.value.join(',')
  router.replace({ query }).catch(() => {})
}

watch([mode, count, () => types.value.join(',')], () => {
  if (phase.value === 'setup') saveQuery()
})

function modeLabel(item) {
  const value = overview.value ? item.count(overview.value) : null
  return value === null || value === undefined ? item.label : `${item.label}（${value}）`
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

async function start() {
  if (!scopeReady.value || !types.value.length || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const quantity = count.value === 0 ? { all_questions: true } : { count: count.value }
    const response = await api.quiz({ ...store.scope, types: types.value.join(','), mode: mode.value, ...quantity })
    if (!response.items.length) {
      error.value = '所选范围没有符合条件的题目。试试更换题型或抽题方式。'
      return
    }
    if (response.items.length < count.value) notify(`符合条件的题目共 ${response.items.length} 道，本轮全部练习`)
    beginRound(response.items)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}

function beginRound(items) {
  clearTimeout(advanceTimer)
  clearInterval(timer)
  questions.value = items
  answers.value = {}
  drafts.value = {}
  results.value = {}
  shown.value = {}
  index.value = 0
  elapsed.value = 0
  error.value = ''
  phase.value = 'running'
  timer = setInterval(() => elapsed.value++, 1000)
}

function redrillWrong() {
  if (wrongItems.value.length) beginRound(wrongItems.value)
}

function backToSetup() {
  phase.value = 'setup'
  loadOverview()
}

function go(next) {
  if (busy.value) return
  clearTimeout(advanceTimer)
  index.value = Math.max(0, Math.min(next, questions.value.length - 1))
  error.value = ''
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
  const given = [...selected.value]
  busy.value = true; error.value = ''
  try {
    const response = await api.recordProgress({ question_id: question.id, answer_ids: given, ...(!hasOptions(question) ? { is_correct: selfCorrect } : {}) })
    results.value[question.id] = { correct: response.is_correct, selected: given }
    questions.value[index.value].state = response.progress
    if (autoNext.value && response.is_correct && ['single', 'judgment'].includes(question.type)) {
      advanceTimer = setTimeout(() => {
        if (phase.value !== 'running' || current.value?.id !== question.id) return
        if (index.value < questions.value.length - 1) go(index.value + 1)
        else if (answered.value === questions.value.length) finish()
      }, 1200)
    }
  } catch (e) { error.value = `记录未保存：${e.message}。请重试。` }
  finally { busy.value = false }
}

function finish() {
  if (busy.value) return
  if (answered.value < questions.value.length && !window.confirm(`还有 ${questions.value.length - answered.value} 道未作答，结束本轮？`)) return
  clearInterval(timer); clearTimeout(advanceTimer); phase.value = 'done'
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
  if (phase.value !== 'running') return true
  return window.confirm('本轮练习尚未结束，离开将放弃本轮进度。确定离开？')
})
window.addEventListener('keydown', onKey)
window.addEventListener('beforeunload', onBeforeUnload)
onBeforeUnmount(() => {
  clearInterval(timer)
  clearTimeout(advanceTimer)
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('beforeunload', onBeforeUnload)
})
onMounted(loadOverview)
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
  () => [store.scope.subject_id, store.scope.term_id, store.scope.phase_id],
  () => { if (phase.value === 'setup') loadOverview() },
)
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
      <div class="setup-grid">
        <TypePicker v-model="types" :types="typeOptions" multiple class="field-wide" />
        <label class="field">抽题方式<select v-model="mode"><option v-for="item in MODES" :key="item.value" :value="item.value">{{ modeLabel(item) }}</option></select></label>
        <label class="field">本轮题量<select v-model.number="count"><option v-for="n in [10, 20, 50, 100]" :key="n" :value="n">{{ n }} 题</option><option :value="0">全部</option></select></label>
      </div>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
      <button class="btn-primary" :disabled="busy || !scopeReady || !types.length" @click="start">{{ busy ? '正在抽题…' : '开始练习' }}</button>
    </div>
  </section>
  <section v-else-if="phase === 'running' && current" class="panel quiz-panel">
    <div class="quiz-head"><span class="eyebrow">第 {{ index + 1 }} / {{ questions.length }} 题</span><span class="muted">{{ formatDuration(elapsed) }} · 已答 {{ answered }} · 正确 {{ correct }}</span></div>
    <div class="progress-bar"><span :style="{ width: answered / questions.length * 100 + '%' }" /></div>
    <nav ref="sheet" class="answer-sheet" aria-label="练习答题卡"><button v-for="(q, i) in questions" :key="q.id" :class="{ current: i === index, correct: results[q.id]?.correct === true, wrong: results[q.id]?.correct === false }" :aria-label="`第 ${i + 1} 题，${results[q.id] ? results[q.id].correct ? '答对' : '答错' : '未答'}`" :aria-current="i === index ? 'step' : undefined" :disabled="busy" @click="go(i)">{{ i + 1 }}</button></nav>
    <div class="quiz-tags">
      <span class="type-chip">{{ TYPE_LABELS[current.type] }}</span>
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
    <label v-else class="field">
      我的答案
      <textarea
        :key="current.id" v-model="drafts[current.id]"
        :rows="current.type === 'code' ? 10 : current.type === 'fill' ? 2 : 5"
        :class="{ 'code-input': current.type === 'code' }"
        :readonly="shown[current.id] || !!result" spellcheck="false"
        placeholder="可在这里作答，草稿仅保留在本轮练习中"
      />
    </label>
    <div v-if="!isChoice && (shown[current.id] || result)" class="answer-box"><strong>参考答案</strong><QuestionText :text="current.answer" :images="imagesAt(current.images, 'answer')" :tables="tablesAt(current.tables, 'answer')" /></div>
    <div v-if="result" class="feedback" :class="result.correct ? 'is-correct' : 'is-wrong'" aria-live="polite"><strong>{{ result.correct ? '答对了' : '已加入错题本' }}</strong><QuestionText v-if="isChoice" :text="current.answer" :images="imagesAt(current.images, 'answer')" :tables="tablesAt(current.tables, 'answer')" /></div>
    <div v-if="(shown[current.id] || result) && current.explanation" class="answer-box">
      <strong>解析与来源</strong>
      <QuestionText :text="current.explanation" :images="imagesAt(current.images, 'explanation')" :tables="tablesAt(current.tables, 'explanation')" />
    </div>
    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    <div class="quiz-actions">
      <template v-if="!result">
        <template v-if="!isChoice"><button v-if="!shown[current.id]" class="btn-primary" @click="shown[current.id] = true">查看参考答案</button><template v-else><button class="btn-primary" :disabled="busy" @click="submit(true)">我答对了</button><button :disabled="busy" @click="submit(false)">我答错了</button></template></template>
        <button v-else class="btn-primary" :disabled="busy || !selected.length" @click="submit()">{{ busy ? '正在保存…' : '提交答案' }}</button>
      </template>
      <button :disabled="busy || index === 0" @click="go(index - 1)">上一题</button><button :disabled="busy || index === questions.length - 1" @click="go(index + 1)">下一题</button><button :disabled="busy" @click="finish">结束本轮</button>
    </div>
    <label class="pick setting"><input v-model="autoNext" type="checkbox"> 单选、判断答对后自动下一题</label><p class="muted keyboard-hint">数字 1–8 或 A–H 选答案 · ← → 翻题 · 多选按回车提交</p>
  </section>
  <section v-else class="panel result-panel"><p class="eyebrow">PRACTICE COMPLETE</p><h1>本轮练习完成</h1>
    <div class="score-grid"><div><strong>{{ answered }}</strong><span>已作答 / {{ questions.length }}</span></div><div><strong>{{ correct }}</strong><span>答对</span></div><div><strong>{{ answered - correct }}</strong><span>答错</span></div><div><strong>{{ accuracy(correct, answered) }}%</strong><span>正确率</span></div></div><p class="muted">用时 {{ formatDuration(elapsed) }}</p>
    <div v-if="wrongItems.length" class="review-list"><h2>本轮错题</h2><article v-for="q in wrongItems" :key="q.id" class="review-item"><QuestionText :text="q.stem" :images="imagesAt(q.images, 'stem')" :tables="tablesAt(q.tables, 'stem')" /><QuestionOptions v-if="hasOptions(q)" :question="q" :model-value="results[q.id].selected" mode="review" />
      <div v-else-if="drafts[q.id]"><strong>我的答案</strong><QuestionText :text="drafts[q.id]" /></div>
      <div class="answer-box"><strong>参考答案</strong><QuestionText :text="q.answer" :images="imagesAt(q.images, 'answer')" :tables="tablesAt(q.tables, 'answer')" />
        <QuestionText v-if="q.explanation" :text="q.explanation" :images="imagesAt(q.images, 'explanation')" :tables="tablesAt(q.tables, 'explanation')" />
      </div></article></div>
    <div class="quiz-actions">
      <button v-if="wrongItems.length" class="btn-primary" :disabled="busy" @click="redrillWrong">重刷本轮错题（{{ wrongItems.length }}）</button>
      <button :class="wrongItems.length ? '' : 'btn-primary'" @click="backToSetup">再来一轮</button>
      <RouterLink class="button-link" :to="{ path: '/wrong', query: singleTypeQuery }">去错题本</RouterLink>
      <RouterLink class="button-link" :to="{ path: '/', query: singleTypeQuery }">去背题</RouterLink>
    </div>
  </section>
</template>
