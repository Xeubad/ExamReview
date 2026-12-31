import assert from 'node:assert/strict'
import test from 'node:test'
import {
  MAX_TEXT_ANSWER,
  SIMULATION_TYPES,
  clearSimulationDraft,
  createDraft,
  findOverLimitTextAnswer,
  readSimulationDraft,
  removeLegacySimulationDraft,
  restoreDraft,
  saveSimulationDraft,
  simulationDraftKey,
  submissionPayload,
} from './simulation.js'

const scope = { branch_id: 6, year_id: 12, phase_id: 22 }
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

test('填空、问答与代码题随试卷保存作答文本，空白作答不进交卷包', () => {
  assert.equal(SIMULATION_TYPES.includes('code'), true)
  const paper = [
    ...questions,
    { id: 202, revision: 'r-qa', type: 'qa', subtype: 'sql_query', language: 'sql', stem: 'SQL 查询', options: [], answer: 'SELECT 1;' },
    { id: 203, revision: 'r-fill', type: 'fill', stem: '填空', options: [], answer: '氢' },
    { id: 204, revision: 'r-code', type: 'code', subtype: 'programming', language: 'c', stem: '编程', options: [], answer: 'int main(){}' },
  ]
  const draft = createDraft(scope, paper, 30, 1000, 'subjective')
  const sqlJson = JSON.stringify({ v: 1, subtype: 'sql_query', data: { sql: 'SELECT * FROM t;', analysis: '全表' } })
  draft.textAnswers[202] = sqlJson
  draft.textAnswers[203] = '   '
  draft.textAnswers[204] = 'int main() { return 0; }'
  const restored = restoreDraft(JSON.stringify(draft))
  const payload = submissionPayload(restored, 2000)
  assert.deepEqual(payload.text_answers, {
    202: sqlJson,
    204: 'int main() { return 0; }',
  })
  assert.equal(restored.questions[1].subtype, 'sql_query')
  assert.equal(restored.questions[1].language, 'sql')
  assert.equal(restored.questions[3].type, 'code')
  assert.equal(restored.questions[3].subtype, 'programming')
  assert.equal(restored.questions[3].language, 'c')
})

test('旧草稿缺少作答文本或 subtype/language 时仍可安全恢复', () => {
  const draft = createDraft(scope, [
    ...questions,
    { id: 205, revision: 'r-old-qa', type: 'qa', stem: '旧问答', options: [] },
    { id: 206, revision: 'r-old-code', type: 'code', stem: '旧代码', options: [] },
  ], 20, 1000, 'legacy')
  delete draft.textAnswers
  delete draft.questions[1].subtype
  delete draft.questions[1].language
  delete draft.questions[2].subtype
  delete draft.questions[2].language

  const restored = restoreDraft(JSON.stringify(draft))
  assert.deepEqual(restored.textAnswers, { 201: '', 205: '', 206: '' })
  assert.equal(restored.questions[1].subtype, 'general')
  assert.equal(restored.questions[1].language, 'text')
  assert.equal(restored.questions[2].subtype, 'code_general')
  assert.equal(restored.questions[2].language, 'text')
})

test('超过 20000 字符的作答被明确检测且不静默截断', () => {
  assert.equal(MAX_TEXT_ANSWER, 20000)
  const draft = createDraft(scope, [
    { id: 302, revision: 'r-long', type: 'qa', subtype: 'application', stem: '综合', options: [] },
  ], 20, 1000, 'long')
  const big = 'a'.repeat(MAX_TEXT_ANSWER + 50)
  draft.textAnswers[302] = JSON.stringify({ v: 1, subtype: 'application', data: { given: big, analysis: '', solution: '' } })
  const over = findOverLimitTextAnswer(draft)
  assert.ok(over)
  assert.equal(over.questionId, 302)
  assert.ok(over.length > MAX_TEXT_ANSWER)
  assert.equal(over.maxLength, MAX_TEXT_ANSWER)
  // 交卷载荷不得静默截断超长文本
  const payload = submissionPayload(draft, 2000)
  assert.equal(payload.text_answers[302].length, draft.textAnswers[302].length)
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

test('模拟草稿按账号和开考范围隔离，不读取普通背题/代码对照草稿', () => {
  const values = new Map()
  const adapter = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  }
  // 放入普通学习草稿，模拟草稿读取不应受其影响
  values.set('examReview.workbench.v1:review:1:201:revision-on-start', '普通背题草稿')
  values.set('examReview.workbench.v1:code-review:1:201:revision-on-start', '普通代码对照草稿')

  const draft = createDraft(scope, questions, 20, 1000, 'isolated')
  assert.notEqual(simulationDraftKey(1, scope), simulationDraftKey(2, scope))
  assert.equal(readSimulationDraft(adapter, 1, scope), null)
  assert.equal(saveSimulationDraft(adapter, 1, draft), true)
  assert.equal(readSimulationDraft(adapter, 1, scope)?.submissionId, 'isolated')
  assert.equal(readSimulationDraft(adapter, 2, scope), null)
  assert.equal(readSimulationDraft(adapter, 1, { ...scope, phase_id: 99 }), null)
  clearSimulationDraft(adapter, 1, scope)
  assert.equal(readSimulationDraft(adapter, 1, scope), null)
  // 普通学习草稿仍原封不动
  assert.equal(values.get('examReview.workbench.v1:review:1:201:revision-on-start'), '普通背题草稿')

  values.set('exam-simulation-draft', JSON.stringify(draft))
  assert.equal(removeLegacySimulationDraft(adapter), true)
  assert.equal(values.has('exam-simulation-draft'), false)
  assert.equal(saveSimulationDraft({ setItem() { throw new Error('quota') } }, 1, draft), false)
})
