<script setup>
import { ref, computed, onBeforeUnmount } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api.js'
import { store, scopeReady, notify } from '../store.js'
import ScopePicker from '../components/ScopePicker.vue'
import QuestionText from '../components/QuestionText.vue'
import QuestionOptions from '../components/QuestionOptions.vue'
import { TYPE_LABELS, formatDuration, accuracy } from '../lib/quiz.js'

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
let timer, advanceTimer
const current = computed(() => questions.value[index.value])
const selected = computed(() => answers.value[current.value?.id] || [])
const result = computed(() => results.value[current.value?.id])
const answered = computed(() => Object.keys(results.value).length)
const correct = computed(() => Object.values(results.value).filter((r) => r.correct).length)
const wrongItems = computed(() => questions.value.filter((q) => results.value[q.id]?.correct === false))

async function start() {
  if (!scopeReady.value || !types.value.length) return
  clearTimeout(advanceTimer)
  busy.value = true
  error.value = ''
  try {
    const response = await api.quiz({ ...store.scope, types: types.value.join(','), count: count.value, mode: mode.value })
    if (!response.items.length) { error.value = '所选范围没有符合条件的题目。试试更换题型或抽题方式。'; return }
    questions.value = response.items
    if (response.items.length < count.value) notify(`符合条件的题目共 ${response.items.length} 道，本轮全部练习`)
    answers.value = {}; results.value = {}; shown.value = {}; index.value = 0; elapsed.value = 0
    phase.value = 'running'
    clearInterval(timer)
    timer = setInterval(() => elapsed.value++, 1000)
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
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
</script>

<template>
  <section v-if="phase === 'setup'">
    <ScopePicker />
    <div class="panel setup-panel">
      <p class="eyebrow">PRACTICE</p><h1>按自己的节奏练习</h1>
      <p class="muted">选择题由系统判分，问答题先看参考答案再自评。每次作答都会保存进度。</p>
      <div class="setup-grid">
        <fieldset class="field"><legend>题型</legend><div class="check-row"><label v-for="(label, type) in TYPE_LABELS" :key="type"><input v-model="types" type="checkbox" :value="type">{{ label }}</label></div></fieldset>
        <label class="field">抽题方式<select v-model="mode"><option value="random">随机练习</option><option value="sequential">顺序练习</option><option value="unseen">未做过的题</option><option value="wrong">错题再练</option></select></label>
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
    <span class="type-chip">{{ TYPE_LABELS[current.type] }}</span><QuestionText :text="current.stem" class="quiz-stem" />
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
    <div class="quiz-actions"><button class="btn-primary" @click="phase = 'setup'">再来一轮</button><RouterLink class="button-link" to="/wrong">去错题本</RouterLink></div>
  </section>
</template>
