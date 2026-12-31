<script setup>
import { computed, reactive, ref, watch } from 'vue'

import { CHOICE_TYPES } from '../lib/quiz.js'
import {
  ALLOWED_LANGUAGES,
  LANGUAGE_LABELS,
  MAIN_TYPES,
  TYPE_LABELS,
  getAllowedSubtypes,
  getSubtypeLabel,
  normalizeLanguage,
  normalizeSubtype,
} from '../lib/questionTypes.js'
import { api } from '../api.js'
import MediaImage from './MediaImage.vue'

const props = defineProps({
  question: { type: Object, default: null },
  saving: Boolean,
})
const emit = defineEmits(['save', 'cancel'])

const TYPES = MAIN_TYPES
const LETTERS = 'ABCDEFGH'

const form = reactive({
  type: 'qa',
  subtype: 'general',
  language: 'text',
  stem: '',
  answer: '',
  explanation: '',
  options: [],
  answerIds: [],
  images: [],
  tables: [],
  section: '',
  source_location: '',
})
const error = ref('')
const uploading = ref(false)

const isChoice = computed(() => CHOICE_TYPES.includes(form.type))
const allowedSubtypes = computed(() => getAllowedSubtypes(form.type))
const hasSubtypes = computed(() => allowedSubtypes.value.length > 0)
const showLanguage = computed(() => form.type === 'code' || form.type === 'qa')
const canAddOption = computed(() => form.options.length < 8)

