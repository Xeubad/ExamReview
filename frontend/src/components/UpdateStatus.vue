<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { api } from '../api'
import { checkUpdate, isAdmin, store } from '../store'

const ACTIVE_PHASES = ['queued', 'backing_up', 'pulling', 'restarting']
const PHASE_LABELS = {
  queued: '已排队',
  backing_up: '正在备份数据库',
  pulling: '正在拉取镜像',
  restarting: '正在重启服务',
  done: '更新完成',
  failed: '更新失败',
}

const open = ref(false)
const root = ref(null)
const canSelfUpdate = ref(false)
const statusLoaded = ref(false)
const updateStatus = ref(null)
const applying = ref(false)
const applyError = ref('')
const offline = ref(false)

let pollTimer = null
let reloadTimer = null
let sawActive = false
let disposed = false

const versionText = computed(() => (store.update.current || '—').replace(/^v/i, ''))
const latestText = computed(() => (store.update.latest || '').replace(/^v/i, ''))
const checkedText = computed(() => {
  if (!store.update.checked_at) return ''
  const date = new Date(store.update.checked_at)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
})
const phase = computed(() => updateStatus.value?.phase || '')
const running = computed(() => ACTIVE_PHASES.includes(phase.value))
const failed = computed(() => phase.value === 'failed')
const phaseLabel = computed(() => PHASE_LABELS[phase.value] || '更新中')

function refresh() {
  if (store.updateLoading || running.value) return
  checkUpdate(true)
}

function onDocumentPointerDown(event) {
  if (open.value && root.value && !root.value.contains(event.target)) open.value = false
}

function onDocumentKeyDown(event) {
  if (event.key === 'Escape') open.value = false
}

function schedulePoll(delay = 2000) {
  if (disposed) return
  window.clearTimeout(pollTimer)
  pollTimer = window.setTimeout(pollStatus, delay)
}

function handleStatus(data) {
  canSelfUpdate.value = Boolean(data?.can_self_update)
  statusLoaded.value = true
  const next = data?.status && typeof data.status === 'object' ? data.status : null
  updateStatus.value = next
  const nextPhase = next?.phase || ''
  if (ACTIVE_PHASES.includes(nextPhase)) {
    sawActive = true
    offline.value = false
    schedulePoll()
    return
  }
  window.clearTimeout(pollTimer)
  pollTimer = null
  offline.value = false
  if (nextPhase === 'done' && sawActive && !reloadTimer) {
    // 宿主机更新服务确认新容器已健康，等浏览器拿到新前端资源后再刷新。
    reloadTimer = window.setTimeout(() => {
      if (!disposed) window.location.reload()
    }, 1500)
  }
}

async function pollStatus() {
  try {
    const data = await api.updateStatus()
    handleStatus(data)
  } catch {
    if (sawActive && !disposed) {
      offline.value = true
      // 服务重启期间接口短暂不可达，继续轮询；恢复后自动拿到 done/failed。
      schedulePoll(3000)
    }
  }
}

async function fetchStatus() {
  try {
    const data = await api.updateStatus()
    handleStatus(data)
  } catch {
    if (running.value || applying.value) offline.value = true
  }
}

async function applyUpdate() {
  if (applying.value || running.value || !canSelfUpdate.value) return
  const target = latestText.value
  const confirmed = window.confirm(
    `将先备份数据库，再拉取最新 GHCR 镜像并重启服务。期间页面可能短暂无法访问，确定更新到 v${target} 吗？`,
  )
  if (!confirmed) return

  applying.value = true
  applyError.value = ''
  offline.value = false
  sawActive = true
  try {
    const response = await api.applyUpdate()
    const wrapper = response?.status || {}
    if (wrapper.status) {
      handleStatus(wrapper)
    } else {
      schedulePoll(1000)
    }
  } catch (err) {
    applyError.value = err?.message || '提交更新失败'
    // 请求可能已被服务端接受但响应在路上丢失；再查一次状态确认。
    try {
      const data = await api.updateStatus()
      handleStatus(data)
    } catch {}
    if (!running.value) sawActive = false
  } finally {
    applying.value = false
  }
}

