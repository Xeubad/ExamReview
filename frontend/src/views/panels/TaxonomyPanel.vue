<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import { api } from '../../api.js'
import {
  branchesOfCourse,
  branchLabel,
  classesOfSchool,
  coursesOfYear,
  phasesOfBranch,
  yearsOfSchool,
} from '../../lib/scope.js'
import { loadTaxonomy, notify, store } from '../../store'

const busy = ref(false)
const error = ref('')
const collapsed = ref(new Set())
const adding = ref(null)
const addingName = ref('')
const addingClassId = ref(null)
const editing = ref(null)
const editingName = ref('')
const moving = ref(null)
const moveTargetId = ref(null)
const menu = ref(null)
const menuEl = ref(null)
const menuStyle = ref({})
let menuTriggerEl = null
const classModal = ref(null)

const schools = computed(() => store.taxonomy?.schools || [])

const schoolNodes = computed(() =>
  schools.value.map((school) => {
    const allBranches = store.taxonomy?.branches || []
    return {
      ...school,
      classes: classesOfSchool(store.taxonomy, school.id).map((item) => ({
        ...item,
        branch_count: allBranches.filter((branch) => branch.class_id === item.id).length,
      })),
      years: yearsOfSchool(store.taxonomy, school.id).map((year) => ({
        ...year,
        courses: coursesOfYear(store.taxonomy, year.id).map((course) => ({
          ...course,
          branches: branchesOfCourse(store.taxonomy, course.id).map((branch) => ({
            ...branch,
            phases: phasesOfBranch(store.taxonomy, branch.id),
          })),
        })),
      })),
    }
  }),
)

const classModalSchool = computed(() => {
  const schoolId = classModal.value?.schoolId
  if (schoolId == null) return null
  return schoolNodes.value.find((school) => school.id === schoolId) || null
})

function isCollapsed(key) {
  return collapsed.value.has(key)
}