function reset(source) {
  error.value = ''
  if (!source) {
    const subtype = normalizeSubtype('qa', '')
    Object.assign(form, {
      type: 'qa',
      subtype,
      language: normalizeLanguage('', subtype),
      stem: '',
      answer: '',
      explanation: '',
      options: [],
      answerIds: [],
      images: [],
      tables: [],
      section: '',
      source_location: '',
    })
    return
  }
  const type = source.type || 'qa'
  const subtype = normalizeSubtype(type, source.subtype)
  Object.assign(form, {
    type,
    subtype,
    language: normalizeLanguage(source.language, subtype),
    stem: source.stem || '',
    explanation: source.explanation || '',
    answer: !CHOICE_TYPES.includes(type) ? source.answer || '' : '',
    options: (source.options || []).map((option) => ({ id: option.id, text: option.text })),
    answerIds: !CHOICE_TYPES.includes(type) ? [] : [...(source.answer_ids || [])],
    images: (source.images || []).map((image) => ({ ...image })),
    tables: (source.tables || []).map((table) => ({ ...table })),
    section: source.section || '',
    source_location: source.source_location || '',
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
  if (!getAllowedSubtypes(type).includes(form.subtype)) {
    form.subtype = ''
  }
  if (type !== 'code' && type !== 'qa') {
    form.language = ''
  } else if (!form.language) {
    form.language = normalizeLanguage('', form.subtype)
  }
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

function onSubtypeChange() {
  if (form.subtype === 'sql_query' && (!form.language || form.language === 'text')) {
    form.language = 'sql'
  }
}

async function addImages(event) {
  const files = [...(event.target.files || [])]
  if (!files.length) return
  error.value = ''
  uploading.value = true
  try {
    for (const file of files) {
      if (!['image/png', 'image/jpeg'].includes(file.type)) throw new Error('仅支持 PNG 或 JPEG 图片')
      const asset = await api.uploadQuestionMedia(file)
      form.images.push({ id: asset.id, placement: 'stem', alt: '' })
    }
  } catch (err) {
    error.value = err.message
  } finally {
    uploading.value = false
    event.target.value = ''
  }
}

function addTable() {
  form.tables.push({ markdown: '', placement: 'stem' })
}

function submit() {
  error.value = ''
  const stem = form.stem.trim()
  if (!stem) {
    error.value = '题干不能为空'
    return
  }
  const media = { images: form.images.filter((item) => item.id), tables: form.tables.filter((item) => String(item.markdown || '').trim()) }
  const metadata = {
    subtype: hasSubtypes.value ? form.subtype : '',
    language: showLanguage.value ? form.language : '',
  }
  if (!isChoice.value) {
    const hasAnswerMedia = media.images.some((item) => ['answer', 'explanation'].includes(item.placement))
      || media.tables.some((item) => ['answer', 'explanation'].includes(item.placement))
    if (!form.answer.trim() && !form.explanation.trim() && !hasAnswerMedia) {
      error.value = '请填写参考答案或解析'
      return
    }
    emit('save', { stem, type: form.type, ...metadata, explanation: form.explanation.trim(), answer: form.answer.trim(), section: form.section.trim(), source_location: form.source_location.trim(), ...media })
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
  emit('save', { stem, type: form.type, ...metadata, explanation: form.explanation.trim(), answer: '', options, answer_ids: form.answerIds, section: form.section.trim(), source_location: form.source_location.trim(), ...media })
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

    <div v-if="hasSubtypes || showLanguage" class="field-row">
      <label v-if="hasSubtypes" class="field">
        <span>细分题型</span>
        <select v-model="form.subtype" @change="onSubtypeChange">
          <option value="">默认</option>
          <option v-for="subtype in allowedSubtypes" :key="subtype" :value="subtype">
            {{ getSubtypeLabel(subtype, form.type) }}
          </option>
        </select>
      </label>
      <label v-if="showLanguage" class="field">
        <span>代码 / 内容语言</span>
        <select v-model="form.language">
          <option v-for="lang in ALLOWED_LANGUAGES" :key="lang" :value="lang">
            {{ LANGUAGE_LABELS[lang] }}
          </option>
        </select>
      </label>
    </div>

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
    <div class="field-row">
      <label class="field">
        <span>章节 / 题型分组</span>
        <input v-model="form.section" maxlength="200" placeholder="如：单选题、简答题" />
      </label>
      <label class="field">
        <span>原稿位置</span>
        <input v-model="form.source_location" maxlength="300" placeholder="如：单选题 第 12 题" />
      </label>
    </div>
    <section class="editor-card">
      <h4>题目配图与表格</h4>
      <p class="search-help">图片仅在保存题目后写入题库；取消编辑不会删除已上传的临时图片。支持 PNG/JPEG，可分别放到题干、选项、答案或解析。</p>
      <div v-for="(image, index) in form.images" :key="image.id" class="docx-attachment-item">
        <MediaImage :image="image" />
        <div class="docx-attachment-fields">
          <label>位置
            <select v-model="image.placement">
              <option value="stem">题干</option>
              <option v-if="isChoice" value="option">选项</option>
              <option value="answer">答案</option>
              <option value="explanation">解析</option>
            </select>
          </label>
          <label v-if="image.placement === 'option'">选项
            <select v-model="image.option_id">
              <option v-for="option in form.options" :key="option.id" :value="option.id">{{ option.id }}</option>
            </select>
          </label>
          <label>替代文字
            <input v-model="image.alt" maxlength="300" />
          </label>
          <button type="button" class="text-button" @click="form.images.splice(index, 1)">移除</button>
        </div>
      </div>
      <label class="field">
        <span>添加图片</span>
        <input type="file" accept="image/png,image/jpeg" multiple :disabled="uploading || saving" @change="addImages" />
      </label>
      <div v-for="(table, index) in form.tables" :key="index" class="field">
        <label>表格位置
          <select v-model="table.placement">
            <option value="stem">题干</option>
            <option value="answer">答案</option>
            <option value="explanation">解析</option>
          </select>
        </label>
        <textarea v-model="table.markdown" rows="3" placeholder="| 列一 | 列二 |&#10;| --- | --- |&#10;| 内容 | 内容 |" />
        <button type="button" class="text-button" @click="form.tables.splice(index, 1)">移除表格</button>
      </div>
      <button type="button" class="secondary-button" @click="addTable">添加表格</button>
    </section>
    <p v-if="error" class="message error" role="alert">{{ error }}</p>
    <div class="form-actions">
      <button class="search-button" :disabled="saving || uploading">{{ saving ? '保存中…' : uploading ? '图片上传中…' : '保存' }}</button>
      <button type="button" class="secondary-button" :disabled="saving" @click="$emit('cancel')">取消</button>
    </div>
  </form>
</template>
