import assert from 'node:assert/strict'
import test from 'node:test'

import { htmlToText, parseQuizText, stripCodeFence } from './htmlImport.js'

test('htmlToText 保留换行并解码实体', () => {
  const html = '<p>第一行</p><p>第二行<br>换行</p><p>&nbsp;A&amp;B &lt;x&gt;</p>'
  const text = htmlToText(html)
  assert.match(text, /第一行\n/)
  assert.match(text, /第二行\n换行/)
  assert.match(text, /A&B <x>/)
})

test('parseQuizText 解析单选与答案字母', () => {
  const { rows, skipped } = parseQuizText(`
    1. CSS 中用于绝对定位的值是？
    A. absolute
    B. float
    答案：A
    解析：position:absolute 才是绝对定位。
  `)
  assert.equal(skipped, 0)
  assert.equal(rows.length, 1)
  assert.equal(rows[0].type, 'single')
  assert.deepEqual(rows[0].answer_ids, ['A'])
  assert.equal(rows[0].options.length, 2)
  assert.equal(rows[0].options[0].text, 'absolute')
})

test('parseQuizText 识别多选标记与多个答案', () => {
  const { rows } = parseQuizText(`
    2、【多选】以下哪些是 HTTP 方法？
    A、GET
    B、POST
    C、TCP
    答案：A、B
  `)
  assert.equal(rows[0].type, 'multiple')
  assert.deepEqual(rows[0].answer_ids, ['A', 'B'])
  assert.equal(rows[0].stem.includes('【多选】'), false)
})

test('parseQuizText 判断题答案写作对错', () => {
  const { rows } = parseQuizText(`
    3. （判断）TCP 是面向连接的协议。
    A. 对
    B. 错
    答案：对
  `)
  assert.equal(rows[0].type, 'judgment')
  assert.deepEqual(rows[0].answer_ids, ['A'])
})

test('parseQuizText 无选项时按问答处理', () => {
  const { rows } = parseQuizText(`
    4. 简述三次握手的作用。
    答案：确认双方的收发能力都正常。
  `)
  assert.equal(rows[0].type, 'qa')
  assert.equal(rows[0].answer, '确认双方的收发能力都正常。')
})

test('parseQuizText 跳过无效块并统计', () => {
  const { rows, skipped } = parseQuizText(`
    1. 有选项但没答案的题？
    A. 甲
    B. 乙
    2. 正常的问答题
    答案：正常答案
  `)
  assert.equal(rows.length, 1)
  assert.equal(rows[0].stem, '正常的问答题')
  assert.equal(skipped, 1)
})

test('parseQuizText 选项文本换行时合并到上一行', () => {
  const { rows } = parseQuizText(`
    5. 下面哪个正确？
    A. 第一段
    继续的说明
    B. 另一个
    答案：A
  `)
  assert.equal(rows[0].options[0].text, '第一段 继续的说明')
})

test('判断题没有选项时自动补齐对错', () => {
  const { rows } = parseQuizText('1. 【判断】TCP 面向连接。\n答案：对')
  assert.equal(rows[0].type, 'judgment')
  assert.deepEqual(rows[0].answer_ids, ['A'])
  assert.equal(rows[0].options.length, 2)
})

test('纯文本中的比较表达式与多行答案保持完整', () => {
  const { rows } = parseQuizText('1. 解释 a < b && b > c\n答案：第一行\n第二行')
  assert.equal(rows[0].stem, '解释 a < b && b > c')
  assert.equal(rows[0].answer, '第一行\n第二行')
})

test('答案后的多行解析不串入题目或选项', () => {
  const { rows } = parseQuizText('1. 单选题\nA. 是\nB. 否\n答案：A\n解析：第一行\n这是解释的后续行')
  assert.equal(rows[0].options[1].text, '否')
  assert.deepEqual(rows[0].answer_ids, ['A'])
  assert.equal(rows[0].explanation, '第一行\n这是解释的后续行')
})

test('程序填空和编程题保留题型与参考答案', () => {
  const { rows } = parseQuizText('1. 【程序填空题】关键字 ____\n答案：go\n2. 【编程题】输出数字\n答案：fmt.Println(42)')
  assert.deepEqual(rows, [
    { type: 'fill', stem: '关键字 ____', answer: 'go' },
    { type: 'code', stem: '输出数字', answer: 'fmt.Println(42)' },
  ])
})

test('stripCodeFence 剥离整段 JSON 围栏', () => {
  const raw = '```json\n{"questions":[{"stem":"题干","answer":"答案"}]}\n```'
  assert.equal(stripCodeFence(raw), '{"questions":[{"stem":"题干","answer":"答案"}]}')
  assert.equal(JSON.parse(stripCodeFence(raw)).questions[0].stem, '题干')
})

test('stripCodeFence 不处理普通文本和未闭合围栏', () => {
  assert.equal(stripCodeFence(' 1. 题目\n答案：A '), '1. 题目\n答案：A')
  assert.equal(stripCodeFence('```json\n{"questions":[]}'), '```json\n{"questions":[]}')
})

test('parseQuizText 识别「正确答案：」与「参考答案：」', () => {
  const correct = parseQuizText('1. 题干\nA. 甲\nB. 乙\n正确答案：B')
  assert.equal(correct.rows[0].type, 'single')
  assert.deepEqual(correct.rows[0].answer_ids, ['B'])

  const reference = parseQuizText('2. 【判断】TCP 面向连接。\n参考答案：正确')
  assert.equal(reference.rows[0].type, 'judgment')
  assert.deepEqual(reference.rows[0].answer_ids, ['A'])
})

test('parseQuizText 不把英文答案拆成选项字母', () => {
  const { rows } = parseQuizText(`
    1. TCP 属于哪一层？
    A. UDP
    B. TCP
    C. 其他
    答案：TCP
  `)
  assert.equal(rows.length, 1)
  assert.deepEqual(rows[0].answer_ids, ['B'])
})

test('parseQuizText 支持 Markdown 列表、引用与加粗答案', () => {
  const { rows } = parseQuizText(`
    - 1. **CSS 中用于绝对定位的值是？**
      > A. absolute
      > B. float
    **答案：A**
  `)
  assert.equal(rows.length, 1)
  assert.equal(rows[0].type, 'single')
  assert.equal(rows[0].stem, 'CSS 中用于绝对定位的值是？')
  assert.deepEqual(rows[0].answer_ids, ['A'])
})

test('parseQuizText 保留题干代码围栏并原样保留围栏内行', () => {
  const { rows } = parseQuizText([
    '1. 下列选择器是什么？',
    '```css',
    '* { font-size: 38px; }',
    '```',
    'A. ID 选择器',
    'B. 通用选择器',
    '答案：B',
  ].join('\n'))
  assert.equal(rows[0].type, 'single')
  assert.equal(rows[0].stem, '下列选择器是什么？\n```css\n* { font-size: 38px; }\n```')
  assert.deepEqual(rows[0].answer_ids, ['B'])
})
