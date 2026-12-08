<script setup>
import { ref } from 'vue'
import { api } from '../api.js'
import { applySession } from '../store.js'

const emit = defineEmits(['ok'])
const mode = ref('login')
const name = ref('')
const password = ref('')
const err = ref('')
const busy = ref(false)

async function submit() {
  const trimmed = name.value.trim()
  if (!trimmed || !password.value || busy.value) return
  busy.value = true
  err.value = ''
  try {
    const session = mode.value === 'login'
      ? await api.login(trimmed, password.value)
      : await api.register(trimmed, password.value)
    applySession(session)
    emit('ok')
  } catch (e) {
    err.value = e.message || (mode.value === 'login' ? '登录失败' : '注册失败')
  } finally {
    busy.value = false
  }
}

function switchMode(next) {
  mode.value = next
  err.value = ''
}
</script>

<template>
  <main class="gate-shell">
    <div class="gate-brand"><span class="brand-mark" aria-hidden="true">ER</span><span>ExamReview · 个人题库</span></div>
    <section class="gate-form-wrap">
      <p class="gate-kicker">复习 / 查找</p>
      <h1>{{ mode === 'login' ? '进入你的题库' : '注册一个账号' }}</h1>
      <p class="gate-description">按科目复习，输入关键词查找题目和答案。每个人有自己的学习进度。</p>
      <form @submit.prevent="submit">
        <label for="account-name">名字</label>
        <input id="account-name" v-model="name" type="text" placeholder="你的名字" autocomplete="username" required :disabled="busy" />
        <label for="account-password">密码</label>
        <input
          id="account-password"
          v-model="password"
          type="password"
          :placeholder="mode === 'login' ? '输入密码' : '设置密码，至少 6 位'"
          :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
          :minlength="mode === 'login' ? 1 : 6"
          required
          :disabled="busy"
        />
        <button class="search-button" :disabled="busy">{{ busy ? '正在验证…' : mode === 'login' ? '进入题库' : '注册并进入' }}</button>
      </form>
      <p v-if="err" class="message error" role="alert">{{ err }}</p>
      <p class="gate-switch">
        <template v-if="mode === 'login'">还没有账号？<button type="button" class="text-button" @click="switchMode('register')">注册一个</button></template>
        <template v-else>已经有账号？<button type="button" class="text-button" @click="switchMode('login')">去登录</button></template>
      </p>
      <p class="gate-switch">账号会写进 <code>data/users.json</code>，管理员也可以直接编辑该文件。</p>
    </section>
  </main>
</template>
