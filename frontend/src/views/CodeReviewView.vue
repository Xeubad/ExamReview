<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { api } from '../api.js'
import QuestionText from '../components/QuestionText.vue'
import QuestionWorkbench from '../components/QuestionWorkbench.vue'
import ScopePicker from '../components/ScopePicker.vue'
import { buildStaticPreview, staticPreviewUnavailableReason } from '../lib/codePreview.js'
import {
  canPreviewCodeAnswer,
  filterCodeReviewQuestions,
  readCodeReviewDraft,
  saveCodeReviewDraft,
} from '../lib/codeReview.js'
import { getLanguageLabel, getSubtypeLabel, normalizeLanguage, normalizeSubtype } from '../lib/questionTypes.js'
import { scopeReady, store } from '../store.js'

const questions = ref([])
const index = ref(0)
const loading = ref(false)
const error = ref('')
const codePane = ref(null)
const draft = ref('')
const revealed = ref(false)
const storageNotice = ref('')
const limitError = ref('')
let requestVersion = 0

const question = computed(() => questions.value[index.value] ?? null)
const canPreview = computed(() => canPreviewCodeAnswer(question.value, revealed.value))
const preview = computed(() => (canPreview.value ? buildStaticPreview(question.value?.answer) : null))
const previewHint = computed(() =>
  staticPreviewUnavailableReason(question.value, revealed.value, preview.value),
)
const subtypeLabel = computed(() =>
  question.value ? getSubtypeLabel(question.value.subtype, question.value.type) : '',
)
const languageLabel = computed(() =>
  question.value ? getLanguageLabel(normalizeLanguage(question.value.language, normalizeSubtype(question.value.type, question.value.subtype))) : '',
)

function storage() {
  try { return window.localStorage } catch { return null }
}

function restoreState() {
  draft.value = ''
  revealed.value = false
  limitError.value = ''
  if (!question.value) return
  const res = readCodeReviewDraft(storage(), store.user?.id, question.value.id, question.value.revision)
  if (!res.ok) {
    storageNotice.value = '浏览器本地存储不可用，离开后不会保留草稿；你仍可正常作答和揭晓。'
    return
  }
  storageNotice.value = ''
  if (res.state) {
    draft.value = res.state.draft
    revealed.value = res.state.revealed
  }
}

function persistState() {
  if (!question.value) return
  const res = saveCodeReviewDraft(storage(), store.user?.id, question.value.id, question.value.revision, {
    draft: draft.value,
    revealed: revealed.value,
  })
  if (!res.ok) {
    storageNotice.value = res.error || '浏览器无法保存本题草稿，离开后不会保留；你仍可正常作答和揭晓。'
  } else {
    storageNotice.value = ''
  }
}

function onDraftUpdate(value) {
  draft.value = value
  persistState()
}

function onLimitError(state) {
  limitError.value = state?.exceedsLimit ? state.error : ''
}

function reveal() {
  revealed.value = true
  persistState()
}

