import { computed, reactive } from 'vue'

import { api, clearToken, getToken, setToken } from './api'
import {
  branchesOfCourse,
  classesOfSchool as classesOfSchoolList,
  coursesOfYear,
  defaultScope,
  normalizeScope,
  phasesOfBranch,
  scopeWithin,
  yearsOfSchool,
} from './lib/scope'

const SCOPE_KEY = 'exam-scope'
const USER_KEY = 'exam_user'

const EMPTY_TAXONOMY = { schools: [], classes: [], years: [], courses: [], branches: [], phases: [] }
const EMPTY_SCOPE = { school_id: null, year_id: null, course_id: null, branch_id: null, phase_id: null }

function readSavedScope() {
  try {
    const saved = JSON.parse(localStorage.getItem(SCOPE_KEY) || 'null')
    if (saved && saved.school_id) {
      return {
        school_id: saved.school_id,
        year_id: saved.year_id ?? null,
        course_id: saved.course_id ?? null,
        branch_id: saved.branch_id ?? null,
        phase_id: saved.phase_id ?? null,
      }
    }
  } catch {}
  return { ...EMPTY_SCOPE }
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
  taxonomy: { ...EMPTY_TAXONOMY },
  scope: readSavedScope(),
  ready: false,
  loading: false,
  error: '',
  toast: '',
  update: {
    current: '',
    latest: null,
    has_update: false,
    package_url: null,
    checked_at: null,
    error: null,
  },
  updateLoading: false,
})

export const isAdmin = computed(() => store.user?.role === 'admin')

export const yearsOfScope = computed(() => yearsOfSchool(store.taxonomy, store.scope.school_id))
export const coursesOfScope = computed(() => coursesOfYear(store.taxonomy, store.scope.year_id))
export const branchesOfScope = computed(() => branchesOfCourse(store.taxonomy, store.scope.course_id))
export const phasesOfScope = computed(() => phasesOfBranch(store.taxonomy, store.scope.branch_id))

export const currentSchool = computed(
  () => store.taxonomy.schools.find((s) => s.id === store.scope.school_id) || null,
)
export const currentYear = computed(
  () => store.taxonomy.years.find((y) => y.id === store.scope.year_id) || null,
)
export const currentCourse = computed(
  () => store.taxonomy.courses.find((c) => c.id === store.scope.course_id) || null,
)
export const currentBranch = computed(
  () => store.taxonomy.branches.find((b) => b.id === store.scope.branch_id) || null,
)
export const currentPhase = computed(
  () => store.taxonomy.phases.find((p) => p.id === store.scope.phase_id) || null,
)
export const classesOfSchool = computed(() => classesOfSchoolList(store.taxonomy, store.scope.school_id))
export const currentClass = computed(
  () => classesOfSchool.value.find((item) => item.id === currentBranch.value?.class_id) || null,
)
export const scopeReady = computed(() =>
  Boolean(store.scope.branch_id && store.scope.year_id && store.scope.phase_id),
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
  store.taxonomy = { ...EMPTY_TAXONOMY }
  store.update = {
    current: '',
    latest: null,
    has_update: false,
    package_url: null,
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
        package_url: data.package_url || null,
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

export async function loadTaxonomy() {
  store.loading = true
  store.error = ''
  try {
    store.taxonomy = await api.taxonomy()
    store.token = getToken()
    const saved = store.scope
    const fallback = normalizeScope(store.taxonomy, { school_id: saved.school_id })
    store.scope = normalizeScope(store.taxonomy, saved) || fallback || defaultScope(store.taxonomy)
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

function applyScope(patch) {
  store.scope = scopeWithin(store.taxonomy, { ...store.scope, ...patch })
  saveScope()
}

export function setSchool(id) {
  if (id === store.scope.school_id) return
  applyScope({ school_id: id, year_id: null, course_id: null, branch_id: null, phase_id: null })
}

export function setYear(id) {
  if (id === store.scope.year_id) return
  applyScope({ year_id: id, course_id: null, branch_id: null, phase_id: null })
}

export function setCourse(id) {
  if (id === store.scope.course_id) return
  applyScope({ course_id: id, branch_id: null, phase_id: null })
}

export function setBranch(id) {
  if (id === store.scope.branch_id) return
  applyScope({ branch_id: id, phase_id: null })
}

export function setPhase(id) {
  if (id === store.scope.phase_id) return
  applyScope({ phase_id: id })
}

/** 直接把范围切到某个分支（导入后跳转到落点等）。 */
export function selectBranchScope(branchId, phaseId = null) {
  const branch = store.taxonomy.branches.find((item) => item.id === branchId)
  if (!branch) return
  const course = store.taxonomy.courses.find((item) => item.id === branch.course_id)
  const year = store.taxonomy.years.find((item) => item.id === course?.year_id)
  if (!course || !year) return
  applyScope({
    school_id: year.school_id,
    year_id: year.id,
    course_id: course.id,
    branch_id: branch.id,
    phase_id: phaseId,
  })
}

export function questionCount(id) {
  const match = store.taxonomy.phases.find((p) => p.id === id)
  return match ? match.question_count : 0
}