function toggle(key) {
  const next = new Set(collapsed.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  collapsed.value = next
}

function expand(key) {
  if (!collapsed.value.has(key)) return
  const next = new Set(collapsed.value)
  next.delete(key)
  collapsed.value = next
}

function resetForms() {
  cancelAdd()
  cancelRename()
  cancelMove()
}

function isAdding(kind, parentId) {
  return adding.value?.kind === kind && adding.value?.parentId === parentId
}

function availableClasses(course) {
  const used = new Set((course.branches || []).filter((branch) => branch.class_id != null).map((branch) => branch.class_id))
  return (store.taxonomy?.classes || []).filter((item) => item.school_id === course.school_id && !used.has(item.id))
}

function startAdd(kind, parentId, parentKey, course = null) {
  if (busy.value) return
  error.value = ''
  cancelRename()
  cancelMove()
  adding.value = { kind, parentId }
  addingName.value = ''
  addingClassId.value = null
  if (kind === 'branch' && course) {
    const options = availableClasses(course)
    addingClassId.value = options[0]?.id ?? null
  }
  if (parentKey) expand(parentKey)
}

function cancelAdd() {
  adding.value = null
  addingName.value = ''
  addingClassId.value = null
}

async function submitAdd() {
  if (!adding.value) return
  const { kind, parentId } = adding.value
  const name = addingName.value.trim()
  if (kind !== 'branch' && !name) {
    error.value = '名称不能为空'
    return
  }
  if (kind === 'branch' && addingClassId.value == null) {
    error.value = '请选择要加入的班级；没有班级时先在学校的「班级管理」里新建'
    return
  }
  const body = { kind, name }
  if (kind !== 'school') body.parent_id = parentId
  if (kind === 'branch') body.class_id = addingClassId.value
  busy.value = true
  error.value = ''
  try {
    await api.createTaxonomy(body)
    cancelAdd()
    await loadTaxonomy()
    notify('分类已创建')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

function startRename(kind, node) {
  if (busy.value) return
  error.value = ''
  cancelAdd()
  cancelMove()
  editing.value = { kind, id: node.id, name: node.name }
  editingName.value = node.name
}

function cancelRename() {
  editing.value = null
  editingName.value = ''
}

function isEditing(kind, id) {
  return editing.value?.kind === kind && editing.value?.id === id
}

async function saveRename(kind, node) {
  const trimmed = editingName.value.trim()
  if (!trimmed) {
    error.value = '名称不能为空'
    return
  }
  if (trimmed === node.name) {
    cancelRename()
    return
  }
  busy.value = true
  error.value = ''
  try {
    await api.renameTaxonomy(kind, node.id, trimmed)
    cancelRename()
    await loadTaxonomy()
    notify('分类已改名')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

function targetsFor(kind, parentId, school) {
  if (kind === 'courses') {
    return (school.years || [])
      .filter((year) => year.id !== parentId)
      .map((year) => ({ id: year.id, label: year.name }))
  }
  if (kind === 'branches') {
    const targets = []
    for (const year of school.years || []) {
      for (const course of year.courses || []) {
        if (course.id !== parentId) targets.push({ id: course.id, label: `${year.name} / ${course.name}` })
      }
    }
    return targets
  }
  if (kind === 'phases') {
    const targets = []
    for (const year of school.years || []) {
      for (const course of year.courses || []) {
        for (const branch of course.branches || []) {
          if (branch.id !== parentId) {
            targets.push({ id: branch.id, label: `${year.name} / ${course.name} / ${branchLabel(branch)}` })
          }
        }
      }
    }
    return targets
  }
  return []
}

function startMove(kind, node, parentId) {
  if (busy.value) return
  error.value = ''
  cancelAdd()
  cancelRename()
  moving.value = { kind, id: node.id, parentId, name: node.name }
  moveTargetId.value = null
}

function cancelMove() {
  moving.value = null
  moveTargetId.value = null
}

function isMoving(kind, id) {
  return moving.value?.kind === kind && moving.value?.id === id
}

async function submitMove(school) {
  if (!moving.value || moveTargetId.value == null || busy.value) return
  const target = targetsFor(moving.value.kind, moving.value.parentId, school).find(
    (item) => item.id === moveTargetId.value,
  )
  if (!target) return
  busy.value = true
  error.value = ''
  try {
    const result = await api.moveTaxonomy(moving.value.kind, moving.value.id, target.id)
    const message = result.moved ? `「${moving.value.name}」已移到「${target.label}」` : '分类位置没有变化'
    cancelMove()
    await loadTaxonomy()
    notify(message)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function moveOrder(kind, node, direction) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await api.orderTaxonomy(kind, node.id, direction)
    if (result.moved) {
      await loadTaxonomy()
      notify(`${node.name} 已${direction === 'up' ? '上移' : '下移'}`)
    }
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function refresh() {
  error.value = ''
  try {
    await loadTaxonomy()
    notify('分类已刷新')
  } catch (err) {
    error.value = err.message
  }
}

async function remove(node, label) {
  const kind = node.kind
  const count = node.question_count || 0
  if (kind === 'classes' && node.branch_count) {
    error.value = `班级「${label}」被 ${node.branch_count} 个课程分支引用，请先移动或删除这些分支`
    return
  }
  let message
  if (kind === 'classes') {
    message = `删除班级「${label}」？`
  } else if (kind === 'schools') {
    message = count
      ? `「${label}」下还有 ${count} 道题目，删除学校会连同其下全部课程、题目与学习进度一起删除，确定继续？`
      : `删除学校「${label}」会连同其下全部学年、课程、分支和阶段一起删除，确定继续？`
  } else if (count) {
    message = `「${label}」下还有 ${count} 道题目，删除分类会连同题目一起删除，确定继续？`
  } else {
    message = `删除分类「${label}」会连同其下全部分类一起删除，确定继续？`
  }
  if (!window.confirm(message)) return
  busy.value = true
  error.value = ''
  try {
    await api.deleteTaxonomy(kind, node.id, count > 0)
    cancelAdd()
    cancelRename()
    cancelMove()
    await loadTaxonomy()
    notify('分类已删除')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

function isMenuOpen(kind, id) {
  return menu.value?.kind === kind && menu.value?.node?.id === id
}

function closeMenu() {
  menu.value = null
  menuTriggerEl = null
}

function openNodeMenu(payload, event) {
  const trigger = event.currentTarget
  if (menu.value && menuTriggerEl === trigger) {
    closeMenu()
    return
  }
  menuTriggerEl = trigger
  const rect = trigger.getBoundingClientRect()
  menuStyle.value = {
    top: `${rect.bottom + 4}px`,
    left: `${Math.max(8, rect.right - 176)}px`,
  }
  menu.value = payload
  nextTick(() => {
    const el = menuEl.value
    if (!el || !menu.value || !menuTriggerEl) return
    const margin = 8
    const rectNow = menuTriggerEl.getBoundingClientRect()
    const width = el.offsetWidth
    const height = el.offsetHeight
    let left = rectNow.right - width
    left = Math.max(margin, Math.min(left, window.innerWidth - width - margin))
    let top = rectNow.bottom + 4
    if (top + height > window.innerHeight - margin) {
      const above = rectNow.top - height - 4
      top = above >= margin ? above : Math.max(margin, window.innerHeight - height - margin)
    }
    menuStyle.value = { top: `${top}px`, left: `${left}px` }
  })
}

function takeMenu() {
  const item = menu.value
  closeMenu()
  return item
}

function menuRename() {
  const item = takeMenu()
  if (item) startRename(item.kind, item.node)
}

function menuMove() {
  const item = takeMenu()
  if (item) startMove(item.kind, item.node, item.parentId)
}

function menuOrder(direction) {
  const item = takeMenu()
  if (item) moveOrder(item.kind, item.node, direction)
}

function menuRemove() {
  const item = takeMenu()
  if (item) remove({ ...item.node, kind: item.kind }, item.label)
}

async function clearPhaseQuestions(item) {
  if (busy.value || item.kind !== 'phases') return
  const count = item.node.question_count || 0
  if (!count) {
    notify(`${item.label} 下没有题目`)
    return
  }
  if (!window.confirm(`清空「${item.label}」的全部 ${count} 道题目和练习进度？历史模拟快照仍保留题目文本。此操作不可恢复，请先导出备份。`)) return
  busy.value = true
  error.value = ''
  try {
    const result = await api.clearQuestions(item.clearScope)
    await loadTaxonomy()
    notify(`已清空「${item.label}」的 ${result.deleted_questions} 道题目`)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

function menuClearQuestions() {
  const item = takeMenu()
  if (item) clearPhaseQuestions(item)
}

function openClassModal(school) {
  closeMenu()
  resetForms()
  error.value = ''
  classModal.value = { schoolId: school.id }
}

function closeClassModal() {
  classModal.value = null
  cancelAdd()
  cancelRename()
  error.value = ''
}

function onDocumentClick() {
  if (menu.value) closeMenu()
}

function onDocumentKeydown(event) {
  if (event.key !== 'Escape') return
  if (menu.value) {
    closeMenu()
    return
  }
  if (classModal.value && !adding.value && !editing.value) closeClassModal()
}

function onViewportChange() {
  if (menu.value) closeMenu()
}

onMounted(() => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('resize', onViewportChange)
  window.addEventListener('scroll', onViewportChange, true)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('resize', onViewportChange)
  window.removeEventListener('scroll', onViewportChange, true)
})
</script>

<template>
  <div class="taxonomy-panel">
    <section class="panel">
      <div class="taxonomy-head">
        <h2 class="panel-title">分类树</h2>
        <div class="taxonomy-head-actions">
          <button class="secondary-button" @click="startAdd('school', 0)">新增学校</button>
          <button class="text-button" @click="refresh">刷新</button>
        </div>
      </div>

      <form v-if="isAdding('school', 0)" class="tax-add" @submit.prevent="submitAdd">
        <input v-model="addingName" maxlength="100" placeholder="学校名称" aria-label="新增学校名称" />
        <button class="search-button" :disabled="busy">创建</button>
        <button type="button" class="text-button" @click="cancelAdd">取消</button>
      </form>

      <p v-if="error && !classModalSchool" class="message error" role="alert">{{ error }}</p>
      <p class="search-help">
        层级：学校 → 学年 → 课程 → 公共题库/班级 → 阶段。每层都可以改名、删除和上下移动；
        课程、公共题库/班级和阶段还可以移动到同校的其他上级，题目与学习记录会随分类一起移动。
        删除分类会移除其下全部题目，历史模拟快照仍保留题目文本；阶段菜单的「清理题库」只清空该阶段题目，
        保留阶段分类。
      </p>

      <div v-if="!schoolNodes.length" class="empty-state">
        <h3>还没有任何分类</h3>
        <p>先建一所学校，再逐级添加学年、课程、公共题库/班级和阶段。</p>
        <button class="search-button" @click="startAdd('school', 0)">新增第一所学校</button>
      </div>

      <div v-else class="tax-schools">
        <article v-for="school in schoolNodes" :key="school.id" class="tax-school">
          <header class="tax-row tax-school-head">
            <div class="tax-row-main">
              <button
                class="tax-toggle"
                :aria-expanded="!isCollapsed(`school:${school.id}`)"
                :aria-label="`${isCollapsed(`school:${school.id}`) ? '展开' : '收起'}学校「${school.name}」`"
                @click="toggle(`school:${school.id}`)"
              >{{ isCollapsed(`school:${school.id}`) ? '▸' : '▾' }}</button>
              <span class="tax-level">学校</span>
              <template v-if="isEditing('schools', school.id)">
                <input
                  v-model="editingName"
                  class="rename-input"
                  maxlength="100"
                  :aria-label="`把「${school.name}」改成`"
                  @keyup.enter="saveRename('schools', school)"
                  @keyup.esc="cancelRename"
                />
              </template>
              <strong v-else class="tax-name">{{ school.name }}</strong>
            </div>
            <div class="tax-row-actions">
              <span class="tax-count">{{ school.question_count }} 题</span>
              <template v-if="isEditing('schools', school.id)">
                <button class="text-button" :disabled="busy" @click="saveRename('schools', school)">保存</button>
                <button class="text-button" @click="cancelRename">取消</button>
              </template>
              <template v-else>
                <button type="button" class="tax-add-button" @click="openClassModal(school)">班级管理</button>
                <button type="button" class="tax-add-button" @click="startAdd('year', school.id, `school:${school.id}`)">＋学年</button>
                <button
                  type="button"
                  class="tax-more"
                  aria-haspopup="menu"
                  :aria-expanded="isMenuOpen('schools', school.id)"
                  :aria-label="`更多操作：${school.name}`"
                  @click.stop="openNodeMenu({ kind: 'schools', node: school, label: school.name, parentId: 0, index: 0, total: 1, canMove: false, canUp: false, canDown: false }, $event)"
                >···</button>
              </template>
            </div>
          </header>

          <div v-if="!isCollapsed(`school:${school.id}`)" class="tax-children tax-school-body">
            <form v-if="isAdding('year', school.id)" class="tax-add" @submit.prevent="submitAdd">
              <input v-model="addingName" maxlength="100" placeholder="学年名称（如 2026-2027-1）" :aria-label="`在「${school.name}」下新增学年`" />
              <button class="search-button" :disabled="busy">创建</button>
              <button type="button" class="text-button" @click="cancelAdd">取消</button>
            </form>

            <p v-if="!school.years.length" class="tax-empty">还没有学年，点上方「＋学年」添加。</p>

            <div v-for="(year, yearIndex) in school.years" :key="year.id" class="tax-year">
              <div class="tax-row tax-year-row">
                <div class="tax-row-main">
                  <button
                    class="tax-toggle"
                    :aria-expanded="!isCollapsed(`year:${year.id}`)"
                    :aria-label="`${isCollapsed(`year:${year.id}`) ? '展开' : '收起'}学年「${year.name}」`"
                    @click="toggle(`year:${year.id}`)"
                  >{{ isCollapsed(`year:${year.id}`) ? '▸' : '▾' }}</button>
                  <span class="tax-level">学年</span>
                  <template v-if="isEditing('years', year.id)">
                    <input v-model="editingName" class="rename-input" maxlength="100" :aria-label="`把学年「${year.name}」改成`" @keyup.enter="saveRename('years', year)" @keyup.esc="cancelRename" />
                  </template>
                  <strong v-else class="tax-name">{{ year.name }}</strong>
                </div>
                <div class="tax-row-actions">
                  <span class="tax-count">{{ year.question_count }} 题</span>
                  <template v-if="isEditing('years', year.id)">
                    <button class="text-button" :disabled="busy" @click="saveRename('years', year)">保存</button>
                    <button class="text-button" @click="cancelRename">取消</button>
                  </template>
                  <template v-else>
                    <button type="button" class="tax-add-button" @click="startAdd('course', year.id, `year:${year.id}`)">＋课程</button>
                    <button
                      type="button"
                      class="tax-more"
                      aria-haspopup="menu"
                      :aria-expanded="isMenuOpen('years', year.id)"
                      :aria-label="`更多操作：${year.name}`"
                      @click.stop="openNodeMenu({ kind: 'years', node: year, label: year.name, parentId: school.id, index: yearIndex, total: school.years.length, canMove: false, canUp: yearIndex > 0, canDown: yearIndex < school.years.length - 1 }, $event)"
                    >···</button>
                  </template>
                </div>
              </div>

              <div v-if="!isCollapsed(`year:${year.id}`)" class="tax-children">
                <form v-if="isAdding('course', year.id)" class="tax-add" @submit.prevent="submitAdd">
                  <input v-model="addingName" maxlength="100" placeholder="课程名称" :aria-label="`在「${year.name}」下新增课程`" />
                  <button class="search-button" :disabled="busy">创建</button>
                  <button type="button" class="text-button" @click="cancelAdd">取消</button>
                </form>

                <p v-if="!year.courses.length" class="tax-empty">还没有课程，点上方「＋课程」添加。</p>

                <article v-for="(course, courseIndex) in year.courses" :key="course.id" class="tax-course">
                  <div class="tax-row tax-course-row">
                    <div class="tax-row-main">
                      <button
                        class="tax-toggle"
                        :aria-expanded="!isCollapsed(`course:${course.id}`)"
                        :aria-label="`${isCollapsed(`course:${course.id}`) ? '展开' : '收起'}课程「${course.name}」`"
                        @click="toggle(`course:${course.id}`)"
                      >{{ isCollapsed(`course:${course.id}`) ? '▸' : '▾' }}</button>
                      <span class="tax-level">课程</span>
                      <template v-if="isEditing('courses', course.id)">
                        <input v-model="editingName" class="rename-input" maxlength="100" :aria-label="`把课程「${course.name}」改成`" @keyup.enter="saveRename('courses', course)" @keyup.esc="cancelRename" />
                      </template>
                      <span v-else class="tax-name">{{ course.name }}</span>
                    </div>
                    <div class="tax-row-actions">
                      <span class="tax-count">{{ course.question_count }} 题</span>
                      <template v-if="isEditing('courses', course.id)">
                        <button class="text-button" :disabled="busy" @click="saveRename('courses', course)">保存</button>
                        <button class="text-button" @click="cancelRename">取消</button>
                      </template>
                      <template v-else>
                        <button type="button" class="tax-add-button" @click="startAdd('branch', course.id, `course:${course.id}`, { ...course, school_id: school.id })">＋班级分支</button>
                        <button
                          type="button"
                          class="tax-more"
                          aria-haspopup="menu"
                          :aria-expanded="isMenuOpen('courses', course.id)"
                          :aria-label="`更多操作：${course.name}`"
                          @click.stop="openNodeMenu({ kind: 'courses', node: course, label: course.name, parentId: year.id, index: courseIndex, total: year.courses.length, canMove: targetsFor('courses', year.id, school).length > 0, canUp: courseIndex > 0, canDown: courseIndex < year.courses.length - 1 }, $event)"
                        >···</button>
                      </template>
                    </div>
                  </div>

                  <form v-if="isMoving('courses', course.id)" class="tax-add tax-subform" @submit.prevent="submitMove(school)">
                    <label>移动「{{ course.name }}」到学年
                      <select v-model.number="moveTargetId" :disabled="busy">
                        <option :value="null" disabled>请选择目标</option>
                        <option v-for="target in targetsFor('courses', year.id, school)" :key="target.id" :value="target.id">{{ target.label }}</option>
                      </select>
                    </label>
                    <span>整门课程及 {{ course.question_count }} 道题将一起移动，学习记录保留。</span>
                    <button class="search-button" :disabled="busy || moveTargetId == null">确认移动</button>
                    <button type="button" class="text-button" :disabled="busy" @click="cancelMove">取消</button>
                  </form>

                  <div v-if="!isCollapsed(`course:${course.id}`)" class="tax-children">
                    <form v-if="isAdding('branch', course.id)" class="tax-add" @submit.prevent="submitAdd">
                      <label>班级
                        <select v-model.number="addingClassId" :disabled="busy || !availableClasses({ ...course, school_id: school.id }).length">
                          <option v-for="group in availableClasses({ ...course, school_id: school.id })" :key="group.id" :value="group.id">{{ group.name }}</option>
                        </select>
                      </label>
                      <span v-if="!availableClasses({ ...course, school_id: school.id }).length">没有可用的班级，请先在学校的「班级管理」里新增班级。</span>
                      <button class="search-button" :disabled="busy || addingClassId == null">创建</button>
                      <button type="button" class="text-button" @click="cancelAdd">取消</button>
                    </form>

                    <p v-if="!course.branches.length" class="tax-empty">还没有公共题库/班级分支。</p>

                    <section v-for="(branch, branchIndex) in course.branches" :key="branch.id" class="tax-branch">
                      <div class="tax-row tax-branch-row">
                        <div class="tax-row-main">
                          <button
                            class="tax-toggle"
                            :aria-expanded="!isCollapsed(`branch:${branch.id}`)"
                            :aria-label="`${isCollapsed(`branch:${branch.id}`) ? '展开' : '收起'}分支「${branchLabel(branch)}」`"
                            @click="toggle(`branch:${branch.id}`)"
                          >{{ isCollapsed(`branch:${branch.id}`) ? '▸' : '▾' }}</button>
                          <span class="tax-level">{{ branch.class_id == null ? '公共题库' : '班级' }}</span>
                          <span class="tax-name">{{ branchLabel(branch) }}</span>
                        </div>
                        <div class="tax-row-actions">
                          <span class="tax-count">{{ branch.question_count }} 题</span>
                          <button type="button" class="tax-add-button" @click="startAdd('phase', branch.id, `branch:${branch.id}`)">＋阶段</button>
                          <button
                            type="button"
                            class="tax-more"
                            aria-haspopup="menu"
                            :aria-expanded="isMenuOpen('branches', branch.id)"
                            :aria-label="`更多操作：${branchLabel(branch)}`"
                            @click.stop="openNodeMenu({ kind: 'branches', node: branch, label: branchLabel(branch), parentId: course.id, index: branchIndex, total: course.branches.length, canMove: targetsFor('branches', course.id, school).length > 0, canUp: branchIndex > 0, canDown: branchIndex < course.branches.length - 1 }, $event)"
                          >···</button>
                        </div>
                      </div>

                      <form v-if="isMoving('branches', branch.id)" class="tax-add tax-subform" @submit.prevent="submitMove(school)">
                        <label>移动「{{ branchLabel(branch) }}」到课程
                          <select v-model.number="moveTargetId" :disabled="busy">
                            <option :value="null" disabled>请选择目标</option>
                            <option v-for="target in targetsFor('branches', course.id, school)" :key="target.id" :value="target.id">{{ target.label }}</option>
                          </select>
                        </label>
                        <span>整个分支及 {{ branch.question_count }} 道题将一起移动，学习记录保留。</span>
                        <button class="search-button" :disabled="busy || moveTargetId == null">确认移动</button>
                        <button type="button" class="text-button" :disabled="busy" @click="cancelMove">取消</button>
                      </form>

                      <div v-if="!isCollapsed(`branch:${branch.id}`)" class="tax-children">
                        <form v-if="isAdding('phase', branch.id)" class="tax-add" @submit.prevent="submitAdd">
                          <input v-model="addingName" maxlength="100" placeholder="阶段名称（如 期中 / 期末）" :aria-label="`在「${branchLabel(branch)}」下新增阶段`" />
                          <button class="search-button" :disabled="busy">创建</button>
                          <button type="button" class="text-button" @click="cancelAdd">取消</button>
                        </form>

                        <p v-if="!branch.phases.length" class="tax-empty">还没有阶段，点上方「＋阶段」添加。</p>

                        <template v-for="(phase, phaseIndex) in branch.phases" :key="phase.id">
                          <div class="tax-row tax-phase-row">
                            <div class="tax-row-main">
                              <span class="tax-toggle-spacer" aria-hidden="true"></span>
                              <span class="tax-level">阶段</span>
                              <template v-if="isEditing('phases', phase.id)">
                                <input v-model="editingName" class="rename-input" maxlength="100" :aria-label="`把阶段「${phase.name}」改成`" @keyup.enter="saveRename('phases', phase)" @keyup.esc="cancelRename" />
                              </template>
                              <span v-else class="tax-name">{{ phase.name }}</span>
                            </div>
                            <div class="tax-row-actions">
                              <span class="tax-count">{{ phase.question_count }} 题</span>
                              <template v-if="isEditing('phases', phase.id)">
                                <button class="text-button" :disabled="busy" @click="saveRename('phases', phase)">保存</button>
                                <button class="text-button" @click="cancelRename">取消</button>
                              </template>
                              <button
                                v-else
                                type="button"
                                class="tax-more"
                                aria-haspopup="menu"
                                :aria-expanded="isMenuOpen('phases', phase.id)"
                                :aria-label="`更多操作：${phase.name}`"
                                @click.stop="openNodeMenu({ kind: 'phases', node: phase, label: phase.name, parentId: branch.id, index: phaseIndex, total: branch.phases.length, canMove: targetsFor('phases', branch.id, school).length > 0, canUp: phaseIndex > 0, canDown: phaseIndex < branch.phases.length - 1, clearScope: { branch_id: branch.id, year_id: year.id, phase_id: phase.id } }, $event)"
                              >···</button>
                            </div>
                          </div>
                          <form v-if="isMoving('phases', phase.id)" class="tax-add" @submit.prevent="submitMove(school)">
                            <label>移动「{{ phase.name }}」到公共题库/班级分支
                              <select v-model.number="moveTargetId" :disabled="busy">
                                <option :value="null" disabled>请选择目标</option>
                                <option v-for="target in targetsFor('phases', branch.id, school)" :key="target.id" :value="target.id">{{ target.label }}</option>
                              </select>
                            </label>
                            <span>整个阶段及 {{ phase.question_count }} 道题将一起移动，学习记录保留。</span>
                            <button class="search-button" :disabled="busy || moveTargetId == null">确认移动</button>
                            <button type="button" class="text-button" :disabled="busy" @click="cancelMove">取消</button>
                          </form>
                        </template>
                      </div>
                    </section>
                  </div>
                </article>
              </div>
            </div>
          </div>
        </article>
      </div>
    </section>

    <Teleport to="body">
      <div
        v-if="menu"
        ref="menuEl"
        class="tax-menu"
        :style="menuStyle"
        role="menu"
        :aria-label="`更多操作：${menu.label}`"
        @click.stop
      >
        <button type="button" class="tax-menu-item" role="menuitem" :disabled="busy" @click="menuRename">改名</button>
        <button v-if="menu.canMove" type="button" class="tax-menu-item" role="menuitem" :disabled="busy" @click="menuMove">移动到…</button>
        <button type="button" class="tax-menu-item" role="menuitem" :disabled="busy || !menu.canUp" @click="menuOrder('up')">上移</button>
        <button type="button" class="tax-menu-item" role="menuitem" :disabled="busy || !menu.canDown" @click="menuOrder('down')">下移</button>
        <div class="tax-menu-sep" role="separator"></div>
        <button v-if="menu.kind === 'phases'" type="button" class="tax-menu-item" role="menuitem" :disabled="busy || !menu.node.question_count" @click="menuClearQuestions">清理题库</button>
        <button type="button" class="tax-menu-item danger" role="menuitem" :disabled="busy" @click="menuRemove">删除</button>
      </div>
    </Teleport>

    <Teleport to="body">
      <div v-if="classModalSchool" class="tax-modal-backdrop" @click.self="closeClassModal">
        <section class="tax-modal" role="dialog" aria-modal="true" :aria-label="`班级管理：${classModalSchool.name}`">
          <header class="tax-modal-head">
            <div>
              <h3 class="tax-modal-title">班级管理</h3>
              <p class="tax-modal-sub">{{ classModalSchool.name }} · {{ classModalSchool.classes.length }} 个班级</p>
            </div>
            <button type="button" class="text-button" @click="closeClassModal">关闭</button>
          </header>

          <p v-if="error" class="message error" role="alert">{{ error }}</p>
          <p class="search-help">班级用于课程下的「班级分支」。被课程分支引用的班级需要先移动或删除这些分支后才能删除。</p>

          <div class="tax-modal-toolbar">
            <button v-if="!isAdding('class', classModalSchool.id)" type="button" class="secondary-button" @click="startAdd('class', classModalSchool.id)">新增班级</button>
          </div>

          <form v-if="isAdding('class', classModalSchool.id)" class="tax-add" @submit.prevent="submitAdd">
            <input v-model="addingName" maxlength="100" placeholder="班级名称" :aria-label="`在「${classModalSchool.name}」下新增班级`" />
            <button class="search-button" :disabled="busy">创建</button>
            <button type="button" class="text-button" @click="cancelAdd">取消</button>
          </form>

          <p v-if="!classModalSchool.classes.length" class="tax-empty">还没有班级，点上方「新增班级」添加。</p>
          <ul v-else class="tax-modal-classes">
            <li v-for="group in classModalSchool.classes" :key="group.id" class="tax-modal-class">
              <template v-if="isEditing('classes', group.id)">
                <input v-model="editingName" class="rename-input" maxlength="100" :aria-label="`把班级「${group.name}」改成`" @keyup.enter="saveRename('classes', group)" @keyup.esc="cancelRename" />
                <div class="tax-modal-class-actions">
                  <button class="text-button" :disabled="busy" @click="saveRename('classes', group)">保存</button>
                  <button class="text-button" @click="cancelRename">取消</button>
                </div>
              </template>
              <template v-else>
                <div class="tax-modal-class-main">
                  <span class="tax-modal-class-name">{{ group.name }}</span>
                  <span class="tax-modal-class-meta">{{ group.branch_count }} 分支 · {{ group.question_count }} 题</span>
                </div>
                <div class="tax-modal-class-actions">
                  <button class="text-button" @click="startRename('classes', group)">改名</button>
                  <button class="text-button danger" @click="remove({ ...group, kind: 'classes' }, group.name)">删除</button>
                </div>
              </template>
            </li>
          </ul>
        </section>
      </div>
    </Teleport>
  </div>
</template>
