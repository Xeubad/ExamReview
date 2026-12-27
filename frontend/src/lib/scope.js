export function yearsOfSchool(taxonomy, schoolId) {
  return (taxonomy?.years || []).filter((year) => year.school_id === schoolId)
}

export function coursesOfYear(taxonomy, yearId) {
  return (taxonomy?.courses || []).filter((course) => course.year_id === yearId)
}

export function branchesOfCourse(taxonomy, courseId) {
  return (taxonomy?.branches || []).filter((branch) => branch.course_id === courseId)
}

export function phasesOfBranch(taxonomy, branchId) {
  return (taxonomy?.phases || []).filter((phase) => phase.branch_id === branchId)
}

export function classesOfSchool(taxonomy, schoolId) {
  return (taxonomy?.classes || []).filter((item) => item.school_id === schoolId)
}

/** 同级里优先选有题目的；题量相同或都没有题目时保持原顺序取第一个。 */
export function richest(list) {
  let best = null
  for (const item of list || []) {
    if (!best || (item.question_count || 0) > (best.question_count || 0)) best = item
  }
  return best
}

export function branchLabel(branch) {
  if (!branch) return '公共题库'
  return branch.class_name || '公共题库'
}

/**
 * 在已选定的上级之下补齐缺失的下级：能保留的已选 id 保留，否则取题量最多的同级节点。
 */
export function scopeWithin(taxonomy, wanted = {}) {
  const school = (taxonomy?.schools || []).find((item) => item.id === wanted.school_id) || null
  const schoolId = school?.id ?? null
  if (schoolId === null) {
    return { school_id: null, year_id: null, course_id: null, branch_id: null, phase_id: null }
  }
  let year = wanted.year_id != null
    ? yearsOfSchool(taxonomy, schoolId).find((item) => item.id === wanted.year_id) || null
    : null
  if (!year) year = richest(yearsOfSchool(taxonomy, schoolId))
  let course = wanted.course_id != null
    ? coursesOfYear(taxonomy, year?.id).find((item) => item.id === wanted.course_id) || null
    : null
  if (!course) course = richest(coursesOfYear(taxonomy, year?.id))
  let branch = wanted.branch_id != null
    ? branchesOfCourse(taxonomy, course?.id).find((item) => item.id === wanted.branch_id) || null
    : null
  if (!branch) branch = richest(branchesOfCourse(taxonomy, course?.id))
  let phase = wanted.phase_id != null
    ? phasesOfBranch(taxonomy, branch?.id).find((item) => item.id === wanted.phase_id) || null
    : null
  if (!phase) phase = richest(phasesOfBranch(taxonomy, branch?.id))
  return {
    school_id: schoolId,
    year_id: year?.id ?? null,
    course_id: course?.id ?? null,
    branch_id: branch?.id ?? null,
    phase_id: phase?.id ?? null,
  }
}

/**
 * 校验已保存的范围：层级链必须自洽；不完整或节点已删除时返回 null，由调用方回退。
 */
export function normalizeScope(taxonomy, saved) {
  if (!saved) return null
  const schoolId = saved.school_id ?? null
  if (schoolId == null || !(taxonomy?.schools || []).some((item) => item.id === schoolId)) return null
  const year = saved.year_id != null
    ? yearsOfSchool(taxonomy, schoolId).find((item) => item.id === saved.year_id)
    : null
  if (saved.year_id != null && !year) return null
  const course = saved.course_id != null
    ? (taxonomy?.courses || []).find((item) => item.id === saved.course_id)
    : null
  if (saved.course_id != null && !course) return null
  if (course && year && course.year_id !== year.id) return null
  const branch = saved.branch_id != null
    ? (taxonomy?.branches || []).find((item) => item.id === saved.branch_id)
    : null
  if (saved.branch_id != null && !branch) return null
  if (branch && course && branch.course_id !== course.id) return null
  const phase = saved.phase_id != null
    ? (taxonomy?.phases || []).find((item) => item.id === saved.phase_id)
    : null
  if (saved.phase_id != null && !phase) return null
  if (phase && branch && phase.branch_id !== branch.id) return null
  // 只给了下级时按链反推上级
  const derivedBranch = branch || (phase ? (taxonomy?.branches || []).find((item) => item.id === phase.branch_id) : null)
  const derivedCourse = course || (derivedBranch ? (taxonomy?.courses || []).find((item) => item.id === derivedBranch.course_id) : null)
  const derivedYear = year || (derivedCourse ? (taxonomy?.years || []).find((item) => item.id === derivedCourse.year_id) : null)
  if (derivedYear && derivedYear.school_id !== schoolId) return null
  if (saved.year_id != null && derivedYear && derivedYear.id !== saved.year_id) return null
  if (saved.course_id != null && derivedCourse && derivedCourse.id !== saved.course_id) return null
  if (saved.branch_id != null && derivedBranch && derivedCourse && derivedBranch.course_id !== derivedCourse.id) return null
  return scopeWithin(taxonomy, {
    school_id: schoolId,
    year_id: derivedYear?.id ?? null,
    course_id: derivedCourse?.id ?? null,
    branch_id: derivedBranch?.id ?? null,
    phase_id: phase?.id ?? null,
  })
}

export function defaultScope(taxonomy) {
  const schools = taxonomy?.schools || []
  const phases = [...(taxonomy?.phases || [])]
    .sort((a, b) => (b.question_count || 0) - (a.question_count || 0))
  for (const phase of phases) {
    const branch = (taxonomy?.branches || []).find((item) => item.id === phase.branch_id)
    if (!branch) continue
    const course = (taxonomy?.courses || []).find((item) => item.id === branch.course_id)
    if (!course) continue
    const year = (taxonomy?.years || []).find((item) => item.id === course.year_id)
    if (!year) continue
    if (!schools.some((item) => item.id === year.school_id)) continue
    return {
      school_id: year.school_id,
      year_id: year.id,
      course_id: course.id,
      branch_id: branch.id,
      phase_id: phase.id,
    }
  }
  return scopeWithin(taxonomy, { school_id: schools[0]?.id ?? null })
}
