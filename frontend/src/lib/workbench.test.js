import assert from 'node:assert/strict'
import test from 'node:test'

import {
  MAX_WORKBENCH_TEXT_LENGTH,
  buildWorkbenchDraftKey,
  clearDraft,
  createWorkbenchDraftStore,
  extractStemCodeBlocks,
  formatWorkbenchAnswerForDisplay,
  getStemAttachmentRefs,
  isMultiColumnSubtype,
  isWorkbenchAnswerEmpty,
  loadDraft,
  parseWorkbenchAnswer,
  renderSafeFormula,
  saveDraft,
  serializeWorkbenchAnswer,
} from './workbench.js'

function createMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial))
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null
    },
    setItem(key, value) {
      map.set(key, String(value))
    },
    removeItem(key) {
      map.delete(key)
    },
    _map: map,
  }
}

test('classifies single-column and multi-column subtypes', () => {
  for (const s of ['program_reading', 'sql_query', 'calculation', 'application']) {
    assert.equal(isMultiColumnSubtype(s), true)
  }
  for (const s of ['programming', 'code_general', 'short_answer', 'general', 'fill']) {
    assert.equal(isMultiColumnSubtype(s), false)
  }
})

test('round-trips every multi-column subtype as versioned JSON', () => {
  const cases = [
    {
      subtype: 'program_reading',
      data: { output: '42', analysis: '指针递增后取值' },
    },
    {
      subtype: 'sql_query',
      data: { sql: 'SELECT id FROM users;', analysis: '按主键过滤' },
    },
    {
      subtype: 'calculation',
      data: { formula: '\\frac{a+b}{2}', steps: ['代入 a=2, b=4', '得 6/2'], result: '3' },
    },
    {
      subtype: 'application',
      data: { given: '带宽 100Mbps', analysis: '先换算字节', solution: '12.5 MB/s [附件: 图1]' },
    },
  ]

  for (const { subtype, data } of cases) {
    const serialized = serializeWorkbenchAnswer(subtype, data)
    assert.equal(serialized.ok, true)
    assert.equal(serialized.empty, false)
    assert.equal(serialized.exceedsLimit, false)
    const parsedJson = JSON.parse(serialized.value)
    assert.equal(parsedJson.v, 1)
    assert.equal(parsedJson.subtype, subtype)

    const parsed = parseWorkbenchAnswer(subtype, serialized.value)
    assert.equal(parsed.mode, 'structured')
    assert.equal(parsed.fallback, false)
    assert.deepEqual(parsed.data, data)
  }
})

test('single-column subtypes serialize as plain text', () => {
  const res = serializeWorkbenchAnswer('programming', 'int main() {\n  return 0;\n}')
  assert.equal(res.ok, true)
  assert.equal(res.value, 'int main() {\n  return 0;\n}')
  const parsed = parseWorkbenchAnswer('programming', res.value)
  assert.equal(parsed.mode, 'single')
  assert.equal(parsed.data, res.value)
})

test('treats all-empty answers as empty and emits empty string', () => {
  assert.equal(isWorkbenchAnswerEmpty('program_reading', { output: '   ', analysis: '\n\t' }), true)
  assert.equal(isWorkbenchAnswerEmpty('sql_query', { sql: '', analysis: '  ' }), true)
  assert.equal(isWorkbenchAnswerEmpty('calculation', { formula: '', steps: ['', '   '], result: '' }), true)
  assert.equal(isWorkbenchAnswerEmpty('application', { given: ' ', analysis: '', solution: '\n' }), true)
  assert.equal(isWorkbenchAnswerEmpty('short_answer', '   \n  '), true)

  const res = serializeWorkbenchAnswer('calculation', { formula: ' ', steps: ['  ', ''], result: '' })
  assert.equal(res.ok, true)
  assert.equal(res.empty, true)
  assert.equal(res.value, '')
})

test('rejects over-limit answers without truncating JSON', () => {
  assert.equal(MAX_WORKBENCH_TEXT_LENGTH, 20000)
  const huge = 'x'.repeat(MAX_WORKBENCH_TEXT_LENGTH + 5)
  const res = serializeWorkbenchAnswer('application', { given: huge, analysis: '', solution: '' })
  assert.equal(res.ok, false)
  assert.equal(res.exceedsLimit, true)
  assert.ok(res.serializedLength > MAX_WORKBENCH_TEXT_LENGTH)
  assert.equal(res.maxLength, MAX_WORKBENCH_TEXT_LENGTH)
  assert.ok(res.error)
  // Full serialized string is preserved intact (not truncated).
  const check = JSON.parse(res.value)
  assert.equal(check.data.given.length, huge.length)
})

test('falls back safely for corrupted JSON, legacy plain text, and subtype mismatch', () => {
  const broken = '{"v":1,"subtype":"sql_query","data":'
  const parsedBroken = parseWorkbenchAnswer('sql_query', broken)
  assert.equal(parsedBroken.mode, 'plain-fallback')
  assert.equal(parsedBroken.fallback, true)
  assert.equal(parsedBroken.raw, broken)

  const legacy = 'SELECT * FROM student;'
  const parsedLegacy = parseWorkbenchAnswer('sql_query', legacy)
  assert.equal(parsedLegacy.mode, 'plain-fallback')
  assert.equal(parsedLegacy.fallback, true)
  assert.equal(parsedLegacy.raw, legacy)

  const mismatched = JSON.stringify({
    v: 1,
    subtype: 'program_reading',
    data: { output: '1', analysis: 'old' },
  })
  const parsedMismatch = parseWorkbenchAnswer('sql_query', mismatched)
  assert.equal(parsedMismatch.mode, 'plain-fallback')
  assert.equal(parsedMismatch.fallback, true)
  assert.equal(parsedMismatch.fallbackReason, 'subtype_mismatch')
  assert.equal(parsedMismatch.raw, mismatched)
})

