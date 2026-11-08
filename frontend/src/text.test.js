import test from 'node:test'
import assert from 'node:assert/strict'
import { highlightText, parseText } from './text.js'

test('中文和英文关键词高亮时保留原文及全部命中', () => {
  assert.deepEqual(highlightText('Go 指针与 go 指针', '指针 GO'), [
    { text: 'Go', match: true }, { text: ' ', match: false },
    { text: '指针', match: true }, { text: '与 ', match: false },
    { text: 'go', match: true }, { text: ' ', match: false },
    { text: '指针', match: true },
  ])
})

test('正则特殊字符按原文匹配，不扩大或破坏高亮', () => {
  assert.deepEqual(highlightText('a[0] 与 a0、.* 和 *p', 'a[0] .* *p'), [
    { text: 'a[0]', match: true }, { text: ' 与 a0、', match: false },
    { text: '.*', match: true }, { text: ' 和 ', match: false },
    { text: '*p', match: true },
  ])
})

test('重叠及重复关键词优先突出完整的长词', () => {
  assert.deepEqual(highlightText('goroutine go', 'go goroutine go'), [
    { text: 'goroutine', match: true }, { text: ' ', match: false },
    { text: 'go', match: true },
  ])
})

test('空查询和没有命中时保持文本', () => {
  assert.deepEqual(highlightText('你好\n world', '  '), [{ text: '你好\n world', match: false }])
  assert.deepEqual(highlightText('你好', 'abc'), [{ text: '你好', match: false }])
})

test('区分正文、行内代码与代码块，保留代码中的缩进和反引号', () => {
  assert.deepEqual(parseText('运行 `fmt.Println`：\n```go\nif ok {\n    fmt.Println(`hi`)\n}\n```\n结果'), [
    { type: 'text', text: '运行 ' }, { type: 'inline', text: 'fmt.Println' },
    { type: 'text', text: '：\n' },
    { type: 'code', text: 'if ok {\n    fmt.Println(`hi`)\n}\n' },
    { type: 'text', text: '\n结果' },
  ])
})

test('HTML 按文本保留，未闭合代码围栏也不能丢内容', () => {
  const html = '<img src=x onerror=alert(1)> <script>alert(1)</script>'
  assert.deepEqual(parseText(html), [{ type: 'text', text: html }])
  const unfinished = '示例\n```go\nvar a = 1'
  assert.deepEqual(parseText(unfinished), [{ type: 'text', text: unfinished }])
})
