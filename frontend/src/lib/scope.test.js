import assert from 'node:assert/strict'
import test from 'node:test'

import {
  branchesOfCourse,
  branchLabel,
  classesOfSchool,
  coursesOfYear,
  defaultScope,
  normalizeScope,
  phasesOfBranch,
  richest,
  scopeWithin,
  yearsOfSchool,
} from './scope.js'

const taxonomy = {
  schools: [
    { id: 1, name: '默认学校' },
    { id: 2, name: '第二学校' },
    { id: 3, name: '空学校' },
  ],
  classes: [{ id: 50, school_id: 2, name: '一班' }],
  years: [
    { id: 11, name: '2026-2027', school_id: 1, question_count: 0 },
    { id: 21, name: '2026-2027', school_id: 2, question_count: 50 },
  ],
  courses: [
    { id: 12, name: '操作系统', year_id: 11, question_count: 0 },
    { id: 22, name: '操作系统', year_id: 21, question_count: 50 },
    { id: 23, name: '数据结构', year_id: 21, question_count: 0 },
  ],
  branches: [
    { id: 13, course_id: 12, class_id: null, class_name: null, question_count: 0 },
    { id: 24, course_id: 22, class_id: null, class_name: null, question_count: 20 },
    { id: 25, course_id: 22, class_id: 50, class_name: '一班', question_count: 30 },
  ],
  phases: [
    { id: 14, branch_id: 13, name: '期末', question_count: 0 },
    { id: 26, branch_id: 24, name: '期中', question_count: 8 },
    { id: 27, branch_id: 24, name: '期末', question_count: 12 },
    { id: 28, branch_id: 25, name: '期末', question_count: 30 },
  ],
}

test('按层级过滤节点', () => {
  assert.deepEqual(yearsOfSchool(taxonomy, 2).map((item) => item.id), [21])
  assert.deepEqual(coursesOfYear(taxonomy, 21).map((item) => item.id), [22, 23])
  assert.deepEqual(branchesOfCourse(taxonomy, 22).map((item) => item.id), [24, 25])
  assert.deepEqual(phasesOfBranch(taxonomy, 24).map((item) => item.id), [26, 27])
  assert.deepEqual(classesOfSchool(taxonomy, 2).map((item) => item.id), [50])
  assert.deepEqual(yearsOfSchool(taxonomy, 3), [])
  assert.deepEqual(phasesOfBranch(taxonomy, 999), [])
})

test('公共题库与班级分支的名称', () => {
  assert.equal(branchLabel({ id: 1, class_name: null }), '公共题库')
  assert.equal(branchLabel({ id: 2, class_name: '一班' }), '一班')
  assert.equal(branchLabel(null), '公共题库')
})

test('同级里优先有题目的，题量相同保持原顺序', () => {
  assert.equal(richest([]), null)
  assert.equal(richest([{ id: 1 }, { id: 2 }]).id, 1)
  assert.equal(richest([{ id: 1, question_count: 0 }, { id: 2, question_count: 5 }]).id, 2)
  assert.equal(richest([{ id: 1, question_count: 5 }, { id: 2, question_count: 5 }]).id, 1)
})

test('scopeWithin 保留有效下级并补齐缺失层级', () => {
  assert.deepEqual(scopeWithin(taxonomy, { school_id: 2, branch_id: 25, phase_id: 28 }), {
    school_id: 2, year_id: 21, course_id: 22, branch_id: 25, phase_id: 28,
  })
  assert.deepEqual(scopeWithin(taxonomy, { school_id: 2 }), {
    school_id: 2, year_id: 21, course_id: 22, branch_id: 25, phase_id: 28,
  })
  assert.deepEqual(scopeWithin(taxonomy, { school_id: 3 }), {
    school_id: 3, year_id: null, course_id: null, branch_id: null, phase_id: null,
  })
  assert.deepEqual(scopeWithin(taxonomy, {}), {
    school_id: null, year_id: null, course_id: null, branch_id: null, phase_id: null,
  })
})

test('normalizeScope 接受自洽范围并从下级反推上级', () => {
  assert.deepEqual(normalizeScope(taxonomy, {
    school_id: 2, year_id: 21, course_id: 22, branch_id: 25, phase_id: 28,
  }), {
    school_id: 2, year_id: 21, course_id: 22, branch_id: 25, phase_id: 28,
  })
  assert.deepEqual(normalizeScope(taxonomy, {
    school_id: 2, branch_id: 25, phase_id: 28,
  }), {
    school_id: 2, year_id: 21, course_id: 22, branch_id: 25, phase_id: 28,
  })
  assert.deepEqual(normalizeScope(taxonomy, {
    school_id: 2, phase_id: 27,
  }), {
    school_id: 2, year_id: 21, course_id: 22, branch_id: 24, phase_id: 27,
  })
})

test('跨校、链断裂或已删除的 scope 被拒绝', () => {
  assert.equal(normalizeScope(taxonomy, { school_id: 1, year_id: 11, course_id: 12, branch_id: 24, phase_id: 27 }), null)
  assert.equal(normalizeScope(taxonomy, { school_id: 2, year_id: 11, course_id: 12, branch_id: 13, phase_id: 14 }), null)
  assert.equal(normalizeScope(taxonomy, { school_id: 2, year_id: 21, course_id: 22, branch_id: 13, phase_id: 14 }), null)
  assert.equal(normalizeScope(taxonomy, { school_id: 2, year_id: 21, course_id: 22, branch_id: 24, phase_id: 28 }), null)
  assert.equal(normalizeScope(taxonomy, { school_id: 999 }), null)
  assert.equal(normalizeScope(taxonomy, null), null)
})

test('defaultScope 选题目最多的范围，空题库回退第一个学校', () => {
  const bank = {
    schools: [{ id: 1, name: '默认学校', question_count: 292 }],
    years: [{ id: 1, name: '2026-2027', school_id: 1, question_count: 292 }],
    courses: [
      { id: 2, name: '空课程', year_id: 1, question_count: 0 },
      { id: 3, name: '有题课程', year_id: 1, question_count: 292 },
    ],
    branches: [
      { id: 4, course_id: 2, class_id: null, question_count: 0 },
      { id: 5, course_id: 3, class_id: null, question_count: 292 },
    ],
    phases: [
      { id: 6, branch_id: 4, name: '期中', question_count: 0 },
      { id: 7, branch_id: 5, name: '期中', question_count: 67 },
      { id: 8, branch_id: 5, name: '期末', question_count: 225 },
    ],
  }
  assert.deepEqual(defaultScope(bank), {
    school_id: 1, year_id: 1, course_id: 3, branch_id: 5, phase_id: 8,
  })
  assert.deepEqual(defaultScope({ schools: [], years: [], courses: [], branches: [], phases: [], classes: [] }), {
    school_id: null, year_id: null, course_id: null, branch_id: null, phase_id: null,
  })
})
