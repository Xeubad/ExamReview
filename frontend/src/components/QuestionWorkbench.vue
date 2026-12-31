<script setup>
import { computed, ref, watch } from 'vue'
import { buildStaticPreview, staticPreviewUnavailableReason } from '../lib/codePreview.js'
import {
  canStaticPreview,
  getLanguageLabel,
  getSubtypeLabel,
  normalizeLanguage,
  normalizeSubtype,
} from '../lib/questionTypes.js'
import {
  MAX_WORKBENCH_TEXT_LENGTH,
  createEmptyWorkbenchData,
  extractStemCodeBlocks,
  getStemAttachmentRefs,
  isMultiColumnSubtype,
  parseWorkbenchAnswer,
  renderSafeFormula,
  serializeWorkbenchAnswer,
} from '../lib/workbench.js'

const TAB_INDENT = '  '

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: String, default: '' },
  readonly: { type: Boolean, default: false },
  revealed: { type: Boolean, default: false },
  showStorageWarning: { type: Boolean, default: false },
  storageWarningText: {
    type: String,
    default: '浏览器本地存储不可用，当前草稿仅保留在当前页面中，仍可正常作答。',
  },
  placeholder: { type: String, default: '' },
  fillSingleLine: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue', 'limit-error'])

const effectiveSubtype = computed(() => {
  if (props.question?.type === 'fill') return 'fill'
  return normalizeSubtype(props.question?.type, props.question?.subtype) || 'general'
})

const effectiveLanguage = computed(() =>
  normalizeLanguage(props.question?.language, effectiveSubtype.value),
)

const subtypeLabel = computed(() => {
  if (effectiveSubtype.value === 'fill') return '填空'
  return getSubtypeLabel(effectiveSubtype.value, props.question?.type)
})

const languageLabel = computed(() => getLanguageLabel(effectiveLanguage.value))
const showLanguageBadge = computed(() =>
  ['programming', 'code_general', 'program_reading', 'sql_query'].includes(effectiveSubtype.value),
)

const multiColumn = computed(() => isMultiColumnSubtype(effectiveSubtype.value))
const stemCodeBlocks = computed(() =>
  effectiveSubtype.value === 'program_reading' ? extractStemCodeBlocks(props.question?.stem) : [],
)
const attachmentRefs = computed(() =>
  effectiveSubtype.value === 'application' ? getStemAttachmentRefs(props.question) : [],
)

const isFillSingleLine = computed(
  () => effectiveSubtype.value === 'fill' && props.fillSingleLine,
)

const localText = ref('')
const localData = ref(createEmptyWorkbenchData(effectiveSubtype.value))
const fallbackMode = ref(false)
const fallbackReason = ref('')
const limitState = ref({
  exceedsLimit: false,
  serializedLength: 0,
  maxLength: MAX_WORKBENCH_TEXT_LENGTH,
  error: '',
})
const tabCaptureArmed = ref(true)
const activeApplicationField = ref('solution')
let lastEmitted = null

const questionKey = computed(() => `${props.question?.id ?? ''}:${props.question?.revision ?? ''}:${effectiveSubtype.value}`)
let lastQuestionKey = ''

function syncFromProps(resetLocal = false) {
  const subtype = effectiveSubtype.value
  const raw = typeof props.modelValue === 'string' ? props.modelValue : ''
  if (resetLocal) {
    lastEmitted = null
    tabCaptureArmed.value = true
    if (limitState.value.exceedsLimit || limitState.value.error) {
      setLimitState({
        exceedsLimit: false,
        serializedLength: raw.length,
        maxLength: MAX_WORKBENCH_TEXT_LENGTH,
        error: '',
      })
    }
  } else if (raw === lastEmitted) {
    lastEmitted = null
    return
  }
  const parsed = parseWorkbenchAnswer(subtype, raw)
  if (parsed.mode === 'plain-fallback') {
    fallbackMode.value = true
    fallbackReason.value = parsed.fallbackReason
    localText.value = parsed.raw
    localData.value = createEmptyWorkbenchData(subtype)
  } else if (parsed.mode === 'structured') {
    fallbackMode.value = false
    fallbackReason.value = ''
    localData.value = parsed.data
    localText.value = ''
  } else {
    fallbackMode.value = false
    fallbackReason.value = ''
    localText.value = parsed.raw
    localData.value = ''
  }
  const len = raw.length
  if (len <= MAX_WORKBENCH_TEXT_LENGTH && limitState.value.exceedsLimit) {
    setLimitState({ exceedsLimit: false, serializedLength: len, maxLength: MAX_WORKBENCH_TEXT_LENGTH, error: '' })
  }
}

