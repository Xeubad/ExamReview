import test from 'node:test'
import assert from 'node:assert/strict'
import { hasAnswerContent, imagesAt, parseTableMarkdown, tablesAt } from './questionMedia.js'

test('按位置与选项筛选图片，忽略非法元数据', () => {
  const images = [
    { id: 'a'.repeat(64), placement: 'stem' },
    { id: 'b'.repeat(64), placement: 'option', option_id: 'A' },
    { id: 'c'.repeat(64), placement: 'option', option_id: 'B' },
    { id: 'd'.repeat(64), placement: 'answer' },
    null,
    { id: 'e'.repeat(64), placement: 'unknown' },
  ]
  assert.deepEqual(imagesAt(images, 'stem').map((item) => item.id), ['a'.repeat(64)])
  assert.deepEqual(imagesAt(images, 'option', 'B').map((item) => item.id), ['c'.repeat(64)])
  assert.deepEqual(imagesAt(images, 'answer').map((item) => item.id), ['d'.repeat(64)])
  assert.deepEqual(imagesAt(images, 'explanation'), [])
  assert.deepEqual(imagesAt(null, 'stem'), [])
})

test('表格按题干/答案/解析筛选并兼容旧字符串格式', () => {
  const tables = [
    '| A | B |\n| --- | --- |\n| 1 | 2 |',
    { markdown: '| X |\n|---|\n| 1 |', placement: 'answer' },
    { markdown: '| Y |\n|---|\n| 2 |', placement: 'explanation' },
    { markdown: '   ', placement: 'stem' },
  ]
  assert.equal(tablesAt(tables, 'stem').length, 1)
  assert.equal(tablesAt(tables, 'answer')[0].markdown, '| X |\n|---|\n| 1 |')
  assert.equal(tablesAt(tables, 'explanation')[0].placement, 'explanation')
  assert.deepEqual(tablesAt(null, 'stem'), [])
})

test('Markdown 表格解析转义竖线且保留原始文本作安全回退', () => {
  const parsed = parseTableMarkdown('| 名称 | 说明 |\n| :--- | ---: |\n| a\\|b | <script>alert(1)</script> |\n| c | |')
  assert.equal(parsed.isTable, true)
  assert.deepEqual(parsed.headers, ['名称', '说明'])
  assert.deepEqual(parsed.rows, [
    ['a|b', '<script>alert(1)</script>'],
    ['c', ''],
  ])
  const plain = parseTableMarkdown('<img src=x onerror=alert(1)>')
  assert.deepEqual(plain, { isTable: false, headers: [], rows: [], fallback: '<img src=x onerror=alert(1)>' })
})

test('识别主观题答案文本或答案/解析附件是否已存在', () => {
  assert.equal(hasAnswerContent({ answer: '答案', images: [], tables: [] }), true)
  assert.equal(hasAnswerContent({ answer: '', explanation: '教材解析', images: [], tables: [] }), false)
  assert.equal(hasAnswerContent({ answer: '', images: [{ id: 'a'.repeat(64), placement: 'answer' }], tables: [] }), true)
  assert.equal(hasAnswerContent({ answer: '', images: [], tables: [{ markdown: '| A |\n|---|\n| 1 |', placement: 'explanation' }] }), true)
  assert.equal(hasAnswerContent({ answer: '  ', images: [{ id: 'a'.repeat(64), placement: 'stem' }], tables: [] }), false)
})
