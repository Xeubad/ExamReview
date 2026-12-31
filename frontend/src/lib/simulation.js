/** 考试草稿固定范围和时间，不受全局筛选和页面刷新影响。 */
import { normalizeLanguage, normalizeSubtype } from './questionTypes.js'
import { MAX_WORKBENCH_TEXT_LENGTH } from './workbench.js'

export const SIMULATION_TYPES = ['single', 'multiple', 'judgment', 'fill', 'qa', 'code']
export const MAX_TEXT_ANSWER = MAX_WORKBENCH_TEXT_LENGTH

const EXAM_IMAGE_PLACEMENTS = new Set(['stem', 'option'])
const EXAM_TABLE_PLACEMENTS = new Set(['stem'])

function sanitizeExamImages(images, options) {
  if (!Array.isArray(images)) return []
  const optionIds = new Set(options.map((option) => option.id))
  return images
    .filter((image) => image && typeof image === 'object'
      && typeof image.id === 'string'
      && EXAM_IMAGE_PLACEMENTS.has(image.placement)
      && (image.placement !== 'option' || optionIds.has(image.option_id)))
    .map((image) => image.placement === 'option'
      ? { id: image.id, placement: 'option', option_id: image.option_id, ...(image.alt ? { alt: String(image.alt) } : {}) }
      : { id: image.id, placement: 'stem', ...(image.alt ? { alt: String(image.alt) } : {}) })
}

function sanitizeExamTables(tables) {
  if (!Array.isArray(tables)) return []
  return tables
    .filter((table) => table && typeof table === 'object'
      && typeof table.markdown === 'string'
      && EXAM_TABLE_PLACEMENTS.has(table.placement))
    .map((table) => ({ markdown: table.markdown, placement: 'stem' }))
}

// 模拟考试草稿只保留题干/选项及其附件和题型元数据；答案、解析和答案图片不进入浏览器存储。
export function sanitizeExamQuestion(question) {
  const options = Array.isArray(question?.options)
    ? question.options
      .filter((option) => option && typeof option === 'object' && typeof option.id === 'string' && typeof option.text === 'string')
      .map((option) => ({ id: option.id, text: option.text }))
    : []
  const type = typeof question?.type === 'string' ? question.type : ''
  const subtype = normalizeSubtype(type, question?.subtype)
  const language = normalizeLanguage(question?.language, subtype)
  return {
    id: question.id,
    revision: question.revision,
    type,
    subtype,
    language,
    stem: typeof question.stem === 'string' ? question.stem : '',
    options,
    images: sanitizeExamImages(question.images, options),
    tables: sanitizeExamTables(question.tables),
  }
}

function submissionId() {
  // getRandomValues 同样可在局域网 HTTP 中使用，randomUUID 仅限安全上下文。
  const bytes = new Uint8Array(16)
  globalThis.crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

export function createDraft(scope, questions, minutes, now = Date.now(), id = submissionId()) {
  const safeQuestions = questions.map(sanitizeExamQuestion)
  return {
    scope: { ...scope }, questions: safeQuestions, minutes, startedAt: now,
    deadline: now + minutes * 60000, submissionId: id,
    answers: Object.fromEntries(safeQuestions.map((q) => [q.id, []])), index: 0,
    textAnswers: Object.fromEntries(safeQuestions.map((q) => [q.id, ''])),
  }
}

export function restoreDraft(raw) {
  try {
    const draft = JSON.parse(raw)
    if (!draft || !Array.isArray(draft.questions) || !draft.questions.length || draft.questions.length > 200) return null
    if (!draft.scope || !['branch_id', 'year_id', 'phase_id'].every((key) => Number.isInteger(draft.scope[key]) && draft.scope[key] > 0)) return null
    if (!Number.isFinite(draft.startedAt) || !Number.isFinite(draft.deadline) || draft.deadline <= draft.startedAt) return null
    if (!Number.isFinite(draft.minutes) || draft.minutes < 1 || draft.minutes > 180 || typeof draft.submissionId !== 'string') return null
    if (draft.questions.some((q) => !q || !Number.isInteger(q.id) || !SIMULATION_TYPES.includes(q.type) || !Array.isArray(q.options) || typeof q.revision !== 'string' || !q.revision)) return null
    draft.questions = draft.questions.map(sanitizeExamQuestion)
    draft.answers = Object.fromEntries(draft.questions.map((q) => [q.id, Array.isArray(draft.answers?.[q.id]) ? draft.answers[q.id].filter((id) => q.options.some((o) => o.id === id)) : []]))
    draft.textAnswers = Object.fromEntries(draft.questions.map((q) => {
      const text = draft.textAnswers?.[q.id]
      return [q.id, typeof text === 'string' ? text : '']
    }))
    if (!Number.isInteger(draft.index) || draft.index < 0 || draft.index >= draft.questions.length) draft.index = 0
    return draft
  } catch { return null }
}

export function findOverLimitTextAnswer(draft, maxLength = MAX_TEXT_ANSWER) {
  if (!draft || !Array.isArray(draft.questions)) return null
  for (const q of draft.questions) {
    const text = draft.textAnswers?.[q.id]
    if (typeof text === 'string' && text.length > maxLength) {
      return { questionId: q.id, length: text.length, maxLength }
    }
  }
  return null
}

export function submissionPayload(draft, now = Date.now()) {
  const textAnswers = Object.fromEntries(Object.entries(draft.textAnswers || {})
    .filter(([id, text]) => typeof text === 'string' && text.trim() && draft.questions.some((q) => String(q.id) === id))
    .map(([id, text]) => [id, text]))
  return {
    ...draft.scope, question_ids: draft.questions.map((q) => q.id), answers: draft.answers,
    text_answers: textAnswers,
    duration_seconds: Math.max(0, Math.min(Math.round((Math.min(now, draft.deadline) - draft.startedAt) / 1000), 86400)),
    submission_id: draft.submissionId,
    question_versions: Object.fromEntries(draft.questions.map((q) => [q.id, q.revision])),
  }
}

export const LEGACY_SIMULATION_KEY = 'exam-simulation-draft'
const SIMULATION_PREFIX = 'examReview.simulationDraft.v2'

export function simulationDraftKey(userId, scope) {
  if (!userId || !scope) return null
  if (![scope.branch_id, scope.year_id, scope.phase_id].every((id) => Number.isInteger(id) && id > 0)) return null
  return `${SIMULATION_PREFIX}:${userId}:${scope.branch_id}:${scope.year_id}:${scope.phase_id}`
}

export function saveSimulationDraft(storage, userId, draft) {
  const key = simulationDraftKey(userId, draft?.scope)
  if (!key) return false
  try {
    storage.setItem(key, JSON.stringify(draft))
    return true
  } catch {
    return false
  }
}

export function readSimulationDraft(storage, userId, scope) {
  const key = simulationDraftKey(userId, scope)
  if (!key) return null
  try {
    const restored = restoreDraft(storage.getItem(key) || '')
    if (!restored) return null
    return ['branch_id', 'year_id', 'phase_id'].every((field) => restored.scope[field] === scope[field]) ? restored : null
  } catch {
    return null
  }
}

export function clearSimulationDraft(storage, userId, scope) {
  const key = simulationDraftKey(userId, scope)
  if (!key) return
  try { storage.removeItem(key) } catch { /* Local cleanup must not replace a confirmed result. */ }
}

export function removeLegacySimulationDraft(storage) {
  try {
    const existed = storage.getItem(LEGACY_SIMULATION_KEY) !== null
    storage.removeItem(LEGACY_SIMULATION_KEY)
    return existed
  } catch {
    return false
  }
}
