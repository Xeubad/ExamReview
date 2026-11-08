<script setup>
import { ref, computed, nextTick, onMounted } from 'vue'
import { api, getToken, clearToken } from './api.js'
import TokenGate from './components/TokenGate.vue'
import QuestionList from './components/QuestionList.vue'

const ready = ref(!!getToken())
const taxonomy = ref({ subjects: [], terms: [], phases: [] })
const subjectId = ref(null)
const termId = ref(null)
const phaseId = ref(null)
const keyword = ref('')
const appliedKeyword = ref('')
const items = ref([])
const total = ref(0)
const offset = ref(0)
const pageSize = 50
const loading = ref(false)
const loadingTaxonomy = ref(false)
const taxonomyFailed = ref(false)
const error = ref('')
const hideAnswers = ref(false)
const searchInput = ref(null)
const resultsHeading = ref(null)
const composing = ref(false)
let requestVersion = 0

const subjects = computed(() => taxonomy.value.subjects.filter(s => s.question_count > 0))
const terms = computed(() => taxonomy.value.terms.filter(t => t.subject_id === subjectId.value && t.question_count > 0))
const phases = computed(() => taxonomy.value.phases.filter(p => p.term_id === termId.value && p.question_count > 0))
const activeSubject = computed(() => subjects.value.find(s => s.id === subjectId.value))
const activeTerm = computed(() => terms.value.find(t => t.id === termId.value))
const activePhase = computed(() => phases.value.find(p => p.id === phaseId.value))
const hasScope = computed(() => !!(subjectId.value && termId.value && phaseId.value))
const busy = computed(() => loading.value || loadingTaxonomy.value)
const firstId = (list) => list[0]?.id ?? null

async function onLogin() {
  const version = ++requestVersion
  ready.value = true
  loadingTaxonomy.value = true
  taxonomyFailed.value = false
  error.value = ''
  try {
    const data = await api.taxonomy()
    if (version !== requestVersion) return
    taxonomy.value = data
    subjectId.value = firstId(subjects.value)
    termId.value = firstId(terms.value)
    phaseId.value = firstId(phases.value)
  } catch (e) {
    if (version !== requestVersion) return
    if (!getToken()) ready.value = false
    taxonomyFailed.value = true
    error.value = e.message
  } finally {
    if (version === requestVersion) loadingTaxonomy.value = false
  }
  if (version === requestVersion && !taxonomyFailed.value) await doSearch()
}
onMounted(() => { if (ready.value) onLogin() })

async function doSearch(reset = true) {
  if (reset) offset.value = 0
  const version = ++requestVersion
  // Never pair a newly selected scope or keyword with the previous response.
  items.value = []
  total.value = 0
  error.value = ''
  if (!hasScope.value) { loading.value = false; return }
  loading.value = true
  try {
    const result = await api.search({
      subject_id: subjectId.value, term_id: termId.value, phase_id: phaseId.value,
      q: appliedKeyword.value, limit: pageSize, offset: offset.value,
    })
    if (version !== requestVersion) return
    items.value = result.items
    total.value = result.total
  } catch (e) {
    if (version !== requestVersion) return
    if (!getToken()) ready.value = false
    error.value = e.message
  } finally {
    if (version === requestVersion) loading.value = false
  }
}
function chooseSubject(id) {
  if (subjectId.value === id) return
  subjectId.value = id
  termId.value = firstId(terms.value)
  phaseId.value = firstId(phases.value)
  doSearch()
}
function chooseTerm(id) {
  if (termId.value === id) return
  termId.value = id
  phaseId.value = firstId(phases.value)
  doSearch()
}
function choosePhase(id) {
  if (phaseId.value === id) return
  phaseId.value = id
  doSearch()
}
function search() {
  if (composing.value) return
  appliedKeyword.value = keyword.value.trim()
  hideAnswers.value = false
  doSearch()
}
function clearSearch() {
  keyword.value = ''
  appliedKeyword.value = ''
  doSearch()
  searchInput.value?.focus()
}
async function changePage(delta) {
  if (busy.value) return
  const next = offset.value + delta * pageSize
  if (next < 0 || next >= total.value) return
  offset.value = next
  const pending = doSearch(false)
  await nextTick()
  resultsHeading.value?.scrollIntoView({ block: 'start' })
  resultsHeading.value?.focus({ preventScroll: true })
  await pending
}
function retry() { taxonomyFailed.value ? onLogin() : doSearch(false) }
function logout() {
  requestVersion++
  clearToken()
  ready.value = false
  loading.value = false
  loadingTaxonomy.value = false
  items.value = []
  total.value = 0
  keyword.value = ''
  appliedKeyword.value = ''
  hideAnswers.value = false
}
</script>

