<script setup>
import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api.js'
import { store, scopeReady, notify } from '../store.js'
import { branchLabel } from '../lib/scope.js'
import ScopePicker from '../components/ScopePicker.vue'
import QuestionText from '../components/QuestionText.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import Pagination from '../components/Pagination.vue'
import TypePicker from '../components/TypePicker.vue'
import { TYPE_LABELS, formatDuration, hasOptions } from '../lib/quiz.js'
import { MAX_TEXT_ANSWER, SIMULATION_TYPES, createDraft, restoreDraft, submissionPayload } from '../lib/simulation.js'
import { imagesAt, tablesAt } from '../lib/questionMedia.js'

const DRAFT_KEY = 'exam-simulation-draft'
const typeOptions = SIMULATION_TYPES.map((value) => ({ value, label: TYPE_LABELS[value] }))
const COUNTS = [10, 20, 30, 50, 100]
const MINUTES = [1, 10, 20, 30, 60, 90, 120]
const route = useRoute()
const router = useRouter()

function queryTypes() {
  if (!('types' in route.query)) return [...SIMULATION_TYPES]
  return String(route.query.types || '').split(',').filter((value) => SIMULATION_TYPES.includes(value))
}
function queryNumber(raw, options, fallback) {
  const value = Number(raw)
  return options.includes(value) ? value : fallback
}

const phase = ref('setup')
const count = ref(queryNumber(route.query.count, COUNTS, 20))
const minutes = ref(queryNumber(route.query.minutes, MINUTES, 20))
const types = ref(queryTypes())
const draft = ref(null)
const sheet = ref(null)
const remaining = ref(0)
const busy = ref(false)
const error = ref('')
const submitted = ref(null)
const history = ref([])
const historyTotal = ref(0)
const historyOffset = ref(0)
const historyLoading = ref(false)
const historyError = ref('')
let timer
let alive = true
const current = computed(() => draft.value?.questions[draft.value.index])
const selected = computed(() => draft.value?.answers[current.value?.id] || [])
const currentText = computed({
  get: () => draft.value?.textAnswers?.[current.value?.id] || '',
  set: (value) => {
    if (!draft.value || busy.value || !remaining.value) return
    draft.value.textAnswers[current.value.id] = value.slice(0, MAX_TEXT_ANSWER)
    persist()
  },
})
function hasAnswered(q) {
  return Boolean(hasOptions(q) ? draft.value.answers[q.id]?.length : draft.value.textAnswers[q.id]?.trim())
}
const answered = computed(() => draft.value?.questions.filter(hasAnswered).length ?? 0)
const pendingCount = computed(() => submitted.value?.pending_count || 0)
const draftScopeLabel = computed(() => {
  const scope = draft.value?.scope
  if (!scope) return ''
  const school = store.taxonomy.schools.find((item) => item.id === scope.school_id)
  const year = store.taxonomy.years.find((item) => item.id === scope.year_id)
  const course = store.taxonomy.courses.find((item) => item.id === scope.course_id)
  const branch = store.taxonomy.branches.find((item) => item.id === scope.branch_id)
  const phaseItem = store.taxonomy.phases.find((item) => item.id === scope.phase_id)
  return [school?.name, year?.name, course?.name, branch ? branchLabel(branch) : '', phaseItem?.name].filter(Boolean).join(' · ') || '开考时的题库范围'
})

function saveQuery() {
  const query = {}
  if (count.value !== 20) query.count = String(count.value)
  if (minutes.value !== 20) query.minutes = String(minutes.value)
  if (types.value.length !== SIMULATION_TYPES.length) query.types = types.value.join(',')
  router.replace({ query }).catch(() => {})
}
watch([count, minutes, () => types.value.join(',')], () => {
  if (phase.value === 'setup') saveQuery()
})

watch(() => draft.value?.index, async () => {
  await nextTick()
  const button = sheet.value?.children[draft.value?.index]
  if (!button) return
  const left = button.offsetLeft - sheet.value.scrollLeft
  const right = left + button.offsetWidth
  if (left < 4) sheet.value.scrollLeft += left - 4
  else if (right > sheet.value.clientWidth - 4) sheet.value.scrollLeft += right - sheet.value.clientWidth + 4
}, { flush: 'post' })

