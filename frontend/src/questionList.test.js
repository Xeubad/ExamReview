import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'

test('隐藏答案时题目列表不渲染答案与解析的图文附件', async (t) => {
  const storage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null } })
  t.after(() => {
    if (storage) Object.defineProperty(globalThis, 'localStorage', storage)
    else delete globalThis.localStorage
  })
  const vite = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)),
    server: { middlewareMode: true, ws: false, watch: null },
    appType: 'custom',
  })
  try {
    const { default: QuestionList } = await vite.ssrLoadModule('/src/components/QuestionList.vue')
    const item = {
      id: 1,
      type: 'qa',
      stem: '示例题干',
      answer: '示例参考答案',
      explanation: '示例解析',
      options: [],
      images: [
        { id: 'a'.repeat(64), placement: 'stem', alt: '题干图' },
        { id: 'b'.repeat(64), placement: 'answer', alt: '答案图' },
        { id: 'c'.repeat(64), placement: 'explanation', alt: '解析图' },
      ],
      tables: [
        { markdown: '| 题干表 |\n| --- |\n| 内容 |', placement: 'stem' },
        { markdown: '| 答案表 |\n| --- |\n| 内容 |', placement: 'answer' },
        { markdown: '| 解析表 |\n| --- |\n| 内容 |', placement: 'explanation' },
      ],
    }

    const hidden = await renderToString(createSSRApp(QuestionList, {
      hideAnswers: true,
      items: [item],
    }))
    assert.match(hidden, /示例题干/)
    assert.match(hidden, /题干表/)
    assert.doesNotMatch(hidden, /示例参考答案|示例解析|答案表|解析表/)
    assert.doesNotMatch(hidden, /class="answer"/)

    const shown = await renderToString(createSSRApp(QuestionList, {
      hideAnswers: false,
      items: [item],
    }))
    assert.match(shown, /示例参考答案/)
    assert.match(shown, /示例解析/)
    assert.match(shown, /答案表/)
    assert.match(shown, /解析表/)
  } finally {
    await vite.close()
  }
})
