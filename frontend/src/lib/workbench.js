/**
 * 共享作答工作台纯逻辑：
 * - 单栏/多栏序列化与反序列化（带版本标记 JSON）
 * - 全空判定、长度上限保护（不截断 JSON）
 * - 旧纯文本 / 损坏 JSON / 子型不匹配安全回退
 * - 本地纯 JS 安全公式渲染（无网络、无宏、无 trust 扩展、严格 HTML 转义）
 * - 按 page / account / questionId / revision 严格隔离的草稿存储
 * - 题干代码块提取与已有题面附件引用列表
 */

export const MAX_WORKBENCH_TEXT_LENGTH = 20000
export const WORKBENCH_VERSION = 1
export const DRAFT_KEY_PREFIX = 'examReview.workbench.v1'

export const MULTI_COLUMN_SUBTYPES = ['program_reading', 'sql_query', 'calculation', 'application']
export const SINGLE_COLUMN_SUBTYPES = ['programming', 'code_general', 'short_answer', 'general', 'fill']

const MULTI_COLUMN_SET = new Set(MULTI_COLUMN_SUBTYPES)

const DISPLAY_LABELS = {
  program_reading: [
    ['output', '输出结果'],
    ['analysis', '分析过程'],
  ],
  sql_query: [
    ['sql', 'SQL 查询'],
    ['analysis', '查询分析'],
  ],
  application: [
    ['given', '已知条件'],
    ['analysis', '分析'],
    ['solution', '解答'],
  ],
}

export function isMultiColumnSubtype(subtype) {
  return MULTI_COLUMN_SET.has(subtype)
}

export function createEmptyWorkbenchData(subtype) {
  switch (subtype) {
    case 'program_reading':
      return { output: '', analysis: '' }
    case 'sql_query':
      return { sql: '', analysis: '' }
    case 'calculation':
      return { formula: '', steps: [''], result: '' }
    case 'application':
      return { given: '', analysis: '', solution: '' }
    default:
      return ''
  }
}

function asString(value) {
  return typeof value === 'string' ? value : ''
}

function normalizeStructuredData(subtype, raw) {
  const source = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
  switch (subtype) {
    case 'program_reading':
      return {
        output: asString(source.output),
        analysis: asString(source.analysis),
      }
    case 'sql_query':
      return {
        sql: asString(source.sql),
        analysis: asString(source.analysis),
      }
    case 'calculation': {
      const steps = Array.isArray(source.steps) && source.steps.length
        ? source.steps.map(asString)
        : ['']
      return {
        formula: asString(source.formula),
        steps,
        result: asString(source.result),
      }
    }
    case 'application':
      return {
        given: asString(source.given),
        analysis: asString(source.analysis),
        solution: asString(source.solution),
      }
    default:
      return asString(raw)
  }
}

export function isWorkbenchAnswerEmpty(subtype, value) {
  if (!isMultiColumnSubtype(subtype)) {
    return asString(value).trim() === ''
  }
  if (typeof value === 'string') {
    if (!value.trim()) return true
    const parsed = parseWorkbenchAnswer(subtype, value)
    if (parsed.fallback) return false
    return isWorkbenchAnswerEmpty(subtype, parsed.data)
  }
  const data = normalizeStructuredData(subtype, value)
  if (subtype === 'calculation') {
    return (
      data.formula.trim() === '' &&
      data.result.trim() === '' &&
      data.steps.every((step) => step.trim() === '')
    )
  }
  return Object.values(data).every((field) => asString(field).trim() === '')
}

