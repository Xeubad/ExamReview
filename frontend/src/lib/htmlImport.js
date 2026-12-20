import { CHOICE_TYPES } from './quiz.js'

/** 把纯文本或网页里复制的题目解析成导入行，纯函数，node --test 可直接测试。 */

const ENTITIES = {
  '&nbsp;': ' ',
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&apos;': "'",
}

export function htmlToText(html) {
  return String(html || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|li|tr|h[1-6])>/gi, '\n')
    .replace(/<li[^>]*>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;|&amp;|&lt;|&gt;|&quot;|&#39;|&apos;/g, (m) => ENTITIES[m] || m)
    .replace(/&#(\d+);/g, (_, code) => String.fromCharCode(Number(code)))
    .replace(/\r\n?/g, '\n')
}

const QUESTION_LINE = /^(\d+)\s*[.、．)）]\s*(.*)$/
const OPTION_LINE = /^([A-Za-z])\s*[.、．)）]\s*(.+)$/
const ANSWER_LINE = /^(?:正确|参考)?答案\s*[:：]?\s*(.+)$/
const EXPLAIN_LINE = /^(解析|分析)\s*[:：]/
const MULTIPLE_MARK = /[【\[(（]\s*(多选|多选题|多项选择)\s*[】\])）]/
const JUDGMENT_MARK = /[【\[(（]\s*判断(题)?\s*[】\])）]/
const TYPE_MARK = /[【\[(（]\s*(单选|多选|多项选择|判断|问答|简答|填空|程序填空|编程|操作|程序改错|编程与操作)题?\s*[】\])）]/g
const FENCE_LINE = /^```/

/** 剥离整段包裹的 Markdown 代码围栏；AI 常把 JSON 放在 ```json 里。 */
export function stripCodeFence(input) {
  const text = String(input || '').trim()
  const match = text.match(/^```[^\r\n`]*\r?\n([\s\S]*?)\r?\n?```$/)
  return match ? match[1].trim() : text
}

/** 围栏外的 Markdown 行去掉引用、标题、列表和加粗标记。 */
function cleanMarkdownLine(line) {
  return line
    .replace(/^>\s?/, '')
    .replace(/^#{1,6}\s+/, '')
    .replace(/^[-*+]\s+/, '')
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/__(.+?)__/g, '$1')
    .trim()
}

function detectType(stem, options, answerIds) {
  if (/[【\[(（]\s*(程序)?填空题?\s*[】\])）]/.test(stem)) return 'fill'
  if (/[【\[(（]\s*(编程|操作|程序改错|编程与操作)题?\s*[】\])）]/.test(stem)) return 'code'
  const hasChoice = Boolean(options && options.length)
  if (JUDGMENT_MARK.test(stem)) return 'judgment'
  if (MULTIPLE_MARK.test(stem)) return 'multiple'
  if (hasChoice && answerIds && answerIds.length > 1) return 'multiple'
  if (hasChoice) return 'single'
  return 'qa'
}

function parseAnswerIds(raw, options) {
  const text = String(raw || '')
    .trim()
    .replace(/^(?:正确|参考)?答案\s*[:：]\s*/, '')
  if (!text) return []
  if (options.length) {
    const judgment = text.replace(/[。.]$/, '')
    if (judgment === '对' || judgment === '正确' || judgment === '√') return ['A']
    if (judgment === '错' || judgment === '错误' || judgment === '×') return ['B']
    // 只有整段都是选项字母时才按 id 解析，避免「TCP」被拆成 C
    const compact = text.replace(/[\s、,，;；/|]+/g, '')
    if (/^[A-Za-z]+$/.test(compact)) {
      const ids = [...new Set(compact.toUpperCase().split(''))]
      if (ids.every((id) => options.some((option) => option.id === id))) return ids
    }
    const prefix = text.match(/^([A-Za-z])\s*[.、．:：)）]\s*(.*)$/)
    if (prefix) {
      const id = prefix[1].toUpperCase()
      if (options.some((option) => option.id === id)) {
        const rest = prefix[2].trim()
        if (!rest) return [id]
        const byText = options.filter((option) => rest.includes(option.text)).map((option) => option.id)
        return byText.length ? byText : [id]
      }
    }
    const byText = options.filter((option) => text.includes(option.text)).map((option) => option.id)
    if (byText.length) return byText
  }
  return []
}

/**
 * 解析「编号题目 + A/B/C 选项 + 答案」的文本，兼容从网页复制的 HTML。
 * 解析不了的块会被跳过，并在 skipped 中计数。
 */
export function parseQuizText(input) {
  const source = stripCodeFence(input)
  const text = /<(?:p|div|br|li|ol|ul|table|section|html)\b/i.test(source) ? htmlToText(source) : source.replace(/\r\n?/g, '\n')
  const rows = []
  const skipped = []
  let current = null
  let inFence = false

  const finish = () => {
    if (!current) return
    const stem = current.stem
      .split('\n')
      .map((line) => line.replace(/[ \t\u3000]+/g, ' ').trim())
      .join('\n')
      .trim()
    if (!stem) {
      skipped.push(current)
      current = null
      return
    }
    const type = detectType(
      stem,
      current.options,
      parseAnswerIds(current.answerText, current.options),
    )
    const isChoice = CHOICE_TYPES.includes(type)
    const options = type === 'judgment' && !current.options.length
      ? [{ id: 'A', text: '对' }, { id: 'B', text: '错' }]
      : current.options
    const answerIds = isChoice ? parseAnswerIds(current.answerText, options) : []
    const row = { stem: stem.replace(TYPE_MARK, '').trim(), type }
    if (isChoice && options.length) {
      row.options = options
      row.answer_ids = answerIds
    }
    if (!isChoice) row.answer = (current.answerText || '').trim()
    if (current.explanation) row.explanation = current.explanation.trim()
    rows.push(row)
    current = null
  }

  for (const rawLine of text.split('\n')) {
    const trimmed = rawLine.trim()
    const isFence = FENCE_LINE.test(trimmed)
    if (isFence) inFence = !inFence
    const line = isFence || inFence ? trimmed : cleanMarkdownLine(trimmed)
    if (!line && !inFence) continue
    const question = !inFence && line.match(QUESTION_LINE)
    if (question) {
      finish()
      current = { stem: question[2] || '', options: [], answerText: '' }
      continue
    }
    if (!current) continue
    if (!inFence && EXPLAIN_LINE.test(line)) {
      current.explanation = line.replace(EXPLAIN_LINE, '').trim()
      continue
    }
    if (current.explanation !== undefined) {
      current.explanation += `\n${line}`
      continue
    }
    const answer = line.match(ANSWER_LINE)
    if (answer) {
      current.answerText = answer[1]
      continue
    }
    if (current.answerText) {
      current.answerText += `\n${line}`
      continue
    }
    const option = line.match(OPTION_LINE)
    if (option && !current.answerText) {
      current.options.push({ id: option[1].toUpperCase(), text: option[2].trim() })
      continue
    }
    if (current.options.length) {
      const last = current.options[current.options.length - 1]
      last.text = `${last.text}${inFence || isFence ? '\n' : ' '}${line}`.trim()
    } else {
      current.stem = `${current.stem}${inFence || isFence ? '\n' : ' '}${line}`.trim()
    }
  }
  finish()

  const valid = rows.filter((row) => {
    if (!CHOICE_TYPES.includes(row.type)) return Boolean(row.answer)
    return row.options.length >= 2 && row.answer_ids.length > 0
  })
  return { rows: valid, skipped: rows.length - valid.length + skipped.length }
}
