import { CHOICE_TYPES } from './quiz.js'
import { isValidSubtypeForType, normalizeLanguage, normalizeSubtype } from './questionTypes.js'

export function normalizeDocxRow(row, scope) {
  const type = row.type_guess || row.type || 'qa'
  const rawSubtype = row.subtype_guess ?? row.subtype ?? ''
  const subtype = normalizeSubtype(type, rawSubtype)
  const rawLanguage = row.language_guess ?? row.language ?? ''
  const language = normalizeLanguage(rawLanguage, subtype)
  return {
    index: row.index,
    include: !(row.blocking_issues || []).length,
    stem: row.stem || '',
    answer: row.answer || '',
    type,
    subtype,
    language,
    subtype_guess: row.subtype_guess ?? '',
    language_guess: row.language_guess ?? '',
    options: (row.options || []).map((option) => ({ id: option.id, text: option.text || '' })),
    answer_ids: [...(row.answer_ids || [])],
    year_id: scope.year_id,
    course_id: scope.course_id ?? null,
    branch_id: scope.branch_id,
    phase_id: scope.phase_id,
    explanation: row.explanation || '',
    images: (row.images || []).map((image) => ({ ...image })),
    tables: (row.tables || []).map((table) => ({ ...table })),
    role_guess: row.role_guess || '',
    confidence: row.confidence || '',
    warnings: [...(row.warnings || [])],
    section: row.section || '',
    source_location: row.source_location || '',
    original_number: row.original_number || '',
    answer_source: row.answer_source || '',
    blocking_issues: [...(row.blocking_issues || [])],
    attachment_issues: [...(row.attachment_issues || [])],
  }
}

export function duplicateActionsFromPreview(duplicates) {
  return (duplicates || []).map((item) => ({
    index: item.index,
    question_id: item.question_id,
    stem: item.stem,
    match_type: item.match_type,
    action: 'skip',
  }))
}

export function imagePayload(image) {
  const payload = {
    id: image.id,
    placement: image.placement || 'stem',
    alt: image.alt || '',
  }
  if (payload.placement === 'option' && image.option_id) payload.option_id = image.option_id
  return payload
}

export function tablesPayload(row) {
  return row.tables
    .filter((table) => typeof table.markdown === 'string' && table.markdown.trim())
    .map((table) => ({ markdown: table.markdown, placement: table.placement || 'stem' }))
}

export function optionsPayload(row) {
  return row.options
    .map((option) => ({ id: String(option.id || '').trim().toUpperCase(), text: String(option.text || '').trim() }))
    .filter((option) => option.id && option.text)
}

export function isChoiceRow(row) {
  return CHOICE_TYPES.includes(row.type)
}

export function docxRowValidationIssue(row) {
  const supplied = new Set((row.images || []).map((image) => image.id))
  const pending = (row.attachment_issues || []).find(
    (issue) => !(row.images || []).some((image) => image.replaces === issue.id && supplied.has(image.id)),
  )
  if (pending) return `${pending.message}（请展开题目补图）`
  if (!isChoiceRow(row)) {
    const hasAnswer = String(row.answer || '').trim()
    const hasExplanation = String(row.explanation || '').trim()
    const hasAnswerMedia = [...(row.images || []), ...(row.tables || [])].some(
      (media) => media && ['answer', 'explanation'].includes(media.placement),
    )
    return hasAnswer || hasExplanation || hasAnswerMedia ? '' : '主观题必须提供答案或解析'
  }
  const options = row.options || []
  if (options.length < 2) return '选择题至少需要 2 个选项'
  if (options.some((option) => !String(option.id || '').trim() || !String(option.text || '').trim())) {
    return '请填写所有选项的编号和内容'
  }
  const optionIds = options.map((option) => String(option.id).trim().toUpperCase())
  if (new Set(optionIds).size !== optionIds.length) return '选项编号不能重复'
  const answerIds = [...new Set((row.answer_ids || []).map((id) => String(id).trim().toUpperCase()).filter(Boolean))]
  if (!answerIds.length) {
    return row.type === 'multiple' ? '多选题至少选择一个正确答案' : '请选择正确答案'
  }
  if (answerIds.some((id) => !optionIds.includes(id))) return '正确答案对应的选项不存在'
  if (row.type !== 'multiple' && answerIds.length !== 1) return '单选题和判断题只能有一个正确答案'
  return ''
}

