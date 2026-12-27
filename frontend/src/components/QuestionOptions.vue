<script setup>
import { computed } from 'vue'
import MediaImage from './MediaImage.vue'
import { imagesAt } from '../lib/questionMedia.js'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false },
  mode: { type: String, default: 'select' }, // select | review
  hint: { type: String, default: '多选题：选完后点「提交答案」。' },
})
const emit = defineEmits(['update:modelValue'])

const multiple = computed(() => props.question.type === 'multiple')

function choose(id) {
  if (props.mode !== 'select' || props.disabled) return
  if (multiple.value) {
    const next = new Set(props.modelValue)
    next.has(id) ? next.delete(id) : next.add(id)
    emit('update:modelValue', [...next].sort())
  } else {
    emit('update:modelValue', [id])
  }
}

function classes(option) {
  const chosen = props.modelValue.includes(option.id)
  const correct = (props.question.answer_ids || []).includes(option.id)
  if (props.mode !== 'review') return { chosen }
  return { chosen, correct, wrong: chosen && !correct, missed: correct && !chosen }
}
</script>

<template>
  <div class="option-list" role="group" :aria-label="multiple ? '多选题选项（可多选）' : '选项（单选）'">
    <button
      v-for="option in question.options"
      :key="option.id"
      type="button"
      class="option-button"
      :class="classes(option)"
      :aria-pressed="modelValue.includes(option.id)"
      :disabled="disabled || mode === 'review'"
      @click="choose(option.id)"
    >
      <span class="option-id" aria-hidden="true">{{ option.id }}</span>
      <span class="option-body">
        <span class="option-text">{{ option.text }}</span>
        <span v-if="imagesAt(question.images, 'option', option.id).length" class="option-images">
          <MediaImage
            v-for="image in imagesAt(question.images, 'option', option.id)"
            :key="image.id"
            :image="image"
          />
        </span>
      </span>
      <span v-if="mode === 'review' && classes(option).correct" class="option-flag">正确答案</span>
      <span v-else-if="mode === 'review' && classes(option).chosen" class="option-flag wrong-flag">你的选择</span>
    </button>
    <p v-if="hint && multiple && mode === 'select'" class="option-hint">{{ hint }}</p>
  </div>
</template>