export function serializeWorkbenchAnswer(subtype, data, maxLength = MAX_WORKBENCH_TEXT_LENGTH) {
  if (!isMultiColumnSubtype(subtype)) {
    const value = asString(data)
    if (isWorkbenchAnswerEmpty(subtype, value)) {
      return { ok: true, value: '', empty: true, serializedLength: 0, maxLength, exceedsLimit: false, error: '' }
    }
    if (value.length > maxLength) {
      return {
        ok: false,
        value,
        empty: false,
        serializedLength: value.length,
        maxLength,
        exceedsLimit: true,
        error: `作答内容共 ${value.length} 字符，超出上限 ${maxLength} 字符，请精简后再提交。`,
      }
    }
    return { ok: true, value, empty: false, serializedLength: value.length, maxLength, exceedsLimit: false, error: '' }
  }

  const normalized = normalizeStructuredData(subtype, data)
  if (isWorkbenchAnswerEmpty(subtype, normalized)) {
    return { ok: true, value: '', empty: true, serializedLength: 0, maxLength, exceedsLimit: false, error: '' }
  }
  const serialized = JSON.stringify({ v: WORKBENCH_VERSION, subtype, data: normalized })
  if (serialized.length > maxLength) {
    return {
      ok: false,
      value: serialized,
      empty: false,
      serializedLength: serialized.length,
      maxLength,
      exceedsLimit: true,
      error: `结构化作答序列化后共 ${serialized.length} 字符，超出上限 ${maxLength} 字符，未自动截断，请精简内容。`,
    }
  }
  return {
    ok: true,
    value: serialized,
    empty: false,
    serializedLength: serialized.length,
    maxLength,
    exceedsLimit: false,
    error: '',
  }
}

export function parseWorkbenchAnswer(subtype, rawValue) {
  const raw = asString(rawValue)
  if (!isMultiColumnSubtype(subtype)) {
    return { mode: 'single', subtype, raw, data: raw, fallback: false, fallbackReason: '' }
  }
  const trimmed = raw.trim()
  if (!trimmed) {
    return {
      mode: 'structured',
      subtype,
      raw: '',
      data: createEmptyWorkbenchData(subtype),
      fallback: false,
      fallbackReason: '',
    }
  }
  if (!trimmed.startsWith('{')) {
    return {
      mode: 'plain-fallback',
      subtype,
      raw,
      data: createEmptyWorkbenchData(subtype),
      fallback: true,
      fallbackReason: 'legacy_plain_text',
    }
  }
  let parsed
  try {
    parsed = JSON.parse(trimmed)
  } catch {
    return {
      mode: 'plain-fallback',
      subtype,
      raw,
      data: createEmptyWorkbenchData(subtype),
      fallback: true,
      fallbackReason: 'invalid_json',
    }
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return {
      mode: 'plain-fallback',
      subtype,
      raw,
      data: createEmptyWorkbenchData(subtype),
      fallback: true,
      fallbackReason: 'unsupported_format',
    }
  }
  if (parsed.v !== WORKBENCH_VERSION || !parsed.data || typeof parsed.data !== 'object' || Array.isArray(parsed.data)) {
    return {
      mode: 'plain-fallback',
      subtype,
      raw,
      data: createEmptyWorkbenchData(subtype),
      fallback: true,
      fallbackReason: 'unsupported_format',
    }
  }
  if (parsed.subtype !== subtype) {
    return {
      mode: 'plain-fallback',
      subtype,
      raw,
      data: createEmptyWorkbenchData(subtype),
      fallback: true,
      fallbackReason: 'subtype_mismatch',
      sourceSubtype: typeof parsed.subtype === 'string' ? parsed.subtype : '',
    }
  }
  return {
    mode: 'structured',
    subtype,
    raw,
    data: normalizeStructuredData(subtype, parsed.data),
    fallback: false,
    fallbackReason: '',
  }
}

export function formatWorkbenchAnswerForDisplay(subtype, rawValue) {
  const parsed = parseWorkbenchAnswer(subtype, rawValue)
  if (!parsed.raw.trim()) return ''
  if (parsed.mode !== 'structured') return parsed.raw

  if (subtype === 'calculation') {
    const sections = []
    if (parsed.data.formula.trim()) sections.push(`【列式】\n${parsed.data.formula.trim()}`)
    const steps = parsed.data.steps.map((s) => s.trim()).filter(Boolean)
    steps.forEach((step, idx) => {
      sections.push(`【步骤 ${idx + 1}】\n${step}`)
    })
    if (parsed.data.result.trim()) sections.push(`【最终结果】\n${parsed.data.result.trim()}`)
    return sections.join('\n\n')
  }

  const fields = DISPLAY_LABELS[subtype] || []
  const sections = []
  for (const [key, label] of fields) {
    const content = asString(parsed.data[key]).trim()
    if (content) sections.push(`【${label}】\n${content}`)
  }
  return sections.join('\n\n')
}

