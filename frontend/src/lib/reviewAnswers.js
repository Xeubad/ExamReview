import { hasOptions } from './quiz.js'

const AI_SOURCES = new Set([
  '原文档未提供该题答案，此答案为 AI 推导，需核对；请以教材和老师要求为准。',
  '原卷答案由 AI 推导。',
])
const KNOWLEDGE_SOURCE = '原文档「重点知识点」条目，原文未附参考答案，未自行编造。'
const EXERCISE_SOURCE = '原文档「综合题」条目，原文未附参考答案，未自行编造。'
const KNOWLEDGE_PLACEHOLDER = '原文档仅列出此条重点知识点，未提供问答题目与参考答案；请按题干原文记忆。'
const EXERCISE_PLACEHOLDER = '原文档未提供参考答案，请对照教材对应页码/题号完成。'

function splitExplanation(text) {
  let inCodeBlock = false
  const sources = new Set()
  const lines = text.split(/\r?\n/).filter((line) => {
    const value = line.trim()
    if (!inCodeBlock && /^```[^`]*$/.test(value)) inCodeBlock = true
    else if (inCodeBlock && value === '```') inCodeBlock = false
    else if (!inCodeBlock && AI_SOURCES.has(value)) {
      sources.add(value)
      return false
    }
    return true
  })
  return { sourceNote: [...sources].join(' '), explanation: sources.size ? lines.join('\n').trim() : text }
}

export function reviewPresentation(question) {
  const answer = question?.answer?.trim() || ''
  const { sourceNote, explanation } = splitExplanation(question?.explanation?.trim() || '')

  let kind = 'open'
  if (hasOptions(question)) kind = 'choice'
  // The marker and placeholder must agree; an updated reference stays answerable.
  else if (explanation === KNOWLEDGE_SOURCE && (answer === KNOWLEDGE_PLACEHOLDER || (
    answer.startsWith(`${KNOWLEDGE_PLACEHOLDER}出处：`) && !/[\r\n]/.test(answer)
  ))) kind = 'note'
  else if (explanation === EXERCISE_SOURCE && answer === EXERCISE_PLACEHOLDER) kind = 'exercise'
  else if (question?.type === 'fill' && !/[\r\n]/.test(answer)) kind = 'fill'

  return { kind, sourceNote, explanation }
}

function normalizeFillAnswer(text) {
  // Avoid NFKC: compatibility characters like ① can carry meaning.
  return (text ?? '')
    .replace(/[！-～]/g, (char) => String.fromCharCode(char.charCodeAt(0) - 0xfee0))
    .replace(/　/g, ' ')
    .trim()
}

export function matchesFillAnswer(input, reference) {
  const expected = normalizeFillAnswer(reference)
  return expected !== '' && normalizeFillAnswer(input) === expected
}
