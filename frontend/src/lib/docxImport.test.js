import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildDocxPayload,
  docxRowValidationIssue,
  duplicateActionsFromPreview,
  normalizeDocxRow,
} from './docxImport.js'

test('DOCX 预览行保留可编辑字段并使用预览时的范围', () => {
  const scope = { branch_id: 4, year_id: 2, course_id: 3, phase_id: 5 }
  const row = normalizeDocxRow({
    index: 0,
    stem: '题干',
    answer: '答案',
    type_guess: 'qa',
    options: [],
    answer_ids: [],
    explanation: '解析',
    images: [{ id: 'img', placement: 'stem', alt: '图' }],
    tables: [{ markdown: '| A |', placement: 'stem' }],
    warnings: ['待核对'],
  }, scope)
  assert.equal(row.year_id, 2)
  assert.equal(row.course_id, 3)
  assert.equal(row.branch_id, 4)
  assert.equal(row.phase_id, 5)
  assert.equal(row.include, true)
  assert.deepEqual(row.images, [{ id: 'img', placement: 'stem', alt: '图' }])
  assert.deepEqual(row.tables, [{ markdown: '| A |', placement: 'stem' }])
  assert.deepEqual(row.warnings, ['待核对'])
  assert.deepEqual(row.options, [])
})

test('确认载荷仅发送选中的新题和明确选择的重复题附件操作', () => {
  const preview = { stage_id: 'stage-1' }
  const scope = { branch_id: 4, year_id: 2, course_id: 3, phase_id: 5 }
  const rows = [
    normalizeDocxRow({ index: 0, stem: '保留题', answer: '新答案', type_guess: 'qa', images: [{ id: 'i0', placement: 'stem' }], tables: [] }, scope),
    normalizeDocxRow({ index: 1, stem: '跳过题', answer: 'x', type_guess: 'qa', images: [], tables: [] }, scope),
    normalizeDocxRow({ index: 2, stem: '重复题', answer: '原答案', type_guess: 'qa', images: [{ id: 'i2', placement: 'answer', alt: '配图' }], tables: [{ markdown: '| 表 |', placement: 'answer' }] }, scope),
  ]
  rows[0].type = 'multiple'
  rows[0].options = [{ id: 'A', text: '甲' }, { id: 'B', text: '乙' }, { id: 'C', text: '' }]
  rows[0].answer_ids = ['A', 'B']
  rows[0].answer = '不应发送'
  rows[1].include = false
  const actions = duplicateActionsFromPreview([
    { index: 2, question_id: 9, stem: '重复题', match_type: 'exact' },
  ])
  assert.equal(actions[0].action, 'skip')

  const skippedPayload = buildDocxPayload(preview, [rows[0]], [actions[0]], rows)
  assert.deepEqual(skippedPayload.rows, [{
    index: 0,
    stem: '保留题',
    answer: '',
    type: 'multiple',
    branch_id: 4,
    year_id: 2,
    phase_id: 5,
    options: [{ id: 'A', text: '甲' }, { id: 'B', text: '乙' }],
    answer_ids: ['A', 'B'],
    explanation: '',
    images: [{ id: 'i0', placement: 'stem', alt: '' }],
    tables: [],
  }])
  assert.deepEqual(skippedPayload.duplicate_actions, [])

  actions[0].action = 'replace'
  const attachPayload = buildDocxPayload(preview, [], actions, rows)
  assert.deepEqual(attachPayload.duplicate_actions, [{
    question_id: 9,
    action: 'replace',
    images: [{ id: 'i2', placement: 'answer', alt: '配图' }],
    tables: [{ markdown: '| 表 |', placement: 'answer' }],
  }])
  assert.equal(buildDocxPayload(preview, [], actions, rows).stage_id, 'stage-1')
})

test('DOCX 选择题校验返回明确的问题文案', () => {
  const base = {
    type: 'single',
    options: [{ id: 'A', text: '甲' }, { id: 'B', text: '乙' }],
    answer_ids: [],
  }
  assert.equal(docxRowValidationIssue(base), '请选择正确答案')
  assert.equal(docxRowValidationIssue({ ...base, type: 'multiple' }), '多选题至少选择一个正确答案')
  assert.equal(docxRowValidationIssue({ ...base, answer_ids: ['A'] }), '')
  assert.equal(docxRowValidationIssue({ ...base, type: 'qa', answer_ids: [], explanation: '教材解析' }), '')
  assert.equal(docxRowValidationIssue({ ...base, answer_ids: ['C'] }), '正确答案对应的选项不存在')
  assert.equal(docxRowValidationIssue({ ...base, type: 'judgment', answer_ids: ['A', 'B'] }), '单选题和判断题只能有一个正确答案')
  assert.equal(docxRowValidationIssue({ ...base, options: [{ id: 'A', text: '' }, { id: 'B', text: '乙' }] }), '请填写所有选项的编号和内容')
})

test('DOCX 主观题允许填写解析后无答案导入并支持后期补充', () => {
  const base = { type: 'qa', answer: '', explanation: '', images: [], tables: [] }
  assert.equal(docxRowValidationIssue(base), '主观题必须提供答案或解析')
  assert.equal(docxRowValidationIssue({ ...base, answer: '答案' }), '')
  assert.equal(docxRowValidationIssue({ ...base, explanation: '教材 123 页' }), '')
  assert.equal(docxRowValidationIssue({ ...base, images: [{ id: 'a'.repeat(64), placement: 'answer' }] }), '')
})
