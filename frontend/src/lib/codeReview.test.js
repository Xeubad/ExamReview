import test from 'node:test'
import assert from 'node:assert/strict'
import {
  canPreviewCodeAnswer,
  clearCodeReviewDraft,
  codeReviewDraftKey,
  codeReviewDraftScope,
  filterCodeReviewQuestions,
  readCodeReviewDraft,
  readCodeReviewState,
  saveCodeReviewDraft,
  saveCodeReviewState,
  validateCodeReviewState,
} from './codeReview.js'

function adapter() {
  const map = new Map()
  return { getItem: (key) => map.get(key) ?? null, setItem: (key, value) => map.set(key, value), removeItem: (key) => map.delete(key) }
}

test('代码题草稿按账号和题目隔离，只保存草稿与揭晓状态', () => {
  assert.notEqual(codeReviewDraftKey(1, 10), codeReviewDraftKey(2, 10))
  assert.notEqual(codeReviewDraftKey(1, 10), codeReviewDraftKey(1, 11))
  assert.equal(codeReviewDraftKey(null, 10), null)
  const storage = adapter()
  assert.equal(saveCodeReviewState(storage, 1, 10, { draft: '我的写法', revealed: false }), true)
  assert.deepEqual(readCodeReviewState(storage, 1, 10), { version: 1, draft: '我的写法', revealed: false })
  assert.equal(readCodeReviewState(storage, 2, 10), null)
  assert.equal(readCodeReviewState(storage, 1, 11), null)
  const raw = storage.getItem(codeReviewDraftKey(1, 10))
  assert.equal(raw.includes('我的写法'), true)
  assert.equal(raw.includes('答案'), false)
})

test('代码题损坏或旧版本草稿被忽略，揭晓状态只接受布尔真值', () => {
  const storage = adapter()
  storage.setItem(codeReviewDraftKey(1, 10), '{bad')
  assert.equal(readCodeReviewState(storage, 1, 10), null)
  assert.equal(validateCodeReviewState({ version: 2, draft: 'x', revealed: true }), null)
  assert.equal(validateCodeReviewState({ version: 1, draft: 7, revealed: 'yes' }).revealed, false)
  assert.equal(validateCodeReviewState({ version: 1, draft: 'x', revealed: true }).revealed, true)
})

test('v2 代码对照草稿按 page/account/questionId/revision 隔离且不存参考答案', () => {
  const storage = adapter()
  assert.deepEqual(codeReviewDraftScope(1, 10, 'rev-1'), {
    page: 'code-review',
    account: 1,
    questionId: 10,
    revision: 'rev-1',
  })
  assert.equal(
    saveCodeReviewDraft(storage, 1, 10, 'rev-1', { draft: 'SELECT 1;', revealed: true, answer: 'should-drop' }).ok,
    true,
  )
  assert.deepEqual(readCodeReviewDraft(storage, 1, 10, 'rev-1'), {
    ok: true,
    state: { version: 1, draft: 'SELECT 1;', revealed: true },
    error: '',
  })
  assert.equal(readCodeReviewDraft(storage, 1, 10, 'rev-2').state, null)
  assert.equal(readCodeReviewDraft(storage, 2, 10, 'rev-1').state, null)
  assert.equal(readCodeReviewDraft(storage, 1, 11, 'rev-1').state, null)
  assert.equal(clearCodeReviewDraft(storage, 1, 10, 'rev-1').ok, true)
  assert.equal(readCodeReviewDraft(storage, 1, 10, 'rev-1').state, null)
})

test('v2 存储不可用时返回非阻塞错误', () => {
  const broken = {
    getItem() { throw new Error('blocked') },
    setItem() { throw new Error('QuotaExceededError') },
    removeItem() { throw new Error('blocked') },
  }
  const readRes = readCodeReviewDraft(broken, 1, 10, 'r1')
  assert.equal(readRes.ok, false)
  assert.ok(readRes.error)
  const saveRes = saveCodeReviewDraft(broken, 1, 10, 'r1', { draft: 'abc', revealed: false })
  assert.equal(saveRes.ok, false)
  assert.ok(saveRes.error)
})

test('v2 代码对照草稿支持正好 20000 字符的草稿且拒绝超出 20000 字符的草稿', () => {
  const storage = adapter()
  const maxDraft = 'x'.repeat(20000)
  assert.equal(saveCodeReviewDraft(storage, 1, 10, 'r1', { draft: maxDraft, revealed: true }).ok, true)
  const readBack = readCodeReviewDraft(storage, 1, 10, 'r1')
  assert.equal(readBack.ok, true)
  assert.equal(readBack.state.draft.length, 20000)
  assert.equal(readBack.state.revealed, true)

  const quotedSql = JSON.stringify({ v: 1, subtype: 'sql_query', data: { sql: '"'.repeat(9900), analysis: '' } })
  assert.ok(quotedSql.length <= 20000)
  assert.equal(saveCodeReviewDraft(storage, 1, 11, 'r1', { draft: quotedSql, revealed: false }).ok, true)
  assert.equal(readCodeReviewDraft(storage, 1, 11, 'r1').state.draft, quotedSql)

  const tooLong = 'x'.repeat(20001)
  assert.equal(saveCodeReviewDraft(storage, 1, 12, 'r1', { draft: tooLong, revealed: false }).ok, false)
})

test('代码对照仅纳入 code 和 qa/sql_query，预览仅在揭晓且语言为 html/css 时开启', () => {
  const filtered = filterCodeReviewQuestions([
    { id: 1, type: 'code', subtype: 'programming', language: 'c' },
    { id: 2, type: 'code', subtype: 'program_reading', language: 'c' },
    { id: 3, type: 'qa', subtype: 'sql_query', language: 'sql' },
    { id: 4, type: 'qa', subtype: 'calculation', language: 'text' },
    { id: 5, type: 'qa', subtype: 'application', language: 'text' },
    { id: 6, type: 'qa', subtype: 'short_answer', language: 'text' },
    { id: 7, type: 'qa', subtype: 'general', language: 'text' },
    { id: 8, type: 'fill', subtype: '', language: 'text' },
  ])
  assert.deepEqual(filtered.map((q) => q.id), [1, 2, 3])

  assert.equal(canPreviewCodeAnswer({ type: 'code', language: 'html' }, false), false)
  assert.equal(canPreviewCodeAnswer({ type: 'code', language: 'html' }, true), true)
  assert.equal(canPreviewCodeAnswer({ type: 'code', language: 'css' }, true), true)
  assert.equal(canPreviewCodeAnswer({ type: 'code', language: 'c' }, true), false)
  assert.equal(canPreviewCodeAnswer({ type: 'qa', subtype: 'sql_query', language: 'sql' }, true), false)
})
