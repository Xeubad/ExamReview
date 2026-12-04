<script setup>
import { computed, ref } from 'vue'
import {
  currentPhase,
  currentSchool,
  currentSubject,
  currentTerm,
  phasesOfTerm,
  setPhase,
  setSchool,
  setSubject,
  setTerm,
  store,
  subjectsOfScope,
  termsOfSubject,
} from '../store'

const expanded = ref(!window.matchMedia('(max-width: 700px)').matches)
const scopeLabel = computed(() =>
  [currentSchool.value, currentSubject.value, currentTerm.value, currentPhase.value]
    .map((node) => node?.name)
    .filter(Boolean)
    .join(' · '),
)
</script>

<template>
  <section class="scope-panel" :class="{ collapsed: !expanded }" aria-label="选择题库范围">
    <div class="scope-summary">
      <span class="scope-current">{{ scopeLabel || '尚未选择范围' }}</span>
      <button class="text-button scope-toggle" :aria-expanded="expanded" @click="expanded = !expanded">
        {{ expanded ? '收起范围' : '切换范围' }}
      </button>
    </div>
    <div class="scope-rows">
    <div v-if="store.taxonomy.schools.length" class="scope-row">
      <span id="school-label" class="scope-label">学校</span>
      <span v-if="store.taxonomy.schools.length === 1" class="term-value">{{ currentSchool?.name }}</span>
      <div v-else class="scope-options" role="group" aria-labelledby="school-label">
        <button
          v-for="school in store.taxonomy.schools"
          :key="school.id"
          class="scope-button"
          :class="{ empty: !school.question_count }"
          :aria-pressed="store.scope.school_id === school.id"
          @click="setSchool(school.id)"
        >
          {{ school.name }} <span class="scope-count">{{ school.question_count }}</span>
        </button>
      </div>
    </div>
    <div class="scope-row">
      <span id="subject-label" class="scope-label">科目</span>
      <div class="scope-options" role="group" aria-labelledby="subject-label">
        <button
          v-for="subject in subjectsOfScope"
          :key="subject.id"
          class="scope-button"
          :class="{ empty: !subject.question_count }"
          :aria-pressed="store.scope.subject_id === subject.id"
          @click="setSubject(subject.id)"
        >
          {{ subject.name }} <span class="scope-count">{{ subject.question_count }}</span>
        </button>
        <span v-if="!subjectsOfScope.length" class="scope-note">暂无题库</span>
      </div>
    </div>
    <div v-if="termsOfSubject.length" class="scope-row secondary-scope">
      <span id="term-label" class="scope-label">学期</span>
      <span v-if="termsOfSubject.length === 1" class="term-value">{{ currentTerm?.name }}</span>
      <div v-else class="scope-options" role="group" aria-labelledby="term-label">
        <button
          v-for="term in termsOfSubject"
          :key="term.id"
          class="scope-button"
          :aria-pressed="store.scope.term_id === term.id"
          @click="setTerm(term.id)"
        >{{ term.name }}</button>
      </div>
      <div v-if="phasesOfTerm.length" class="scope-options phase-options" role="group" aria-label="考试范围">
        <button
          v-for="phase in phasesOfTerm"
          :key="phase.id"
          class="scope-button"
          :aria-pressed="store.scope.phase_id === phase.id"
          @click="setPhase(phase.id)"
        >{{ phase.name }} <span class="scope-count">{{ phase.question_count }}</span></button>
      </div>
    </div>
    <p v-if="!currentPhase" class="scope-note">先在「管理」里建好学校、科目、学期和阶段。</p>
    </div>
  </section>
</template>
