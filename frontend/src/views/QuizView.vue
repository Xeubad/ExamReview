<script setup>
import { ref, computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api.js'
import { store, scopeReady, notify } from '../store.js'
import ScopePicker from '../components/ScopePicker.vue'
import QuestionText from '../components/QuestionText.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import { TYPE_LABELS, formatDuration, accuracy, stateBadges, todayBreakdown } from '../lib/quiz.js'

const route = useRoute()
const phase = ref('setup')
const types = ref(['qa', 'single', 'multiple', 'judgment'])
const mode = ref(route.query.mode || 'random')
const count = ref(20)
const questions = ref([])
const index = ref(0)
const answers = ref({})
const results = ref({})
const shown = ref({})
const busy = ref(false)
const error = ref('')
const elapsed = ref(0)
const autoNext = ref(true)
const overview = ref(null)
let timer, advanceTimer
const current = computed(() => questions.value[index.value])
const selected = computed(() => answers.value[current.value?.id] || [])
const result = computed(() => results.value[current.value?.id])
const answered = computed(() => Object.keys(results.value).length)
const correct = computed(() => Object.values(results.value).filter((r) => r.correct).length)
const wrongItems = computed(() => questions.value.filter((q) => results.value[q.id]?.correct === false))

const MODES = [
  { value: 'today', label: '今日任务', count: (o) => o.today },
  { value: 'unreviewed', label: '没背过的题', count: (o) => o.unreviewed },
  { value: 'unknown', label: '背过不会的题', count: (o) => o.unknown },
  { value: 'wrong', label: '错题再练', count: (o) => o.wrong_open },
  { value: 'flagged', label: '有疑问的题', count: (o) => o.flagged },
  { value: 'random', label: '随机练习', count: (o) => o.total },
  { value: 'sequential', label: '顺序练习', count: (o) => o.total },
  { value: 'unseen', label: '没做过的题', count: () => null },
]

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

async function start(extra = {}) {
  if (!scopeReady.value || !types.value.length) return
  clearTimeout(advanceTimer)
  busy.value = true
  error.value = ''
  try {
    const response = await api.quiz({ ...store.scope, types: types.value.join(','), count: count.value, mode: mode.value, ...extra })
    if (!response.items.length) { error.value = '所选范围没有符合条件的题目。试试更换题型或抽题方式。'; return }
    questions.value = response.items
    if (!extra.question_ids && response.items.length < count.value) notify(`符合条件的题目共 ${response.items.length} 道，本轮全部练习`)
    answers.value = {}; results.value = {}; shown.value = {}; index.value = 0; elapsed.value = 0
    phase.value = 'running'
    clearInterval(timer)
    timer = setInterval(() => elapsed.value++, 1000)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}

function startToday() {
  mode.value = 'today'
  start()
}

function redrillWrong() {
  const ids = wrongItems.value.map((q) => q.id)
  if (ids.length) start({ question_ids: ids.join(',') })
}

function backToSetup() {
  phase.value = 'setup'
  loadOverview()
}

async function toggleFlag() {
  if (!current.value || busy.value) return
  try {
    const { progress } = await api.flag(current.value.id, !current.value.state?.flagged)
    questions.value[index.value].state = progress
  } catch (e) { error.value = e.message }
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
  if (current.value.type !== 'qa' && !selected.value.length) return
  const question = current.value
  const given = [...selected.value]
  busy.value = true; error.value = ''
  try {
    const response = await api.recordProgress({ question_id: question.id, answer_ids: given, ...(question.type === 'qa' ? { is_correct: selfCorrect } : {}) })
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
  if (result.value || current.value.type === 'qa') return
  const n = /^[1-8]$/.test(e.key) ? Number(e.key) - 1 : e.key.toUpperCase().charCodeAt(0) - 65
  const option = current.value.options[n]
  if (!option || e.key.length !== 1) return
  e.preventDefault()
  choose(current.value.type === 'multiple' ? selected.value.includes(option.id) ? selected.value.filter((id) => id !== option.id) : [...selected.value, option.id] : [option.id])
}
window.addEventListener('keydown', onKey)
onBeforeUnmount(() => { clearInterval(timer); clearTimeout(advanceTimer); window.removeEventListener('keydown', onKey) })
onMounted(loadOverview)
watch(
  () => [store.scope.subject_id, store.scope.term_id, store.scope.phase_id],
  () => { if (phase.value === 'setup') loadOverview() },
)
</script>

<template>
  <section v-if="phase === 'setup'">
    <ScopePicker />
    <div v-if="overview" class="panel today-panel">
      <div class="today-main">
        <div>
          <p class="eyebrow">TODAY</p>
          <h1>今天要刷 {{ overview.today }} 题</h1>
          <p class="muted">{{ todayBreakdown(overview) }}</p>
        </div>
        <button class="btn-primary" :disabled="busy || !overview.today || !scopeReady" @click="startToday">
          {{ overview.today ? '开始今日任务' : '今天没有任务' }}
        </button>
      </div>
      <div class="score-grid">
        <div><strong>{{ overview.unreviewed }}</strong><span>没背过</span></div>
        <div><strong>{{ overview.unknown }}</strong><span>背过不会</span></div>
        <div><strong>{{ overview.wrong_open }}</strong><span>错题未掌握</span></div>
        <div><strong>{{ overview.flagged }}</strong><span>有疑问</span></div>
        <div><strong>{{ overview.accuracy }}%</strong><span>正确率</span></div>
        <div><strong>{{ overview.total }}</strong><span>本范围题量</span></div>
      </div>
    </div>
    <div class="panel setup-panel">
      <p class="eyebrow">PRACTICE</p><h1>自己挑题练</h1>
      <p class="muted">选择题由系统判分，问答题先看参考答案再自评。每次作答都会保存进度。</p>
      <div class="setup-grid">
        <fieldset class="field"><legend>题型</legend><div class="check-row"><label v-for="(label, type) in TYPE_LABELS" :key="type"><input v-model="types" type="checkbox" :value="type">{{ label }}</label></div></fieldset>
        <label class="field">抽题方式<select v-model="mode"><option v-for="item in MODES" :key="item.value" :value="item.value">{{ modeLabel(item) }}</option></select></label>
        <label class="field">本轮题量<select v-model.number="count"><option v-for="n in [10, 20, 50, 100]" :key="n" :value="n">{{ n }} 题</option></select></label>
      </div>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
      <button class="btn-primary" :disabled="busy || !scopeReady || !types.length" @click="start">{{ busy ? '正在抽题…' : '开始练习' }}</button>
    </div>
  </section>
  <section v-else-if="phase === 'running' && current" class="panel quiz-panel">
    <div class="quiz-head"><span class="eyebrow">第 {{ index + 1 }} / {{ questions.length }} 题</span><span class="muted">{{ formatDuration(elapsed) }} · 已答 {{ answered }} · 正确 {{ correct }}</span></div>
    <div class="progress-bar"><span :style="{ width: answered / questions.length * 100 + '%' }" /></div>
    <nav class="answer-sheet" aria-label="练习答题卡"><button v-for="(q, i) in questions" :key="q.id" :class="{ current: i === index, correct: results[q.id]?.correct === true, wrong: results[q.id]?.correct === false }" :aria-label="`第 ${i + 1} 题，${results[q.id] ? results[q.id].correct ? '答对' : '答错' : '未答'}`" :aria-current="i === index ? 'step' : undefined" :disabled="busy" @click="go(i)">{{ i + 1 }}</button></nav>
    <span class="type-chip">{{ TYPE_LABELS[current.type] }}</span>
    <span class="state-badges">
      <span v-for="badge in stateBadges(current.state)" :key="badge.key" class="state-badge" :class="badge.key">{{ badge.label }}</span>
    </span>
    <button class="btn-text flag-button" :aria-pressed="Boolean(current.state?.flagged)" :disabled="busy" @click="toggleFlag">{{ current.state?.flagged ? '取消疑问' : '标为疑问' }}</button>
    <QuestionText :text="current.stem" class="quiz-stem" />
    <QuestionOptions v-if="current.type !== 'qa'" :question="current" :model-value="selected" :mode="result ? 'review' : 'select'" :disabled="busy" @update:model-value="choose" />
    <div v-if="current.type === 'qa' && (shown[current.id] || result)" class="answer-box"><strong>参考答案</strong><QuestionText :text="current.answer" /></div>
    <div v-if="result" class="feedback" :class="result.correct ? 'is-correct' : 'is-wrong'" aria-live="polite"><strong>{{ result.correct ? '答对了' : '已加入错题本' }}</strong><QuestionText v-if="current.type !== 'qa'" :text="current.answer" /></div>
    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    <div class="quiz-actions">
      <template v-if="!result">
        <template v-if="current.type === 'qa'"><button v-if="!shown[current.id]" class="btn-primary" @click="shown[current.id] = true">查看参考答案</button><template v-else><button class="btn-primary" :disabled="busy" @click="submit(true)">我答对了</button><button :disabled="busy" @click="submit(false)">我答错了</button></template></template>
        <button v-else class="btn-primary" :disabled="busy || !selected.length" @click="submit()">{{ busy ? '正在保存…' : '提交答案' }}</button>
      </template>
      <button :disabled="busy || index === 0" @click="go(index - 1)">上一题</button><button :disabled="busy || index === questions.length - 1" @click="go(index + 1)">下一题</button><button :disabled="busy" @click="finish">结束本轮</button>
    </div>
    <label class="practice-setting"><input v-model="autoNext" type="checkbox"> 单选、判断答对后自动下一题</label><p class="muted keyboard-hint">数字 1–8 或 A–H 选答案 · ← → 翻题 · 多选按回车提交</p>
  </section>
  <section v-else class="panel result-panel"><p class="eyebrow">PRACTICE COMPLETE</p><h1>本轮练习完成</h1>
    <div class="score-grid"><div><strong>{{ answered }}</strong><span>已作答 / {{ questions.length }}</span></div><div><strong>{{ correct }}</strong><span>答对</span></div><div><strong>{{ answered - correct }}</strong><span>答错</span></div><div><strong>{{ accuracy(correct, answered) }}%</strong><span>正确率</span></div></div><p class="muted">用时 {{ formatDuration(elapsed) }}</p>
    <div v-if="wrongItems.length" class="review-list"><h2>本轮错题</h2><article v-for="q in wrongItems" :key="q.id" class="review-item"><QuestionText :text="q.stem" /><QuestionOptions v-if="q.type !== 'qa'" :question="q" :model-value="results[q.id].selected" mode="review" /><div class="answer-box"><QuestionText :text="q.answer" /></div></article></div>
    <div class="quiz-actions">
      <button v-if="wrongItems.length" class="btn-primary" :disabled="busy" @click="redrillWrong">重刷本轮错题（{{ wrongItems.length }}）</button>
      <button :class="wrongItems.length ? '' : 'btn-primary'" @click="backToSetup">再来一轮</button>
      <RouterLink class="button-link" to="/wrong">去错题本</RouterLink>
      <RouterLink class="button-link" to="/">去背题</RouterLink>
    </div>
  </section>
</template>
