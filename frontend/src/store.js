import { computed, reactive } from 'vue'

import { api, clearToken, getToken, setToken } from './api'
import {
  defaultScope,
  normalizeScope,
  richest,
  scopeOfSubject,
  subjectsInTerms,
  termNames,
} from './lib/scope'

const SCOPE_KEY = 'exam-scope'
const USER_KEY = 'exam_user'
const FILTER_KEY = 'exam-term-filter'

function readSavedScope() {
  try {
    const saved = JSON.parse(localStorage.getItem(SCOPE_KEY) || 'null')
    if (saved && saved.subject_id && saved.term_id && saved.phase_id) return saved
  } catch {}
  return { school_id: null, subject_id: null, term_id: null, phase_id: null }
}

function readSavedTermFilter() {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTER_KEY) || '[]')
    if (Array.isArray(saved)) return saved.filter((name) => typeof name === 'string')
  } catch {}
  return []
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
  termFilter: readSavedTermFilter(),
  ready: false,
  loading: false,
  error: '',
  toast: '',
  update: {
    current: '',
    latest: null,
    has_update: false,
    release_url: null,
    published_at: null,
    notes: '',
    checked_at: null,
    error: null,
  },
  updateLoading: false,
})

export const isAdmin = computed(() => store.user?.role === 'admin')

export const termOptions = computed(() => termNames(store.taxonomy, store.scope.school_id))

export const subjectsOfScope = computed(() =>
  subjectsInTerms(store.taxonomy, store.scope.school_id, store.termFilter),
)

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
  store.update = {
    current: '',
    latest: null,
    has_update: false,
    release_url: null,
    published_at: null,
    notes: '',
    checked_at: null,
    error: null,
  }
}

let updateRequest = null

/** 读取服务版本；更新检查失败时仍能显示当前版本。 */
export async function loadVersion() {
  try {
    const health = await api.health()
    if (health?.version && !store.update.current) store.update.current = health.version
  } catch {}
}

/** 检查 GitHub 是否有新版本；任何失败都不影响正常使用。 */
export async function checkUpdate(force = false) {
  if (!store.token) return null
  if (updateRequest && !force) return updateRequest
  store.updateLoading = true
  updateRequest = (async () => {
    try {
      const data = await api.updateCheck(force)
      store.update = {
        current: data.current || store.update.current || '',
        latest: data.latest || null,
        has_update: Boolean(data.has_update),
        release_url: data.release_url || null,
        published_at: data.published_at || null,
        notes: data.notes || '',
        checked_at: data.checked_at || null,
        error: data.error || null,
      }
      return data
    } catch {
      // 网络错误或超时：保留上次结果，不弹全局错误
      return null
    } finally {
      store.updateLoading = false
      updateRequest = null
    }
  })()
  return updateRequest
}

export function saveScope() {
  localStorage.setItem(SCOPE_KEY, JSON.stringify(store.scope))
}

function saveTermFilter() {
  localStorage.setItem(FILTER_KEY, JSON.stringify(store.termFilter))
}

export async function loadTaxonomy() {
  store.loading = true
  store.error = ''
  try {
    store.taxonomy = await api.taxonomy()
    store.token = getToken()
    const known = new Set(store.taxonomy.terms.map((term) => term.name))
    store.termFilter = store.termFilter.filter((name) => known.has(name))
    saveTermFilter()
    store.scope = normalizeScope(store.taxonomy, store.scope) || defaultScope(store.taxonomy)
    reconcileScope()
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
  if (!subject) {
    store.scope.subject_id = null
    store.scope.term_id = null
    store.scope.phase_id = null
    return
  }
  Object.assign(store.scope, scopeOfSubject(store.taxonomy, subject, store.termFilter))
}

/** 学期筛选和当前范围对不上时，把范围挪到筛选结果里题量最多的科目、学期上。 */
function reconcileScope() {
  if (!store.termFilter.length) return
  const matches = subjectsOfScope.value
  const subject = currentSubject.value
  if (!matches.some((item) => item.id === subject?.id)) {
    const next = richest(matches)
    if (next) applySubject(next.id)
    else {
      store.scope.subject_id = null
      store.scope.term_id = null
      store.scope.phase_id = null
    }
    return
  }
  const term = currentTerm.value
  if (!term || !store.termFilter.includes(term.name)) applySubject(subject.id)
}

export function toggleTermName(name) {
  const index = store.termFilter.indexOf(name)
  if (index >= 0) store.termFilter.splice(index, 1)
  else store.termFilter.push(name)
  saveTermFilter()
  reconcileScope()
  saveScope()
}

export function setSchool(id) {
  store.scope.school_id = id
  const first = richest(subjectsOfScope.value)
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

export function setPhase(id) {
  store.scope.phase_id = id
  saveScope()
}

export function questionCount(id) {
  const match = store.taxonomy.phases.find((p) => p.id === id)
  return match ? match.question_count : 0
}
