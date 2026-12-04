import assert from 'node:assert/strict'
import test from 'node:test'

import { defaultScope, normalizeScope, subjectsOfSchool } from './scope.js'

const taxonomy = {
  schools: [
    { id: 1, name: '默认学校' },
    { id: 2, name: '第二学校' },
    { id: 3, name: '空学校' },
  ],
  subjects: [
    { id: 10, name: '操作系统', school_id: 1 },
    { id: 20, name: '操作系统', school_id: 2 },
    { id: 21, name: '数据结构', school_id: 2 },
  ],
  terms: [
    { id: 11, subject_id: 10, name: '2026-2027-1' },
    { id: 22, subject_id: 20, name: '2026-2027-1' },
    { id: 23, subject_id: 21, name: '2026-2027-1' },
  ],
  phases: [
    { id: 12, term_id: 11, name: '期末' },
    { id: 24, term_id: 22, name: '期末' },
  ],
}

test('subjectsOfSchool 只返回该校科目', () => {
  assert.deepEqual(subjectsOfSchool(taxonomy, 2).map((s) => s.id), [20, 21])
  assert.deepEqual(subjectsOfSchool(taxonomy, 3), [])
})

test('旧 scope 无 school_id 时由科目推导', () => {
  const scope = normalizeScope(taxonomy, { subject_id: 20, term_id: 22, phase_id: 24 })
  assert.deepEqual(scope, { school_id: 2, subject_id: 20, term_id: 22, phase_id: 24 })
})

test('跨校、链断裂的 scope 被拒绝', () => {
  assert.equal(
    normalizeScope(taxonomy, { school_id: 1, subject_id: 20, term_id: 22, phase_id: 24 }),
    null,
  )
  assert.equal(
    normalizeScope(taxonomy, { school_id: 2, subject_id: 20, term_id: 11, phase_id: 24 }),
    null,
  )
  assert.equal(normalizeScope(taxonomy, null), null)
})

test('defaultScope 跳过无学期/无阶段的科目与空学校', () => {
  assert.deepEqual(defaultScope(taxonomy), {
    school_id: 1,
    subject_id: 10,
    term_id: 11,
    phase_id: 12,
  })
  assert.deepEqual(defaultScope({ schools: [], subjects: [], terms: [], phases: [] }), {
    school_id: null,
    subject_id: null,
    term_id: null,
    phase_id: null,
  })
})
