<script setup>
import { computed } from 'vue'
import { highlightText, parseText } from '../text.js'

const props = defineProps({ text: { type: String, default: '' }, query: { type: String, default: '' } })
const blocks = computed(() => parseText(props.text).map(block => ({
  ...block,
  parts: highlightText(block.text, props.query),
})))
</script>

<template>
  <div class="readable-text">
    <component
      :is="block.type === 'code' ? 'pre' : block.type === 'inline' ? 'code' : 'span'"
      v-for="(block, index) in blocks"
      :key="index"
      :class="{ 'code-block': block.type === 'code' }"
      :tabindex="block.type === 'code' ? 0 : undefined"
    ><template v-for="(part, partIndex) in block.parts" :key="partIndex"><mark v-if="part.match">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></component>
  </div>
</template>
