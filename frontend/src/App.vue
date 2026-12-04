<script setup>
import { onMounted, ref } from 'vue'

import AppNav from './components/AppNav.vue'
import TokenGate from './components/TokenGate.vue'
import { api } from './api'
import { loadTaxonomy, logout, setUser, store } from './store'

const bootError = ref('')

onMounted(async () => {
  if (!store.token) return
  try {
    const { user } = await api.me()
    setUser(user)
    await loadTaxonomy()
  } catch (err) {
    bootError.value = err.message
  }
})

async function onLogin() {
  bootError.value = ''
  try {
    await loadTaxonomy()
  } catch (err) {
    bootError.value = err.message
  }
}

async function exit() {
  try {
    await api.logout()
  } catch {}
  logout()
  bootError.value = ''
}
</script>

<template>
  <TokenGate v-if="!store.token" @ok="onLogin" />
  <div v-else class="app-shell">
    <AppNav @logout="exit" />
    <p v-if="store.error" class="message error app-banner" role="alert">
      {{ store.error }}
      <button class="secondary-button" @click="onLogin">重试</button>
    </p>
    <main id="main" class="workspace">
      <p v-if="store.loading && !store.ready" class="state-message">正在加载题库…</p>
      <router-view v-else-if="store.ready" />
      <p v-else-if="bootError" class="state-message">{{ bootError }}，请重新登录。</p>
    </main>
    <transition name="toast">
      <p v-if="store.toast" class="toast" role="status">{{ store.toast }}</p>
    </transition>
  </div>
</template>
