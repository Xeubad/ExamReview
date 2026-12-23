<script setup>
import { computed, ref } from 'vue'

import { api } from '../../api.js'
import { subjectsOfSchool } from '../../lib/scope.js'
import { loadTaxonomy, notify, store } from '../../store'

const busy = ref(false)
const error = ref('')
const collapsed = ref(new Set())
const adding = ref(null)
const addingName = ref('')
const editingKind = ref('')
const editingId = ref(0)
const editingName = ref('')
const movingId = ref(null)
const moveTarget = ref('')

const schools = computed(() => store.taxonomy?.schools || [])
const groups = computed(() =>
  schools.value.map((school) => ({
    ...school,
    branches: [
      { id: null, name: '公共题库' },
      ...(store.taxonomy?.classes || []).filter((group) => group.school_id === school.id),
    ].map((group) => ({
      ...group,
      key: `branch:${school.id}:${group.id ?? 'public'}`,
      question_count: group.question_count ?? subjectsOfSchool(store.taxonomy, school.id).reduce((sum, subject) => sum + subject.question_count, 0),
      subjects: subjectsOfSchool(store.taxonomy, school.id, group.id)
      .map((subject) => ({
        ...subject,
        terms: (store.taxonomy?.terms || [])
          .filter((term) => term.subject_id === subject.id)
          .map((term) => ({
            ...term,
            phases: (store.taxonomy?.phases || []).filter((phase) => phase.term_id === term.id),
          })),
      })),
    })),
  })),
)

function isCollapsed(key) {
  return collapsed.value.has(key)
}

function toggle(key) {
  const next = new Set(collapsed.value)
  next.has(key) ? next.delete(key) : next.add(key)
  collapsed.value = next
}

function expand(key) {
  if (!collapsed.value.has(key)) return
  const next = new Set(collapsed.value)
  next.delete(key)
  collapsed.value = next
}

function isAdding(kind, parentId, classId = null) {
  return adding.value?.kind === kind && adding.value?.parentId === parentId && adding.value?.classId === classId
}

function startAdd(kind, parentId, parentKey, classId = null) {
  if (busy.value) return
  error.value = ''
  cancelRename()
  cancelMove()
  adding.value = { kind, parentId, classId }
  addingName.value = ''
  if (parentKey) expand(parentKey)
}

function cancelAdd() {
  adding.value = null
  addingName.value = ''
}

