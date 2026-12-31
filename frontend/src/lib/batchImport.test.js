import assert from 'node:assert/strict'
import test from 'node:test'

import {
  DEFAULT_IMPORT_CONCURRENCY,
  normalizeFileList,
  runConcurrentQueue,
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
