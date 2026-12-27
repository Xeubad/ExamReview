import { CHOICE_TYPES } from './quiz.js'

export function normalizeDocxRow(row, scope) {
  return {
    index: row.index,
    include: true,
    stem: row.stem || '',
    answer: row.answer || '',
    type: row.type_guess || 'qa',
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
  const payloadRows = includedNewRows.map((row) => {
    const choice = isChoiceRow(row)
    return {
      index: row.index,
      stem: row.stem,
      answer: choice ? '' : row.answer,
      type: row.type,
      branch_id: row.branch_id,
      year_id: row.year_id,
      phase_id: row.phase_id,
      options: choice ? optionsPayload(row) : [],
      answer_ids: choice ? row.answer_ids : [],
      explanation: row.explanation || '',
      images: row.images.map(imagePayload),
      tables: tablesPayload(row),
    }
  })
  const actions = activeDuplicateActions.filter((action) => action.action !== 'skip').map((action) => {
    const row = rows.find((item) => item.index === action.index)
    return {
      question_id: action.question_id,
      action: action.action,
      images: (row?.images || []).map(imagePayload),
      tables: row ? tablesPayload(row) : [],
    }
  })
  return { stage_id: preview.stage_id, rows: payloadRows, duplicate_actions: actions }
}