function persist() {
  try { localStorage.setItem(DRAFT_KEY, JSON.stringify(draft.value)) }
  catch { error.value = '浏览器无法保存草稿，请保持本页打开并完成交卷。' }
}
function tick() {
  remaining.value = Math.max(0, Math.ceil((draft.value.deadline - Date.now()) / 1000))
  if (!remaining.value) { clearInterval(timer); submit(true) }
}
function startTimer() { clearInterval(timer); timer = setInterval(tick, 1000); tick() }
async function start() {
  if (!scopeReady.value || !types.value.length || busy.value) return
  busy.value = true; error.value = ''
  const scope = { ...store.scope }
  const duration = minutes.value
  try {
    const response = await api.quiz({ ...scope, types: types.value.join(','), count: count.value, mode: 'random', hide_answers: '1' })
    if (!response.items.length) { error.value = '当前范围没有所选题型，请换个题型或考试范围。'; return }
    if (response.items.length < count.value) notify(`符合条件的题目共 ${response.items.length} 道，本次全部抽取`)
    if (!alive) return
    draft.value = createDraft(scope, response.items, duration)
    persist(); submitted.value = null; phase.value = 'running'; startTimer()
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
function choose(ids) {
  if (busy.value || !remaining.value) return
  draft.value.answers[current.value.id] = ids; persist()
}
function go(index) {
  if (busy.value) return
  draft.value.index = Math.max(0, Math.min(index, draft.value.questions.length - 1)); persist()
}
async function submit(auto = false) {
  if (phase.value !== 'running' || busy.value) return
  const missing = draft.value.questions.length - answered.value
  if (!auto && remaining.value > 0 && missing && !window.confirm(`还有 ${missing} 道题未作答。确认交卷？`)) return
  busy.value = true; error.value = ''; clearInterval(timer); persist()
  try {
    const result = await api.createSimulation(submissionPayload(draft.value))
    localStorage.removeItem(DRAFT_KEY)
    if (!alive) return
    submitted.value = result; phase.value = 'done'; draft.value = null
    await loadHistory()
  } catch (e) {
    if (!alive) return
    if (e.status === 409) {
      // 题库改过版本，这场考试已经交不上去：重试没用，只能放弃后重开
      error.value = '题库已发生变化，这场考试无法交卷。请点「放弃本次」后重新开始。'
      return
    }
    error.value = `交卷未确认：${e.message}。答案已保留，请点击交卷重试。`
    // 到期后只自动提交一次，失败交由用户重试；同一 submission_id 由后端保证幂等。
    remaining.value = Math.max(0, Math.ceil((draft.value.deadline - Date.now()) / 1000))
    if (remaining.value > 0) timer = setInterval(tick, 1000)
  } finally { busy.value = false }
}
function discard() {
  if (busy.value || !window.confirm('放弃本次考试？草稿会被清除，不生成成绩。')) return
  clearInterval(timer); localStorage.removeItem(DRAFT_KEY); draft.value = null; phase.value = 'setup'; error.value = ''
}
async function loadHistory() {
  historyLoading.value = true; historyError.value = ''
  try {
    const response = await api.simulations({ limit: 10, offset: historyOffset.value })
    if (!alive) return
    if (!response.items.length && historyOffset.value) { historyOffset.value = Math.max(0, historyOffset.value - 10); return loadHistory() }
    history.value = response.items; historyTotal.value = response.total
  } catch (e) { if (alive) historyError.value = `成绩列表加载失败：${e.message}` }
  finally { if (alive) historyLoading.value = false }
}
async function openHistory(id) {
  if (phase.value === 'running' || busy.value) return
  busy.value = true; error.value = ''
  try { submitted.value = await api.simulation(id); phase.value = 'done' }
  catch (e) { error.value = e.message }
  finally { busy.value = false }
}
async function gradeItem(item, correct) {
  if (busy.value || !submitted.value || hasOptions(item) || !item.question_id) return
  busy.value = true; error.value = ''
  try {
    submitted.value = await api.selfGradeSimulation(submitted.value.id, { question_id: item.question_id, is_correct: correct })
    await loadHistory()
  } catch (e) { notify(`自评未保存：${e.message}`) }
  finally { busy.value = false }
}
async function removeHistory(id) {
  if (phase.value === 'running' || busy.value || !window.confirm('删除这次成绩？已累计的练习进度会保留。')) return
  busy.value = true
  try {
    await api.deleteSimulation(id)
    if (submitted.value?.id === id) { submitted.value = null; phase.value = 'setup' }
    await loadHistory(); notify('成绩已删除')
  } catch (e) { notify(e.message) }
  finally { busy.value = false }
}
function changeHistory(delta) { historyOffset.value = Math.max(0, historyOffset.value + delta * 10); loadHistory() }
function keydown(e) {
  if (phase.value !== 'running' || busy.value || /INPUT|TEXTAREA|SELECT|BUTTON/.test(e.target?.tagName) || e.target?.isContentEditable) return
  if (e.key === 'ArrowLeft') { e.preventDefault(); go(draft.value.index - 1) }
  if (e.key === 'ArrowRight') { e.preventDefault(); go(draft.value.index + 1) }
}
onMounted(() => {
  loadHistory()
  const raw = localStorage.getItem(DRAFT_KEY)
  if (!raw) return
  const restored = restoreDraft(raw)
  if (!restored) { localStorage.removeItem(DRAFT_KEY); notify('旧草稿已失效，请重新开始考试'); return }
  draft.value = restored; phase.value = 'running'; minutes.value = restored.minutes
  notify('已恢复考试草稿'); startTimer()
})
window.addEventListener('keydown', keydown)
onBeforeUnmount(() => { alive = false; clearInterval(timer); window.removeEventListener('keydown', keydown) })
</script>

<template>
  <section v-if="phase === 'setup'">
    <ScopePicker />
    <div class="panel setup-panel"><p class="eyebrow">MOCK EXAM</p><h1>模拟测试</h1><p class="muted">随机抽题计时作答，交卷后统一查看答案。单选、多选、判断交卷即判分；填空、问答交卷后在成绩页对照参考答案自评。编程与操作题请到刷题页练习。</p>
      <div class="setup-grid"><label class="field">题量<select v-model.number="count"><option v-for="n in [10, 20, 30, 50, 100]" :key="n" :value="n">{{ n }} 题</option></select></label><label class="field">限时<select v-model.number="minutes"><option v-for="n in [1, 10, 20, 30, 60, 90, 120]" :key="n" :value="n">{{ n }} 分钟</option></select></label><TypePicker v-model="types" :types="typeOptions" multiple class="field-wide" /></div>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p><button class="btn-primary" :disabled="busy || !scopeReady || !types.length" @click="start">{{ busy ? '正在抽题…' : '开始模拟测试' }}</button>
    </div>
  </section>
  <section v-else-if="phase === 'running' && current" class="panel quiz-panel">
    <div class="quiz-head"><span class="eyebrow">第 {{ draft.index + 1 }} / {{ draft.questions.length }} 题</span><strong class="timer" :class="{ urgent: remaining <= 60 }" role="timer">{{ formatDuration(remaining) }}</strong></div>
    <div class="sim-meta">
      <p class="muted">已答 {{ answered }} / {{ draft.questions.length }} · 刷新页面可继续本场考试</p>
      <p class="muted">本场范围：{{ draftScopeLabel }}（以开考时为准）</p>
    </div>
    <nav ref="sheet" class="answer-sheet" aria-label="考试答题卡"><button v-for="(q, i) in draft.questions" :key="q.id" :disabled="busy" :class="{ current: i === draft.index, answered: hasAnswered(q) }" :aria-label="`第 ${i + 1} 题，${hasAnswered(q) ? '已答' : '未答'}`" :aria-current="i === draft.index ? 'step' : undefined" @click="go(i)">{{ i + 1 }}</button></nav>
    <span class="type-chip">{{ TYPE_LABELS[current.type] }}</span><QuestionText class="quiz-stem" :text="current.stem" :images="imagesAt(current.images, 'stem')" :tables="tablesAt(current.tables, 'stem')" />
    <QuestionOptions v-if="hasOptions(current)" :question="current" :model-value="selected" :disabled="busy || !remaining" @update:model-value="choose" />
    <label v-else class="field">我的答案<textarea :key="current.id" v-model="currentText" :rows="current.type === 'fill' ? 2 : 5" :maxlength="MAX_TEXT_ANSWER" :readonly="busy || !remaining" spellcheck="false" placeholder="可在这里作答，交卷后对照参考答案自评" /></label>
    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    <div class="quiz-actions"><button :disabled="busy || draft.index === 0" @click="go(draft.index - 1)">上一题</button><button :disabled="busy || draft.index === draft.questions.length - 1" @click="go(draft.index + 1)">下一题</button><button class="btn-primary" :disabled="busy" @click="submit()">{{ busy ? '正在交卷…' : remaining ? '交卷' : '重试交卷' }}</button><button class="btn-text" :disabled="busy" @click="discard">放弃本次</button></div>
  </section>
  <section v-else-if="submitted" class="panel result-panel"><p class="eyebrow">EXAM RESULT</p><h1>模拟测试成绩</h1>
    <div class="score-grid"><div><strong>{{ submitted.score }}</strong><span>得分 / 100</span></div><div><strong>{{ submitted.correct_count }} / {{ submitted.total }}</strong><span>答对题数</span></div><div><strong>{{ submitted.total - submitted.correct_count - pendingCount }}</strong><span>答错（含未答）</span></div><div v-if="pendingCount"><strong>{{ pendingCount }}</strong><span>待自评</span></div><div><strong>{{ formatDuration(submitted.duration_seconds) }}</strong><span>用时</span></div></div>
    <p v-if="pendingCount" class="muted">还有 {{ pendingCount }} 道填空/问答题等待自评：在下方逐题回顾里对照参考答案标记对错后，成绩会补上。</p>
    <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    <div class="quiz-actions"><button class="btn-primary" :disabled="busy" @click="phase = 'setup'; error = ''">再考一次</button><RouterLink class="button-link" to="/wrong">去错题本</RouterLink><RouterLink class="button-link" to="/">去背题</RouterLink></div>
    <div class="review-list">
      <h2>逐题回顾</h2>
      <article v-for="(q, i) in submitted.items" :key="i" class="review-item">
        <div class="review-item-head">
          <span class="type-chip">{{ i + 1 }} · {{ TYPE_LABELS[q.type] }}</span>
          <span v-if="q.self_graded === false" class="muted">待自评</span>
          <span v-else :class="q.is_correct ? 'text-correct' : 'text-wrong'">{{ q.is_correct ? '答对' : (q.given_text || q.answer_ids_given.length) ? '答错' : '未答' }}</span>
        </div>
        <QuestionText :text="q.stem" :images="imagesAt(q.images, 'stem')" :tables="tablesAt(q.tables, 'stem')" />
        <QuestionOptions v-if="hasOptions(q)" :question="q" :model-value="q.answer_ids_given" mode="review" />
        <div v-if="hasOptions(q) && (imagesAt(q.images, 'answer').length || tablesAt(q.tables, 'answer').length)" class="answer-box">
          <strong>参考答案</strong>
          <QuestionText :text="''" :images="imagesAt(q.images, 'answer')" :tables="tablesAt(q.tables, 'answer')" />
        </div>
        <template v-else-if="!hasOptions(q)">
          <div v-if="q.given_text" class="answer-box"><strong>你的作答</strong><QuestionText :text="q.given_text" /></div>
          <p v-else class="muted">这道题没有作答。</p>
          <div class="answer-box"><strong>参考答案</strong><QuestionText :text="q.answer" :images="imagesAt(q.images, 'answer')" :tables="tablesAt(q.tables, 'answer')" /></div>
          <div v-if="q.question_id" class="quiz-actions">
            <button v-if="!q.self_graded || !q.is_correct" :class="q.self_graded ? 'btn-text' : 'btn-primary'" :disabled="busy" @click="gradeItem(q, true)">{{ q.self_graded ? '改为答对' : '我答对了' }}</button>
            <button v-if="!q.self_graded || q.is_correct" :class="{ 'btn-text': q.self_graded }" :disabled="busy" @click="gradeItem(q, false)">{{ q.self_graded ? '改为答错' : '我答错了' }}</button>
          </div>
        </template>
        <div v-if="q.explanation" class="answer-box"><strong>解析</strong><QuestionText :text="q.explanation" :images="imagesAt(q.images, 'explanation')" :tables="tablesAt(q.tables, 'explanation')" /></div>
      </article>
    </div>
  </section>
  <section v-if="phase !== 'running'" class="panel history-panel"><div class="section-heading"><h2>历史成绩</h2><span class="muted">{{ historyTotal }} 次测试</span></div><p v-if="historyError" class="error-text" role="alert">{{ historyError }} <button class="btn-text" @click="loadHistory()">重试</button></p><p v-else-if="!history.length" class="muted">{{ historyLoading ? '正在加载成绩…' : '完成首次模拟测试后，这里会保存成绩与逐题快照。' }}</p><ul v-else class="history-list"><li v-for="record in history" :key="record.id"><div><strong>{{ record.score }} 分</strong><span class="muted">{{ record.correct_count }} / {{ record.total }} 题 · {{ formatDuration(record.duration_seconds) }} · {{ record.created_at }}</span></div><div class="row-actions"><button :disabled="busy || phase === 'running'" @click="openHistory(record.id)">查看</button><button class="btn-danger-text" :disabled="busy || phase === 'running'" @click="removeHistory(record.id)">删除</button></div></li></ul><Pagination :total="historyTotal" :limit="10" :offset="historyOffset" :busy="busy || phase === 'running'" unit="次" @change="changeHistory" />
  </section>
</template>