/* ---------- 本地安全公式渲染 ---------- */

const MATH_SYMBOLS = {
  times: '×',
  div: '÷',
  cdot: '·',
  pm: '±',
  mp: '∓',
  le: '≤',
  leq: '≤',
  ge: '≥',
  geq: '≥',
  ne: '≠',
  neq: '≠',
  approx: '≈',
  equiv: '≡',
  infty: '∞',
  sum: '∑',
  prod: '∏',
  int: '∫',
  to: '→',
  rightarrow: '→',
  leftarrow: '←',
  Rightarrow: '⇒',
  Leftrightarrow: '⇔',
  in: '∈',
  notin: '∉',
  subset: '⊂',
  cup: '∪',
  cap: '∩',
  land: '∧',
  lor: '∨',
  neg: '¬',
  oplus: '⊕',
  ll: '≪',
  gg: '≫',
  log: 'log',
  ln: 'ln',
  sin: 'sin',
  cos: 'cos',
  tan: 'tan',
  max: 'max',
  min: 'min',
  mod: 'mod',
  alpha: 'α',
  beta: 'β',
  gamma: 'γ',
  delta: 'δ',
  epsilon: 'ε',
  theta: 'θ',
  lambda: 'λ',
  mu: 'μ',
  pi: 'π',
  rho: 'ρ',
  sigma: 'σ',
  tau: 'τ',
  phi: 'φ',
  omega: 'ω',
  Gamma: 'Γ',
  Delta: 'Δ',
  Theta: 'Θ',
  Lambda: 'Λ',
  Pi: 'Π',
  Sigma: 'Σ',
  Phi: 'Φ',
  Psi: 'Ψ',
  Omega: 'Ω',
}

