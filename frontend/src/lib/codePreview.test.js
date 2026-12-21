import assert from 'node:assert/strict'
import test from 'node:test'

import { splitCodeAnswer } from './codePreview.js'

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
