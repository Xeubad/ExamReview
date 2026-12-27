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
  assert.deepEqual(payload, { ...scope, question_ids: [201], answers: { 201: ['B'] }, text_answers: {}, duration_seconds: 60, submission_id: 'once', question_versions: { 201: 'revision-on-start' } })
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

test('填空与问答随试卷保存作答文本，空白作答不进交卷包', () => {
  const paper = [
    ...questions,
    { id: 202, revision: 'r-qa', type: 'qa', stem: '问答', options: [], answer: '参考答案' },
    { id: 203, revision: 'r-fill', type: 'fill', stem: '填空', options: [], answer: '氢' },
  ]
  const draft = createDraft(scope, paper, 30, 1000, 'subjective')
  draft.textAnswers[202] = '我的回答'
  draft.textAnswers[203] = '   '
  const restored = restoreDraft(JSON.stringify(draft))
  const payload = submissionPayload(restored, 2000)
  assert.deepEqual(payload.text_answers, { 202: '我的回答' })
  assert.deepEqual(Object.keys(restored.textAnswers).sort(), ['201', '202', '203'])
  assert.equal(restored.questions[1].type, 'qa')
})

test('旧草稿缺少作答文本时不崩，也接受编程题以外的所有题型', () => {
  const draft = createDraft(scope, questions, 20, 1000, 'legacy')
  delete draft.textAnswers
  const restored = restoreDraft(JSON.stringify(draft))
  assert.deepEqual(restored.textAnswers, { 201: '' })
  const legacy = { ...draft, questions: [{ ...questions[0], type: 'code' }] }
  assert.equal(restoreDraft(JSON.stringify(legacy)), null)
})

test('考试草稿仅保留题干和选项媒体，答案与解析媒体不写入本地存储', () => {
  const stemImage = { id: 'a'.repeat(64), placement: 'stem', alt: '题干图' }
  const optionImage = { id: 'b'.repeat(64), placement: 'option', option_id: 'A' }
  const answerImage = { id: 'c'.repeat(64), placement: 'answer' }
  const explanationImage = { id: 'd'.repeat(64), placement: 'explanation' }
  const question = {
    ...questions[0],
    id: 301,
    answer: '标准答案',
    explanation: '敏感解析',
    answer_ids: ['A'],
    images: [stemImage, optionImage, answerImage, explanationImage, { id: 'e'.repeat(64), placement: 'option', option_id: 'Z' }],
    tables: [
      { markdown: '| 表 |\n| --- |\n| 题干 |', placement: 'stem' },
      { markdown: '| 表 |\n| --- |\n| 答案 |', placement: 'answer' },
    ],
  }
  const draft = createDraft(scope, [question], 20, 1000, 'media')
  const stored = JSON.parse(JSON.stringify(draft))
  assert.equal('answer' in stored.questions[0], false)
  assert.equal('explanation' in stored.questions[0], false)
  assert.equal('answer_ids' in stored.questions[0], false)
  assert.deepEqual(stored.questions[0].images.map((item) => item.id), [stemImage.id, optionImage.id])
  assert.deepEqual(stored.questions[0].tables, [{ markdown: '| 表 |\n| --- |\n| 题干 |', placement: 'stem' }])
  // 旧草稿若曾在本地包含答案媒体，恢复时也会被清除。
  const raw = JSON.stringify({ ...draft, questions: [question] })
  const restored = restoreDraft(raw)
  assert.deepEqual(restored.questions[0].images.map((item) => item.id), [stemImage.id, optionImage.id])
  assert.equal('answer' in restored.questions[0], false)
})
