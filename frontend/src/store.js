import { computed, reactive } from 'vue'

import { api, clearToken, getToken, setToken } from './api'
import { defaultScope, normalizeScope, subjectsOfSchool } from './lib/scope'

const SCOPE_KEY = 'exam-scope'
const USER_KEY = 'exam_user'

function readSavedScope() {
  try {
    const saved = JSON.parse(localStorage.getItem(SCOPE_KEY) || 'null')
    if (saved && saved.subject_id && saved.term_id && saved.phase_id) return saved
  } catch {}
  return { school_id: null, subject_id: null, term_id: null, phase_id: null }
}

function readSavedUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}

export const store = reactive({
  token: getToken(),
  user: readSavedUser(),
  taxonomy: { schools: [], subjects: [], terms: [], phases: [] },
  scope: readSavedScope(),
  ready: false,
  loading: false,
  error: '',
  toast: '',
})

export const isAdmin = computed(() => store.user?.role === 'admin')

export const subjectsOfScope = computed(() =>
  subjectsOfSchool(store.taxonomy, store.scope.school_id),
)

export const termsOfSubject = computed(() => {
  const { subject_id } = store.scope
  return store.taxonomy.terms.filter((t) => t.subject_id === subject_id)
})

export const phasesOfTerm = computed(() => {
  const { term_id } = store.scope
  return store.taxonomy.phases.filter((p) => p.term_id === term_id)
})

export const currentSchool = computed(
  () => store.taxonomy.schools.find((s) => s.id === store.scope.school_id) || null,
)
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
  localStorage.removeItem(USER_KEY)
  store.token = ''
  store.user = null
  store.ready = false
  store.taxonomy = { schools: [], subjects: [], terms: [], phases: [] }
}

export function saveScope() {
  localStorage.setItem(SCOPE_KEY, JSON.stringify(store.scope))
}

export async function loadTaxonomy() {
  store.loading = true
  store.error = ''
  try {
    store.taxonomy = await api.taxonomy()
    store.token = getToken()
    store.scope = normalizeScope(store.taxonomy, store.scope) || defaultScope(store.taxonomy)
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

export function setUser(user) {
  store.user = user
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}

export function applySession({ token, user }) {
  applyToken(token)
  setUser(user)
}

function applySubject(id) {
  const subject = store.taxonomy.subjects.find((s) => s.id === id)
  store.scope.subject_id = id
  store.scope.school_id = subject?.school_id ?? null
  const term = store.taxonomy.terms.find((t) => t.subject_id === id)
  store.scope.term_id = term ? term.id : null
  const phase = term ? store.taxonomy.phases.find((p) => p.term_id === term.id) : null
  store.scope.phase_id = phase ? phase.id : null
}

export function setSchool(id) {
  store.scope.school_id = id
  const first = subjectsOfSchool(store.taxonomy, id)[0]
  if (first) applySubject(first.id)
  else {
    store.scope.subject_id = null
    store.scope.term_id = null
    store.scope.phase_id = null
  }
  saveScope()
}

export function setSubject(id) {
  applySubject(id)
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
