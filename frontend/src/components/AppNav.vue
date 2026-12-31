<script setup>
import { computed, ref } from 'vue'
import { api } from '../api.js'
import { isAdmin, notify, store } from '../store.js'
import UpdateStatus from './UpdateStatus.vue'

defineEmits(['logout'])

const links = computed(() => [
  { to: '/', label: '背题' },
  { to: '/code-review', label: '代码对照' },
  { to: '/quiz', label: '刷题' },
  { to: '/simulation', label: '模拟' },
  { to: '/wrong', label: '错题本' },
  ...(isAdmin.value ? [{ to: '/manage', label: '管理' }] : []),
])

const showPwDialog = ref(false)
const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const pwError = ref('')
const pwBusy = ref(false)

function openPwDialog() {
  oldPassword.value = ''
  newPassword.value = ''
  confirmPassword.value = ''
  pwError.value = ''
  showPwDialog.value = true
}

function closePwDialog() {
  if (pwBusy.value) return
  showPwDialog.value = false
}

async function submitPassword() {
  pwError.value = ''
  if (newPassword.value.length < 4) {
    pwError.value = '新密码至少 4 位'
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    pwError.value = '两次输入的新密码不一致'
    return
  }
  pwBusy.value = true
  try {
    await api.changePassword(oldPassword.value, newPassword.value)
    showPwDialog.value = false
    notify('密码已更新，其他设备登录会话已退出')
  } catch (err) {
    pwError.value = err.message
  } finally {
    pwBusy.value = false
  }
}
</script>

<template>
  <header class="topbar">
    <div class="brand-group">
      <router-link class="brand" to="/" aria-label="ExamReview 首页">
        <span class="brand-mark" aria-hidden="true">ER</span>
        <h1>ExamReview</h1>
      </router-link>
      <UpdateStatus />
    </div>
    <nav class="nav-links" aria-label="主导航">
      <router-link v-for="link in links" :key="link.to" :to="link.to" class="nav-link" active-class="active">
        {{ link.label }}
      </router-link>
    </nav>
    <div class="nav-side">
      <span v-if="store.user" class="user-name">{{ store.user.name }}</span>
      <button v-if="store.user" type="button" class="quiet-button" @click="openPwDialog">改密</button>
      <button class="quiet-button" @click="$emit('logout')">退出</button>
    </div>
  </header>

  <div
    v-if="showPwDialog"
    class="modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="change-pw-title"
    @click.self="closePwDialog"
    @keydown.esc="closePwDialog"
  >
    <div class="confirm-dialog">
      <h2 id="change-pw-title">修改密码</h2>
      <p class="search-help">修改后当前会话保持有效，其他设备的登录会自动退出。</p>
      <form class="dialog-form" @submit.prevent="submitPassword">
        <label class="field">
          <span>原密码</span>
          <input v-model="oldPassword" type="password" class="text-input" required autocomplete="current-password">
        </label>
        <label class="field">
          <span>新密码</span>
          <input v-model="newPassword" type="password" class="text-input" minlength="4" maxlength="128" required autocomplete="new-password">
        </label>
        <label class="field">
          <span>确认新密码</span>
          <input v-model="confirmPassword" type="password" class="text-input" minlength="4" maxlength="128" required autocomplete="new-password">
        </label>
        <p v-if="pwError" class="message error" role="alert">{{ pwError }}</p>
        <div class="dialog-actions">
          <button type="button" class="secondary-button" :disabled="pwBusy" @click="closePwDialog">取消</button>
          <button type="submit" class="primary-button" :disabled="pwBusy">{{ pwBusy ? '保存中…' : '确认修改' }}</button>
        </div>
      </form>
    </div>
  </div>
</template>
