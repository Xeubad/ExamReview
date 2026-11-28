<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'

import Pagination from '../components/Pagination.vue'
import QuestionList from '../components/QuestionList.vue'
import ScopePicker from '../components/ScopePicker.vue'
import { api, getToken } from '../api.js'
import { currentPhase, currentSubject, scopeReady, store } from '../store'

const PAGE_SIZE = 20
const keyword = ref('')
const appliedKeyword = ref('')
const typeFilter = ref('')
const items = ref([])
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const error = ref('')
const hideAnswers = ref(false)
const composing = ref(false)
const searchInput = ref(null)
const resultsHeading = ref(null)
let requestVersion = 0

const types = [
  { value: '', label: '全部题型' },
  { value: 'qa', label: '问答' },
  { value: 'single', label: '单选' },
  { value: 'multiple', label: '多选' },
  { value: 'judgment', label: '判断' },
]

const busy = computed(() => loading.value)

async function load(reset = true) {
  if (reset) offset.value = 0
  const version = ++requestVersion
  items.value = []
  total.value = 0
  error.value = ''
  if (!scopeReady.value) return
  loading.value = true
  try {
    const result = await api.search({
      ...store.scope,
      q: appliedKeyword.value,
      type: typeFilter.value,
      limit: PAGE_SIZE,
      offset: offset.value,
    })
    if (version !== requestVersion) return
    items.value = result.items
    total.value = result.total
  } catch (err) {
    if (version !== requestVersion) return
    if (!getToken()) store.token = ''
    error.value = err.message
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function submitSearch() {
  if (composing.value) return
  appliedKeyword.value = keyword.value.trim()
  hideAnswers.value = false
  load()
}

function clearSearch() {
  keyword.value = ''
  appliedKeyword.value = ''
  typeFilter.value = ''
  load()
  searchInput.value?.focus()
}

async function changePage(delta) {
  if (busy.value) return
  const next = offset.value + delta * PAGE_SIZE
  if (next < 0 || next >= total.value) return
  offset.value = next
  const pending = load(false)
  await nextTick()
  resultsHeading.value?.scrollIntoView({ block: 'start' })
  resultsHeading.value?.focus({ preventScroll: true })
  await pending
}

watch(
  () => [store.scope.subject_id, store.scope.term_id, store.scope.phase_id],
  () => load(),
)
watch(typeFilter, () => load())

onMounted(() => {
  if (scopeReady.value) load()
})
</script>

<template>
  <div class="view">
    <ScopePicker />

    <section class="lookup-toolbar" aria-label="搜索与背题设置">
      <form class="search-form" role="search" @submit.prevent="submitSearch">
        <label class="sr-only" for="keyword">搜索题目、答案或选项</label>
        <input
          id="keyword"
          ref="searchInput"
          v-model="keyword"
          type="search"
          maxlength="500"
          placeholder="输入题目、答案或选项关键词"
          enterkeyhint="search"
          autocomplete="off"
          :disabled="!scopeReady"
          @compositionstart="composing = true"
          @compositionend="composing = false"
        />
        <select v-model="typeFilter" aria-label="题型过滤" :disabled="!scopeReady">
          <option v-for="type in types" :key="type.value" :value="type.value">{{ type.label }}</option>
        </select>
        <button class="search-button" :disabled="!scopeReady">搜索</button>
      </form>
      <div class="search-options">
        <p class="search-help">多个关键词用空格分开，同时包含才算命中</p>
        <label class="reveal-control"><input v-model="hideAnswers" type="checkbox" /><span>隐藏答案 · 背题</span></label>
      </div>
    </section>

    <section class="results" :aria-busy="busy" aria-label="题目与答案">
      <div ref="resultsHeading" class="results-heading" tabindex="-1">
        <div>
          <h2>
            {{ appliedKeyword ? '搜索结果' : '全部题目' }}
            <span v-if="!busy && !error" class="result-count">{{ total }} 题</span>
          </h2>
          <p v-if="scopeReady" class="scope-caption">
            {{ currentSubject?.name }} · {{ currentPhase?.name }}
            <template v-if="appliedKeyword"> · “{{ appliedKeyword }}”</template>
          </p>
        </div>
        <button v-if="keyword || appliedKeyword || typeFilter" class="text-button" @click="clearSearch">清空筛选</button>
      </div>

      <div v-if="error" class="message error" role="alert">
        <p>{{ error }}</p>
        <button class="secondary-button" @click="load(false)">重试</button>
      </div>
      <p v-else-if="busy" class="state-message">正在加载题目…</p>
      <template v-else>
        <QuestionList :items="items" :hide-answers="hideAnswers" :query="appliedKeyword" :offset="offset" />
        <div v-if="!items.length" class="empty-state">
          <h3>{{ appliedKeyword || typeFilter ? '没有找到匹配题目' : '当前范围暂无题目' }}</h3>
          <p>{{ appliedKeyword || typeFilter ? '试试更短的片段，或切换科目、范围和题型。' : '导入题库后，即可在这里复习和查找。' }}</p>
          <button v-if="appliedKeyword || typeFilter" class="secondary-button" @click="clearSearch">查看全部题目</button>
          <router-link v-else class="search-button" to="/manage">去导入题库</router-link>
        </div>
      </template>
      <Pagination :total="total" :limit="PAGE_SIZE" :offset="offset" :busy="busy" @change="changePage" />
    </section>

    <section v-if="items.length" class="quick-links">
      <router-link class="secondary-button" to="/quiz">用当前范围刷题</router-link>
      <router-link class="secondary-button" to="/simulation">开始模拟测试</router-link>
    </section>
  </div>
</template>
