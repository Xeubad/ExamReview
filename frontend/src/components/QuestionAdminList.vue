<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'

import Pagination from './Pagination.vue'
import QuestionEditor from './QuestionEditor.vue'
import QuestionOptions from './QuestionOptions.vue'
import { api } from '../api.js'
import { CHOICE_TYPES, TYPE_LABELS, shorten } from '../lib/quiz.js'
import { hasAnswerContent } from '../lib/questionMedia.js'
import { subjectsOfSchool } from '../lib/scope.js'
import { loadTaxonomy, notify, scopeReady, store } from '../store'

const PAGE_SIZE = 20
const items = ref([])
const total = ref(0)
const offset = ref(0)
const keyword = ref('')
const appliedKeyword = ref('')
const type = ref('')
const loading = ref(false)
const error = ref('')
const editing = ref(null)
const creating = ref(false)
const saving = ref(false)
const selected = reactive(new Set())
const copyOpen = ref(false)
const copying = ref(false)
const copyTarget = reactive({ school_id: null, class_id: null, subject_id: null, term_id: null, phase_id: null })

const allSelected = computed(
  () => items.value.length > 0 && items.value.every((q) => selected.has(q.id)),
)
const copyClasses = computed(() => (store.taxonomy.classes || []).filter((group) => group.school_id === copyTarget.school_id))
const copySubjects = computed(() => subjectsOfSchool(store.taxonomy, copyTarget.school_id, copyTarget.class_id))
const copyTerms = computed(() =>
  store.taxonomy.terms.filter((t) => t.subject_id === copyTarget.subject_id),
)
const copyPhases = computed(() =>
  store.taxonomy.phases.filter((p) => p.term_id === copyTarget.term_id),
)
const copyReady = computed(() =>
  Boolean(
    copyTarget.school_id &&
      copyTarget.subject_id &&
      copyTarget.term_id &&
      copyTarget.phase_id,
  ),
)

const types = [
  { value: '', label: '全部题型' },
  ...Object.entries(TYPE_LABELS).map(([value, label]) => ({ value, label })),
]

function isAnswerPending(question) {
  return !CHOICE_TYPES.includes(question.type) && !hasAnswerContent(question)
}

let requestVersion = 0

function clearSelection() {
  selected.clear()
  copyOpen.value = false
  copyTarget.school_id = null
  copyTarget.class_id = null
  copyTarget.subject_id = null
  copyTarget.term_id = null
  copyTarget.phase_id = null
}

function toggle(id) {
  if (selected.has(id)) selected.delete(id)
  else selected.add(id)
  if (!selected.size) copyOpen.value = false
}

function toggleAll() {
  if (allSelected.value) items.value.forEach((q) => selected.delete(q.id))
  else items.value.forEach((q) => selected.add(q.id))
}

function onTargetSchool() {
  copyTarget.class_id = null
  onTargetClass()
}

function onTargetClass() {
  copyTarget.subject_id = null
  onTargetSubject()
}

function onTargetSubject() {
  copyTarget.term_id = null
  copyTarget.phase_id = null
}

function onTargetTerm() {
  copyTarget.phase_id = null
}

async function copySelected() {
  if (!selected.size || !copyReady.value || copying.value) return
  copying.value = true
  error.value = ''
  try {
    const { school_id, subject_id, term_id, phase_id } = copyTarget
    const result = await api.copyQuestions({ question_ids: [...selected], school_id, subject_id, term_id, phase_id })
    notify(
      result.skipped
        ? `复制 ${result.copied} 题，跳过 ${result.skipped} 题（目标范围已存在）`
        : `已复制 ${result.copied} 题`,
    )
    clearSelection()
    await Promise.all([load(), loadTaxonomy()])
  } catch (err) {
    error.value = err.message
  } finally {
    copying.value = false
  }
}