function escapeHtml(text) {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function parseBracedGroup(src, startIndex) {
  if (src[startIndex] !== '{') return null
  let depth = 0
  let i = startIndex
  while (i < src.length) {
    const ch = src[i]
    if (ch === '\\' && i + 1 < src.length) {
      i += 2
      continue
    }
    if (ch === '{') depth += 1
    else if (ch === '}') {
      depth -= 1
      if (depth === 0) {
        return { content: src.slice(startIndex + 1, i), nextIndex: i + 1 }
      }
    }
    i += 1
  }
  return null
}

const MAX_FORMULA_DEPTH = 24

function renderFormulaSegment(src, depth = 0) {
  if (depth > MAX_FORMULA_DEPTH) return { ok: false, html: '' }
  let out = ''
  let i = 0
  while (i < src.length) {
    const ch = src[i]
    if (ch === '{') {
      const group = parseBracedGroup(src, i)
      if (!group) return { ok: false, html: '' }
      const inner = renderFormulaSegment(group.content, depth + 1)
      if (!inner.ok) return inner
      out += inner.html
      i = group.nextIndex
      continue
    }
    if (ch === '}') {
      return { ok: false, html: '' }
    }
    if (ch === '\\') {
      if (i + 1 >= src.length) return { ok: false, html: '' }
      const next = src[i + 1]
      if (next === '{' || next === '}' || next === '%' || next === '_') {
        out += escapeHtml(next)
        i += 2
        continue
      }
      const match = /^([A-Za-z]+)/.exec(src.slice(i + 1))
      if (!match) {
        out += escapeHtml(next)
        i += 2
        continue
      }
      const cmd = match[1]
      i += 1 + cmd.length
      if (cmd === 'frac') {
        while (i < src.length && src[i] === ' ') i += 1
        const numGroup = parseBracedGroup(src, i)
        if (!numGroup) return { ok: false, html: '' }
        i = numGroup.nextIndex
        while (i < src.length && src[i] === ' ') i += 1
        const denGroup = parseBracedGroup(src, i)
        if (!denGroup) return { ok: false, html: '' }
        i = denGroup.nextIndex
        const numHtml = renderFormulaSegment(numGroup.content, depth + 1)
        const denHtml = renderFormulaSegment(denGroup.content, depth + 1)
        if (!numHtml.ok || !denHtml.ok) return { ok: false, html: '' }
        out += `<span class="wb-frac"><span class="wb-frac-num">${numHtml.html}</span><span class="wb-frac-den">${denHtml.html}</span></span>`
        continue
      }
      if (cmd === 'sqrt') {
        while (i < src.length && src[i] === ' ') i += 1
        const bodyGroup = parseBracedGroup(src, i)
        if (!bodyGroup) return { ok: false, html: '' }
        i = bodyGroup.nextIndex
        const bodyHtml = renderFormulaSegment(bodyGroup.content, depth + 1)
        if (!bodyHtml.ok) return { ok: false, html: '' }
        out += `<span class="wb-sqrt"><span class="wb-sqrt-sign" aria-hidden="true">√</span><span class="wb-sqrt-body">${bodyHtml.html}</span></span>`
        continue
      }
      if (MATH_SYMBOLS[cmd]) {
        out += `<span class="wb-math-sym">${escapeHtml(MATH_SYMBOLS[cmd])}</span>`
        continue
      }
      // 未知命令按转义纯文本输出，不执行任何宏或扩展
      out += escapeHtml(`\\${cmd}`)
      continue
    }
    if (ch === '^' || ch === '_') {
      const tag = ch === '^' ? 'sup' : 'sub'
      i += 1
      if (i >= src.length) return { ok: false, html: '' }
      if (src[i] === '{') {
        const group = parseBracedGroup(src, i)
        if (!group) return { ok: false, html: '' }
        const inner = renderFormulaSegment(group.content, depth + 1)
        if (!inner.ok) return inner
        out += `<${tag}>${inner.html}</${tag}>`
        i = group.nextIndex
      } else {
        out += `<${tag}>${escapeHtml(src[i])}</${tag}>`
        i += 1
      }
      continue
    }
    out += escapeHtml(ch)
    i += 1
  }
  return { ok: true, html: out }
}

export function renderSafeFormula(input) {
  const raw = asString(input).trim()
  if (!raw) return { html: '', ok: true, fallbackText: '' }
  const result = renderFormulaSegment(raw)
  if (!result.ok) {
    return { html: escapeHtml(raw), ok: false, fallbackText: raw }
  }
  return { html: result.html, ok: true, fallbackText: raw }
}

/* ---------- 作用域隔离的草稿存储 ---------- */

function encodePart(value) {
  return encodeURIComponent(String(value ?? '').trim())
}

export function buildWorkbenchDraftKey(scope) {
  if (!scope || typeof scope !== 'object') return null
  const page = encodePart(scope.page)
  const account = encodePart(scope.account)
  const questionId = encodePart(scope.questionId)
  const revision = encodePart(scope.revision)
  if (!page || !account || !questionId || !revision) return null
  return `${DRAFT_KEY_PREFIX}:${page}:${account}:${questionId}:${revision}`
}

function defaultStorage() {
  try {
    return globalThis.localStorage || null
  } catch {
    return null
  }
}

export function loadDraft(storage, scope) {
  const key = buildWorkbenchDraftKey(scope)
  if (!key) return { ok: false, value: null, key: null, error: '草稿作用域信息不完整' }
  if (!storage || typeof storage.getItem !== 'function') {
    return { ok: false, value: null, key, error: '本地存储不可用' }
  }
  try {
    const value = storage.getItem(key)
    return { ok: true, value: typeof value === 'string' ? value : null, key, error: '' }
  } catch (err) {
    return { ok: false, value: null, key, error: err?.message || '读取本地草稿失败' }
  }
}

export function saveDraft(storage, scope, value) {
  const key = buildWorkbenchDraftKey(scope)
  if (!key) return { ok: false, key: null, error: '草稿作用域信息不完整' }
  if (!storage || typeof storage.setItem !== 'function') {
    return { ok: false, key, error: '本地存储不可用' }
  }
  const text = asString(value)
  if (text.length > MAX_WORKBENCH_TEXT_LENGTH) {
    return {
      ok: false,
      key,
      error: `草稿长度 ${text.length} 超出上限 ${MAX_WORKBENCH_TEXT_LENGTH} 字符`,
    }
  }
  try {
    if (!text) {
      if (typeof storage.removeItem === 'function') storage.removeItem(key)
    } else {
      storage.setItem(key, text)
    }
    return { ok: true, key, error: '' }
  } catch (err) {
    const isQuota = err?.name === 'QuotaExceededError'
    return {
      ok: false,
      key,
      error: isQuota ? '浏览器本地存储空间已满，草稿未保存' : err?.message || '保存本地草稿失败',
    }
  }
}

export function clearDraft(storage, scope) {
  const key = buildWorkbenchDraftKey(scope)
  if (!key) return { ok: false, key: null, error: '草稿作用域信息不完整' }
  if (!storage || typeof storage.removeItem !== 'function') {
    return { ok: false, key, error: '本地存储不可用' }
  }
  try {
    storage.removeItem(key)
    return { ok: true, key, error: '' }
  } catch (err) {
    return { ok: false, key, error: err?.message || '清除本地草稿失败' }
  }
}

export function createWorkbenchDraftStore(storage = defaultStorage()) {
  return {
    keyFor: buildWorkbenchDraftKey,
    loadDraft: (scope) => loadDraft(storage, scope),
    saveDraft: (scope, value) => saveDraft(storage, scope, value),
    clearDraft: (scope) => clearDraft(storage, scope),
  }
}

/* ---------- 题干代码块提取与题面附件引用 ---------- */

export function extractStemCodeBlocks(stem) {
  const source = asString(stem)
  if (!source) return []
  const blocks = []
  const regex = /```([A-Za-z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```/g
  let match
  while ((match = regex.exec(source)) !== null) {
    blocks.push({
      language: (match[1] || '').trim().toLowerCase(),
      code: match[2].replace(/\r?\n$/, ''),
    })
  }
  return blocks
}

export function getStemAttachmentRefs(question) {
  if (!question || typeof question !== 'object') return []
  const refs = []
  const seen = new Set()

  const addRef = (id, rawLabel) => {
    const label = asString(rawLabel).trim() || id
    const token = `[附件: ${label}]`
    if (seen.has(token)) return
    seen.add(token)
    refs.push({ id, label, token })
  }

  for (const list of [question.stem_attachments, question.attachments]) {
    if (!Array.isArray(list)) continue
    list.forEach((item, idx) => {
      if (!item || typeof item !== 'object') return
      if (item.placement && item.placement !== 'stem') return
      addRef(item.id || `att-${idx + 1}`, item.name || item.title || item.label || `附件 ${idx + 1}`)
    })
  }

  if (Array.isArray(question.images)) {
    let count = 0
    for (const img of question.images) {
      if (!img || typeof img !== 'object') continue
      if (img.placement !== 'stem') continue
      count += 1
      addRef(img.id || `img-${count}`, img.alt || img.name || `题面图片 ${count}`)
    }
  }

  if (Array.isArray(question.tables)) {
    let count = 0
    for (const tbl of question.tables) {
      if (typeof tbl === 'string') {
        if (!tbl.trim()) continue
        count += 1
        addRef(`tbl-${count}`, `题面表格 ${count}`)
      } else if (tbl && typeof tbl === 'object' && tbl.placement === 'stem') {
        if (!asString(tbl.markdown).trim()) continue
        count += 1
        addRef(tbl.id || `tbl-${count}`, tbl.title || `题面表格 ${count}`)
      }
    }
  }

  return refs
}
