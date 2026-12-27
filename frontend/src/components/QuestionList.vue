<script setup>
import { ref, watch } from 'vue'
import QuestionOptions from './QuestionOptions.vue'
import QuestionText from './QuestionText.vue'
import { TYPE_LABELS, stateBadges } from '../lib/quiz.js'
import { imagesAt, tablesAt } from '../lib/questionMedia.js'

const props = defineProps({
  items: { type: Array, default: () => [] },
  hideAnswers: Boolean,
  query: { type: String, default: '' },
  offset: { type: Number, default: 0 },
})
const open = ref(new Set())
watch(() => [props.items, props.hideAnswers], () => { open.value = new Set() })

function toggle(id) {
  const next = new Set(open.value)
  next.has(id) ? next.delete(id) : next.add(id)
  open.value = next
}
</script>

<template>
  <div class="question-list">
    <article v-for="(question, index) in items" :key="question.id" class="question-item" :aria-labelledby="`question-${question.id}`">
      <div class="question-heading">
        <h3 :id="`question-${question.id}`" class="question-number">题目 {{ offset + index + 1 }}</h3>
        <span class="state-badges">
          <span v-for="badge in stateBadges(question.state)" :key="badge.key" class="state-badge" :class="badge.key">{{ badge.label }}</span>
        </span>
        <button
          v-if="hideAnswers" class="answer-toggle"
          :aria-expanded="open.has(question.id)" :aria-controls="`answer-${question.id}`"
          :aria-label="`${open.has(question.id) ? '收起' : '查看'}第 ${offset + index + 1} 题答案`"
          @click="toggle(question.id)"
        >{{ open.has(question.id) ? '收起答案' : '查看答案' }}</button>
      </div>
      <QuestionText class="question-text" :text="question.stem" :query="query" :images="imagesAt(question.images, 'stem')" :tables="tablesAt(question.tables, 'stem')" />
      <div v-if="!hideAnswers || open.has(question.id)" :id="`answer-${question.id}`" class="answer">
        <span class="answer-label">
          <span v-if="question.type !== 'qa'" class="type-chip">{{ TYPE_LABELS[question.type] }}</span>
          答案
        </span>
        <div>
          <QuestionOptions
            v-if="question.options.length"
            mode="review"
            :question="question"
            :model-value="[]"
          />
          <QuestionText :text="question.answer" :query="query" :images="imagesAt(question.images, 'answer')" :tables="tablesAt(question.tables, 'answer')" />
          <QuestionText v-if="question.explanation" :text="question.explanation" :images="imagesAt(question.images, 'explanation')" :tables="tablesAt(question.tables, 'explanation')" />
        </div>
      </div>
    </article>
  </div>
</template>
