import assert from 'node:assert/strict'
import test from 'node:test'

import { splitCodeAnswer, staticPreviewUnavailableReason } from './codePreview.js'

test('recognizes an HTML document without changing its source', () => {
  const html = '<!doctype html>\n<html><body><p>你好</p></body></html>'
  assert.deepEqual(splitCodeAnswer(html), { html, css: '' })
})

test('separates the stylesheet under a standalone filename heading', () => {
  const html = '<!doctype html>\n<html><body><div class="demo">示例</div></body></html>'
  const css = '.demo:hover { width: 300px; }'
  assert.deepEqual(splitCodeAnswer(`index.html\r\n${html}\r\n\r\nstyle.css\r\n${css}`), { html, css })
})

test('does not preview an empty answer, Go code, or HTML with a script', () => {
  for (const answer of ['', 'package main\nfunc main() {}', '<html><SCRIPT>console.log(1)</SCRIPT></html>']) {
    assert.equal(splitCodeAnswer(answer), null)
  }
})

test('staticPreviewUnavailableReason reports hint only for revealed non-previewable HTML/CSS answers', () => {
  const htmlQ = { type: 'code', subtype: 'programming', language: 'html', answer: '<div>片段</div>' }
  const cQ = { type: 'code', subtype: 'programming', language: 'c', answer: 'int main(){}' }
  assert.equal(staticPreviewUnavailableReason(htmlQ, false, null), '')
  assert.equal(staticPreviewUnavailableReason(htmlQ, true, { srcdoc: '...' }), '')
  assert.equal(staticPreviewUnavailableReason(cQ, true, null), '')
  assert.equal(staticPreviewUnavailableReason({ ...htmlQ, answer: '   ' }, true, null), '')
  assert.equal(
    staticPreviewUnavailableReason(htmlQ, true, null),
    '仅完整 HTML 文档（不含 <script>）支持静态预览',
  )
})
