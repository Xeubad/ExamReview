<script setup>
import { computed, ref } from 'vue'

import { api } from '../../api.js'
import { loadTaxonomy, notify, store } from '../../store'

const kind = ref('subject')
const parentId = ref(0)
const name = ref('')
const busy = ref(false)
const error = ref('')

const subjects = computed(() => store.taxonomy?.subjects || [])
const parents = computed(() => {
  if (kind.value === 'term') return subjects.value
  if (kind.value === 'phase') {
    return (store.taxonomy?.terms || []).map((term) => ({ ...term, name: `${subjects.value.find((s) => s.id === term.subject_id)?.name || ''} / ${term.name}` }))
  }
  return []
})

function changeKind(value) {
  kind.value = value
  parentId.value = 0
}

const groups = computed(() =>
  subjects.value.map((subject) => ({
    ...subject,
    terms: (store.taxonomy?.terms || [])
      .filter((term) => term.subject_id === subject.id)
      .map((term) => ({
        ...term,
        phases: (store.taxonomy?.phases || []).filter((phase) => phase.term_id === term.id),
      })),
  })),
)

async function create() {
  error.value = ''
  const trimmed = name.value.trim()
  if (!trimmed) {
    error.value = '名称不能为空'
    return
  }
  const body = { kind: kind.value, name: trimmed }
  if (kind.value === 'term' || kind.value === 'phase') body.parent_id = parentId.value
  if ((kind.value === 'term' || kind.value === 'phase') && !parentId.value) {
    error.value = '请选择上级分类'
    return
  }
  busy.value = true
  try {
    await api.createTaxonomy(body)
    name.value = ''
    await loadTaxonomy()
    notify('分类已创建')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function remove(node, label) {
  const count = node.question_count || 0
  const message = count
    ? `「${label}」下还有 ${count} 道题目，删除分类会连同题目一起删除，确定继续？`
    : `删除分类「${label}」？`
  if (!window.confirm(message)) return
  try {
    await api.deleteTaxonomy(`${node.kind}s`, node.id, count > 0)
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
      <h2 class="panel-title">新增分类</h2>
      <form class="scope-form" @submit.prevent="create">
        <label class="field">
          <span>层级</span>
          <select :value="kind" @change="changeKind($event.target.value)">
            <option value="subject">科目</option>
            <option value="term">学期</option>
            <option value="phase">阶段</option>
          </select>
        </label>
        <label v-if="kind !== 'subject'" class="field">
          <span>{{ kind === 'term' ? '所属科目' : '所属学期' }}</span>
          <select v-model.number="parentId">
            <option :value="0">请选择</option>
            <option v-for="item in parents" :key="item.id" :value="item.id">{{ item.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>名称</span>
          <input v-model="name" maxlength="100" placeholder="例如 2026-2027-2 / 期末 / 操作系统" />
        </label>
        <button class="search-button" :disabled="busy">创建</button>
      </form>
      <p v-if="error" class="message error" role="alert">{{ error }}</p>
      <p class="search-help">删除分类会移除其下全部题目；对应题目进度会删除，历史模拟快照仍保留题目文本。</p>
    </section>

    <section class="panel">
      <h2 class="panel-title">分类树</h2>
      <p v-if="!groups.length" class="state-message">还没有任何分类。</p>
      <ul class="tree">
        <li v-for="subject in groups" :key="subject.id" class="tree-subject">
          <div class="tree-row">
            <strong>{{ subject.name }}</strong>
            <span class="result-count">{{ subject.question_count }} 题</span>
            <button class="text-button danger" @click="remove({ ...subject, kind: 'subject' }, subject.name)">删除</button>
          </div>
          <ul>
            <li v-for="term in subject.terms" :key="term.id" class="tree-term">
              <div class="tree-row">
                <span>{{ term.name }}</span>
                <span class="result-count">{{ term.question_count }} 题</span>
                <button class="text-button danger" @click="remove({ ...term, kind: 'term' }, term.name)">删除</button>
              </div>
              <ul class="tree-phases">
                <li v-for="phase in term.phases" :key="phase.id" class="tree-row">
                  <span>{{ phase.name }}</span>
                  <span class="result-count">{{ phase.question_count }} 题</span>
                  <button class="text-button danger" @click="remove({ ...phase, kind: 'phase' }, phase.name)">删除</button>
                </li>
              </ul>
            </li>
          </ul>
        </li>
      </ul>
    </section>
  </div>
</template>
