import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { RouterLink } from 'vue-router'
import { MAIN_TYPES, TYPE_LABELS, getLanguageLabel, getSubtypeLabel, normalizeSubtype } from './lib/questionTypes.js'
import { imagesAt, tablesAt } from './lib/questionMedia.js'
import { formatWorkbenchAnswerForDisplay } from './lib/workbench.js'

test('错题卡片只显示一次参考答案，解析留在同一内容栏', async (t) => {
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
    const { default: view } = await vite.ssrLoadModule('/src/views/WrongView.vue')
    const { default: QuestionText } = await vite.ssrLoadModule('/src/components/QuestionText.vue')
    const { default: QuestionOptions } = await vite.ssrLoadModule('/src/components/QuestionOptions.vue')
    const { default: Pagination } = await vite.ssrLoadModule('/src/components/Pagination.vue')
    const app = createSSRApp({
      ...view,
      setup: () => ({
        QuestionText,
        QuestionOptions,
        Pagination,
        ScopePicker: { render: () => null },
        items: [
          { id: 1, type: 'qa', subtype: 'calculation', language: 'text', wrong_count: 1, stem: '示例题干', options: [],
            answer: '示例参考答案\n第二行', explanation: '示例解析',
            last_given_text: JSON.stringify({ v: 1, subtype: 'calculation', data: { formula: '2^{10}', steps: ['1024'], result: '1024' } }) },
          { id: 2, type: 'multiple', wrong_count: 1, stem: '选择题题干',
            options: [{ id: 'A', text: '第一个正确选项' }, { id: 'B', text: '错误选项' }, { id: 'C', text: '第二个正确选项' }],
            answer_ids: ['A', 'C'], answer: 'A. 第一个正确选项；C. 第二个正确选项', explanation: '',
            tables: [{ markdown: '| 答案表格 |\n| --- |\n| 内容 |', placement: 'answer' }] },
        ],
        mastered: true,
        summary: null,
        error: '',
        loading: false,
        busyId: null,
        type: '',
        subtype: '',
        allowedSubtypes: [],
        currentSubject: null,
        currentPhase: null,
        total: 2,
        offset: 0,
        PAGE_SIZE: 20,
        master: () => {},
        MAIN_TYPES,
        TYPE_LABELS,
        getSubtypeLabel,
        getLanguageLabel,
        formatLastGiven: (item) => item?.last_given_text
          ? formatWorkbenchAnswerForDisplay(item.type === 'fill' ? 'fill' : normalizeSubtype(item.type, item.subtype) || 'general', item.last_given_text)
          : '',
        imagesAt,
        tablesAt,
      }),
    })
    app.component('RouterLink', RouterLink)
    const html = await renderToString(app)
    assert.equal(html.split('示例参考答案').length - 1, 1, '答案不应在最近作答一栏重复')
    assert.match(html, /计算/, '应展示细分题型标签')
    assert.match(html, /答案<\/span>\s*<div[^>]*>\s*<div class="readable-text">[\s\S]*示例参考答案\s+第二行[\s\S]*<\/div>\s*<div class="readable-text">[\s\S]*示例解析[\s\S]*<\/div>\s*<\/div>/)
    assert.equal(html.split('第一个正确选项').length - 1, 1, '选择题答案只在选项中展示')
    assert.equal(html.split('class="option-flag">正确答案').length - 1, 2)
    assert.match(html, /答案表格/, '选择题的答案附件仍应显示在答案区域')
    assert.match(html, /上次作答/, '有历史作答文本时应显示上次作答')
    assert.match(html, /2\^\{10\}/, '结构化上次作答应格式化展示')
    assert.equal(html.split('上次作答').length - 1, 1, '无历史作答文本的题目不应显示上次作答')
  } finally {
    await vite.close()
  }
})
