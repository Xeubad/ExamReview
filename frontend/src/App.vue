<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'

import AppNav from './components/AppNav.vue'
import TokenGate from './components/TokenGate.vue'
import { api } from './api'
import { checkUpdate, loadTaxonomy, loadVersion, logout, setUser, store } from './store'

const bootError = ref('')
let updateTimer = null

function refreshUpdate() {
  if (store.token) checkUpdate()
}

function startUpdateTimer() {
  if (!updateTimer) updateTimer = window.setInterval(refreshUpdate, 30 * 60 * 1000)
}

function stopUpdateTimer() {
  if (updateTimer) {
    window.clearInterval(updateTimer)
    updateTimer = null
  }
}

onMounted(async () => {
  if (!store.token) return
  try {
    const { user } = await api.me()
    setUser(user)
    await loadTaxonomy()
    loadVersion()
    refreshUpdate()
    startUpdateTimer()
  } catch (err) {
    bootError.value = err.message
  }
})

onBeforeUnmount(stopUpdateTimer)

async function onLogin() {
  bootError.value = ''
  try {
    await loadTaxonomy()
    loadVersion()
    refreshUpdate()
    startUpdateTimer()
  } catch (err) {
    bootError.value = err.message
  }
}

async function exit() {
  try {
    await api.logout()
  } catch {}
  logout()
  stopUpdateTimer()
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
