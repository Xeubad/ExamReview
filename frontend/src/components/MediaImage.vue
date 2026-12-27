<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api.js'

const props = defineProps({ image: { type: Object, required: true } })
const url = ref('')
const loading = ref(false)
const failed = ref(false)
let version = 0

const alt = computed(() => props.image.alt || '题目配图')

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
  if (!props.image?.id) return
  loading.value = true
  try {
    const blob = await api.media(props.image.id)
    if (current !== version) return
    url.value = URL.createObjectURL(blob)
  } catch {
    if (current === version) failed.value = true
  } finally {
    if (current === version) loading.value = false
  }
}

function onError() {
  revoke()
  failed.value = true
}

onMounted(load)
watch(() => props.image?.id, load)
onBeforeUnmount(() => {
  version += 1
  revoke()
})
</script>

<template>
  <span class="question-image" :class="{ 'is-loading': loading, 'is-failed': failed }">
    <img v-if="url" :src="url" :alt="alt" loading="lazy" decoding="async" @error="onError" />
    <span v-else-if="failed" class="media-error" role="img" :aria-label="alt">配图加载失败</span>
    <span v-else-if="loading" class="media-loading" role="status">配图加载中…</span>
  </span>
</template>
