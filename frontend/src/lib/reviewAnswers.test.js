import assert from 'node:assert/strict'
import test from 'node:test'
import { matchesFillAnswer, reviewPresentation } from './reviewAnswers.js'

const aiMarker = '原文档未提供该题答案，此答案为 AI 推导，需核对；请以教材和老师要求为准。'
const noteMarker = '原文档「重点知识点」条目，原文未附参考答案，未自行编造。'
const exerciseMarker = '原文档「综合题」条目，原文未附参考答案，未自行编造。'

test('题型而非题库名称决定输入方式，多行填空可完整作答并自评', () => {
  const cases = [
    [{ type: 'judgment', options: [{ id: 'A', text: '对' }] }, 'choice'],
    [{ type: 'fill', answer: '  submit\n' }, 'fill'],
    [{ type: 'fill', answer: '第一空\n第二空' }, 'open'],
    [{ type: 'qa', answer: '用自己的话解释即可' }, 'open'],
    [{ type: 'code', answer: 'return true;' }, 'open'],
  ]
  for (const [card, expected] of cases) assert.equal(reviewPresentation(card).kind, expected)
})

test('明确的来源标记与占位答案一起出现时才识别为知识点或教材练习', () => {
  assert.equal(reviewPresentation({
    type: 'qa', explanation: noteMarker,
    answer: '原文档仅列出此条重点知识点，未提供问答题目与参考答案；请按题干原文记忆。出处：书本 23 页。',
  }).kind, 'note')
  assert.equal(reviewPresentation({
    type: 'qa', explanation: noteMarker,
    answer: '原文档仅列出此条重点知识点，未提供问答题目与参考答案；请按题干原文记忆。出处：书本 23 页。\n参考答案：补充的答案',
  }).kind, 'open')
  assert.equal(reviewPresentation({
    type: 'qa', explanation: exerciseMarker, answer: '原文档未提供参考答案，请对照教材对应页码/题号完成。',
  }).kind, 'exercise')
  assert.equal(reviewPresentation({
    type: 'qa', explanation: exerciseMarker, answer: '这里已经补上了可用的参考答案。',
  }).kind, 'open')
  assert.equal(reviewPresentation({
    type: 'qa', explanation: '这段普通解析提及原文未提供参考答案。', answer: '题库的参考答案',
  }).kind, 'open')
})

test('独立的 AI 来源说明和正文解析分别保留，不从普通解析猜测答案来源', () => {
  const explanation = '这里解释为什么 B 正确。\n以及为什么其他选项不对。'
  const card = { type: 'single', options: [{ id: 'B', text: '选项' }] }
  assert.deepEqual(reviewPresentation({ ...card, explanation: `${aiMarker}\n\n${explanation}` }), {
    kind: 'choice', sourceNote: aiMarker, explanation,
  })
  assert.equal(reviewPresentation({ ...card, explanation: aiMarker }).explanation, '')
  const ordinaryExplanation = 'AI 推导，需核对，是本题提问的一部分。'
  assert.deepEqual(reviewPresentation({ ...card, explanation: ordinaryExplanation }), {
    kind: 'choice', sourceNote: '', explanation: ordinaryExplanation,
  })
  const quotedMarker = `示例文本：\n\`\`\`text\n${aiMarker}\n\`\`\``
  assert.deepEqual(reviewPresentation({ ...card, explanation: quotedMarker }), {
    kind: 'choice', sourceNote: '', explanation: quotedMarker,
  })
  assert.deepEqual(reviewPresentation({ ...card, explanation: `原卷答案由 AI 推导。\n${explanation}` }), {
    kind: 'choice', sourceNote: '原卷答案由 AI 推导。', explanation,
  })
  assert.equal(reviewPresentation({ ...card, explanation: '原卷 AI 推导答案有误，已订正。' }).sourceNote, '')
})

test('填空比较只宽容全半角和首尾空白，不忽略代码与网络地址的差异', () => {
  assert.equal(matchesFillAnswer(' １９２．１６８．１．０／２４ ', '192.168.1.0/24'), true)
  assert.equal(matchesFillAnswer('a　b', 'ａ b'), true)
  assert.equal(matchesFillAnswer('192.168.1.0/25', '192.168.1.0/24'), false)
  assert.equal(matchesFillAnswer('192.168.1.024', '192.168.1.0/24'), false)
  assert.equal(matchesFillAnswer('GET', 'get'), false)
  assert.equal(matchesFillAnswer('a  b', 'a b'), false)
  assert.equal(matchesFillAnswer('①', '1'), false)
  assert.equal(matchesFillAnswer('　', ''), false)
})
