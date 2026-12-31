import test from 'node:test'
import assert from 'node:assert/strict'

import {
  buildPracticeSnapshot,
  clearPracticeSnapshot,
  practiceDraftKey,
  practiceSnapshotMismatch,
  readPracticeSnapshot,
  savePracticeSnapshot,
  validatePracticeSnapshot,
} from './practiceRound.js'

const scope = { school_id: 1, year_id: 2, course_id: 3, branch_id: 4, phase_id: 5 }
const questions = [
  { id: 10, revision: 'r10', stem: '题干一', answer: '答案一', explanation: '解析一', options: [{ id: 'A', text: '甲' }], images: [{ id: 'img' }] },
  { id: 11, revision: 'r11', stem: '题干二', answer: '答案二', options: [], images: [], tables: [] },
]

test('练习快照按账号和范围使用不同的本地存储键', () => {
  assert.notEqual(practiceDraftKey(1, scope), practiceDraftKey(2, scope))
  assert.notEqual(practiceDraftKey(1, scope), practiceDraftKey(1, { ...scope, phase_id: 6 }))
  assert.equal(practiceDraftKey(null, scope), null)
  assert.equal(practiceDraftKey(1, null), null)
})

test('练习快照只保存题目引用与作答状态，不复制题面答案库', () => {
  const snapshot = buildPracticeSnapshot({
    scope, mode: 'random', count: 20, types: ['single', 'fill'], questions,
    answers: { 10: ['A'] }, drafts: { 11: '草稿' }, results: { 10: { correct: true, selected: ['A'] } },
    shown: { 11: true }, index: 1, elapsed: 42,
  })
  assert.deepEqual(snapshot.questions, [{ id: 10, revision: 'r10' }, { id: 11, revision: 'r11' }])
  const serialized = JSON.stringify(snapshot)
  for (const secret of ['题干一', '答案一', '解析一', '甲']) assert.equal(serialized.includes(secret), false)
  assert.equal(snapshot.answers[10][0], 'A')
  assert.equal(snapshot.drafts[11], '草稿')
  assert.equal(snapshot.results[10].correct, true)
  assert.equal(snapshot.shown[11], true)
})

test('读取练习快照会拒绝损坏内容和旧版本，并按当前账号范围隔离', () => {
  const storage = new Map()
  const adapter = {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  }
  const snapshot = buildPracticeSnapshot({
    scope, mode: 'wrong', count: 10, types: ['single'], questions,
    answers: {}, drafts: {}, results: {}, shown: {}, index: 0, elapsed: 0,
  })
  assert.equal(savePracticeSnapshot(adapter, 1, snapshot), true)
  assert.equal(readPracticeSnapshot(adapter, 1, scope)?.mode, 'wrong')
  assert.equal(readPracticeSnapshot(adapter, 2, scope), null)
  assert.equal(readPracticeSnapshot(adapter, 1, { ...scope, phase_id: 6 }), null)
  storage.set(practiceDraftKey(1, scope), '{bad json')
  assert.equal(readPracticeSnapshot(adapter, 1, scope), null)
  assert.equal(validatePracticeSnapshot({ ...snapshot, version: 1 }), null)
  clearPracticeSnapshot(adapter, 1, scope)
  assert.equal(readPracticeSnapshot(adapter, 1, scope), null)
})

test('恢复快照时逐题校验 ID、版本和数量', () => {
  const snapshot = buildPracticeSnapshot({
    scope, mode: 'random', count: 20, types: ['single'], questions,
    answers: {}, drafts: {}, results: {}, shown: {}, index: 0, elapsed: 0,
  })
  assert.equal(validatePracticeSnapshot(snapshot)?.questions.length, 2)
  assert.equal(validatePracticeSnapshot({ ...snapshot, questions: [{ id: 10, revision: 'changed' }, { id: 11, revision: 'r11' }] })?.questions[0].revision, 'changed')
  assert.equal(validatePracticeSnapshot({ ...snapshot, questions: [{ id: 10, revision: 'r10' }] })?.questions.length, 1)
  assert.equal(validatePracticeSnapshot({ ...snapshot, questions: [] }), null)
})

test('“全部”练习可保存超过 200 题，并按题目版本判断能否继续', () => {
  const many = Array.from({ length: 260 }, (_, index) => ({ id: index + 1, revision: `r${index + 1}` }))
  const snapshot = buildPracticeSnapshot({
    scope, mode: 'random', count: 0, types: ['single'], questions: many,
    answers: {}, drafts: {}, results: {}, pending: {}, shown: {}, index: 259, elapsed: 0,
  })
  assert.equal(snapshot.questions.length, 260)
  assert.equal(practiceSnapshotMismatch(snapshot, many), '')
  assert.match(practiceSnapshotMismatch(snapshot, many.slice(1)), /删除|范围/)
  const changed = many.map((item, index) => index === 7 ? { ...item, revision: 'changed' } : item)
  assert.match(practiceSnapshotMismatch(snapshot, changed), /更新/)
})

test('待确认作答只保留引用内的作答草稿，恢复后不会被当成已确认结果', () => {
  const snapshot = buildPracticeSnapshot({
    scope, mode: 'random', count: 20, types: ['single', 'fill'], questions,
    answers: { 10: ['A'] }, drafts: {}, results: {}, pending: { 10: { given: ['A'] }, 11: { given: [], selfCorrect: true }, 99: { given: ['A'] } },
    shown: {}, index: 0, elapsed: 3,
  })
  assert.deepEqual(snapshot.pending, { 10: { given: ['A'] }, 11: { given: [], selfCorrect: true } })
  assert.deepEqual(snapshot.results, {})
})