async function load() {
  const version = ++requestVersion
  questions.value = []
  index.value = 0
  error.value = ''
  loading.value = scopeReady.value
  if (!loading.value) return
  try {
    const { items } = await api.quiz({
      ...store.scope,
      mode: 'random',
      all_questions: true,
      types: 'code,qa',
      subtypes: 'program_reading,programming,code_general,sql_query',
    })
    if (version === requestVersion) {
      questions.value = filterCodeReviewQuestions(items)
      restoreState()
    }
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
  restoreState()
  if (codePane.value) codePane.value.scrollTo(0, 0)
}

watch(() => [store.scope.school_id, store.scope.branch_id, store.scope.year_id, store.scope.phase_id], load, { immediate: true })
onBeforeUnmount(() => { requestVersion++ })
</script>

<template>
  <div class="view code-study">
    <ScopePicker />
    <section class="code-study-section" aria-labelledby="code-study-title" :aria-busy="loading">
      <header class="study-header">
        <div>
          <h2 id="code-study-title">代码题对照</h2>
          <p>先写下思路或代码，再揭晓参考答案与网页效果</p>
        </div>
        <div v-if="question" class="study-navigation" aria-label="翻题">
          <button type="button" class="secondary-button" :disabled="index === 0" @click="go(-1)">上一题</button>
          <span class="study-position" role="status" :aria-label="`第 ${index + 1} 题，共 ${questions.length} 题`">{{ index + 1 }} / {{ questions.length }}</span>
          <button type="button" class="secondary-button" :disabled="index === questions.length - 1" @click="go(1)">下一题</button>
        </div>
      </header>

      <p v-if="!scopeReady" class="state-message">请选择课程、学年和阶段。</p>
      <p v-else-if="loading" class="state-message" role="status">正在加载代码题…</p>
      <div v-else-if="error" class="message error" role="alert">
        {{ error }} <button type="button" class="secondary-button" @click="load">重试</button>
      </div>
      <p v-else-if="!question" class="state-message">当前范围没有程序阅读、编程或 SQL 查询分析题。</p>
      <template v-else>
        <section class="study-prompt" aria-labelledby="study-prompt-title">
          <div class="study-prompt-head">
            <h3 id="study-prompt-title">题目要求</h3>
            <span class="type-chip">{{ subtypeLabel }}</span>
          </div>
          <QuestionText :text="question.stem" />
        </section>

        <section class="study-pane draft-pane" aria-labelledby="study-draft-title">
          <header class="pane-header">
            <h3 id="study-draft-title">我的作答</h3><span>{{ languageLabel }} · 草稿仅保存在本机</span>
          </header>
          <div class="workbench-wrap">
            <QuestionWorkbench
              :key="`${question.id}-${question.revision || ''}`"
              :question="question"
              :model-value="draft"
              :revealed="revealed"
              :show-storage-warning="Boolean(storageNotice)"
              :storage-warning-text="storageNotice"
              @update:model-value="onDraftUpdate"
              @limit-error="onLimitError"
            >
              <template #preview />
            </QuestionWorkbench>
          </div>
        </section>

        <div v-if="revealed" class="study-split">
          <section class="study-pane code-pane" aria-labelledby="study-code-title">
            <header class="pane-header">
              <h3 id="study-code-title">参考答案</h3><span>已揭晓</span>
            </header>
            <pre v-if="question.answer" ref="codePane" tabindex="0" aria-label="参考答案内容"><code>{{ question.answer }}</code></pre>
            <p v-else class="pane-empty">暂无参考答案。</p>
          </section>

          <section class="study-pane preview-pane" aria-labelledby="study-preview-title">
            <header class="pane-header">
              <h3 id="study-preview-title">效果预览</h3><span v-if="canPreview && preview">{{ languageLabel }}</span>
            </header>
            <p v-if="preview?.hasMissingAssets" class="asset-note">预览不加载原素材；图片可能显示为占位图，背景素材可能省略。</p>
            <iframe v-if="preview" :key="question.id" title="参考答案网页效果" sandbox="" referrerpolicy="no-referrer" :srcdoc="preview.srcdoc" />
            <p v-else-if="previewHint" class="pane-empty preview-unavailable-hint">{{ previewHint }}</p>
            <p v-else class="pane-empty">此题仅提供代码/SQL 对照。效果预览仅在揭晓后对明确标记为 HTML / CSS 的题目开放。</p>
          </section>
        </div>
        <section v-else class="study-pane locked-pane">
          <h3>参考答案尚未揭晓</h3>
          <p>先写下自己的作答；揭晓后可并排对照参考代码与静态网页效果。本页不会执行参考代码中的脚本。</p>
          <button type="button" class="btn-primary" @click="reveal">揭晓参考答案</button>
        </section>

        <section v-if="revealed && question.explanation" class="study-prompt" aria-labelledby="study-explanation-title">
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
.study-prompt-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; }
.study-prompt h3 { margin: 0; font-size: .94rem; }
.workbench-wrap { padding: 12px 14px; }
.draft-pane { background: #f7f9fc; color: #23374d; border-color: #b6c5d5; }
.draft-pane textarea { width: 100%; box-sizing: border-box; min-height: 170px; resize: vertical; border: 0; padding: 14px 16px; background: transparent; color: inherit; font: .86rem/1.65 ui-monospace, 'SF Mono', Consolas, monospace; tab-size: 4; }
.draft-pane textarea:focus-visible { outline: 2px solid #2563eb; outline-offset: -3px; }
.locked-pane { align-items: start; gap: 8px; padding: 18px; background: #f5f8fc; border-style: dashed; border-color: #9fb3c9; }
.locked-pane h3 { margin: 0; font-size: 1rem; }
.locked-pane p { margin: 0 0 4px; opacity: .8; max-width: 62ch; }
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
