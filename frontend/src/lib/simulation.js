/** 考试草稿固定范围和时间，不受全局筛选和页面刷新影响。 */
export const SIMULATION_TYPES = ['single', 'multiple', 'judgment', 'fill', 'qa']
export const MAX_TEXT_ANSWER = 2000

function submissionId() {
  // getRandomValues 同样可在局域网 HTTP 中使用，randomUUID 仅限安全上下文。
  const bytes = new Uint8Array(16)
  globalThis.crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

export function createDraft(scope, questions, minutes, now = Date.now(), id = submissionId()) {
  return {
    scope: { ...scope }, questions, minutes, startedAt: now,
    deadline: now + minutes * 60000, submissionId: id,
    answers: Object.fromEntries(questions.map((q) => [q.id, []])), index: 0,
    textAnswers: Object.fromEntries(questions.map((q) => [q.id, ''])),
  }
}

export function restoreDraft(raw) {
  try {
    const draft = JSON.parse(raw)
    if (!draft || !Array.isArray(draft.questions) || !draft.questions.length || draft.questions.length > 200) return null
    if (!draft.scope || !['subject_id', 'term_id', 'phase_id'].every((key) => Number.isInteger(draft.scope[key]) && draft.scope[key] > 0)) return null
    if (!Number.isFinite(draft.startedAt) || !Number.isFinite(draft.deadline) || draft.deadline <= draft.startedAt) return null
    if (!Number.isFinite(draft.minutes) || draft.minutes < 1 || draft.minutes > 180 || typeof draft.submissionId !== 'string') return null
    if (draft.questions.some((q) => !q || !Number.isInteger(q.id) || !SIMULATION_TYPES.includes(q.type) || !Array.isArray(q.options) || typeof q.revision !== 'string' || !q.revision)) return null
    draft.answers = Object.fromEntries(draft.questions.map((q) => [q.id, Array.isArray(draft.answers?.[q.id]) ? draft.answers[q.id].filter((id) => q.options.some((o) => o.id === id)) : []]))
    draft.textAnswers = Object.fromEntries(draft.questions.map((q) => {
      const text = draft.textAnswers?.[q.id]
      return [q.id, typeof text === 'string' ? text.slice(0, MAX_TEXT_ANSWER) : '']
    }))
    if (!Number.isInteger(draft.index) || draft.index < 0 || draft.index >= draft.questions.length) draft.index = 0
    return draft
  } catch { return null }
}

export function submissionPayload(draft, now = Date.now()) {
  const textAnswers = Object.fromEntries(Object.entries(draft.textAnswers || {})
    .filter(([id, text]) => typeof text === 'string' && text.trim() && draft.questions.some((q) => String(q.id) === id))
    .map(([id, text]) => [id, text.slice(0, MAX_TEXT_ANSWER)]))
  return {
    ...draft.scope, question_ids: draft.questions.map((q) => q.id), answers: draft.answers,
    text_answers: textAnswers,
    duration_seconds: Math.max(0, Math.min(Math.round((Math.min(now, draft.deadline) - draft.startedAt) / 1000), 86400)),
    submission_id: draft.submissionId,
    question_versions: Object.fromEntries(draft.questions.map((q) => [q.id, q.revision])),
  }
}
