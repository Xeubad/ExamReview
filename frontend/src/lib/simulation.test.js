import assert from 'node:assert/strict'
import test from 'node:test'
import { createDraft, restoreDraft, submissionPayload } from './simulation.js'

const scope = { subject_id: 6, term_id: 12, phase_id: 22 }
const questions = [{ id: 201, revision: 'revision-on-start', type: 'single', stem: '题目', options: [{ id: 'A', text: '甲' }, { id: 'B', text: '乙' }], answer_ids: ['A'] }]

test('30分钟考试刷新后保持原范围、答案和实际用时', () => {
  const draft = createDraft(scope, questions, 30, 1000000, 'once')
  draft.answers[201] = ['B']
  const restored = restoreDraft(JSON.stringify(draft))
  const payload = submissionPayload(restored, 1060000)
  assert.deepEqual(payload, { ...scope, question_ids: [201], answers: { 201: ['B'] }, duration_seconds: 60, submission_id: 'once', question_versions: { 201: 'revision-on-start' } })
  assert.equal(restored.deadline, 2800000)
})

test('到期草稿仍可恢复，交卷用时上限为考试时长', () => {
  const restored = restoreDraft(JSON.stringify(createDraft(scope, questions, 1, 1000, 'expired')))
  assert.equal(submissionPayload(restored, 999999).duration_seconds, 60)
})

test('损坏或不兼容的草稿安全忽略', () => {
  for (const raw of ['bad', '{}', '{"questions":[]}', 'null']) assert.equal(restoreDraft(raw), null)
  const draft = createDraft(scope, questions, 20, 1000, 'bad-index')
  draft.index = 200
  assert.equal(restoreDraft(JSON.stringify(draft)).index, 0)
})

test('局域网HTTP没有randomUUID时也能生成不同的提交ID', () => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis.crypto, 'randomUUID')
  Object.defineProperty(globalThis.crypto, 'randomUUID', { value: undefined, configurable: true })
  try {
    const a = createDraft(scope, questions, 20)
    const b = createDraft(scope, questions, 20)
    assert.equal(typeof a.submissionId, 'string')
    assert.notEqual(a.submissionId, b.submissionId)
  } finally {
    if (descriptor) Object.defineProperty(globalThis.crypto, 'randomUUID', descriptor)
    else delete globalThis.crypto.randomUUID
  }
})
