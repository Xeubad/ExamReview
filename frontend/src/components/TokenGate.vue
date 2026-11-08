<script setup>
import { ref } from 'vue'
import { setToken, clearToken, api } from '../api.js'

const emit = defineEmits(['ok'])
const input = ref('')
const err = ref('')
const busy = ref(false)

async function submit() {
  const token = input.value.trim()
  if (!token || busy.value) return
  setToken(token)
  busy.value = true
  err.value = ''
  try {
    await api.taxonomy()
    emit('ok')
  } catch (e) {
    clearToken()
    err.value = e.message || 'token 无效'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="gate-shell">
    <div class="gate-brand"><span class="brand-mark" aria-hidden="true">ER</span><span>ExamReview · 个人题库</span></div>
    <section class="gate-form-wrap">
      <p class="gate-kicker">复习 / 查找</p>
      <h1>进入你的题库</h1>
      <p class="gate-description">按科目复习，输入关键词查找题目和答案。</p>
      <form @submit.prevent="submit">
        <label for="access-token">访问 token</label>
        <input id="access-token" v-model="input" type="password" placeholder="输入访问 token" autocomplete="current-password" required :disabled="busy" />
        <button class="search-button" :disabled="busy">{{ busy ? '正在验证…' : '进入题库' }}</button>
      </form>
      <p v-if="err" class="message error" role="alert">{{ err }}</p>
    </section>
  </main>
</template>
