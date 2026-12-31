/** 刷题续做只保存题目引用和作答状态；题面与参考答案始终从题库重新读取。 */
const VERSION = 2
const PREFIX = 'examReview.practiceRound.v2'
export const LEGACY_PRACTICE_KEY = 'examReview.practiceRound.v1'
const MAX_DRAFT = 20000

export function practiceDraftKey(userId, scope) {
  if (!userId || !scope) return null
  if (![scope.branch_id, scope.year_id, scope.phase_id].every((id) => Number.isInteger(id) && id > 0)) return null
  return `${PREFIX}:${userId}:${scope.branch_id}:${scope.year_id}:${scope.phase_id}`
}

function plainObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

function safeText(value) {
  return typeof value === 'string' ? value.slice(0, MAX_DRAFT) : ''
}

export function validatePracticeSnapshot(value) {
  if (!value || value.version !== VERSION) return null
  const scope = plainObject(value.scope)
  if (!['school_id', 'year_id', 'course_id', 'branch_id', 'phase_id'].every((key) => Number.isInteger(scope[key]) && scope[key] > 0)) return null
  if (!Array.isArray(value.questions) || !value.questions.length || value.questions.length > 5000) return null
  const refs = []
  for (const item of value.questions) {
    if (!item || !Number.isInteger(item.id) || typeof item.revision !== 'string' || !item.revision) return null
    refs.push({ id: item.id, revision: item.revision })
  }
  if (!Number.isInteger(value.index) || value.index < 0 || value.index >= refs.length) return null
  if (!Number.isFinite(value.elapsed) || value.elapsed < 0) return null
  const validIds = new Set(refs.map((item) => String(item.id)))
  const answers = {}
  for (const [id, ids] of Object.entries(plainObject(value.answers))) {
    if (validIds.has(id) && Array.isArray(ids)) answers[id] = ids.filter((item) => typeof item === 'string')
  }
  const drafts = {}
  for (const [id, text] of Object.entries(plainObject(value.drafts))) {
    if (validIds.has(id)) drafts[id] = safeText(text)
  }
  const results = {}
  for (const [id, item] of Object.entries(plainObject(value.results))) {
    if (!validIds.has(id) || !item || typeof item.correct !== 'boolean') continue
    results[id] = {
      correct: item.correct,
      selected: Array.isArray(item.selected) ? item.selected.filter((choice) => typeof choice === 'string') : [],
      ...(item.uncertain === true ? { uncertain: true } : {}),
    }
  }
  const pending = {}
  for (const [id, item] of Object.entries(plainObject(value.pending))) {
    if (!validIds.has(id) || !item || !Array.isArray(item.given)) continue
    pending[id] = {
      given: item.given.filter((choice) => typeof choice === 'string'),
      ...(typeof item.selfCorrect === 'boolean' ? { selfCorrect: item.selfCorrect } : {}),
    }
  }
  const shown = {}
  for (const [id, visible] of Object.entries(plainObject(value.shown))) {
    if (validIds.has(id) && visible === true) shown[id] = true
  }
  const types = Array.isArray(value.types) ? value.types.filter((item) => typeof item === 'string') : []
  const subtypes = Array.isArray(value.subtypes) ? value.subtypes.filter((item) => typeof item === 'string') : []
  return {
    version: VERSION,
    scope: Object.fromEntries(['school_id', 'year_id', 'course_id', 'branch_id', 'phase_id'].map((key) => [key, scope[key]])),
    mode: typeof value.mode === 'string' ? value.mode : 'random',
    count: Number.isInteger(value.count) && value.count >= 0 ? value.count : 20,
    types,
    subtypes,
    questions: refs,
    answers,
    drafts,
    results,
    pending,
    shown,
    index: value.index,
    elapsed: Math.floor(value.elapsed),
  }
}

export function buildPracticeSnapshot({ scope, mode, count, types, subtypes, questions, answers, drafts, results, pending, shown, index, elapsed }) {
  return validatePracticeSnapshot({
    version: VERSION, scope, mode, count, types, subtypes,
    questions: questions.map(({ id, revision }) => ({ id, revision })),
    answers, drafts, results, pending, shown, index, elapsed,
  })
}

export function readPracticeSnapshot(storage, userId, scope) {
  const key = practiceDraftKey(userId, scope)
  if (!key) return null
  try {
    const saved = validatePracticeSnapshot(JSON.parse(storage.getItem(key) || 'null'))
    if (!saved) return null
    return ['school_id', 'year_id', 'course_id', 'branch_id', 'phase_id'].every((field) => saved.scope[field] === scope[field]) ? saved : null
  } catch {
    return null
  }
}

export function savePracticeSnapshot(storage, userId, snapshot) {
  const key = practiceDraftKey(userId, snapshot?.scope)
  if (!key) return false
  try {
    storage.setItem(key, JSON.stringify(snapshot))
    return true
  } catch {
    return false
  }
}

export function clearPracticeSnapshot(storage, userId, scope) {
  const key = practiceDraftKey(userId, scope)
  if (!key) return
  try { storage.removeItem(key) } catch { /* Storage is optional. */ }
}

export function removeLegacyPracticeSnapshot(storage) {
  try {
    const existed = storage.getItem(LEGACY_PRACTICE_KEY) !== null
    storage.removeItem(LEGACY_PRACTICE_KEY)
    return existed
  } catch {
    return false
  }
}

/** 返回空串表示恢复的引用与当前题库完全一致；否则返回用户能看懂的原因。 */
export function practiceSnapshotMismatch(snapshot, items) {
  if (!snapshot || !Array.isArray(items)) return '无法读取上一轮题目'
  if (items.length !== snapshot.questions.length) return '部分题目已删除或不再属于当前范围'
  const current = new Map(items.map((item) => [item.id, item]))
  for (const ref of snapshot.questions) {
    const question = current.get(ref.id)
    if (!question) return '部分题目已删除或不再属于当前范围'
    if (question.revision !== ref.revision) return '部分题目的内容已经更新'
  }
  return ''
}
