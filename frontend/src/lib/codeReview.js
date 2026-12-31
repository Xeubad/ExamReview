/** 代码题作答草稿只保存在当前浏览器，按页面、账号、题目与 revision 隔离，不保存参考答案。 */
import { canStaticPreview, isCodeReviewEligible } from './questionTypes.js'
import { MAX_WORKBENCH_TEXT_LENGTH, buildWorkbenchDraftKey, clearDraft, loadDraft } from './workbench.js'

const VERSION = 1
const PREFIX = 'examReview.codeReview.v1'
const MAX_DRAFT = 20000

export function codeReviewDraftKey(userId, questionId) {
  if (!userId || !Number.isInteger(questionId) || questionId <= 0) return null
  return `${PREFIX}:${userId}:${questionId}`
}

export function validateCodeReviewState(value) {
  if (!value || value.version !== VERSION) return null
  return {
    version: VERSION,
    draft: typeof value.draft === 'string' ? value.draft.slice(0, MAX_DRAFT) : '',
    revealed: value.revealed === true,
  }
}

export function readCodeReviewState(storage, userId, questionId) {
  const key = codeReviewDraftKey(userId, questionId)
  if (!key) return null
  try {
    return validateCodeReviewState(JSON.parse(storage.getItem(key) || 'null'))
  } catch {
    return null
  }
}

export function saveCodeReviewState(storage, userId, questionId, state) {
  const key = codeReviewDraftKey(userId, questionId)
  const checked = validateCodeReviewState({ ...state, version: VERSION })
  if (!key || !checked) return false
  try {
    storage.setItem(key, JSON.stringify(checked))
    return true
  } catch {
    return false
  }
}

/* ---------- v2：带 page / account / questionId / revision 隔离的代码对照草稿 ---------- */

export function codeReviewDraftScope(userId, questionId, revision) {
  return {
    page: 'code-review',
    account: userId ?? '',
    questionId: questionId ?? '',
    revision: revision ?? '',
  }
}

export function readCodeReviewDraft(storage, userId, questionId, revision) {
  const scope = codeReviewDraftScope(userId, questionId, revision)
  const res = loadDraft(storage, scope)
  if (!res.ok) return { ok: false, state: null, error: res.error }
  if (!res.value) return { ok: true, state: null, error: '' }
  try {
    const parsed = JSON.parse(res.value)
    const checked = validateCodeReviewState(parsed)
    return { ok: true, state: checked, error: '' }
  } catch {
    return { ok: true, state: null, error: '' }
  }
}

export function saveCodeReviewDraft(storage, userId, questionId, revision, state) {
  const scope = codeReviewDraftScope(userId, questionId, revision)
  const key = buildWorkbenchDraftKey(scope)
  if (!key) return { ok: false, key: null, error: '草稿作用域信息不完整' }
  if (!storage || typeof storage.setItem !== 'function') {
    return { ok: false, key, error: '本地存储不可用' }
  }
  const draft = typeof state?.draft === 'string' ? state.draft : ''
  if (draft.length > MAX_WORKBENCH_TEXT_LENGTH) {
    return {
      ok: false,
      key,
      error: `草稿长度 ${draft.length} 超出上限 ${MAX_WORKBENCH_TEXT_LENGTH} 字符`,
    }
  }
  const revealed = state?.revealed === true
  const payload = JSON.stringify({ version: VERSION, draft, revealed })
  try {
    storage.setItem(key, payload)
    return { ok: true, key, error: '' }
  } catch (err) {
    const isQuota = err?.name === 'QuotaExceededError'
    return {
      ok: false,
      key,
      error: isQuota ? '浏览器本地存储空间已满，草稿未保存' : err?.message || '保存本地草稿失败',
    }
  }
}

export function clearCodeReviewDraft(storage, userId, questionId, revision) {
  return clearDraft(storage, codeReviewDraftScope(userId, questionId, revision))
}

export function filterCodeReviewQuestions(items) {
  if (!Array.isArray(items)) return []
  return items.filter(isCodeReviewEligible)
}

export function canPreviewCodeAnswer(question, revealed) {
  return canStaticPreview(question, revealed)
}