watch(
  () => [questionKey.value, props.modelValue],
  ([nextKey]) => {
    const changedQuestion = nextKey !== lastQuestionKey
    lastQuestionKey = nextKey
    syncFromProps(changedQuestion)
  },
  { immediate: true },
)

function setLimitState(next) {
  limitState.value = next
  emit('limit-error', next)
}

function emitSerialized(result) {
  if (!result.ok && result.exceedsLimit) {
    setLimitState({
      exceedsLimit: true,
      serializedLength: result.serializedLength,
      maxLength: result.maxLength,
      error: result.error,
    })
    return
  }
  if (limitState.value.exceedsLimit) {
    setLimitState({
      exceedsLimit: false,
      serializedLength: result.serializedLength,
      maxLength: result.maxLength,
      error: '',
    })
  }
  const currentProp = typeof props.modelValue === 'string' ? props.modelValue : ''
  lastEmitted = result.value === currentProp ? null : result.value
  emit('update:modelValue', result.value)
}

function updatePlainText(value) {
  localText.value = value
  const result = serializeWorkbenchAnswer(
    fallbackMode.value ? 'general' : effectiveSubtype.value,
    value,
  )
  emitSerialized(result)
}

function updateField(field, value) {
  const next = { ...localData.value, [field]: value }
  localData.value = next
  emitSerialized(serializeWorkbenchAnswer(effectiveSubtype.value, next))
}

function updateStep(index, value) {
  const steps = Array.isArray(localData.value?.steps) ? [...localData.value.steps] : ['']
  steps[index] = value
  updateField('steps', steps)
}

function addStep() {
  const steps = Array.isArray(localData.value?.steps) ? [...localData.value.steps] : ['']
  steps.push('')
  updateField('steps', steps)
}

function removeStep(index) {
  const steps = Array.isArray(localData.value?.steps) ? [...localData.value.steps] : ['']
  if (steps.length <= 1) {
    steps[0] = ''
  } else {
    steps.splice(index, 1)
  }
  updateField('steps', steps)
}

function insertAttachmentRef(token) {
  if (props.readonly) return
  const field = activeApplicationField.value || 'solution'
  const current = String(localData.value?.[field] || '')
  const sep = current && !/\s$/.test(current) ? ' ' : ''
  updateField(field, `${current}${sep}${token}`)
}

function lineNumbersFor(text) {
  const count = Math.max(1, String(text || '').split(/\r?\n/).length)
  return Array.from({ length: count }, (_, i) => i + 1)
}

const codeLineNumbers = computed(() => lineNumbersFor(localText.value))
const sqlLineNumbers = computed(() => lineNumbersFor(localData.value?.sql || ''))

function onCodeKeydown(event, currentValue, applyUpdate) {
  if (props.readonly) return
  if (event.key === 'Escape') {
    tabCaptureArmed.value = false
    return
  }
  if (event.key === 'Tab' && !event.shiftKey && tabCaptureArmed.value) {
    event.preventDefault()
    const el = event.target
    const start = el.selectionStart ?? currentValue.length
    const end = el.selectionEnd ?? currentValue.length
    const next = `${currentValue.slice(0, start)}${TAB_INDENT}${currentValue.slice(end)}`
    applyUpdate(next)
    requestAnimationFrame(() => {
      el.selectionStart = el.selectionEnd = start + TAB_INDENT.length
    })
  }
}

function onCodeFocus() {
  tabCaptureArmed.value = true
}

function onCodeBlur() {
  tabCaptureArmed.value = true
}

