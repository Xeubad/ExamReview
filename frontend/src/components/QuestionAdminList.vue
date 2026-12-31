<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'

import Pagination from './Pagination.vue'
import QuestionEditor from './QuestionEditor.vue'
import QuestionOptions from './QuestionOptions.vue'
import { api } from '../api.js'
import { CHOICE_TYPES, shorten } from '../lib/quiz.js'
import {
  MAIN_TYPES,
  TYPE_LABELS,
  getAllowedSubtypes,
  getLanguageLabel,
  getSubtypeLabel,
} from '../lib/questionTypes.js'
import { hasAnswerContent } from '../lib/questionMedia.js'
import { branchesOfCourse, coursesOfYear, phasesOfBranch, yearsOfSchool, branchLabel } from '../lib/scope.js'
import { loadTaxonomy, notify, scopeReady, store } from '../store'

const PAGE_SIZE = 20
const items = ref([])
const total = ref(0)
const offset = ref(0)
const keyword = ref('')
const appliedKeyword = ref('')
const type = ref('')
const subtype = ref('')
const section = ref('')
const sections = ref([])
const loading = ref(false)
const error = ref('')
const editing = ref(null)
const creating = ref(false)
const saving = ref(false)
const selected = reactive(new Set())
const copyOpen = ref(false)
const copying = ref(false)
const copyTarget = reactive({ school_id: null, year_id: null, course_id: null, branch_id: null, phase_id: null })

const allSelected = computed(
  () => items.value.length > 0 && items.value.every((q) => selected.has(q.id)),
)
const copyYears = computed(() => yearsOfSchool(store.taxonomy, copyTarget.school_id))
const copyCourses = computed(() => coursesOfYear(store.taxonomy, copyTarget.year_id))
const copyBranches = computed(() => branchesOfCourse(store.taxonomy, copyTarget.course_id))
const copyPhases = computed(() => phasesOfBranch(store.taxonomy, copyTarget.branch_id))
const copyReady = computed(() =>
  Boolean(copyTarget.school_id && copyTarget.year_id && copyTarget.branch_id && copyTarget.phase_id),
)

const types = [
  { value: '', label: '全部题型' },
  ...MAIN_TYPES.map((value) => ({ value, label: TYPE_LABELS[value] })),
]
const allowedSubtypes = computed(() => getAllowedSubtypes(type.value))

function isAnswerPending(question) {
  return !CHOICE_TYPES.includes(question.type) && !hasAnswerContent(question)
}

let requestVersion = 0

function clearSelection() {
  selected.clear()
  copyOpen.value = false
  copyTarget.school_id = null
  copyTarget.year_id = null
  copyTarget.course_id = null
  copyTarget.branch_id = null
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
  copyTarget.year_id = null
  onTargetYear()
}

function onTargetYear() {
  copyTarget.course_id = null
  onTargetCourse()
}

function onTargetCourse() {
  copyTarget.branch_id = null
  onTargetBranch()
}

function onTargetBranch() {
  copyTarget.phase_id = null
}

async function copySelected() {
  if (!selected.size || !copyReady.value || copying.value) return
  copying.value = true
  error.value = ''
  try {
    const { branch_id, year_id, phase_id } = copyTarget
    const result = await api.copyQuestions({ question_ids: [...selected], branch_id, year_id, phase_id })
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
      subtype: subtype.value,
      section: section.value,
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
  if (!scopeReady.value || !window.confirm('清空当前分支、学年、阶段的全部题目和练习进度？模拟成绩快照保留。此操作不可恢复，请先导出备份。')) return
  saving.value = true
  try {
    const result = await api.clearQuestions({ ...store.scope })
    editing.value = null; creating.value = false
    await Promise.all([load(), loadTaxonomy()])
    notify(`已清空 ${result.deleted_questions} 道题目`)
  } catch (err) { error.value = err.message }
  finally { saving.value = false }
}

watch(type, (nextType) => {
  if (!getAllowedSubtypes(nextType).includes(subtype.value)) subtype.value = ''
  load()
})
watch(subtype, () => load())
watch(section, () => load())
async function loadSections() {
  if (!scopeReady.value) return
  try {
    const data = await api.questionSections(store.scope)
    sections.value = data.items || []
    if (section.value && !sections.value.some((item) => item.section === section.value)) section.value = ''
  } catch { sections.value = [] }
}
watch(
  () => [store.scope.branch_id, store.scope.year_id, store.scope.phase_id],
  () => { editing.value = null; creating.value = false; section.value = ''; load(); loadSections() },
)
onMounted(() => { load(); loadSections() })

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
      <select v-if="allowedSubtypes.length" v-model="subtype" class="filter-select" aria-label="细分题型过滤">
        <option value="">全部子型</option>
        <option v-for="item in allowedSubtypes" :key="item" :value="item">{{ getSubtypeLabel(item, type) }}</option>
      </select>
      <select v-model="section" class="filter-select" aria-label="章节过滤">
        <option value="">全部章节</option>
        <option v-for="item in sections" :key="item.section" :value="item.section">{{ item.section }}（{{ item.count }}）</option>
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
      <select v-model.number="copyTarget.year_id" aria-label="目标学年" :disabled="!copyYears.length" @change="onTargetYear">
        <option :value="null" disabled>目标学年</option>
        <option v-for="year in copyYears" :key="year.id" :value="year.id">{{ year.name }}</option>
      </select>
      <select v-model.number="copyTarget.course_id" aria-label="目标课程" :disabled="!copyCourses.length" @change="onTargetCourse">
        <option :value="null" disabled>目标课程</option>
        <option v-for="course in copyCourses" :key="course.id" :value="course.id">{{ course.name }}</option>
      </select>
      <select v-model.number="copyTarget.branch_id" aria-label="目标公共题库或班级" :disabled="!copyBranches.length" @change="onTargetBranch">
        <option :value="null" disabled>目标题库</option>
        <option v-for="branch in copyBranches" :key="branch.id" :value="branch.id">{{ branchLabel(branch) }}</option>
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
          <span v-if="question.subtype" class="state-badge">{{ getSubtypeLabel(question.subtype, question.type) }}</span>
          <span v-if="question.language && question.language !== 'text'" class="state-badge">{{ getLanguageLabel(question.language) }}</span>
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
