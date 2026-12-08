<script setup>
import { onMounted, ref } from 'vue'

import { api } from '../../api.js'

const items = ref([])
const loading = ref(false)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    items.value = (await api.users()).items
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="users-panel">
    <section class="panel">
      <h2 class="panel-title">账号</h2>
      <p class="search-help">
        账号和密码写在 <code>data/users.json</code> 里：登录时读取，注册时追加写回；也可以直接编辑这个文件，保存后立即生效。
      </p>
      <p v-if="error" class="message error" role="alert">{{ error }}</p>
      <p v-else-if="loading" class="state-message">正在加载账号…</p>
      <p v-else-if="!items.length" class="state-message">还没有账号。</p>
      <ul v-else class="user-list">
        <li v-for="user in items" :key="user.id" class="user-row">
          <span class="user-main">
            <span class="user-title">
              {{ user.name }}
              <span class="type-chip">{{ user.role === 'admin' ? '管理员' : '成员' }}</span>
              <span v-if="user.disabled" class="type-chip">已停用</span>
            </span>
            <span class="user-meta">
              累计作答 {{ user.attempts }} 次
              <template v-if="user.last_answered_at"> · 最近 {{ user.last_answered_at }}</template>
            </span>
          </span>
        </li>
      </ul>
    </section>
  </div>
</template>
