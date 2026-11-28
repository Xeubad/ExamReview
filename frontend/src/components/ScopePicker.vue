<script setup>
import {
  currentPhase,
  currentTerm,
  phasesOfTerm,
  setPhase,
  setSubject,
  setTerm,
  store,
  termsOfSubject,
} from '../store'
</script>

<template>
  <section class="scope-panel" aria-label="选择题库范围">
    <div class="scope-row">
      <span id="subject-label" class="scope-label">科目</span>
      <div class="scope-options" role="group" aria-labelledby="subject-label">
        <button
          v-for="subject in store.taxonomy.subjects"
          :key="subject.id"
          class="scope-button"
          :class="{ empty: !subject.question_count }"
          :aria-pressed="store.scope.subject_id === subject.id"
          @click="setSubject(subject.id)"
        >
          {{ subject.name }} <span class="scope-count">{{ subject.question_count }}</span>
        </button>
        <span v-if="!store.taxonomy.subjects.length" class="scope-note">暂无题库</span>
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
    <p v-if="!currentPhase" class="scope-note">先在「管理」里建好科目、学期和阶段。</p>
  </section>
</template>
