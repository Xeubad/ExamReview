<script setup>
import { computed, ref } from 'vue'
import {
  classesOfSchool,
  currentClass,
  currentPhase,
  currentSchool,
  currentSubject,
  currentTerm,
  phasesOfTerm,
  setClass,
  setPhase,
  setSchool,
  setSubject,
  store,
  subjectsOfScope,
  termOptions,
  toggleTermName,
} from '../store'

const expanded = ref(!window.matchMedia('(max-width: 700px)').matches)
const publicCount = computed(() => (currentSchool.value?.question_count || 0) - classesOfSchool.value.reduce((sum, group) => sum + group.question_count, 0))
const scopeLabel = computed(() =>
  [currentSchool.value?.name, currentSchool.value && (currentClass.value?.name || '公共题库'), currentSubject.value?.name, currentTerm.value?.name, currentPhase.value?.name]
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
    <div v-if="classesOfSchool.length" class="scope-row">
      <span id="class-label" class="scope-label">班级</span>
      <div class="scope-options" role="group" aria-labelledby="class-label">
        <button class="scope-button" :aria-pressed="store.scope.class_id === null" @click="setClass(null)">
          公共题库 <span class="scope-count">{{ publicCount }}</span>
        </button>
        <button v-for="group in classesOfSchool" :key="group.id" class="scope-button"
          :class="{ empty: !group.question_count }" :aria-pressed="store.scope.class_id === group.id" @click="setClass(group.id)">
          {{ group.name }} <span class="scope-count">{{ group.question_count }}</span>
        </button>
      </div>
    </div>
    <div v-if="termOptions.length" class="scope-row">
      <span id="term-label" class="scope-label">学期</span>
      <div class="scope-options" role="group" aria-labelledby="term-label">
        <label
          v-for="term in termOptions"
          :key="term.name"
          class="pick"
          :class="{ empty: !term.question_count }"
        >
          <input
            type="checkbox"
            :checked="store.termFilter.includes(term.name)"
            @change="toggleTermName(term.name)"
          >
          {{ term.name }} <span class="scope-count">{{ term.question_count }}</span>
        </label>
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
        <span v-if="!subjectsOfScope.length" class="scope-note">{{ store.termFilter.length ? '所选学期下暂无科目' : '当前题库暂无科目' }}</span>
      </div>
    </div>
    <div v-if="phasesOfTerm.length" class="scope-row secondary-scope">
      <span id="phase-label" class="scope-label">{{ currentTerm ? `考试范围 · ${currentTerm.name}` : '考试范围' }}</span>
      <div class="scope-options phase-options" role="group" aria-labelledby="phase-label">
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