<template>
  <TokenGate v-if="!ready" @ok="onLogin" />
  <div v-else class="app-shell">
    <header class="topbar">
      <a class="brand" href="#main" aria-label="ExamReview，跳转到题库"><span class="brand-mark" aria-hidden="true">ER</span><h1>复习题库</h1></a>
      <button class="quiet-button" @click="logout">退出</button>
    </header>

    <main id="main" class="workspace">
      <section class="scope-panel" aria-label="选择题库范围">
        <div class="scope-row">
          <span id="subject-label" class="scope-label">科目</span>
          <div class="scope-options" role="group" aria-labelledby="subject-label">
            <button v-for="subject in subjects" :key="subject.id" class="scope-button" :aria-pressed="subjectId === subject.id" @click="chooseSubject(subject.id)">
              {{ subject.name }} <span class="scope-count">{{ subject.question_count }}</span>
            </button>
            <span v-if="!subjects.length" class="scope-note">{{ loadingTaxonomy ? '正在加载…' : '暂无题库' }}</span>
          </div>
        </div>
        <div v-if="terms.length" class="scope-row secondary-scope">
          <span id="term-label" class="scope-label">学期</span>
          <span v-if="terms.length === 1" class="term-value">{{ activeTerm?.name }}</span>
          <div v-else class="scope-options" role="group" aria-labelledby="term-label">
            <button v-for="term in terms" :key="term.id" class="scope-button" :aria-pressed="termId === term.id" @click="chooseTerm(term.id)">{{ term.name }}</button>
          </div>
          <div class="scope-options phase-options" role="group" aria-label="考试范围">
            <button v-for="phase in phases" :key="phase.id" class="scope-button" :aria-pressed="phaseId === phase.id" @click="choosePhase(phase.id)">{{ phase.name }}</button>
          </div>
        </div>
      </section>

      <section class="lookup-toolbar" aria-label="搜索与背题设置">
        <form class="search-form" role="search" @submit.prevent="search">
          <label class="sr-only" for="keyword">搜索题目或答案</label>
          <input
            id="keyword" ref="searchInput" v-model="keyword" type="search" maxlength="500"
            placeholder="输入题目或答案关键词" enterkeyhint="search" autocomplete="off"
            :disabled="!hasScope || loadingTaxonomy"
            @compositionstart="composing = true" @compositionend="composing = false"
            @keydown.enter="event => { if (event.isComposing) event.preventDefault() }"
          />
          <button class="search-button" :disabled="!hasScope || loadingTaxonomy">搜索</button>
        </form>
        <div class="search-options">
          <p class="search-help">多个关键词用空格分开</p>
          <label class="reveal-control"><input v-model="hideAnswers" type="checkbox" /><span>隐藏答案 · 背题</span></label>
        </div>
      </section>

      <section class="results" :aria-busy="busy" aria-label="题目与答案">
        <div ref="resultsHeading" class="results-heading" tabindex="-1">
          <div>
            <h2>{{ appliedKeyword ? '搜索结果' : '全部题目' }}<span v-if="!busy && !error" class="result-count">{{ total }} 题</span></h2>
            <p v-if="hasScope" class="scope-caption">{{ activeSubject?.name }} · {{ activePhase?.name }}<template v-if="appliedKeyword"> · “{{ appliedKeyword }}”</template></p>
          </div>
          <button v-if="keyword || appliedKeyword" class="text-button" @click="clearSearch">清空搜索</button>
        </div>
        <p class="sr-only" role="status">{{ busy ? '正在加载题目' : error ? '' : `共 ${total} 道题目` }}</p>
        <div v-if="error" class="message error" role="alert"><p>{{ error }}</p><button class="secondary-button" @click="retry">重试</button></div>
        <p v-else-if="busy" class="state-message">正在加载题目…</p>
        <template v-else>
          <QuestionList :items="items" :hide-answers="hideAnswers" :query="appliedKeyword" :offset="offset" />
          <div v-if="!items.length" class="empty-state">
            <h3>{{ appliedKeyword ? '没有找到匹配题目' : '当前范围暂无题目' }}</h3>
            <p>{{ appliedKeyword ? '试试更短的题目片段，或切换科目和考试范围。' : '导入题库后，即可在这里复习和查找。' }}</p>
            <button v-if="appliedKeyword" class="secondary-button" @click="clearSearch">查看全部题目</button>
          </div>
        </template>
        <nav v-if="total > pageSize" class="pagination" aria-label="结果分页">
          <button class="secondary-button" :disabled="offset === 0 || busy" @click="changePage(-1)">上一页</button>
          <span>{{ Math.floor(offset / pageSize) + 1 }} / {{ Math.ceil(total / pageSize) }}</span>
          <button class="secondary-button" :disabled="offset + pageSize >= total || busy" @click="changePage(1)">下一页</button>
        </nav>
      </section>
    </main>
  </div>
</template>
