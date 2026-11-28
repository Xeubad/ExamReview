<script setup>
import { computed } from 'vue'

const props = defineProps({
  total: { type: Number, default: 0 },
  limit: { type: Number, default: 50 },
  offset: { type: Number, default: 0 },
  busy: Boolean,
  unit: { type: String, default: '题' },
})
defineEmits(['change'])

const pages = computed(() => Math.max(1, Math.ceil(props.total / props.limit)))
const page = computed(() => Math.floor(props.offset / props.limit) + 1)
</script>

<template>
  <nav v-if="total > limit" class="pagination" aria-label="结果分页">
    <button class="secondary-button" :disabled="offset === 0 || busy" @click="$emit('change', -1)">上一页</button>
    <span>{{ page }} / {{ pages }} · 共 {{ total }} {{ unit }}</span>
    <button class="secondary-button" :disabled="offset + limit >= total || busy" @click="$emit('change', 1)">下一页</button>
  </nav>
</template>
