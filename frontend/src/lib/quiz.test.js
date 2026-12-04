import assert from 'node:assert/strict'
import test from 'node:test'

import {
  accuracy,
  answerText,
  formatDuration,
  gradeAnswer,
  sameIds,
  shorten,
  shuffle,
  stateBadges,
  todayBreakdown,
} from './quiz.js'

const single = {
  type: 'single',
  options: [
    { id: 'A', text: '绝对定位' },
    { id: 'B', text: '浮动' },
  ],
  answer_ids: ['A'],
}

const multiple = {
  type: 'multiple',
  options: [
    { id: 'A', text: 'GET' },
    { id: 'B', text: 'POST' },
    { id: 'C', text: 'TCP' },
  ],
  answer_ids: ['A', 'B'],
}

test('sameIds 忽略顺序与重复', () => {
  assert.equal(sameIds(['B', 'A'], ['A', 'B']), true)
  assert.equal(sameIds(['A', 'A'], ['A']), true)
  assert.equal(sameIds(['A'], ['A', 'B']), false)
  assert.equal(sameIds([], []), true)
})

test('gradeAnswer 单选与多选', () => {
  assert.equal(gradeAnswer(single, ['A']), true)
  assert.equal(gradeAnswer(single, ['A', 'B']), false)
  assert.equal(gradeAnswer(multiple, ['B', 'A']), true)
  assert.equal(gradeAnswer(multiple, ['A']), false)
  assert.equal(gradeAnswer({ type: 'qa', answer: 'x' }, []), null)
})

test('formatDuration 补零并按分钟换算', () => {
  assert.equal(formatDuration(0), '00:00')
  assert.equal(formatDuration(65), '01:05')
  assert.equal(formatDuration(3599), '59:59')
  assert.equal(formatDuration('120'), '02:00')
})

test('accuracy 保留一位小数', () => {
  assert.equal(accuracy(1, 3), 33.3)
  assert.equal(accuracy(0, 0), 0)
  assert.equal(accuracy(5, 5), 100)
})

test('answerText 组装选项答案，问答题返回原文', () => {
  assert.equal(answerText(multiple), 'A. GET；B. POST')
  assert.equal(answerText({ type: 'qa', answer: '原始答案' }), '原始答案')
})

test('shorten 压缩空白并截断', () => {
  assert.equal(shorten('  多个   空格\n换行  '), '多个 空格 换行')
  assert.equal(shorten('一二三四五六', 3), '一二三…')
})

test('shuffle 不修改原数组且元素齐全', () => {
  const source = [1, 2, 3, 4, 5]
  const result = shuffle(source)
  assert.deepEqual(source, [1, 2, 3, 4, 5])
  assert.deepEqual([...result].sort(), [1, 2, 3, 4, 5])
})

test('stateBadges 按优先级给出学习状态', () => {
  assert.deepEqual(stateBadges(null), [{ key: 'unreviewed', label: '没背过' }])
  assert.deepEqual(stateBadges({ attempts: 0, known: null, flagged: false }), [
    { key: 'unreviewed', label: '没背过' },
  ])
  assert.deepEqual(stateBadges({ known: true, flagged: false }), [{ key: 'known', label: '会' }])
  assert.deepEqual(stateBadges({ known: false, flagged: true }), [
    { key: 'flagged', label: '有疑问' },
    { key: 'unknown', label: '不会' },
  ])
  assert.deepEqual(stateBadges({ known: true, flagged: false, wrong: 2, mastered: false }), [
    { key: 'wrong', label: '错 2 次' },
    { key: 'known', label: '会' },
  ])
  assert.deepEqual(stateBadges({ known: null, flagged: false, wrong: 1, mastered: true }), [
    { key: 'mastered', label: '已掌握' },
  ])
})

test('todayBreakdown 讲清今日任务构成', () => {
  assert.equal(todayBreakdown(null), '')
  assert.equal(
    todayBreakdown({ wrong_open: 2, unknown: 1, unreviewed: 5 }),
    '错题未掌握 2 · 背过不会 1 · 没背过 5',
  )
  assert.equal(todayBreakdown({ wrong_open: 0, unknown: 0, unreviewed: 0 }), '本范围已全部背过一遍')
})
