<script setup>
import { onMounted, ref } from 'vue'

import { api } from '../../api.js'
import { notify } from '../../store.js'

const items = ref([])
const loading = ref(false)
const error = ref('')
const busyId = ref(null)
const resettingId = ref(null)
const newPassword = ref('')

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

async function toggleDisabled(user) {
  busyId.value = user.id
  error.value = ''
  try {
    await api.setUserDisabled(user.id, !user.disabled)
    notify(user.disabled ? `已启用账号 ${user.name}` : `已停用账号 ${user.name}`)
    await load()
  } catch (err) {
    error.value = err.message
  } finally {
    busyId.value = null
  }
}

function openReset(user) {
  resettingId.value = resettingId.value === user.id ? null : user.id
  newPassword.value = ''
  error.value = ''
}

async function submitReset(user) {
  if (newPassword.value.length < 4) {
    error.value = '新密码至少 4 位'
    return
  }
  busyId.value = user.id
  error.value = ''
  try {
    await api.resetUserPassword(user.id, newPassword.value)
    notify(`已重置账号 ${user.name} 的密码，其既有登录会话已失效`)
    resettingId.value = null
    newPassword.value = ''
  } catch (err) {
    error.value = err.message
  } finally {
    busyId.value = null
  }
}

onMounted(load)
</script>

<template>
  <div class="users-panel">
    <section class="panel">
      <h2 class="panel-title">账号</h2>
      <p class="search-help">
        账号保存在 <code>data/users.json</code> 中：新注册、改密与重置均使用 PBKDF2-SHA256 哈希存储，旧版明文密码会在首次登录成功后自动升级为哈希。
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
          <span v-if="user.role !== 'admin'" class="user-actions">
            <button
              type="button"
              class="secondary-button"
              :disabled="busyId === user.id"
              @click="toggleDisabled(user)"
            >
              {{ user.disabled ? '启用' : '停用' }}
            </button>
            <button
              type="button"
              class="secondary-button"
              :disabled="busyId === user.id"
              @click="openReset(user)"
            >
              重置密码
            </button>
          </span>
          <form
            v-if="resettingId === user.id"
            class="user-reset-form"
            @submit.prevent="submitReset(user)"
          >
            <input
              v-model="newPassword"
              type="password"
              class="text-input"
              placeholder="输入新密码（至少 4 位）"
              minlength="4"
              maxlength="128"
              required
              autocomplete="new-password"
            >
            <button type="submit" class="primary-button" :disabled="busyId === user.id">保存新密码</button>
            <button type="button" class="secondary-button" @click="resettingId = null">取消</button>
          </form>
        </li>
      </ul>
    </section>
  </div>
</template>
