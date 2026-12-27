<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api.js'

const props = defineProps({
  stageId: { type: String, required: true },
  assetId: { type: String, required: true },
  alt: { type: String, default: '题目配图' },
})
const url = ref('')
const loading = ref(false)
const failed = ref(false)
let version = 0

const label = computed(() => props.alt || '题目配图')

function revoke() {
  if (url.value) {
    URL.revokeObjectURL(url.value)
    url.value = ''
  }
}

async function load() {
  const current = ++version
  revoke()
  failed.value = false
  loading.value = false
  if (!props.stageId || !props.assetId) return
  loading.value = true
  try {
    const blob = await api.stagedAsset(props.stageId, props.assetId)
    if (current !== version) return
    url.value = URL.createObjectURL(blob)
  } catch {
    if (current === version) failed.value = true
  } finally {
    if (current === version) loading.value = false
  }
}

onMounted(load)
watch(() => [props.stageId, props.assetId], load)
onBeforeUnmount(() => {
  version += 1
  revoke()
})
</script>

<template>
  <span class="question-image" :class="{ 'is-loading': loading, 'is-failed': failed }">
    <img v-if="url" :src="url" :alt="label" loading="lazy" decoding="async" />
    <span v-else-if="failed" class="media-error" role="img" :aria-label="label">配图加载失败</span>
    <span v-else-if="loading" class="media-loading" role="status">配图加载中…</span>
  </span>
</template>