const formulaPreview = computed(() => renderSafeFormula(localData.value?.formula || ''))
const stepPreviews = computed(() => {
  const steps = Array.isArray(localData.value?.steps) ? localData.value.steps : []
  return steps.map((step) => renderSafeFormula(step))
})

const showStaticPreview = computed(() => canStaticPreview(props.question, props.revealed))
const staticPreview = computed(() => {
  if (!showStaticPreview.value) return null
  return buildStaticPreview(props.question?.answer || '')
})
const staticPreviewHint = computed(() =>
  staticPreviewUnavailableReason(props.question, props.revealed, staticPreview.value),
)

const fallbackMessage = computed(() => {
  if (fallbackReason.value === 'subtype_mismatch') {
    return '该条作答记录的题型与当前题型不一致，已按纯文本安全显示，内容未丢失。'
  }
  if (fallbackReason.value === 'invalid_json') {
    return '该条结构化作答数据格式有误，已按纯文本安全显示，内容未丢失。'
  }
  return '检测到旧版纯文本作答记录，已按纯文本安全显示，内容未丢失。'
})

const serializedCount = computed(() => {
  if (limitState.value.exceedsLimit) return limitState.value.serializedLength
  return String(props.modelValue || '').length
})
</script>

<template>
  <div class="wb-root" :data-subtype="effectiveSubtype">
    <div class="wb-toolbar">
      <div class="wb-badges">
        <span class="wb-badge wb-badge-subtype">{{ subtypeLabel }}</span>
        <span v-if="showLanguageBadge" class="wb-badge wb-badge-lang">{{ languageLabel }}</span>
      </div>
      <span class="wb-counter" :class="{ 'wb-counter-over': limitState.exceedsLimit }">
        {{ serializedCount }} / {{ MAX_WORKBENCH_TEXT_LENGTH }}
      </span>
    </div>

    <p v-if="showStorageWarning" class="wb-notice wb-notice-warn" role="status">
      {{ storageWarningText }}
    </p>

    <p v-if="limitState.exceedsLimit" class="wb-notice wb-notice-error" role="alert">
      {{ limitState.error }}
    </p>

    <!-- 回退纯文本模式：保留损坏 JSON / 旧纯文本 / 子型不匹配的原始内容 -->
    <template v-if="fallbackMode">
      <p class="wb-notice wb-notice-info" role="status">{{ fallbackMessage }}</p>
      <label class="wb-label">
        <span>原始作答内容（纯文本）</span>
        <textarea
          class="wb-textarea"
          rows="5"
          :value="localText"
          :readonly="readonly"
          :placeholder="placeholder || '在这里继续编辑或查看你的作答…'"
          @input="updatePlainText($event.target.value)"
        ></textarea>
      </label>
    </template>

    <!-- 程序阅读：只读题面代码块 + 输出 / 分析 -->
    <template v-else-if="effectiveSubtype === 'program_reading'">
      <div v-if="stemCodeBlocks.length" class="wb-stem-code-list">
        <div v-for="(block, index) in stemCodeBlocks" :key="index" class="wb-stem-code-wrap">
          <div class="wb-stem-code-head">
            <span>题面代码 {{ stemCodeBlocks.length > 1 ? index + 1 : '' }}</span>
            <span v-if="block.language" class="wb-badge wb-badge-lang">{{ getLanguageLabel(block.language) }}</span>
          </div>
          <pre class="wb-stem-code" tabindex="0"><code>{{ block.code }}</code></pre>
        </div>
      </div>

      <div class="wb-grid-two">
        <label class="wb-label">
          <span>输出结果</span>
          <textarea
            class="wb-textarea wb-mono"
            rows="3"
            :value="localData.output"
            :readonly="readonly"
            placeholder="写出程序的运行输出结果…"
            @input="updateField('output', $event.target.value)"
          ></textarea>
        </label>
        <label class="wb-label">
          <span>分析过程</span>
          <textarea
            class="wb-textarea"
            rows="3"
            :value="localData.analysis"
            :readonly="readonly"
            placeholder="简述关键变量变化或执行逻辑…"
            @input="updateField('analysis', $event.target.value)"
          ></textarea>
        </label>
      </div>
    </template>

    <!-- 编程 / 通用代码：带行号、等宽字体、Tab 缩进与 Esc 离开提示 -->
    <template v-else-if="effectiveSubtype === 'programming' || effectiveSubtype === 'code_general'">
      <div class="wb-editor-wrap">
        <div class="wb-editor-hint">
          <span>支持 Tab 缩进（2 空格）；先按 <kbd>Esc</kbd> 再按 <kbd>Tab</kbd> 可离开编辑器。</span>
          <span v-if="!tabCaptureArmed" class="wb-escape-state">已解除 Tab 捕获</span>
        </div>
        <div class="wb-code-editor">
          <div class="wb-gutter" aria-hidden="true">
            <span v-for="n in codeLineNumbers" :key="n">{{ n }}</span>
          </div>
          <textarea
            class="wb-code-input"
            rows="10"
            spellcheck="false"
            :aria-label="`${subtypeLabel}代码作答区`"
            :value="localText"
            :readonly="readonly"
            :placeholder="placeholder || '输入代码草稿（仅对照，不执行）'"
            @focus="onCodeFocus"
            @blur="onCodeBlur"
            @keydown="onCodeKeydown($event, localText, updatePlainText)"
            @input="updatePlainText($event.target.value)"
          ></textarea>
        </div>
      </div>
    </template>

    <!-- SQL / 查询分析：SQL 代码编辑器 + 分析栏 -->
    <template v-else-if="effectiveSubtype === 'sql_query'">
      <div class="wb-editor-wrap">
        <div class="wb-editor-hint">
          <span>SQL 编辑区：支持 Tab 缩进（2 空格）；先按 <kbd>Esc</kbd> 再按 <kbd>Tab</kbd> 可离开编辑器。不连接数据库、不执行查询。</span>
          <span v-if="!tabCaptureArmed" class="wb-escape-state">已解除 Tab 捕获</span>
        </div>
        <div class="wb-code-editor">
          <div class="wb-gutter" aria-hidden="true">
            <span v-for="n in sqlLineNumbers" :key="n">{{ n }}</span>
          </div>
          <textarea
            class="wb-code-input"
            rows="6"
            spellcheck="false"
            aria-label="SQL 查询语句输入区"
            :value="localData.sql"
            :readonly="readonly"
            placeholder="SELECT ... FROM ... WHERE ...;"
            @focus="onCodeFocus"
            @blur="onCodeBlur"
            @keydown="onCodeKeydown($event, localData.sql, (val) => updateField('sql', val))"
            @input="updateField('sql', $event.target.value)"
          ></textarea>
        </div>
      </div>
      <label class="wb-label">
        <span>查询分析</span>
        <textarea
          class="wb-textarea"
          rows="3"
          :value="localData.analysis"
          :readonly="readonly"
          placeholder="说明查询思路、连接条件或索引影响…"
          @input="updateField('analysis', $event.target.value)"
        ></textarea>
      </label>
    </template>

    <!-- 计算题：列式 + 可增删步骤 + 最终结果 + 本地安全公式预览 -->
    <template v-else-if="effectiveSubtype === 'calculation'">
      <div class="wb-calc-section">
        <label class="wb-label">
          <span>列式</span>
          <input
            type="text"
            class="wb-input wb-mono"
            :value="localData.formula"
            :readonly="readonly"
            placeholder="如：\frac{a+b}{2} 或 x^2 + y_1"
            @input="updateField('formula', $event.target.value)"
          />
        </label>
        <div v-if="localData.formula.trim()" class="wb-formula-preview" aria-label="列式公式预览">
          <span class="wb-formula-tag">{{ formulaPreview.ok ? '公式预览' : '原文显示' }}</span>
          <span class="wb-formula-body" v-html="formulaPreview.html"></span>
        </div>
      </div>

      <div class="wb-calc-steps">
        <div class="wb-steps-head">
          <span class="wb-label-title">计算步骤</span>
          <button
            v-if="!readonly"
            type="button"
            class="wb-btn-inline"
            @click="addStep"
          >
            + 添加步骤
          </button>
        </div>
        <div v-for="(step, idx) in localData.steps" :key="idx" class="wb-step-row">
          <span class="wb-step-index">{{ idx + 1 }}</span>
          <div class="wb-step-main">
            <input
              type="text"
              class="wb-input wb-mono"
              :aria-label="`计算步骤 ${idx + 1}`"
              :value="step"
              :readonly="readonly"
              placeholder="输入这一步的推导或数值计算…"
              @input="updateStep(idx, $event.target.value)"
            />
            <div v-if="step.trim()" class="wb-formula-preview wb-formula-preview-sm">
              <span class="wb-formula-body" v-html="stepPreviews[idx].html"></span>
            </div>
          </div>
          <button
            v-if="!readonly && localData.steps.length > 1"
            type="button"
            class="wb-btn-remove"
            :aria-label="`删除步骤 ${idx + 1}`"
            @click="removeStep(idx)"
          >
            删除
          </button>
        </div>
      </div>

      <label class="wb-label">
        <span>最终结果</span>
        <input
          type="text"
          class="wb-input wb-mono"
          :value="localData.result"
          :readonly="readonly"
          placeholder="写出最终结果与单位…"
          @input="updateField('result', $event.target.value)"
        />
      </label>
    </template>

    <!-- 应用 / 综合题：已知条件 / 分析 / 解答 + 可引用已有题面附件 -->
    <template v-else-if="effectiveSubtype === 'application'">
      <div v-if="attachmentRefs.length && !readonly" class="wb-ref-chips" aria-label="引用已有题面附件">
        <span class="wb-ref-title">插入题面附件引用：</span>
        <button
          v-for="refItem in attachmentRefs"
          :key="refItem.token"
          type="button"
          class="wb-chip"
          @click="insertAttachmentRef(refItem.token)"
        >
          {{ refItem.label }}
        </button>
      </div>
      <label class="wb-label">
        <span>已知条件</span>
        <textarea
          class="wb-textarea"
          rows="2"
          :value="localData.given"
          :readonly="readonly"
          placeholder="列出题干给出的条件与参数…"
          @focus="activeApplicationField = 'given'"
          @input="updateField('given', $event.target.value)"
        ></textarea>
      </label>
      <label class="wb-label">
        <span>分析</span>
        <textarea
          class="wb-textarea"
          rows="3"
          :value="localData.analysis"
          :readonly="readonly"
          placeholder="写出解题思路与建模分析…"
          @focus="activeApplicationField = 'analysis'"
          @input="updateField('analysis', $event.target.value)"
        ></textarea>
      </label>
      <label class="wb-label">
        <span>解答</span>
        <textarea
          class="wb-textarea"
          rows="4"
          :value="localData.solution"
          :readonly="readonly"
          placeholder="写出完整解答与结论…"
          @focus="activeApplicationField = 'solution'"
          @input="updateField('solution', $event.target.value)"
        ></textarea>
      </label>
    </template>

    <!-- 填空题：保持单行精确核对 / 多行自评兼容 -->
    <template v-else-if="effectiveSubtype === 'fill'">
      <label class="wb-label">
        <span class="sr-only">填空作答</span>
        <input
          v-if="isFillSingleLine"
          type="text"
          class="wb-input"
          :value="localText"
          :readonly="readonly"
          :placeholder="placeholder || '输入你的答案…'"
          @input="updatePlainText($event.target.value)"
        />
        <textarea
          v-else
          class="wb-textarea"
          rows="3"
          :value="localText"
          :readonly="readonly"
          :placeholder="placeholder || '输入你的答案（支持多行）…'"
          @input="updatePlainText($event.target.value)"
        ></textarea>
      </label>
    </template>

    <!-- 简答 / 通用问答 -->
    <template v-else>
      <label class="wb-label">
        <span class="sr-only">作答内容</span>
        <textarea
          class="wb-textarea"
          rows="5"
          :value="localText"
          :readonly="readonly"
          :placeholder="placeholder || '在这里写下你的思路或答案…'"
          @input="updatePlainText($event.target.value)"
        ></textarea>
      </label>
    </template>

    <!-- 仅在揭晓后且语言明确为 html/css 时允许无脚本沙箱静态预览 -->
    <div v-if="revealed && showStaticPreview" class="wb-preview-panel">
      <slot name="preview" :preview="staticPreview">
        <div v-if="staticPreview" class="wb-preview-box">
          <div class="wb-preview-head">
            <span>静态 HTML/CSS 预览（无脚本沙箱）</span>
            <span v-if="staticPreview.hasMissingAssets" class="wb-preview-note">部分外部资源已安全忽略或以占位显示</span>
          </div>
          <iframe
            class="wb-preview-frame"
            sandbox=""
            title="HTML/CSS 静态预览"
            :srcdoc="staticPreview.srcdoc"
          ></iframe>
        </div>
        <p v-else-if="staticPreviewHint" class="wb-hint preview-unavailable-hint">{{ staticPreviewHint }}</p>
      </slot>
    </div>
  </div>
