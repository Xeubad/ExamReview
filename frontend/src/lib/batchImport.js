/**
 * Bounded concurrency queue utilities for multi-file question bank analysis & upload.
 */

export const DEFAULT_IMPORT_CONCURRENCY = 3

/**
 * Normalize a FileList or iterable of File-like entries into a clean array.
 * @param {ArrayLike<File | null | undefined> | null | undefined} files
 * @returns {File[]}
 */
export function normalizeFileList(files) {
  if (!files) return []
  return Array.from(files).filter(Boolean)
}

/**
 * Execute an async worker across items with a bounded concurrency limit.
 * Preserves input order and isolates per-item failures so siblings keep running.
 *
 * @template T, R
 * @param {T[]} items
 * @param {(item: T, index: number) => Promise<R>} worker
 * @param {{ concurrency?: number, onItemUpdate?: (index: number, state: { status: string, result?: R, error?: string }) => void }} [options]
 * @returns {Promise<Array<{ status: 'done' | 'error', result?: R, error?: string }>>}
 */
export async function runConcurrentQueue(items, worker, options = {}) {
  const list = Array.isArray(items) ? items : []
  const limit = Math.max(1, Math.min(Number(options.concurrency) || DEFAULT_IMPORT_CONCURRENCY, list.length || 1))
  const onItemUpdate = typeof options.onItemUpdate === 'function' ? options.onItemUpdate : null
  const results = new Array(list.length)
  let nextIndex = 0

  async function runOne() {
    while (nextIndex < list.length) {
      const index = nextIndex
      nextIndex += 1
      onItemUpdate?.(index, { status: 'running' })
      try {
        const result = await worker(list[index], index)
        const state = { status: 'done', result }
        results[index] = state
        onItemUpdate?.(index, state)
      } catch (err) {
        const state = { status: 'error', error: err?.message || String(err) || '处理失败' }
        results[index] = state
        onItemUpdate?.(index, state)
      }
    }
  }

  const runners = []
  for (let i = 0; i < limit; i += 1) {
    runners.push(runOne())
  }
  await Promise.all(runners)
  return results
}

/**
 * Aggregate per-file status and question counts for a batch import task list.
 * @param {Array<{ status: string, result?: { imported?: number, skipped?: number, created?: number, updated?: number } | null }>} tasks
 */
export function summarizeBatchImport(tasks) {
  const summary = {
    total: 0,
    pending: 0,
    running: 0,
    done: 0,
    failed: 0,
    imported: 0,
    skipped: 0,
    created: 0,
    updated: 0,
  }
  for (const task of tasks || []) {
    summary.total += 1
    if (task.status === 'pending') summary.pending += 1
    else if (task.status === 'running' || task.status === 'previewing' || task.status === 'confirming') summary.running += 1
    else if (task.status === 'done' || task.status === 'confirmed' || task.status === 'ready') summary.done += 1
    else if (task.status === 'error') summary.failed += 1

    const res = task.result
    if (res && typeof res === 'object') {
      summary.imported += Number(res.imported || 0)
      summary.skipped += Number(res.skipped || 0)
      summary.created += Number(res.created || 0)
      summary.updated += Number(res.updated || 0)
    }
  }
  return summary
}

const PARSER_MODE_LABELS = {
  standard_v1: '标准题库 V1',
  structured_c: 'C 语言结构化',
  structured_db: '数据库结构化',
  structured_computer: '组成原理结构化',
  legacy: '通用解析',
}

const CONFIDENCE_LABELS = {
  high: '高置信',
  medium: '中置信',
  low: '低置信',
  none: '未识别',
}

export function parserModeLabel(mode) {
  return PARSER_MODE_LABELS[mode] || mode || '通用解析'
}

export function scopeConfidenceLabel(confidence) {
  return CONFIDENCE_LABELS[confidence] || '未识别'
}

/**
 * Aggregate pre-import analysis results across multiple analyzed files.
 */
export function summarizeAnalysisBatch(tasks) {
  const byType = {}
  const bySubtype = {}
  const detectedCourses = []
  const seenCourses = new Set()
  let totalFiles = 0
  let analyzedFiles = 0
  let failedFiles = 0
  let totalRows = 0
  let validCount = 0
  let invalidCount = 0
  let newCount = 0
  let duplicateCount = 0
  let intraDuplicateCount = 0

  for (const task of tasks || []) {
    totalFiles += 1
    if (task.status === 'error') {
      failedFiles += 1
      continue
    }
    const a = task.analysis
    if (!a) continue
    analyzedFiles += 1
    totalRows += Number(a.total_rows || 0)
    validCount += Number(a.valid_count ?? a.ready_count ?? 0)
    invalidCount += Number(a.invalid_count ?? a.blocked_count ?? 0)
    newCount += Number(a.new_count ?? a.ready_count ?? 0)
    duplicateCount += Number(a.duplicate_count ?? ((a.duplicate_exact_count || 0) + (a.duplicate_similar_count || 0)))
    intraDuplicateCount += Number(a.intra_duplicate_count || 0)
    for (const [k, v] of Object.entries(a.by_type || {})) {
      byType[k] = (byType[k] || 0) + Number(v || 0)
    }
    for (const [k, v] of Object.entries(a.by_subtype || {})) {
      bySubtype[k] = (bySubtype[k] || 0) + Number(v || 0)
    }
    const course = a.scope_detection?.detected?.course
    if (course && !seenCourses.has(course)) {
      seenCourses.add(course)
      detectedCourses.push(course)
    }
  }

  return {
    totalFiles,
    analyzedFiles,
    failedFiles,
    totalRows,
    validCount,
    invalidCount,
    newCount,
    duplicateCount,
    intraDuplicateCount,
    byType,
    bySubtype,
    detectedCourses,
  }
}
