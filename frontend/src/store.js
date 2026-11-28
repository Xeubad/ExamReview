import { computed, reactive } from 'vue'

import { api, clearToken, getToken, setToken } from './api'

const SCOPE_KEY = 'exam-scope'

function readSavedScope() {
  try {
    const saved = JSON.parse(localStorage.getItem(SCOPE_KEY) || 'null')
    if (saved && saved.subject_id && saved.term_id && saved.phase_id) return saved
  } catch {}
  return { subject_id: null, term_id: null, phase_id: null }
}

export const store = reactive({
  token: getToken(),
  taxonomy: { subjects: [], terms: [], phases: [] },
  scope: readSavedScope(),
  ready: false,
  loading: false,
  error: '',
  toast: '',
})

export const termsOfSubject = computed(() => {
  const { subject_id } = store.scope
  return store.taxonomy.terms.filter((t) => t.subject_id === subject_id)
})

export const phasesOfTerm = computed(() => {
  const { term_id } = store.scope
  return store.taxonomy.phases.filter((p) => p.term_id === term_id)
})

export const currentSubject = computed(
  () => store.taxonomy.subjects.find((s) => s.id === store.scope.subject_id) || null,
)
export const currentTerm = computed(
  () => store.taxonomy.terms.find((t) => t.id === store.scope.term_id) || null,
)
export const currentPhase = computed(
  () => store.taxonomy.phases.find((p) => p.id === store.scope.phase_id) || null,
)
export const scopeReady = computed(() =>
  Boolean(store.scope.subject_id && store.scope.term_id && store.scope.phase_id),
)

let toastTimer = null

export function notify(message) {
  store.toast = message
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    store.toast = ''
  }, 2600)
}

if (typeof window !== 'undefined') window.addEventListener('exam-unauthorized', () => logout())

export function logout() {
  clearToken()
  store.token = ''
  store.ready = false
  store.taxonomy = { subjects: [], terms: [], phases: [] }
}

export function saveScope() {
  localStorage.setItem(SCOPE_KEY, JSON.stringify(store.scope))
}

function isValidScope() {
  const { subject_id, term_id, phase_id } = store.scope
  const term = store.taxonomy.terms.find((t) => t.id === term_id)
  const phase = store.taxonomy.phases.find((p) => p.id === phase_id)
  return Boolean(
    subject_id &&
      term &&
      phase &&
      term.subject_id === subject_id &&
      phase.term_id === term_id,
  )
}

function pickDefaultScope() {
  const { subjects, terms, phases } = store.taxonomy
  for (const subject of subjects) {
    const term = terms.find((t) => t.subject_id === subject.id)
    if (!term) continue
    const phase = phases.find((p) => p.term_id === term.id)
    if (!phase) continue
    return { subject_id: subject.id, term_id: term.id, phase_id: phase.id }
  }
  return { subject_id: null, term_id: null, phase_id: null }
}

export async function loadTaxonomy() {
  store.loading = true
  store.error = ''
  try {
    store.taxonomy = await api.taxonomy()
    store.token = getToken()
    if (!isValidScope()) store.scope = pickDefaultScope()
    saveScope()
    store.ready = true
  } catch (err) {
    store.error = err.message
    store.ready = false
    throw err
  } finally {
    store.loading = false
  }
}

export function applyToken(token) {
  setToken(token)
  store.token = token
}

export function setSubject(id) {
  store.scope.subject_id = id
  const term = store.taxonomy.terms.find((t) => t.subject_id === id)
  store.scope.term_id = term ? term.id : null
  const phase = term ? store.taxonomy.phases.find((p) => p.term_id === term.id) : null
  store.scope.phase_id = phase ? phase.id : null
  saveScope()
}

export function setTerm(id) {
  store.scope.term_id = id
  const phase = store.taxonomy.phases.find((p) => p.term_id === id)
  store.scope.phase_id = phase ? phase.id : null
  saveScope()
}

export function setPhase(id) {
  store.scope.phase_id = id
  saveScope()
}

export function questionCount(id) {
  const match = store.taxonomy.phases.find((p) => p.id === id)
  return match ? match.question_count : 0
}
