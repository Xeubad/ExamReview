<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { api } from '../api.js'
import QuestionText from '../components/QuestionText.vue'
import ScopePicker from '../components/ScopePicker.vue'
import { buildStaticPreview } from '../lib/codePreview.js'
import { scopeReady, store } from '../store.js'

const questions = ref([])
const index = ref(0)
const loading = ref(false)
const error = ref('')
const codePane = ref(null)
let requestVersion = 0

const question = computed(() => questions.value[index.value] ?? null)
const preview = computed(() => buildStaticPreview(question.value?.answer))

async function load() {
  const version = ++requestVersion
  questions.value = []
  index.value = 0
  error.value = ''
  loading.value = scopeReady.value
  if (!loading.value) return
  try {
    const { items } = await api.quiz({ ...store.scope, mode: 'random', all_questions: true, types: 'code' })
    if (version === requestVersion) questions.value = items
  } catch (err) {
    if (version === requestVersion) error.value = err.message || '读取代码题失败'
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function go(step) {
  const next = index.value + step
  if (next < 0 || next >= questions.value.length) return
  index.value = next
  if (codePane.value) codePane.value.scrollTo(0, 0)
}

watch(() => [store.scope.school_id, store.scope.subject_id, store.scope.term_id, store.scope.phase_id], load, { immediate: true })
onBeforeUnmount(() => { requestVersion++ })
</script>

<template>
  <div class="view code-study">
    <ScopePicker />
    <section class="code-study-section" aria-labelledby="code-study-title" :aria-busy="loading">
      <header class="study-header">
        <div>
          <h2 id="code-study-title">代码背题</h2>
          <p>对照参考代码与网页效果</p>
        </div>
        <div v-if="question" class="study-navigation" aria-label="翻题">
          <button type="button" class="secondary-button" :disabled="index === 0" @click="go(-1)">上一题</button>
          <span class="study-position" role="status" :aria-label="`第 ${index + 1} 题，共 ${questions.length} 题`">{{ index + 1 }} / {{ questions.length }}</span>
          <button type="button" class="secondary-button" :disabled="index === questions.length - 1" @click="go(1)">下一题</button>
        </div>
      </header>

      <p v-if="!scopeReady" class="state-message">请选择科目、学期和阶段。</p>
      <p v-else-if="loading" class="state-message" role="status">正在加载代码题…</p>
      <div v-else-if="error" class="message error" role="alert">
        {{ error }} <button type="button" class="secondary-button" @click="load">重试</button>
      </div>
      <p v-else-if="!question" class="state-message">当前范围没有编程与操作题。</p>
      <template v-else>
        <section class="study-prompt" aria-labelledby="study-prompt-title">
          <h3 id="study-prompt-title">题目要求</h3>
          <QuestionText :text="question.stem" />
        </section>

        <div class="study-split">
          <section class="study-pane code-pane" aria-labelledby="study-code-title">
            <header class="pane-header">
              <h3 id="study-code-title">参考代码</h3><span>只读</span>
            </header>
            <pre v-if="question.answer" ref="codePane" tabindex="0" aria-label="参考代码内容"><code>{{ question.answer }}</code></pre>
            <p v-else class="pane-empty">暂无参考代码。</p>
          </section>

          <section class="study-pane preview-pane" aria-labelledby="study-preview-title">
            <header class="pane-header">
              <h3 id="study-preview-title">效果预览</h3><span v-if="preview">HTML / CSS</span>
            </header>
            <p v-if="preview?.hasMissingAssets" class="asset-note">预览不加载原素材；图片可能显示为占位图，背景素材可能省略。</p>
            <iframe v-if="preview" :key="question.id" title="参考答案网页效果" sandbox="" referrerpolicy="no-referrer" :srcdoc="preview.srcdoc" />
            <p v-else class="pane-empty">此题仅提供代码对照。效果预览仅支持静态 HTML / CSS。</p>
          </section>
        </div>

        <section v-if="question.explanation" class="study-prompt" aria-labelledby="study-explanation-title">
          <h3 id="study-explanation-title">解题说明</h3>
          <QuestionText :text="question.explanation" />
        </section>
      </template>
    </section>
  </div>
</template>

<style scoped>
.code-study-section { min-width: 0; display: grid; gap: 16px; }
.study-header { display: flex; justify-content: space-between; align-items: end; gap: 14px; flex-wrap: wrap; }
.study-header h2 { margin: 0; font-size: 1.5rem; }
.study-header p { margin: 3px 0 0; opacity: .72; }
.study-navigation { display: flex; align-items: center; gap: 12px; }
.study-position { font-variant-numeric: tabular-nums; white-space: nowrap; }
.study-prompt { min-width: 0; border-inline-start: 3px solid #6485ae; padding: 4px 14px; overflow-wrap: anywhere; }
.study-prompt h3 { margin: 0 0 6px; font-size: .94rem; }
.study-split { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.study-pane { min-width: 0; display: flex; flex-direction: column; border: 1px solid #b6c5d5; border-radius: 12px; overflow: hidden; }
.pane-header { padding: 10px 14px; display: flex; justify-content: space-between; gap: 8px; align-items: center; border-bottom: 1px solid currentColor; }
.pane-header h3 { margin: 0; font-size: .9rem; }
.pane-header span { font: .73rem ui-monospace, monospace; }
.code-pane { background: #111b2b; color: #e1edfb; border-color: #263952; }
.code-pane .pane-header { background: #18263a; border-color: #3b4c63; }
.code-pane pre { margin: 0; padding: 16px; height: 408px; overflow: auto; font: .82rem/1.65 ui-monospace, 'SF Mono', Consolas, monospace; tab-size: 4; }
.code-pane pre:focus-visible { outline: 2px solid #93c5fd; outline-offset: -3px; }
.code-pane code { font: inherit; color: inherit; background: none; padding: 0; }
.preview-pane { background: #fff; color: #23374d; }
.preview-pane .pane-header { background: #edf4fa; border-color: #b6c5d5; }
.asset-note { margin: 0; padding: 8px 14px; background: #fff5db; color: #654600; font-size: .78rem; }
.preview-pane iframe { display: block; flex: 1 0 368px; width: 100%; border: 0; background: white; }
.pane-empty { margin: 0; padding: 20px 14px; }
@media (max-width: 760px) {
  .study-split { grid-template-columns: minmax(0, 1fr); }
  .code-pane pre { height: auto; max-height: 315px; }
  .preview-pane iframe { flex-basis: 350px; }
}
</style>
