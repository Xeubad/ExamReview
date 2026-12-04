<script setup>
import { ref } from 'vue'

import ScopePicker from '../components/ScopePicker.vue'
import ImportPanel from './panels/ImportPanel.vue'
import QuestionAdminList from '../components/QuestionAdminList.vue'
import StatsPanel from './panels/StatsPanel.vue'
import TaxonomyPanel from './panels/TaxonomyPanel.vue'
import UsersPanel from './panels/UsersPanel.vue'

const TABS = [
  { value: 'questions', label: '题目管理' },
  { value: 'import', label: '导入导出' },
  { value: 'taxonomy', label: '分类管理' },
  { value: 'users', label: '账号' },
  { value: 'stats', label: '统计' },
]

const tab = ref('questions')
</script>

<template>
  <div class="view manage-view">
    <ScopePicker />

    <nav class="tab-bar" aria-label="管理功能">
      <button
        v-for="item in TABS"
        :key="item.value"
        class="tab-button"
        :class="{ active: tab === item.value }"
        :aria-current="tab === item.value ? 'page' : undefined"
        @click="tab = item.value"
      >
        {{ item.label }}
      </button>
    </nav>

    <QuestionAdminList v-if="tab === 'questions'" />
    <ImportPanel v-else-if="tab === 'import'" />
    <TaxonomyPanel v-else-if="tab === 'taxonomy'" />
    <UsersPanel v-else-if="tab === 'users'" />
    <StatsPanel v-else />
  </div>
</template>