async function load(reset = true) {
  const version = ++requestVersion
  clearSelection()
  if (reset) offset.value = 0
  items.value = []
  total.value = 0
  error.value = ''
  loading.value = false
  if (!scopeReady.value) return
  loading.value = true
  try {
    const data = await api.search({
      ...store.scope,
      q: appliedKeyword.value,
      type: type.value,
      limit: PAGE_SIZE,
      offset: offset.value,
    })
    if (version !== requestVersion) return
    if (data.total > 0 && offset.value >= data.total) {
      offset.value = Math.floor((data.total - 1) / PAGE_SIZE) * PAGE_SIZE
      return load(false)
    }
    items.value = data.items
    total.value = data.total
  } catch (err) {
    if (version === requestVersion) error.value = err.message
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function search() {
  appliedKeyword.value = keyword.value.trim()
  load()
}

async function save(payload) {
  saving.value = true
  error.value = ''
  try {
    if (editing.value) {
      await api.updateQuestion(editing.value.id, payload)
      notify('题目已更新')
    } else {
      await api.createQuestion(store.scope, payload)
      notify('题目已新增')
    }
    editing.value = null
    creating.value = false
    await Promise.all([load(false), loadTaxonomy()])
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = false
  }
}

async function remove(question) {
  if (!window.confirm(`删除题目「${shorten(question.stem, 24)}」？此操作不可恢复。`)) return
  try {
    await api.deleteQuestion(question.id)
    notify('题目已删除')
    await Promise.all([load(false), loadTaxonomy()])
  } catch (err) {
    error.value = err.message
  }
}

async function clearScope() {
  if (!scopeReady.value || !window.confirm('清空当前科目、学期、阶段的全部题目和练习进度？模拟成绩快照保留。此操作不可恢复，请先导出备份。')) return
  saving.value = true
  try {
    const result = await api.clearQuestions({ ...store.scope })
    editing.value = null; creating.value = false
    await Promise.all([load(), loadTaxonomy()])
    notify(`已清空 ${result.deleted_questions} 道题目`)
  } catch (err) { error.value = err.message }
  finally { saving.value = false }
}

watch(type, () => load())
watch(
  () => [store.scope.subject_id, store.scope.term_id, store.scope.phase_id],
  () => { editing.value = null; creating.value = false; load() },
)
onMounted(() => load())

defineExpose({ reload: load })
</script>

<template>
  <div class="admin-list">
    <QuestionEditor
      v-if="creating || editing"
      :question="editing"
      :saving="saving"
      @save="save"
      @cancel="creating = false; editing = null"
    />

    <form class="search-form" role="search" @submit.prevent="search">
      <label class="sr-only" for="manage-keyword">搜索题目</label>
      <input id="manage-keyword" v-model="keyword" type="search" maxlength="500" placeholder="搜索题目、答案或选项" />
      <select v-model="type" class="filter-select" aria-label="题型过滤">
        <option v-for="item in types" :key="item.value" :value="item.value">{{ item.label }}</option>
      </select>
      <button class="search-button">搜索</button>
      <button type="button" class="secondary-button" :disabled="saving || !scopeReady" @click="creating = true; editing = null">新增题目</button>
      <button type="button" class="text-button danger" :disabled="saving || loading || !scopeReady" @click="clearScope">清空当前范围</button>
    </form>

    <div v-if="items.length" class="select-bar">
      <label class="pick">
        <input type="checkbox" :checked="allSelected" @change="toggleAll" />
        全选当前页
      </label>
      <span class="select-count">
        {{ selected.size ? `已选 ${selected.size} 题` : '勾选题目后可复制到其他范围' }}
      </span>
      <button
        v-if="selected.size"
        type="button"
        class="secondary-button"
        @click="copyOpen = !copyOpen"
      >{{ copyOpen ? '收起复制' : '复制到…' }}</button>
    </div>

    <div v-if="selected.size && copyOpen" class="copy-bar">
      <select v-model.number="copyTarget.school_id" aria-label="目标学校" @change="onTargetSchool">
        <option :value="null" disabled>目标学校</option>
        <option v-for="school in store.taxonomy.schools" :key="school.id" :value="school.id">
          {{ school.name }}
        </option>
      </select>
      <select v-if="copyClasses.length" v-model.number="copyTarget.class_id" aria-label="目标班级" @change="onTargetClass">
        <option :value="null">公共题库</option>
        <option v-for="group in copyClasses" :key="group.id" :value="group.id">{{ group.name }}</option>
      </select>
      <select
        v-model.number="copyTarget.subject_id"
        aria-label="目标科目"
        :disabled="!copySubjects.length"
        @change="onTargetSubject"
      >
        <option :value="null" disabled>目标科目</option>
        <option v-for="subject in copySubjects" :key="subject.id" :value="subject.id">
          {{ subject.name }}
        </option>
      </select>
      <select
        v-model.number="copyTarget.term_id"
        aria-label="目标学期"
        :disabled="!copyTerms.length"
        @change="onTargetTerm"
      >
        <option :value="null" disabled>目标学期</option>
        <option v-for="term in copyTerms" :key="term.id" :value="term.id">{{ term.name }}</option>
      </select>
      <select v-model.number="copyTarget.phase_id" aria-label="目标阶段" :disabled="!copyPhases.length">
        <option :value="null" disabled>目标阶段</option>
        <option v-for="phase in copyPhases" :key="phase.id" :value="phase.id">{{ phase.name }}</option>
      </select>
      <button
        type="button"
        class="search-button"
        :disabled="!copyReady || copying"
        @click="copySelected"
      >复制 {{ selected.size }} 题</button>
    </div>

    <p v-if="error" class="message error" role="alert">{{ error }}</p>
    <p v-if="loading" class="state-message">正在加载…</p>
    <p v-else-if="!items.length" class="state-message">当前范围没有题目，导入或新增后即可管理。</p>

    <ul v-else class="admin-rows">
      <li v-for="question in items" :key="question.id" class="admin-row">
        <div class="admin-row-main">
          <label class="pick bare">
            <input
              type="checkbox"
              class="row-select"
              :checked="selected.has(question.id)"
              :aria-label="`选择题目：${shorten(question.stem, 30)}`"
              @change="toggle(question.id)"
            />
          </label>
          <span class="type-chip">{{ TYPE_LABELS[question.type] }}</span>
          <span v-if="isAnswerPending(question)" class="pending-chip">答案待补充</span>
          <span class="admin-stem">{{ shorten(question.stem, 60) }}</span>
        </div>
        <div class="admin-row-actions">
          <button class="text-button" @click="editing = question; creating = false">编辑</button>
          <button class="text-button danger" @click="remove(question)">删除</button>
        </div>
        <QuestionOptions
          v-if="question.options.length"
          mode="review"
          :question="question"
          :model-value="[]"
        />
      </li>
    </ul>

    <Pagination
      :total="total"
      :limit="PAGE_SIZE"
      :offset="offset"
      :busy="loading"
      @change="(delta) => { offset = Math.max(0, offset + delta * PAGE_SIZE); load(false) }"
    />
  </div>
</template>