</template>

<style scoped>
.wb-root {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.wb-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.wb-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.wb-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.wb-badge-subtype {
  background: var(--accent-soft, #e9f3ed);
  color: var(--accent, #176044);
  border: 1px solid #b9d0c2;
}

.wb-badge-lang {
  background: #edf2ef;
  color: #213a2f;
  border: 1px solid #d0dbd4;
  font-family: var(--mono);
}

.wb-counter {
  font: 12px var(--mono);
  color: var(--muted, #56675e);
}

.wb-counter-over {
  color: #9c2d24;
  font-weight: 700;
}

.wb-notice {
  margin: 0;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.5;
}

.wb-notice-warn {
  background: #fef6e4;
  color: #7c5200;
  border: 1px solid #ebd09b;
}

.wb-notice-error {
  background: #fff1ef;
  color: #9c2d24;
  border: 1px solid #eab8b2;
}

.wb-notice-info {
  background: #eff5fb;
  color: #1f4f73;
  border: 1px solid #bdd4e7;
}

.wb-label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  font-weight: 600;
  color: var(--muted, #56675e);
  min-width: 0;
}

.wb-label-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--muted, #56675e);
}

.wb-input,
.wb-textarea {
  width: 100%;
  min-width: 0;
  border: 1px solid #b9c9be;
  border-radius: 6px;
  background: var(--surface, #fff);
  color: var(--ink, #182b25);
  padding: 9px 11px;
  font-size: 15px;
  font-weight: 400;
  line-height: 1.6;
}

.wb-mono {
  font-family: var(--mono);
  font-size: 14px;
}

.wb-grid-two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.wb-stem-code-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-stem-code-wrap {
  border: 1px solid #dce5df;
  border-radius: 6px;
  overflow: hidden;
  background: #f2f5f3;
}

.wb-stem-code-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 10px;
  font-size: 12px;
  color: var(--muted, #56675e);
  background: #e8eeea;
  border-bottom: 1px solid #dce5df;
}

.wb-stem-code {
  margin: 0;
  padding: 10px 12px;
  font: 400 13px/1.65 var(--mono);
  color: #213a2f;
  overflow-x: auto;
  white-space: pre;
  tab-size: 4;
}

.wb-editor-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wb-editor-hint {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: var(--muted, #56675e);
}

.wb-editor-hint kbd {
  font: 11px var(--mono);
  padding: 1px 4px;
  border: 1px solid #c3d0c7;
  border-radius: 3px;
  background: #f5f7f6;
}

.wb-escape-state {
  color: var(--accent, #176044);
  font-weight: 600;
}

.wb-code-editor {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  border: 1px solid #b9c9be;
  border-radius: 6px;
  background: #f8faf8;
  overflow: hidden;
}

.wb-gutter {
  display: flex;
  flex-direction: column;
  padding: 10px 8px;
  background: #ecf1ee;
  border-right: 1px solid #d8e1db;
  color: #6b7d72;
  font: 400 13px/1.65 var(--mono);
  text-align: right;
  user-select: none;
  min-width: 36px;
}

.wb-code-input {
  width: 100%;
  min-width: 0;
  border: 0;
  border-radius: 0;
  padding: 10px 12px;
  background: transparent;
  color: #182b25;
  font: 400 13px/1.65 var(--mono);
  line-height: 1.65;
  resize: vertical;
  white-space: pre;
  overflow-x: auto;
  tab-size: 2;
}

.wb-code-input:placeholder-shown {
  white-space: pre-wrap;
  overflow-x: hidden;
}

.wb-code-input:focus {
  outline: none;
}

.wb-code-editor:focus-within {
  outline: 2px solid #307451;
  outline-offset: 1px;
}

.wb-calc-section,
.wb-calc-steps {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-steps-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.wb-btn-inline {
  min-height: 32px;
  padding: 4px 10px;
  border: 1px solid #b9d0c2;
  border-radius: 5px;
  background: var(--accent-soft, #e9f3ed);
  color: var(--accent, #176044);
  font-size: 13px;
  font-weight: 600;
}

.wb-step-row {
  display: grid;
  grid-template-columns: 24px minmax(0, 1fr) auto;
  gap: 8px;
  align-items: start;
}

.wb-step-index {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  margin-top: 10px;
  border-radius: 999px;
  background: #e8eeea;
  color: var(--muted, #56675e);
  font: 600 12px var(--mono);
}

.wb-step-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.wb-btn-remove {
  min-height: 36px;
  padding: 4px 8px;
  margin-top: 4px;
  border: 1px solid #e0c3bf;
  border-radius: 5px;
  background: #fff5f4;
  color: #9c2d24;
  font-size: 12px;
}

.wb-formula-preview {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 5px;
  background: #f2f6f3;
  border: 1px solid #dce5df;
  overflow-x: auto;
}

.wb-formula-preview-sm {
  padding: 4px 8px;
  font-size: 13px;
}

.wb-formula-tag {
  font-size: 11px;
  font-weight: 600;
  color: var(--accent, #176044);
}

.wb-formula-body {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 15px;
  color: var(--ink, #182b25);
}

.wb-formula-body :deep(.wb-frac) {
  display: inline-flex;
  flex-direction: column;
  vertical-align: middle;
  text-align: center;
  margin: 0 2px;
  line-height: 1.1;
}

.wb-formula-body :deep(.wb-frac-num) {
  border-bottom: 1px solid currentColor;
  padding: 0 3px 1px;
}

.wb-formula-body :deep(.wb-frac-den) {
  padding: 1px 3px 0;
}

.wb-formula-body :deep(.wb-sqrt) {
  display: inline-flex;
  align-items: stretch;
  vertical-align: middle;
}

.wb-formula-body :deep(.wb-sqrt-body) {
  border-top: 1px solid currentColor;
  padding: 0 2px;
}

.wb-ref-chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.wb-ref-title {
  font-size: 12px;
  color: var(--muted, #56675e);
}

.wb-chip {
  min-height: 30px;
  padding: 2px 10px;
  border: 1px solid #b9d0c2;
  border-radius: 999px;
  background: var(--accent-soft, #e9f3ed);
  color: var(--accent, #176044);
  font-size: 12px;
}

.wb-preview-box {
  border: 1px solid #dce5df;
  border-radius: 6px;
  overflow: hidden;
  background: #fff;
}

.wb-preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  padding: 6px 10px;
  font-size: 12px;
  color: var(--muted, #56675e);
  background: #f2f5f3;
  border-bottom: 1px solid #dce5df;
}

.wb-preview-note {
  color: #7c5200;
}

.wb-preview-frame {
  width: 100%;
  min-height: 220px;
  border: 0;
  background: #fff;
}

@media (max-width: 700px) {
  .wb-grid-two {
    grid-template-columns: minmax(0, 1fr);
  }
  .wb-step-row {
    grid-template-columns: 20px minmax(0, 1fr) auto;
    gap: 6px;
  }
}
</style>
