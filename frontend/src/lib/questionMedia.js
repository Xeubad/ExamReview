// 题目图片与表格按位置挂载到安全文本组件；只读取服务端校验过的元数据。
export function imagesAt(images, placement, optionId = undefined) {
  if (!Array.isArray(images)) return []
  return images.filter((image) => {
    if (!image || typeof image !== 'object' || image.placement !== placement) return false
    if (placement === 'option') return image.option_id === optionId
    return true
  })
}

export function tablesAt(tables, placement) {
  if (!Array.isArray(tables)) return []
  return tables
    .map((table) => {
      if (typeof table === 'string') return { markdown: table, placement: 'stem' }
      if (!table || typeof table !== 'object' || typeof table.markdown !== 'string') return null
      return { markdown: table.markdown, placement: table.placement || 'stem' }
    })
    .filter((table) => table && table.placement === placement && table.markdown.trim())
}

export function hasAnswerContent(question) {
  if (!question || typeof question !== 'object') return false
  if (String(question.answer || '').trim()) return true
  return (
    imagesAt(question.images, 'answer').length > 0 ||
    imagesAt(question.images, 'explanation').length > 0 ||
    tablesAt(question.tables, 'answer').length > 0 ||
    tablesAt(question.tables, 'explanation').length > 0
  )
}

function splitRow(line) {
  let text = line.trim()
  if (text.startsWith('|')) text = text.slice(1)
  if (text.endsWith('|') && !text.endsWith('\\|')) text = text.slice(0, -1)
  const cells = []
  let current = ''
  let escaped = false
  for (const char of text) {
    if (escaped) {
      current += char === '|' ? '|' : `\\${char}`
      escaped = false
    } else if (char === '\\') {
      escaped = true
    } else if (char === '|') {
      cells.push(current.trim())
      current = ''
    } else {
      current += char
    }
  }
  if (escaped) current += '\\'
  cells.push(current.trim())
  return cells
}

const DIVIDER = /^:?-{3,}:?$/

export function parseTableMarkdown(raw) {
  const fallback = typeof raw === 'string' ? raw.trim() : ''
  const lines = fallback ? fallback.split(/\r?\n/).filter((line) => line.trim()) : []
  if (lines.length < 2) return { isTable: false, headers: [], rows: [], fallback }
  const headers = splitRow(lines[0])
  const divider = splitRow(lines[1])
  if (!headers.length || divider.length !== headers.length || !divider.every((cell) => DIVIDER.test(cell.replace(/\s+/g, '')))) {
    return { isTable: false, headers: [], rows: [], fallback }
  }
  const rows = lines.slice(2).map(splitRow).map((row) => headers.map((_, index) => row[index] ?? ''))
  return { isTable: true, headers, rows, fallback: '' }
}
