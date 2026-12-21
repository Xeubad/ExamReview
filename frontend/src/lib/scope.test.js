import assert from 'node:assert/strict'
import test from 'node:test'

import { defaultScope, normalizeScope, richest, scopeOfBranch, scopeOfSubject, subjectsInTerms, subjectsOfSchool, termNames } from './scope.js'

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

test('班级和公共题库的同名学期与科目不混在一起', () => {
  const bank = {
    ...taxonomy,
    classes: [{ id: 50, school_id: 2 }, { id: 51, school_id: 2 }],
    subjects: [...taxonomy.subjects, { id: 52, school_id: 2, class_id: 50, name: '操作系统' }],
    terms: [...taxonomy.terms, { id: 53, subject_id: 52, name: '2026-2027-1', question_count: 100 }],
  }
  assert.deepEqual(termNames(bank, 2), [{ name: '2026-2027-1', question_count: 0 }])
  assert.deepEqual(termNames(bank, 2, 50), [{ name: '2026-2027-1', question_count: 100 }])
  assert.deepEqual(subjectsInTerms(bank, 2, ['2026-2027-1'], 50).map((s) => s.id), [52])
  const empty = { school_id: 2, class_id: 51, subject_id: null, term_id: null, phase_id: null }
  assert.deepEqual(scopeOfBranch(bank, 2, 51), empty)
  assert.deepEqual(normalizeScope(bank, empty), empty)
  assert.equal(normalizeScope(bank, { school_id: 2, class_id: 50, subject_id: 20, term_id: 22, phase_id: 24 }), null)
})

test('subjectsOfSchool 只返回该校科目', () => {
  assert.deepEqual(subjectsOfSchool(taxonomy, 2).map((s) => s.id), [20, 21])
  assert.deepEqual(subjectsOfSchool(taxonomy, 3), [])
})

test('旧 scope 无 school_id 时由科目推导', () => {
  const scope = normalizeScope(taxonomy, { subject_id: 20, term_id: 22, phase_id: 24 })
  assert.deepEqual(scope, { school_id: 2, class_id: null, subject_id: 20, term_id: 22, phase_id: 24 })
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
    class_id: null,
    subject_id: 10,
    term_id: 11,
    phase_id: 12,
  })
  assert.deepEqual(defaultScope({ schools: [], subjects: [], terms: [], phases: [] }), {
    school_id: null,
    class_id: null,
    subject_id: null,
    term_id: null,
    phase_id: null,
  })
})

test('richest 同题量时保持原顺序', () => {
  assert.equal(richest([]), null)
  assert.equal(richest([{ id: 1 }, { id: 2 }]).id, 1)
  assert.equal(richest([{ id: 1, question_count: 0 }, { id: 2, question_count: 5 }]).id, 2)
})

test('默认范围与切换科目都落在有题目的学期和阶段上', () => {
  const bank = {
    schools: [{ id: 1, name: '默认学校', question_count: 292 }],
    subjects: [
      { id: 1, name: '空科目', school_id: 1, question_count: 0 },
      { id: 2, name: '有题科目', school_id: 1, question_count: 292 },
    ],
    terms: [
      { id: 1, subject_id: 1, name: '2026-2027-1', question_count: 0 },
      { id: 2, subject_id: 2, name: '未指定学期', question_count: 0 },
      { id: 3, subject_id: 2, name: '2026-2027-1', question_count: 292 },
    ],
    phases: [
      { id: 1, term_id: 1, name: '期中', question_count: 0 },
      { id: 2, term_id: 3, name: '期中', question_count: 67 },
      { id: 3, term_id: 3, name: '期末', question_count: 225 },
    ],
  }
  assert.deepEqual(defaultScope(bank), {
    school_id: 1,
    class_id: null,
    subject_id: 2,
    term_id: 3,
    phase_id: 3,
  })
  assert.deepEqual(scopeOfSubject(bank, bank.subjects[1]), {
    school_id: 1,
    class_id: null,
    subject_id: 2,
    term_id: 3,
    phase_id: 3,
  })
  assert.deepEqual(scopeOfSubject(bank, bank.subjects[0]), {
    school_id: 1,
    class_id: null,
    subject_id: 1,
    term_id: 1,
    phase_id: 1,
  })
})

const termBank = {
  schools: [{ id: 1, name: '默认学校', question_count: 300 }],
  subjects: [
    { id: 1, name: '操作系统', school_id: 1, question_count: 200 },
    { id: 2, name: '数据结构', school_id: 1, question_count: 100 },
  ],
  terms: [
    { id: 1, subject_id: 1, name: '上学期', question_count: 120 },
    { id: 2, subject_id: 1, name: '下学期', question_count: 80 },
    { id: 3, subject_id: 2, name: '下学期', question_count: 100 },
  ],
  phases: [
    { id: 1, term_id: 1, name: '期末', question_count: 120 },
    { id: 2, term_id: 2, name: '期末', question_count: 80 },
    { id: 3, term_id: 3, name: '期末', question_count: 100 },
  ],
}

test('学期复选框按学期名去重并累加题量', () => {
  assert.deepEqual(termNames(termBank, 1), [
    { name: '上学期', question_count: 120 },
    { name: '下学期', question_count: 180 },
  ])
  assert.deepEqual(termNames(termBank, 99), [])
})

test('勾选学期只筛科目，一个都不勾就是全部', () => {
  const ids = (names) => subjectsInTerms(termBank, 1, names).map((s) => s.id)
  assert.deepEqual(ids([]), [1, 2])
  assert.deepEqual(ids(['上学期']), [1])
  assert.deepEqual(ids(['下学期']), [1, 2])
  assert.deepEqual(ids(['上学期', '下学期']), [1, 2])
  assert.deepEqual(ids(['不存在的学期']), [])
})

test('选科目时学期跟着勾选项走', () => {
  const os = termBank.subjects[0]
  assert.deepEqual(scopeOfSubject(termBank, os, ['下学期']), {
    school_id: 1,
    class_id: null,
    subject_id: 1,
    term_id: 2,
    phase_id: 2,
  })
  assert.deepEqual(scopeOfSubject(termBank, os, ['上学期', '下学期']), {
    school_id: 1,
    class_id: null,
    subject_id: 1,
    term_id: 1,
    phase_id: 1,
  })
  // 勾的学期这门课没有：退回它自己题量最多的学期
  assert.deepEqual(scopeOfSubject(termBank, termBank.subjects[1], ['上学期']), {
    school_id: 1,
    class_id: null,
    subject_id: 2,
    term_id: 3,
    phase_id: 3,
  })
})
