import assert from 'node:assert/strict'
import test from 'node:test'

import {
  DEFAULT_IMPORT_CONCURRENCY,
  normalizeFileList,
  parserModeLabel,
  runConcurrentQueue,
  scopeConfidenceLabel,
  summarizeAnalysisBatch,
  summarizeBatchImport,
} from './batchImport.js'

test('normalizeFileList filters empty entries and converts array-like FileList', () => {
  const f1 = { name: 'a.json' }
  const f2 = { name: 'b.csv' }
  assert.deepEqual(normalizeFileList([f1, null, undefined, f2]), [f1, f2])
  assert.deepEqual(normalizeFileList(null), [])
})

test('runConcurrentQueue respects concurrency cap and preserves item order', async () => {
  assert.equal(DEFAULT_IMPORT_CONCURRENCY, 3)
  let inFlight = 0
  let maxInFlight = 0
  const transitions = []
  const items = [40, 10, 30, 5, 20, 15]

  const results = await runConcurrentQueue(
    items,
    async (ms) => {
      inFlight += 1
      maxInFlight = Math.max(maxInFlight, inFlight)
      await new Promise((r) => setTimeout(r, ms))
      inFlight -= 1
      return ms * 2
    },
    {
      concurrency: 2,
      onItemUpdate: (idx, state) => transitions.push({ idx, status: state.status }),
    },
  )

  assert.equal(maxInFlight, 2)
  assert.deepEqual(
    results.map((r) => r.result),
    [80, 20, 60, 10, 40, 30],
  )
  assert.ok(results.every((r) => r.status === 'done'))
  assert.ok(transitions.some((t) => t.status === 'running'))
  assert.equal(transitions.filter((t) => t.status === 'done').length, items.length)
})

test('runConcurrentQueue isolates item errors without stopping sibling tasks', async () => {
  const results = await runConcurrentQueue(
    ['ok1', 'bad', 'ok2'],
    async (val) => {
      if (val === 'bad') throw new Error('解析失败')
      return { imported: 2, skipped: 1 }
    },
    { concurrency: 2 },
  )

  assert.equal(results[0].status, 'done')
  assert.equal(results[1].status, 'error')
  assert.equal(results[1].error, '解析失败')
  assert.equal(results[2].status, 'done')
})

test('summarizeBatchImport aggregates status and import counts', () => {
  const summary = summarizeBatchImport([
    { status: 'done', result: { imported: 5, skipped: 2, created: 1, updated: 0 } },
    { status: 'done', result: { imported: 3, skipped: 0, created: 0, updated: 1 } },
    { status: 'error', error: 'boom' },
    { status: 'running' },
    { status: 'pending' },
  ])
  assert.deepEqual(summary, {
    total: 5,
    pending: 1,
    running: 1,
    done: 2,
    failed: 1,
    imported: 8,
    skipped: 2,
    created: 1,
    updated: 1,
  })
})

test('summarizeAnalysisBatch aggregates counts, types, and detected courses', () => {
  assert.equal(parserModeLabel('standard_v1'), '标准题库 V1')
  assert.equal(scopeConfidenceLabel('high'), '高置信')
  const agg = summarizeAnalysisBatch([
    {
      status: 'analyzed',
      analysis: {
        total_rows: 10,
        valid_count: 9,
        invalid_count: 1,
        new_count: 7,
        duplicate_count: 1,
        intra_duplicate_count: 1,
        by_type: { single: 5, qa: 4 },
        by_subtype: { calculation: 2 },
        scope_detection: { detected: { course: '计算机组成原理' } },
      },
    },
    {
      status: 'analyzed',
      analysis: {
        total_rows: 5,
        valid_count: 5,
        invalid_count: 0,
        new_count: 5,
        duplicate_count: 0,
        intra_duplicate_count: 0,
        by_type: { qa: 5 },
        by_subtype: { sql_query: 3 },
        scope_detection: { detected: { course: '数据库原理及应用' } },
      },
    },
    { status: 'error', error: 'bad file' },
  ])
  assert.equal(agg.totalFiles, 3)
  assert.equal(agg.analyzedFiles, 2)
  assert.equal(agg.failedFiles, 1)
  assert.equal(agg.totalRows, 15)
  assert.equal(agg.newCount, 12)
  assert.equal(agg.duplicateCount, 1)
  assert.equal(agg.intraDuplicateCount, 1)
  assert.equal(agg.invalidCount, 1)
  assert.deepEqual(agg.byType, { single: 5, qa: 9 })
  assert.deepEqual(agg.bySubtype, { calculation: 2, sql_query: 3 })
  assert.deepEqual(agg.detectedCourses, ['计算机组成原理', '数据库原理及应用'])
})
