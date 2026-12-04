<script setup>
import { onMounted, ref } from 'vue'

import { api } from '../../api.js'
import { notify, store } from '../../store'

const items = ref([])
const loading = ref(false)
const error = ref('')
const busyId = ref(0)
const resetting = ref(0)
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

function isSelf(user) {
  return user.id === store.user?.id
}

async function toggleDisabled(user) {
  if (user.disabled) {
    await patch(user, { disabled: false }, `${user.name} 已启用`)
    return
  }
  if (!window.confirm(`停用 ${user.name}？该账号会立刻退出登录。`)) return
  await patch(user, { disabled: true }, `${user.name} 已停用`)
}

async function resetPassword(user) {
  const password = newPassword.value.trim()
  if (password.length < 4) {
    error.value = '新密码至少 4 位'
    return
  }
  await patch(user, { password }, `${user.name} 的密码已重置`)
  resetting.value = 0
  newPassword.value = ''
}

async function patch(user, body, message) {
  busyId.value = user.id
  error.value = ''
  try {
    await api.updateUser(user.id, body)
    notify(message)
    await load()
  } catch (err) {
    error.value = err.message
  } finally {
    busyId.value = 0
  }
}

onMounted(load)
</script>

<template>
  <div class="users-panel">
    <section class="panel">
      <h2 class="panel-title">账号</h2>
      <p class="search-help">
        注册默认开放，谁都可以自己建账号。停用会立刻踢掉该账号的登录会话；重置密码后对方需要用新密码重新登录。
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
          <span class="user-actions">
            <button
              v-if="resetting !== user.id"
              class="secondary-button"
              :disabled="busyId === user.id"
              @click="resetting = user.id; newPassword = ''"
            >重置密码</button>
            <template v-else>
              <input
                v-model="newPassword"
                type="password"
                minlength="4"
                maxlength="128"
                placeholder="新密码，至少 4 位"
                :aria-label="`给 ${user.name} 设置新密码`"
              />
              <button class="search-button" :disabled="busyId === user.id" @click="resetPassword(user)">保存</button>
              <button class="text-button" @click="resetting = 0">取消</button>
            </template>
            <button
              class="text-button"
              :class="{ danger: !user.disabled }"
              :disabled="busyId === user.id || isSelf(user)"
              :title="isSelf(user) ? '不能停用自己' : ''"
              @click="toggleDisabled(user)"
            >{{ user.disabled ? '启用' : '停用' }}</button>
          </span>
        </li>
      </ul>
    </section>
  </div>
</template>