export function buildDocxPayload(preview, includedNewRows, activeDuplicateActions, rows) {
  const rowPayload = (row) => {
    const choice = isChoiceRow(row)
    const rawSubtype = typeof row.subtype === 'string' ? row.subtype.trim() : ''
    const subtype = !choice && rawSubtype && isValidSubtypeForType(row.type, rawSubtype) ? rawSubtype : ''
    const rawLanguage = typeof row.language === 'string' ? row.language.trim() : ''
    const language = choice ? '' : (rawLanguage ? normalizeLanguage(rawLanguage, subtype) : '')
    return {
      index: row.index,
      stem: row.stem,
      answer: choice ? '' : row.answer,
      type: row.type,
      subtype,
      language,
      branch_id: row.branch_id,
      year_id: row.year_id,
      phase_id: row.phase_id,
      options: choice ? optionsPayload(row) : [],
      answer_ids: choice ? row.answer_ids : [],
      explanation: row.explanation || '',
      images: row.images.map(imagePayload),
      tables: tablesPayload(row),
      section: row.section || '',
      source_location: row.source_location || '',
    }
  }
  const actions = activeDuplicateActions.filter((action) => action.action !== 'skip').map((action) => {
    const row = rows.find((item) => item.index === action.index)
    if (action.action === 'update') return { question_id: action.question_id, action: 'update', row: rowPayload(row) }
    return {
      question_id: action.question_id,
      action: action.action,
      index: action.index,
      images: (row?.images || []).map(imagePayload),
      tables: row ? tablesPayload(row) : [],
    }
  })
  return { stage_id: preview.stage_id, rows: includedNewRows.map(rowPayload), duplicate_actions: actions }
}

function csvCell(value) {
  const raw = String(value ?? '')
  const text = /^(?:\s*[=+\-@＝＋－＠]|[\t\r\n])/.test(raw) ? `'${raw}` : raw
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
}

const DUPLICATE_ACTION_LABELS = { skip: '跳过（保留原题）', attach: '补充本次附件', replace: '替换原题附件', update: '原位更新内容及附件' }

/**
 * 导出导入前需要人工确认的题目。CSV 带 UTF-8 BOM，便于 Excel 直接打开中文；
 * 只导出清单，不会修改题目或触发导入。
 */
export function buildReviewChecklistCsv(rows, duplicateActions = [], filename = '') {
  const duplicates = new Map(duplicateActions.map((item) => [item.index, item]))
  const header = ['序号', '处理状态', '源文件', '章节', '原题号', '原稿位置', '题型', '题干', '答案', '答案来源', '解析', '问题与警告', '图片数', '表格数', '匹配现有题ID']
  const lines = [header.map(csvCell).join(',')]
  for (const row of rows || []) {
    const duplicate = duplicates.get(row.index)
    const repaired = new Set((row.images || []).map((item) => item.replaces).filter(Boolean))
    const missing = (row.attachment_issues || []).filter((item) => !repaired.has(item.id))
    const repairedMessages = new Set((row.attachment_issues || []).filter((item) => repaired.has(item.id)).map((item) => item.message))
    const issue = docxRowValidationIssue(row)
    const blocked = issue ? [...(row.blocking_issues || []).filter((item) => !repairedMessages.has(item)), ...missing.map((item) => item.message)] : []
    const issues = [...blocked, ...(row.warnings || []).filter((item) => !repairedMessages.has(item))]
    const candidate = /红色标注|候选/.test(row.answer_source || '')
    if (!duplicate && !issues.length && !candidate) continue
    const status = duplicate
      ? `重复题：${DUPLICATE_ACTION_LABELS[duplicate.action] || duplicate.action}`
      : missing.length ? '待补附件' : blocked.length ? '待修复' : candidate ? '答案待核对' : '含警告'
    lines.push([
      row.index + 1, status, filename, row.section, row.original_number, row.source_location, row.type, row.stem, row.answer, row.answer_source, row.explanation,
      [...new Set(issues)].join('；'), (row.images || []).length, (row.tables || []).length,
      duplicate ? duplicate.question_id : '',
    ].map(csvCell).join(','))
  }
  return `\uFEFF${lines.join('\r\n')}\r\n`
}