test('formats structured answers and fallback text for display', () => {
  const serialized = serializeWorkbenchAnswer('calculation', {
    formula: 'P = W / t',
    steps: ['W = 100J', 't = 5s'],
    result: '20W',
  })
  const formatted = formatWorkbenchAnswerForDisplay('calculation', serialized.value)
  assert.match(formatted, /P = W \/ t/)
  assert.match(formatted, /W = 100J/)
  assert.match(formatted, /20W/)
  assert.equal(formatWorkbenchAnswerForDisplay('sql_query', 'legacy text'), 'legacy text')
  assert.equal(formatWorkbenchAnswerForDisplay('sql_query', ''), '')
})

test('renders safe local math formulas and escapes malicious HTML', () => {
  const ok = renderSafeFormula('\\frac{a + b}{2} \\times \\sqrt{x^2 + y_1} \\le \\alpha')
  assert.equal(ok.ok, true)
  assert.match(ok.html, /wb-frac/)
  assert.match(ok.html, /wb-sqrt/)
  assert.match(ok.html, /<sup>2<\/sup>/)
  assert.match(ok.html, /<sub>1<\/sub>/)
  assert.match(ok.html, /×/)
  assert.match(ok.html, /≤/)
  assert.match(ok.html, /α/)

  const xss = renderSafeFormula('<script>alert(1)</script> \\frac{<img onerror=alert(1)>}{2}')
  assert.doesNotMatch(xss.html, /<script/i)
  assert.doesNotMatch(xss.html, /<img/i)
  assert.match(xss.html, /&lt;script&gt;/)

  const bad = renderSafeFormula('\\frac{a+b}{2')
  assert.equal(bad.ok, false)
  assert.equal(bad.fallbackText, '\\frac{a+b}{2')
  assert.equal(bad.html, '\\frac{a+b}{2')

  const deep = '{'.repeat(40) + 'x' + '}'.repeat(40)
  const deepRes = renderSafeFormula(deep)
  assert.equal(deepRes.ok, false)
  assert.equal(deepRes.fallbackText, deep)
  assert.equal(deepRes.html, deep)
})

test('isolates drafts by page, account, questionId, and revision', () => {
  const storage = createMemoryStorage()
  const store = createWorkbenchDraftStore(storage)
  const base = { page: 'review', account: 'u1', questionId: 101, revision: 'r1' }
  const k1 = buildWorkbenchDraftKey(base)
  const k2 = buildWorkbenchDraftKey({ ...base, page: 'code-review' })
  const k3 = buildWorkbenchDraftKey({ ...base, account: 'u2' })
  const k4 = buildWorkbenchDraftKey({ ...base, questionId: 102 })
  const k5 = buildWorkbenchDraftKey({ ...base, revision: 'r2' })
  assert.equal(new Set([k1, k2, k3, k4, k5]).size, 5)

  assert.equal(store.saveDraft(base, 'draft-u1-r1').ok, true)
  assert.equal(store.loadDraft(base).value, 'draft-u1-r1')
  assert.equal(store.loadDraft({ ...base, account: 'u2' }).value, null)
  assert.equal(store.loadDraft({ ...base, revision: 'r2' }).value, null)
  assert.equal(store.loadDraft({ ...base, page: 'quiz' }).value, null)

  assert.equal(clearDraft(storage, base).ok, true)
  assert.equal(loadDraft(storage, base).value, null)
})

test('handles unavailable localStorage or QuotaExceededError gracefully', () => {
  const brokenStorage = {
    getItem() {
      throw new Error('SecurityError')
    },
    setItem() {
      const err = new Error('QuotaExceededError')
      err.name = 'QuotaExceededError'
      throw err
    },
    removeItem() {
      throw new Error('SecurityError')
    },
  }
  const scope = { page: 'review', account: 'u1', questionId: 1, revision: 'r1' }
  const loaded = loadDraft(brokenStorage, scope)
  assert.equal(loaded.ok, false)
  assert.equal(loaded.value, null)
  assert.ok(loaded.error)

  const saved = saveDraft(brokenStorage, scope, 'hello')
  assert.equal(saved.ok, false)
  assert.ok(saved.error)
})

test('extracts stem code blocks as plain text and lists stem attachment refs', () => {
  const stem = '阅读下面程序：\n```c\nint main() { return 0; }\n```\n输出结果是什么？'
  const blocks = extractStemCodeBlocks(stem)
  assert.deepEqual(blocks, [{ language: 'c', code: 'int main() { return 0; }' }])

  const refs = getStemAttachmentRefs({
    images: [
      { id: 'img-1', placement: 'stem', alt: '电路图' },
      { id: 'img-no-placement', alt: '缺少位置不应出现' },
      { id: 'img-2', placement: 'answer', alt: '答案图不应出现' },
    ],
    tables: [
      { markdown: '| a | b |\n|---|---|\n| 1 | 2 |', placement: 'stem' },
      { markdown: '| m | n |\n|---|---|\n| 5 | 6 |' },
      { markdown: '| x | y |\n|---|---|\n| 3 | 4 |', placement: 'answer' },
    ],
  })
  assert.equal(refs.length, 2)
  assert.match(refs[0].token, /\[附件:/)
  assert.ok(!refs.some((r) => r.label.includes('答案图')))
  assert.ok(!refs.some((r) => r.label.includes('缺少位置')))
})
