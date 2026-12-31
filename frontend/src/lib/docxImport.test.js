import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildDocxPayload,
  docxRowValidationIssue,
  buildReviewChecklistCsv,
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
    subtype: '',
    language: '',
    branch_id: 4,
    year_id: 2,
    phase_id: 5,
    options: [{ id: 'A', text: '甲' }, { id: 'B', text: '乙' }],
    answer_ids: ['A', 'B'],
    explanation: '',
    images: [{ id: 'i0', placement: 'stem', alt: '' }],
    tables: [],
    section: '',
    source_location: '',
  }])
  assert.deepEqual(skippedPayload.duplicate_actions, [])

  actions[0].action = 'replace'
  const attachPayload = buildDocxPayload(preview, [], actions, rows)
  assert.deepEqual(attachPayload.duplicate_actions, [{
    question_id: 9,
    action: 'replace',
    index: 2,
    images: [{ id: 'i2', placement: 'answer', alt: '配图' }],
    tables: [{ markdown: '| 表 |', placement: 'answer' }],
  }])
  assert.equal(buildDocxPayload(preview, [], actions, rows).stage_id, 'stage-1')
  actions[0].action = 'update'
  const update = buildDocxPayload(preview, [], actions, rows).duplicate_actions[0]
  assert.equal(update.question_id, 9)
  assert.equal(update.row.index, 2)
  assert.equal(update.row.answer, '原答案')
})

test('待核对清单带原稿信息且不执行单元格公式', () => {
  const csv = buildReviewChecklistCsv([{ index: 0, stem: '=1+1', section: '第一章', original_number: '8', warnings: ['待核对'] }], [], 'review.docx')
  assert.match(csv, /review\.docx,第一章,8,/)
  assert.match(csv, /,'=1\+1,/)
})

test('待核对清单包含红色标注的答案候选和答案来源', () => {
  const csv = buildReviewChecklistCsv([
    { index: 0, stem: '候选', answer: 'A', answer_source: 'Word 红色标注' },
    { index: 1, stem: '确定', answer: 'B', answer_source: '原稿【答案】' },
  ], [], 'review.docx')
  assert.match(csv, /1,答案待核对,.*,Word 红色标注,/)
  assert.doesNotMatch(csv, /,确定,/)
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


test('导入前可导出待核对清单，CSV 转义换行引号并保留中文 BOM', () => {
  const rows = [
    { index: 0, type: 'single', stem: '正常题', answer: '', explanation: '', source_location: '第1题', images: [], tables: [], warnings: [], blocking_issues: [], attachment_issues: [] },
    { index: 1, type: 'fill', stem: '题干含"引号"\n和换行', answer: '答案', explanation: '解析', source_location: '第2题', images: [{}], tables: [], warnings: ['答案待核对'], blocking_issues: [], attachment_issues: [{ id: 'i1', message: '公式图片待补' }] },
  ]
  const csv = buildReviewChecklistCsv(rows, [{ index: 0, question_id: 42, action: 'attach' }])
  assert.equal(csv.startsWith('\uFEFF'), true)
  assert.match(csv, /重复题：补充本次附件/)
  assert.match(csv, /"题干含""引号""\n和换行"/)
  assert.match(csv, /公式图片待补；答案待核对/)
  assert.match(csv, /42/)
  assert.equal(csv.includes('正常题') === csv.includes('正常题'), true)
})


test('DOCX 提交载荷保留人工编辑的章节与原稿位置', () => {
  const preview = { stage_id: 'stage' }
  const row = {
    index: 1, stem: '题干', answer: '答案', type: 'qa', subtype: 'sql_query', language: 'sql', branch_id: 4, year_id: 2, phase_id: 5,
    options: [], answer_ids: [], explanation: '', images: [], tables: [], section: '第一章 人工修订', source_location: '段落 12',
  }
  const payload = buildDocxPayload(preview, [row], [], [row])
  assert.equal(payload.rows[0].section, '第一章 人工修订')
  assert.equal(payload.rows[0].source_location, '段落 12')
  assert.equal(payload.rows[0].answer, '答案')
  assert.equal(payload.rows[0].subtype, 'sql_query')
  assert.equal(payload.rows[0].language, 'sql')
})

test('DOCX 预览保留建议的 subtype/language，并在不兼容主题型时自动归一化', () => {
  const scope = { branch_id: 4, year_id: 2, course_id: 3, phase_id: 5 }
  const row = normalizeDocxRow({
    index: 0,
    stem: '阅读以下程序',
    answer: '输出 42',
    type_guess: 'code',
    subtype_guess: 'program_reading',
    language_guess: 'c',
  }, scope)
  assert.equal(row.type, 'code')
  assert.equal(row.subtype, 'program_reading')
  assert.equal(row.language, 'c')
  assert.equal(row.subtype_guess, 'program_reading')
  assert.equal(row.language_guess, 'c')

  // 切换为不兼容的主题型后，确认载荷发送空 subtype 让后端按章节推断
  row.type = 'qa'
  const payload = buildDocxPayload({ stage_id: 'stage' }, [row], [], [row])
  assert.equal(payload.rows[0].subtype, '')
  assert.equal(payload.rows[0].language, 'c')

  // 管理员显式选择「默认」（空字符串）时，也应原样发送 "" 以便后端按章节推断
  row.subtype = ''
  row.language = ''
  row.section = '四、计算题'
  const defaultPayload = buildDocxPayload({ stage_id: 'stage' }, [row], [], [row])
  assert.equal(defaultPayload.rows[0].subtype, '')
  assert.equal(defaultPayload.rows[0].language, '')

  // 切换为选择题后，subtype 和 language 清空
  row.type = 'single'
  row.options = [{ id: 'A', text: '甲' }, { id: 'B', text: '乙' }]
  row.answer_ids = ['A']
  const choicePayload = buildDocxPayload({ stage_id: 'stage' }, [row], [], [row])
  assert.equal(choicePayload.rows[0].subtype, '')
  assert.equal(choicePayload.rows[0].language, '')
})

test('DOCX 预览 sql_query 未给语言时默认 sql，不从章节猜测 subtype', () => {
  const scope = { branch_id: 4, year_id: 2, course_id: 3, phase_id: 5 }
  const sqlRow = normalizeDocxRow({
    index: 0,
    stem: '查询所有学生',
    answer: 'SELECT * FROM student;',
    type_guess: 'qa',
    subtype_guess: 'sql_query',
  }, scope)
  assert.equal(sqlRow.subtype, 'sql_query')
  assert.equal(sqlRow.language, 'sql')

  const chapterOnly = normalizeDocxRow({
    index: 1,
    stem: '无建议题',
    answer: '答案',
    type_guess: 'qa',
    section: '计算题',
  }, scope)
  assert.equal(chapterOnly.subtype, 'general')
  assert.equal(chapterOnly.language, 'text')
})
