<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { checkUpdate, store } from '../store'

const open = ref(false)
const root = ref(null)

const versionText = computed(() => (store.update.current || '—').replace(/^v/i, ''))
const latestText = computed(() => (store.update.latest || '').replace(/^v/i, ''))
const checkedText = computed(() => {
  if (!store.update.checked_at) return ''
  const date = new Date(store.update.checked_at)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
})

function refresh() {
  if (store.updateLoading) return
  checkUpdate(true)
}

function onDocumentPointerDown(event) {
  if (open.value && root.value && !root.value.contains(event.target)) open.value = false
}

function onDocumentKeyDown(event) {
  if (event.key === 'Escape') open.value = false
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeyDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeyDown)
})
</script>

<template>
  <div ref="root" class="update-wrap">
    <button
      class="update-pill"
      :class="{ 'has-update': store.update.has_update }"
      type="button"
      :aria-expanded="open"
      aria-haspopup="true"
      :title="store.update.has_update ? '发现新版本，点击查看' : '版本与更新'"
      @click="open = !open"
    >
      <span>v{{ versionText }}</span>
      <span v-if="store.update.has_update" class="update-dot">新版本</span>
    </button>
    <div v-if="open" class="update-popover" role="dialog" aria-label="版本与更新">
      <div class="update-head">
        <strong>版本与更新</strong>
        <button
          class="quiet-button update-refresh"
          type="button"
          :disabled="store.updateLoading"
          @click="refresh"
        >
          {{ store.updateLoading ? '检查中…' : '重新检查' }}
        </button>
      </div>
      <p class="muted">当前版本：v{{ versionText }}</p>
      <template v-if="store.update.has_update">
        <p><strong>发现新版本 v{{ latestText }}</strong></p>
        <p v-if="store.update.published_at" class="muted">
          发布时间：{{ new Date(store.update.published_at).toLocaleString('zh-CN', { hour12: false }) }}
        </p>
        <p v-if="store.update.notes" class="update-notes">{{ store.update.notes }}</p>
        <a
          v-if="store.update.release_url"
          class="button-link"
          :href="store.update.release_url"
          target="_blank"
          rel="noopener noreferrer"
        >
          查看更新说明
        </a>
        <p class="muted update-hint">
          在服务器项目目录执行 <code>./scripts/update.sh</code> 完成更新。
        </p>
      </template>
      <p v-else-if="store.update.error" class="update-error">{{ store.update.error }}</p>
      <p v-else class="muted">已是最新版本</p>
      <p v-if="checkedText" class="update-time">上次检查：{{ checkedText }}</p>
    </div>
  </div>
</template>
