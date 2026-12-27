<script setup>
import { computed, ref } from 'vue'
import {
  branchesOfScope,
  coursesOfScope,
  currentBranch,
  currentCourse,
  currentPhase,
  currentSchool,
  currentYear,
  phasesOfScope,
  setBranch,
  setCourse,
  setPhase,
  setSchool,
  setYear,
  store,
  yearsOfScope,
} from '../store'
import { branchLabel } from '../lib/scope'

const expanded = ref(!window.matchMedia('(max-width: 700px)').matches)
const scopeLabel = computed(() =>
  [
    currentSchool.value?.name,
    currentYear.value?.name,
    currentCourse.value?.name,
    currentBranch.value ? branchLabel(currentBranch.value) : '',
    currentPhase.value?.name,
  ]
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
    <div v-if="yearsOfScope.length" class="scope-row">
      <span id="year-label" class="scope-label">学年</span>
      <div class="scope-options" role="group" aria-labelledby="year-label">
        <button
          v-for="year in yearsOfScope"
          :key="year.id"
          class="scope-button"
          :class="{ empty: !year.question_count }"
          :aria-pressed="store.scope.year_id === year.id"
          @click="setYear(year.id)"
        >{{ year.name }} <span class="scope-count">{{ year.question_count }}</span></button>
      </div>
    </div>
    <div v-if="coursesOfScope.length" class="scope-row">
      <span id="course-label" class="scope-label">课程</span>
      <div class="scope-options" role="group" aria-labelledby="course-label">
        <button
          v-for="course in coursesOfScope"
          :key="course.id"
          class="scope-button"
          :class="{ empty: !course.question_count }"
          :aria-pressed="store.scope.course_id === course.id"
          @click="setCourse(course.id)"
        >{{ course.name }} <span class="scope-count">{{ course.question_count }}</span></button>
        <span v-if="!coursesOfScope.length" class="scope-note">当前学年下暂无课程</span>
      </div>
    </div>
    <div v-if="branchesOfScope.length" class="scope-row">
      <span id="branch-label" class="scope-label">公共题库 / 班级</span>
      <div class="scope-options" role="group" aria-labelledby="branch-label">
        <button
          v-for="branch in branchesOfScope"
          :key="branch.id"
          class="scope-button"
          :class="{ empty: !branch.question_count }"
          :aria-pressed="store.scope.branch_id === branch.id"
          @click="setBranch(branch.id)"
        >{{ branchLabel(branch) }} <span class="scope-count">{{ branch.question_count }}</span></button>
      </div>
    </div>
    <div v-if="phasesOfScope.length" class="scope-row secondary-scope">
      <span id="phase-label" class="scope-label">{{ currentBranch ? `考试范围 · ${branchLabel(currentBranch)}` : '考试范围' }}</span>
      <div class="scope-options phase-options" role="group" aria-labelledby="phase-label">
        <button
          v-for="phase in phasesOfScope"
          :key="phase.id"
          class="scope-button"
          :aria-pressed="store.scope.phase_id === phase.id"
          @click="setPhase(phase.id)"
        >{{ phase.name }} <span class="scope-count">{{ phase.question_count }}</span></button>
      </div>
    </div>
    <p v-if="!currentPhase" class="scope-note">先在「管理」里建好学校、学年、课程、公共题库或班级，再添加阶段。</p>
    </div>
  </section>
</template>
