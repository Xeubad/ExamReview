/** 判分与展示用的纯函数，便于 node --test 直接测试。 */

export const TYPE_LABELS = {
  qa: '问答',
  single: '单选',
  multiple: '多选',
  judgment: '判断',
  fill: '填空',
  code: '编程与操作',
}

export const CHOICE_TYPES = ['single', 'multiple', 'judgment']

export const hasOptions = (question) =>
  Boolean(question && Array.isArray(question.options) && question.options.length)

/** 比较两组选项 id，顺序无关。 */
export function sameIds(a = [], b = []) {
  const left = [...new Set(a)].sort()
  const right = [...new Set(b)].sort()
  return left.length === right.length && left.every((id, i) => id === right[i])
}

/**
 * 前端即时反馈用判分；服务端仍以库内答案为最终依据。
 * 单选题的答案集合必须完全一致，问答题返回 null（需要自评）。
 */
export function gradeAnswer(question, selected = []) {
  if (!question) return null
  if (question.type === 'qa' || !hasOptions(question)) return null
  return sameIds(question.answer_ids || [], selected)
}

export function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

export function accuracy(correct, total) {
  if (!total) return 0
  return Math.round((correct / total) * 1000) / 10
}

export function shuffle(list) {
  const items = [...list]
  for (let i = items.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[items[i], items[j]] = [items[j], items[i]]
  }
  return items
}

/** 把题干截断成列表标题，保留完整文本给题卡。 */
export function shorten(text, max = 42) {
  const plain = String(text || '').replace(/\s+/g, ' ').trim()
  return plain.length > max ? `${plain.slice(0, max)}…` : plain
}

export function answerText(question) {
  if (!question) return ''
  if (question.type === 'qa' || !hasOptions(question)) return question.answer || ''
  const ids = question.answer_ids || []
  return question.options
    .filter((option) => ids.includes(option.id))
    .map((option) => `${option.id}. ${option.text}`)
    .join('；')
}

/** 只看作答记录的状态标签：错过的题标错次，掌握后标已掌握。 */
export function stateBadges(state) {
  if (!state?.wrong) return []
  return [
    state.mastered
      ? { key: 'mastered', label: '已掌握' }
      : { key: 'wrong', label: `错 ${state.wrong} 次` },
  ]
}
