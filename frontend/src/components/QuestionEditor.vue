<script setup>
import { computed, reactive, ref, watch } from 'vue'

import { TYPE_LABELS, CHOICE_TYPES } from '../lib/quiz.js'

const props = defineProps({
  question: { type: Object, default: null },
  saving: Boolean,
})
const emit = defineEmits(['save', 'cancel'])

const TYPES = Object.keys(TYPE_LABELS)
const LETTERS = 'ABCDEFGH'

const form = reactive({
  type: 'qa',
  stem: '',
  answer: '',
  explanation: '',
  options: [],
  answerIds: [],
})
const error = ref('')

const isChoice = computed(() => CHOICE_TYPES.includes(form.type))
const canAddOption = computed(() => form.options.length < 8)

function reset(source) {
  error.value = ''
  if (!source) {
    Object.assign(form, { type: 'qa', stem: '', answer: '', explanation: '', options: [], answerIds: [] })
    return
  }
  Object.assign(form, {
    type: source.type || 'qa',
    stem: source.stem || '',
    explanation: source.explanation || '',
    answer: !CHOICE_TYPES.includes(source.type) ? source.answer || '' : '',
    options: (source.options || []).map((option) => ({ id: option.id, text: option.text })),
    answerIds: !CHOICE_TYPES.includes(source.type) ? [] : [...(source.answer_ids || [])],
  })
}

watch(() => props.question, reset, { immediate: true })

function nextId() {
  const used = new Set(form.options.map((option) => option.id))
  return [...LETTERS].find((letter) => !used.has(letter)) || ''
}

function addOption() {
  const id = nextId()
  if (!id) return
  form.options.push({ id, text: '' })
}

function removeOption(id) {
  form.options = form.options.filter((option) => option.id !== id)
  form.answerIds = form.answerIds.filter((answerId) => answerId !== id)
}

function toggleAnswer(id) {
  if (form.type === 'multiple') {
    const next = new Set(form.answerIds)
    next.has(id) ? next.delete(id) : next.add(id)
    form.answerIds = [...next].sort()
  } else {
    form.answerIds = [id]
  }
}

function changeType(type) {
  form.type = type
  form.answerIds = []
  if (type === 'judgment') {
    form.options = [
      { id: 'A', text: '对' },
      { id: 'B', text: '错' },
    ]
  } else if (!CHOICE_TYPES.includes(type)) {
    form.options = []
  } else if (form.options.length < 2) {
    form.options = [
      { id: 'A', text: '' },
      { id: 'B', text: '' },
    ]
  }
}

function submit() {
  error.value = ''
  const stem = form.stem.trim()
  if (!stem) {
    error.value = '题干不能为空'
    return
  }
  if (!isChoice.value) {
    if (!form.answer.trim() && !form.explanation.trim()) {
      error.value = '请填写参考答案或解析'
      return
    }
    emit('save', { stem, type: form.type, explanation: form.explanation.trim(), answer: form.answer.trim() })
    return
  }
  const options = form.options
    .map((option) => ({ id: option.id, text: option.text.trim() }))
    .filter((option) => option.text)
  if (options.length < 2) {
    error.value = '选项至少 2 个且不能为空'
    return
  }
  const ids = options.map((option) => option.id)
  if (!form.answerIds.length) {
    error.value = '请选择正确答案'
    return
  }
  if (form.answerIds.some((id) => !ids.includes(id))) {
    error.value = '正确答案引用了已删除的选项'
    return
  }
  if (form.type !== 'multiple' && form.answerIds.length !== 1) {
    error.value = '单选和判断题只能有一个正确答案'
    return
  }
  emit('save', { stem, type: form.type, explanation: form.explanation.trim(), answer: '', options, answer_ids: form.answerIds })
}
</script>

<template>
  <form class="editor-card" @submit.prevent="submit">
    <header class="editor-head">
      <h3>{{ question ? '编辑题目' : '新增题目' }}</h3>
      <button type="button" class="text-button" @click="$emit('cancel')">关闭</button>
    </header>

    <fieldset class="field">
      <legend>题型</legend>
      <div class="pick-row">
        <label v-for="type in TYPES" :key="type" class="pick">
          <input
            type="radio"
            name="question-type"
            :value="type"
            :checked="form.type === type"
            @change="changeType(type)"
          />
          {{ TYPE_LABELS[type] }}
        </label>
      </div>
    </fieldset>

    <label class="field">
      <span>题干</span>
      <textarea v-model="form.stem" rows="3" maxlength="5000" placeholder="支持多行，代码可写在 ``` 代码块里" />
    </label>

    <template v-if="isChoice">
      <fieldset class="option-editor">
        <legend>选项与正确答案</legend>
        <div v-for="option in form.options" :key="option.id" class="option-row">
          <label class="pick bare">
            <input
              :type="form.type === 'multiple' ? 'checkbox' : 'radio'"
              :name="`answer-${question?.id || 'new'}`"
              :checked="form.answerIds.includes(option.id)"
              @change="toggleAnswer(option.id)"
            />
            <span class="option-id">{{ option.id }}</span>
          </label>
          <input v-model="option.text" type="text" maxlength="500" :placeholder="`选项 ${option.id}`" />
          <button type="button" class="text-button" :disabled="form.options.length <= 2" @click="removeOption(option.id)">删除</button>
        </div>
        <button type="button" class="secondary-button" :disabled="!canAddOption" @click="addOption">添加选项</button>
      </fieldset>
    </template>
    <label v-else class="field">
      <span>答案</span>
      <textarea v-model="form.answer" rows="3" placeholder="背题时显示的内容；可先留空，导入后补充" />
      <span class="search-help">没有图片时答案可留空，但需保留解析；之后可在题目管理中补充答案。</span>
    </label>

    <label class="field">
      <span>解析与来源（选填）</span>
      <textarea v-model="form.explanation" rows="3" />
    </label>
    <p v-if="error" class="message error" role="alert">{{ error }}</p>
    <div class="form-actions">
      <button class="search-button" :disabled="saving">{{ saving ? '保存中…' : '保存' }}</button>
      <button type="button" class="secondary-button" :disabled="saving" @click="$emit('cancel')">取消</button>
    </div>
  </form>
</template>