async function submitAdd() {
  if (!adding.value) return
  const name = addingName.value.trim()
  if (!name) {
    error.value = '名称不能为空'
    return
  }
  const body = { kind: adding.value.kind, name }
  if (adding.value.kind !== 'school') body.parent_id = adding.value.parentId
  if (adding.value.classId !== null) body.class_id = adding.value.classId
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

function isEditing(kind, id) {
  return editingKind.value === kind && editingId.value === id
}

function startRename(kind, node) {
  if (busy.value) return
  error.value = ''
  cancelAdd()
  cancelMove()
  editingKind.value = kind
  editingId.value = node.id
  editingName.value = node.name
}

function cancelRename() {
  editingKind.value = ''
  editingId.value = 0
  editingName.value = ''
}

async function saveRename(kind, node) {
  const trimmed = editingName.value.trim()
  if (!trimmed) {
    error.value = '名称不能为空'
    return
  }
  error.value = ''
  if (trimmed === node.name) {
    cancelRename()
    return
  }
  busy.value = true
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

function startMove(subject) {
  if (busy.value) return
  error.value = ''
  cancelAdd()
  cancelRename()
  movingId.value = subject.id
  moveTarget.value = ''
}

function cancelMove() {
  movingId.value = null
  moveTarget.value = ''
}

async function submitMove(school, subject) {
  if (busy.value || movingId.value !== subject.id || moveTarget.value === '') return
  const target = school.branches.find((branch) => branch.key === moveTarget.value && branch.id !== subject.class_id)
  if (!target) return
  error.value = ''
  busy.value = true
  try {
    const result = await api.moveSubject(subject.id, target.id)
    if (store.scope.subject_id === subject.id) store.scope.class_id = result.class_id
    cancelMove()
    expand(target.key)
    await loadTaxonomy()
    notify(`「${subject.name}」已移到「${target.name}」`)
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
  const count = node.question_count || 0
  const message = count
    ? node.kind === 'school'
      ? `「${label}」下还有 ${count} 道题目，删除学校会连同其下全部题目与学习进度一起删除，确定继续？`
      : `「${label}」下还有 ${count} 道题目，删除分类会连同题目一起删除，确定继续？`
    : `删除分类「${label}」？`
  if (!window.confirm(message)) return
  try {
    await api.deleteTaxonomy(node.kind === 'class' ? 'classes' : `${node.kind}s`, node.id, count > 0)
    await loadTaxonomy()
    notify('分类已删除')
  } catch (err) {
    error.value = err.message
  }
}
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

      <p v-if="error" class="message error" role="alert">{{ error }}</p>
      <p class="search-help">删除分类会移除其下全部题目；对应题目进度会删除，历史模拟快照仍保留题目文本。</p>

      <div v-if="!groups.length" class="empty-state">
        <h3>还没有任何分类</h3>
        <p>先建一所学校，再逐级添加科目、学期和阶段。</p>
        <button class="search-button" @click="startAdd('school', 0)">新增第一所学校</button>
      </div>

      <div v-else class="tax-schools">
        <article v-for="school in groups" :key="school.id" class="tax-school">
          <header class="tax-school-head">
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
              <span class="tax-count">{{ school.question_count }} 题</span>
              <button class="text-button" :disabled="busy" @click="saveRename('schools', school)">保存</button>
              <button class="text-button" @click="cancelRename">取消</button>
            </template>
            <template v-else>
              <strong class="tax-name">{{ school.name }}</strong>
              <span class="tax-count">{{ school.question_count }} 题</span>
              <div class="tax-actions">
                 <button class="text-button" @click="startAdd('class', school.id, `school:${school.id}`)">＋班级</button>
                <button class="text-button" @click="startRename('schools', school)">改名</button>
                <button class="text-button danger" @click="remove({ ...school, kind: 'school' }, school.name)">删除</button>
              </div>
            </template>
          </header>

           <form v-if="isAdding('class', school.id)" class="tax-add tax-add-child" @submit.prevent="submitAdd">
             <input v-model="addingName" maxlength="100" placeholder="班级名称" :aria-label="`在「${school.name}」下新增班级`" />
            <button class="search-button" :disabled="busy">创建</button>
            <button type="button" class="text-button" @click="cancelAdd">取消</button>
          </form>

           <div v-if="!isCollapsed(`school:${school.id}`)" class="tax-school-body">
           <section v-for="branch in school.branches" :key="branch.key" class="tax-subject">
             <div class="tax-row tax-subject-row">
               <button class="tax-toggle" :aria-expanded="!isCollapsed(branch.key)" :aria-label="`切换「${branch.name}」`" @click="toggle(branch.key)">{{ isCollapsed(branch.key) ? '▸' : '▾' }}</button>
               <span v-if="branch.id" class="tax-level">班级</span>
               <form v-if="branch.id && isEditing('classes', branch.id)" class="tax-add" @submit.prevent="saveRename('classes', branch)">
                 <input v-model="editingName" class="rename-input" maxlength="100" :aria-label="`把班级「${branch.name}」改成`" @keyup.esc="cancelRename" />
                 <button class="text-button" :disabled="busy">保存</button>
                 <button type="button" class="text-button" @click="cancelRename">取消</button>
               </form>
               <template v-else>
                 <strong class="tax-name">{{ branch.name }}</strong>
                 <span class="tax-count">{{ branch.question_count }} 题</span>
                 <div class="tax-actions">
                   <button class="text-button" @click="startAdd('subject', school.id, branch.key, branch.id)">＋科目</button>
                   <template v-if="branch.id">
                     <button class="text-button" @click="startRename('classes', branch)">改名</button>
                     <button class="text-button danger" @click="remove({ ...branch, kind: 'class' }, branch.name)">删除</button>
                   </template>
                 </div>
               </template>
             </div>
             <div v-if="!isCollapsed(branch.key)" class="tax-terms">
             <form v-if="isAdding('subject', school.id, branch.id)" class="tax-add tax-add-child" @submit.prevent="submitAdd">
               <input v-model="addingName" maxlength="100" placeholder="科目名称" :aria-label="`在「${branch.name}」下新增科目`" />
               <button class="search-button" :disabled="busy">创建</button>
               <button type="button" class="text-button" @click="cancelAdd">取消</button>
             </form>
             <p v-if="!branch.subjects.length" class="tax-empty">还没有科目，点上方「＋科目」添加。</p>
             <article v-for="subject in branch.subjects" :key="subject.id" class="tax-subject">
              <div class="tax-row tax-subject-row">
                <button
                  class="tax-toggle"
                  :aria-expanded="!isCollapsed(`subject:${subject.id}`)"
                  :aria-label="`${isCollapsed(`subject:${subject.id}`) ? '展开' : '收起'}科目「${subject.name}」`"
                  @click="toggle(`subject:${subject.id}`)"
                >{{ isCollapsed(`subject:${subject.id}`) ? '▸' : '▾' }}</button>
                <span class="tax-level">科目</span>
                <template v-if="isEditing('subjects', subject.id)">
                  <input
                    v-model="editingName"
                    class="rename-input"
                    maxlength="100"
                    :aria-label="`把科目「${subject.name}」改成`"
                    @keyup.enter="saveRename('subjects', subject)"
                    @keyup.esc="cancelRename"
                  />
                  <span class="tax-count">{{ subject.question_count }} 题</span>
                  <button class="text-button" :disabled="busy" @click="saveRename('subjects', subject)">保存</button>
                  <button class="text-button" @click="cancelRename">取消</button>
                </template>
                <template v-else>
                  <span class="tax-name">{{ subject.name }}</span>
                  <span class="tax-count">{{ subject.question_count }} 题</span>
                  <div class="tax-actions">
                    <button class="text-button" @click="startAdd('term', subject.id, `subject:${subject.id}`)">＋学期</button>
                    <button class="text-button" @click="startRename('subjects', subject)">改名</button>
                    <button v-if="school.branches.length > 1" class="text-button" :disabled="busy" @click="startMove(subject)">移动到…</button>
                    <button class="text-button danger" @click="remove({ ...subject, kind: 'subject' }, subject.name)">删除</button>
                  </div>
                </template>
              </div>

              <form v-if="movingId === subject.id" class="tax-add tax-add-child" @submit.prevent="submitMove(school, subject)">
                <label>移动「{{ subject.name }}」到
                  <select v-model="moveTarget" :disabled="busy">
                    <option value="" disabled>请选择目标</option>
                    <option v-for="target in school.branches.filter((item) => item.id !== branch.id)" :key="target.key" :value="target.key">{{ target.name }}</option>
                  </select>
                </label>
                <span>整个科目及 {{ subject.question_count }} 道题将一起移动，学习记录保留。</span>
                <button class="search-button" :disabled="busy || !moveTarget">确认移动</button>
                <button type="button" class="text-button" :disabled="busy" @click="cancelMove">取消</button>
              </form>

              <form v-if="isAdding('term', subject.id)" class="tax-add tax-add-child" @submit.prevent="submitAdd">
                <input v-model="addingName" maxlength="100" placeholder="学期名称" :aria-label="`在「${subject.name}」下新增学期`" />
                <button class="search-button" :disabled="busy">创建</button>
                <button type="button" class="text-button" @click="cancelAdd">取消</button>
              </form>

              <div v-if="!isCollapsed(`subject:${subject.id}`)" class="tax-terms">
                <p v-if="!subject.terms.length" class="tax-empty">还没有学期，点上方「＋学期」添加。</p>
                <div v-for="term in subject.terms" :key="term.id" class="tax-term">
                  <div class="tax-row tax-term-row">
                    <button
                      class="tax-toggle"
                      :aria-expanded="!isCollapsed(`term:${term.id}`)"
                      :aria-label="`${isCollapsed(`term:${term.id}`) ? '展开' : '收起'}学期「${term.name}」`"
                      @click="toggle(`term:${term.id}`)"
                    >{{ isCollapsed(`term:${term.id}`) ? '▸' : '▾' }}</button>
                    <span class="tax-level">学期</span>
                    <template v-if="isEditing('terms', term.id)">
                      <input
                        v-model="editingName"
                        class="rename-input"
                        maxlength="100"
                        :aria-label="`把学期「${term.name}」改成`"
                        @keyup.enter="saveRename('terms', term)"
                        @keyup.esc="cancelRename"
                      />
                      <span class="tax-count">{{ term.question_count }} 题</span>
                      <button class="text-button" :disabled="busy" @click="saveRename('terms', term)">保存</button>
                      <button class="text-button" @click="cancelRename">取消</button>
                    </template>
                    <template v-else>
                      <span class="tax-name">{{ term.name }}</span>
                      <span class="tax-count">{{ term.question_count }} 题</span>
                      <div class="tax-actions">
                        <button class="text-button" @click="startAdd('phase', term.id, `term:${term.id}`)">＋阶段</button>
                        <button class="text-button" @click="startRename('terms', term)">改名</button>
                        <button class="text-button danger" @click="remove({ ...term, kind: 'term' }, term.name)">删除</button>
                      </div>
                    </template>
                  </div>

                  <form v-if="isAdding('phase', term.id)" class="tax-add tax-add-child" @submit.prevent="submitAdd">
                    <input v-model="addingName" maxlength="100" placeholder="阶段名称" :aria-label="`在「${term.name}」下新增阶段`" />
                    <button class="search-button" :disabled="busy">创建</button>
                    <button type="button" class="text-button" @click="cancelAdd">取消</button>
                  </form>

                  <div v-if="!isCollapsed(`term:${term.id}`)" class="tax-phases">
                    <p v-if="!term.phases.length" class="tax-empty">还没有阶段，点上方「＋阶段」添加。</p>
                    <template v-for="phase in term.phases" :key="phase.id">
                      <form
                        v-if="isEditing('phases', phase.id)"
                        class="tax-add tax-add-phase" @submit.prevent="saveRename('phases', phase)"
                      >
                        <input
                          v-model="editingName"
                          maxlength="100"
                          :aria-label="`把阶段「${phase.name}」改成`"
                          @keyup.esc="cancelRename"
                        />
                        <span class="tax-count">{{ phase.question_count }} 题</span>
                        <button class="search-button" :disabled="busy">保存</button>
                        <button type="button" class="text-button" @click="cancelRename">取消</button>
                      </form>
                      <div v-else class="tax-phase">
                        <span class="tax-level">阶段</span>
                        <span class="tax-phase-name">{{ phase.name }}</span>
                        <span class="tax-count">{{ phase.question_count }} 题</span>
                        <button class="text-button" @click="startRename('phases', phase)">改名</button>
                        <button class="text-button danger" @click="remove({ ...phase, kind: 'phase' }, phase.name)">删除</button>
                      </div>
                    </template>
                  </div>
                </div>
              </div>
             </article>
             </div>
           </section>
           </div>
        </article>
      </div>
    </section>
  </div>
</template>