function toggleOpen() {
  open.value = !open.value
  if (open.value) fetchStatus()
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeyDown)
  fetchStatus()
})

onBeforeUnmount(() => {
  disposed = true
  window.clearTimeout(pollTimer)
  window.clearTimeout(reloadTimer)
  document.removeEventListener('pointerdown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeyDown)
})
</script>

<template>
  <div ref="root" class="update-wrap">
    <button
      class="update-pill"
      :class="{ 'has-update': store.update.has_update || running }"
      type="button"
      :aria-expanded="open"
      aria-haspopup="true"
      :title="running ? '更新进行中，点击查看进度' : store.update.has_update ? '发现新版本，点击查看' : '版本与更新'"
      @click="toggleOpen"
    >
      <span>v{{ versionText }}</span>
      <span v-if="running" class="update-dot">更新中</span>
      <span v-else-if="store.update.has_update" class="update-dot">新版本</span>
    </button>
    <div v-if="open" class="update-popover" role="dialog" aria-label="版本与更新">
      <div class="update-head">
        <strong>版本与更新</strong>
        <button
          class="quiet-button update-refresh"
          type="button"
          :disabled="store.updateLoading || running"
          @click="refresh"
        >
          {{ store.updateLoading ? '检查中…' : '重新检查' }}
        </button>
      </div>
      <p class="muted">当前版本：v{{ versionText }}</p>

      <template v-if="store.update.has_update">
        <p><strong>发现新版本 v{{ latestText }}</strong></p>
        <a
          v-if="store.update.package_url"
          class="button-link"
          :href="store.update.package_url"
          target="_blank"
          rel="noopener noreferrer"
        >
          在 GitHub 查看软件包
        </a>
      </template>
      <p v-else-if="store.update.error" class="update-error">{{ store.update.error }}</p>
      <p v-else-if="!running" class="muted">已是最新版本</p>

      <div v-if="running" class="update-progress" role="status" aria-live="polite">
        <p><strong>{{ phaseLabel }}</strong></p>
        <p class="update-step">{{ updateStatus?.step || '正在执行更新' }}</p>
        <p v-if="updateStatus?.detail" class="update-detail">{{ updateStatus.detail }}</p>
        <p class="muted update-hint">宿主机更新服务会备份数据库、拉取镜像并重启服务，期间页面可能短暂断开；完成后会自动刷新。</p>
      </div>
      <div v-else-if="failed" class="update-failure">
        <p class="update-error"><strong>{{ updateStatus?.step || '更新失败' }}</strong></p>
        <p v-if="updateStatus?.detail" class="update-detail">{{ updateStatus.detail }}</p>
        <p class="muted update-hint">问题处理后可重试；也可以在服务器上手动更新。</p>
      </div>

      <p v-if="applyError" class="update-error">{{ applyError }}</p>
      <p v-if="offline" class="update-error">暂时无法连接服务，可能正在重启；恢复后会自动继续。</p>

      <template v-if="store.update.has_update">
        <div v-if="isAdmin && canSelfUpdate && !running" class="update-actions">
          <button class="update-apply" type="button" :disabled="applying" @click="applyUpdate">
            {{ applying ? '正在提交…' : failed ? '重试更新' : `立即更新到 v${latestText}` }}
          </button>
        </div>
        <p v-else-if="isAdmin && statusLoaded && !canSelfUpdate && !running" class="muted update-hint">
          当前部署未启用自动更新（宿主机更新服务未运行）。请在服务器检查
          <code>systemctl status examreview-updater</code>，或执行
          <code>./scripts/update.sh</code> 手动更新。
        </p>
        <p v-else-if="!isAdmin && !running" class="muted update-hint">
          请联系管理员在左上角执行更新。
        </p>
      </template>

      <p v-if="phase === 'done' && !running" class="update-time">
        上次更新：{{ updateStatus?.step }}<template v-if="updateStatus?.detail"> · {{ updateStatus.detail }}</template>
      </p>
      <p v-if="checkedText" class="update-time">上次检查：{{ checkedText }}</p>
    </div>
  </div>
</template>
