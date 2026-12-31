<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { getAllowedSubtypes, getSubtypeLabel } from '../lib/questionTypes.js'

const props = defineProps({
  modelValue: { type: [String, Array], required: true },
  types: { type: Array, required: true },
  multiple: { type: Boolean, default: false },
  subtypes: { type: Array, default: null },
  selectedSubtypes: { type: [String, Array], default: () => [] },
  showSubtypes: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'update:selectedSubtypes'])

const root = ref(null)
const open = ref(false)
const groupName = useId()
const panelId = useId()

const selectedValues = computed(() =>
  Array.isArray(props.modelValue) ? props.modelValue : [props.modelValue],
)
const selectedSubtypeValues = computed(() =>
  Array.isArray(props.selectedSubtypes)
    ? props.selectedSubtypes
    : (props.selectedSubtypes ? [props.selectedSubtypes] : []),
)
const availableSubtypes = computed(() => {
  if (Array.isArray(props.subtypes)) return props.subtypes
  if (!props.showSubtypes) return []
  const seen = new Set()
  const list = []
  for (const type of selectedValues.value) {
    for (const subtype of getAllowedSubtypes(type)) {
      if (seen.has(subtype)) continue
      seen.add(subtype)
      list.push({ value: subtype, label: getSubtypeLabel(subtype, type) })
    }
  }
  return list
})
const hasSubtypePicker = computed(() => availableSubtypes.value.length > 0 && (props.showSubtypes || Array.isArray(props.subtypes)))
const summary = computed(() => {
  const picked = props.types.filter((item) => selectedValues.value.includes(item.value))
  const pickedSubtypes = hasSubtypePicker.value
    ? availableSubtypes.value.filter((item) => selectedSubtypeValues.value.includes(item.value))
    : []
  if (!picked.length) return '未选择题型'
  const base = props.multiple && picked.length === props.types.length
    ? '全部题型'
    : picked.map((item) => item.label).join('、')
  if (!pickedSubtypes.length) return base
  return `${base}（${pickedSubtypes.map((item) => item.label).join('、')}）`
})

function isSelected(value) {
  return selectedValues.value.includes(value)
}

function isSubtypeSelected(value) {
  return selectedSubtypeValues.value.includes(value)
}

function pruneSubtypes(nextTypes) {
  if (!hasSubtypePicker.value && !selectedSubtypeValues.value.length) return
  if (Array.isArray(props.subtypes)) return
  const allowed = new Set()
  for (const t of nextTypes) {
    for (const st of getAllowedSubtypes(t)) allowed.add(st)
  }
  const filtered = selectedSubtypeValues.value.filter((st) => allowed.has(st))
  if (filtered.length !== selectedSubtypeValues.value.length) {
    emit('update:selectedSubtypes', Array.isArray(props.selectedSubtypes) ? filtered : (filtered[0] || ''))
  }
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
    pruneSubtypes(next)
    return
  }
  emit('update:modelValue', value)
  pruneSubtypes([value])
  if (!hasSubtypePicker.value) open.value = false
}

function onSubtypeChange(value, event) {
  if (Array.isArray(props.selectedSubtypes)) {
    const next = [...props.selectedSubtypes]
    const at = next.indexOf(value)
    if (event.target.checked) {
      if (at === -1) next.push(value)
    } else if (at !== -1) {
      next.splice(at, 1)
    }
    emit('update:selectedSubtypes', next)
    return
  }
  emit('update:selectedSubtypes', event.target.checked ? value : '')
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
      <div v-if="hasSubtypePicker" class="pick-row" role="group" aria-label="细分题型">
        <span class="pick-label type-picker-desktop-label">子型</span>
        <label v-for="item in availableSubtypes" :key="item.value" class="pick">
          <input
            :type="Array.isArray(selectedSubtypes) ? 'checkbox' : 'radio'"
            :name="Array.isArray(selectedSubtypes) ? undefined : `${groupName}-subtype`"
            :value="item.value"
            :checked="isSubtypeSelected(item.value)"
            @change="onSubtypeChange(item.value, $event)"
          >
          {{ item.label }}
        </label>
      </div>
      <button
        v-if="multiple || hasSubtypePicker"
        type="button"
        class="btn-primary type-picker-done"
        @click="open = false"
      >
        完成
      </button>
    </div>
  </div>
</template>
