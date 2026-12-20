<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'

const props = defineProps({
  modelValue: { type: [String, Array], required: true },
  types: { type: Array, required: true },
  multiple: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])

const root = ref(null)
const open = ref(false)
const groupName = useId()
const panelId = useId()

const selectedValues = computed(() =>
  Array.isArray(props.modelValue) ? props.modelValue : [props.modelValue],
)
const summary = computed(() => {
  const picked = props.types.filter((item) => selectedValues.value.includes(item.value))
  if (!picked.length) return '未选择题型'
  if (props.multiple && picked.length === props.types.length) return '全部题型'
  return picked.map((item) => item.label).join('、')
})

function isSelected(value) {
  return selectedValues.value.includes(value)
}

function onChange(value, event) {
  if (props.multiple) {
    const next = [...props.modelValue]
    const at = next.indexOf(value)
    if (event.target.checked) {
      if (at === -1) next.push(value)
    } else if (at !== -1) {
      next.splice(at, 1)
    }
    emit('update:modelValue', next)
    return
  }
  emit('update:modelValue', value)
  open.value = false
}

function closeOnOutside(event) {
  if (open.value && root.value && !root.value.contains(event.target)) open.value = false
}

function closeOnEscape(event) {
  if (event.key === 'Escape') open.value = false
}

onMounted(() => {
  document.addEventListener('pointerdown', closeOnOutside)
  document.addEventListener('keydown', closeOnEscape)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', closeOnOutside)
  document.removeEventListener('keydown', closeOnEscape)
})
</script>

<template>
  <div ref="root" class="type-picker" :class="{ open }">
    <button
      type="button"
      class="type-picker-toggle"
      :aria-expanded="open"
      :aria-controls="panelId"
      @click="open = !open"
    >
      <span class="pick-label">题型</span>
      <span class="type-picker-value">{{ summary }}</span>
      <span class="type-picker-chevron" aria-hidden="true">⌄</span>
    </button>
    <div :id="panelId" class="type-picker-panel">
      <div class="pick-row" role="group" aria-label="题型">
        <span class="pick-label type-picker-desktop-label">题型</span>
        <label v-for="item in types" :key="item.value" class="pick">
          <input
            :type="multiple ? 'checkbox' : 'radio'"
            :name="multiple ? undefined : groupName"
            :value="item.value"
            :checked="isSelected(item.value)"
            @change="onChange(item.value, $event)"
          >
          {{ item.label }}
        </label>
      </div>
      <button
        v-if="multiple"
        type="button"
        class="btn-primary type-picker-done"
        @click="open = false"
      >
        完成
      </button>
    </div>
  </div>
</template>
