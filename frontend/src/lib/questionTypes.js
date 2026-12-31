/**
 * 题型与细分题型的唯一前端定义。
 * 题库管理、编辑、导入预览、筛选、统计、刷题、背题、模拟和代码对照共用此模块。
 * 前端从不根据章节名猜测子题型，仅使用服务端给出的 subtype 与安全默认值。
 */

export const MAIN_TYPES = ['single', 'multiple', 'judgment', 'fill', 'qa', 'code']

export const TYPE_LABELS = {
  single: '单选',
  multiple: '多选',
  judgment: '判断',
  fill: '填空',
  qa: '问答',
  code: '编程与操作',
}

export const SUBTYPES_BY_TYPE = {
  single: [],
  multiple: [],
  judgment: [],
  fill: [],
  qa: ['sql_query', 'calculation', 'application', 'short_answer', 'general'],
  code: ['program_reading', 'programming', 'code_general'],
}

export const DEFAULT_SUBTYPE_BY_TYPE = {
  single: '',
  multiple: '',
  judgment: '',
  fill: '',
  qa: 'general',
  code: 'code_general',
}

export const SUBTYPE_LABELS = {
  program_reading: '程序阅读',
  programming: '编程',
  code_general: '通用代码',
  sql_query: 'SQL / 查询分析',
  calculation: '计算',
  application: '应用 / 综合',
  short_answer: '简答',
  general: '通用问答',
}

export const ALLOWED_LANGUAGES = ['c', 'sql', 'html', 'css', 'text']

export const LANGUAGE_LABELS = {
  c: 'C 语言',
  sql: 'SQL',
  html: 'HTML',
  css: 'CSS',
  text: '纯文本',
}

const ALLOWED_LANGUAGE_SET = new Set(ALLOWED_LANGUAGES)
const STATIC_PREVIEW_LANGUAGES = new Set(['html', 'css'])

export function getAllowedSubtypes(type) {
  const list = SUBTYPES_BY_TYPE[type]
  return Array.isArray(list) ? [...list] : []
}

export function isValidSubtypeForType(type, subtype) {
  const value = typeof subtype === 'string' ? subtype.trim() : ''
  const allowed = SUBTYPES_BY_TYPE[type]
  if (!Array.isArray(allowed)) return false
  if (allowed.length === 0) return value === ''
  return allowed.includes(value)
}

export function normalizeSubtype(type, subtype) {
  const value = typeof subtype === 'string' ? subtype.trim() : ''
  const allowed = SUBTYPES_BY_TYPE[type]
  if (!Array.isArray(allowed) || allowed.length === 0) return ''
  if (allowed.includes(value)) return value
  return DEFAULT_SUBTYPE_BY_TYPE[type] || ''
}

export function normalizeLanguage(language, subtype = '') {
  const value = typeof language === 'string' ? language.trim().toLowerCase() : ''
  if (ALLOWED_LANGUAGE_SET.has(value)) return value
  if (subtype === 'sql_query') return 'sql'
  return 'text'
}

export function getSubtypeLabel(subtype, type = '') {
  const value = typeof subtype === 'string' ? subtype.trim() : ''
  if (value && SUBTYPE_LABELS[value]) return SUBTYPE_LABELS[value]
  if (type) {
    const normalized = normalizeSubtype(type, value)
    return normalized ? SUBTYPE_LABELS[normalized] || '' : ''
  }
  return ''
}

export function getLanguageLabel(language) {
  const normalized = normalizeLanguage(language)
  return LANGUAGE_LABELS[normalized] || LANGUAGE_LABELS.text
}

export function isCodeReviewEligible(question) {
  if (!question || typeof question !== 'object') return false
  if (question.type === 'code') return true
  return question.type === 'qa' && question.subtype === 'sql_query'
}

export function canStaticPreview(question, revealed) {
  if (!revealed || !question || typeof question !== 'object') return false
  const language = typeof question.language === 'string' ? question.language.trim().toLowerCase() : ''
  return STATIC_PREVIEW_LANGUAGES.has(language)
}
