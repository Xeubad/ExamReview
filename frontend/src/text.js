// Return text fragments, never HTML. Vue escapes every fragment when rendering.
export function highlightText(text, query = '') {
  const words = [...new Set(query.trim().split(/\s+/).filter(Boolean))]
    .sort((a, b) => b.length - a.length)
  if (!words.length) return [{ text, match: false }]

  const escaped = words.map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  const pattern = new RegExp(escaped.join('|'), 'gi')
  const parts = []
  let cursor = 0
  for (const match of text.matchAll(pattern)) {
    if (match.index > cursor) parts.push({ text: text.slice(cursor, match.index), match: false })
    parts.push({ text: match[0], match: true })
    cursor = match.index + match[0].length
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), match: false })
  return parts
}

export function parseText(text) {
  const pattern = /```[^\r\n`]*\r?\n([\s\S]*?)```|`([^`\r\n]+)`/g
  const blocks = []
  let cursor = 0
  for (const match of text.matchAll(pattern)) {
    if (match.index > cursor) blocks.push({ type: 'text', text: text.slice(cursor, match.index) })
    blocks.push({ type: match[1] !== undefined ? 'code' : 'inline', text: match[1] ?? match[2] })
    cursor = match.index + match[0].length
  }
  if (cursor < text.length) blocks.push({ type: 'text', text: text.slice(cursor) })
  return blocks
}
