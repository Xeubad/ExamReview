export function subjectsOfSchool(taxonomy, schoolId, classId = null) {
  return (taxonomy?.subjects || []).filter((subject) => subject.school_id === schoolId && (subject.class_id ?? null) === classId)
}

/** 学期复选框的选项：同一学校下按学期名去重，题量累加。 */
export function termNames(taxonomy, schoolId, classId = null) {
  const subjectIds = new Set(subjectsOfSchool(taxonomy, schoolId, classId).map((subject) => subject.id))
  const byName = new Map()
  for (const term of taxonomy?.terms || []) {
    if (!subjectIds.has(term.subject_id)) continue
    const seen = byName.get(term.name)
    if (seen) seen.question_count += term.question_count || 0
    else byName.set(term.name, { name: term.name, question_count: term.question_count || 0 })
  }
  return [...byName.values()]
}

/** 勾了学期就只留有这些学期的科目；一个都没勾就是全部。 */
export function subjectsInTerms(taxonomy, schoolId, names = [], classId = null) {
  const subjects = subjectsOfSchool(taxonomy, schoolId, classId)
  if (!names.length) return subjects
  const wanted = new Set(names)
  const subjectIds = new Set(
    (taxonomy?.terms || []).filter((term) => wanted.has(term.name)).map((term) => term.subject_id),
  )
  return subjects.filter((subject) => subjectIds.has(subject.id))
}

/** 同级里优先选有题目的；题量相同或都没有题目时保持原顺序取第一个。 */
export function richest(list) {
  let best = null
  for (const item of list) {
    if (!best || (item.question_count || 0) > (best.question_count || 0)) best = item
  }
  return best
}

export function normalizeScope(taxonomy, saved) {
  if (!saved) return null
  const subjects = taxonomy?.subjects || []
  const terms = taxonomy?.terms || []
  const phases = taxonomy?.phases || []
  const subject = subjects.find((item) => item.id === saved.subject_id)
  const term = terms.find((item) => item.id === saved.term_id)
  const phase = phases.find((item) => item.id === saved.phase_id)
  const schoolId = subject?.school_id ?? saved.school_id ?? null
  if (!schoolId) return null
  if (saved.school_id != null && saved.school_id !== schoolId) return null
  const classId = subject ? subject.class_id ?? null : saved.class_id ?? null
  if ('class_id' in saved && saved.class_id !== classId) return null
  if (!(taxonomy?.schools || []).some((item) => item.id === schoolId)) return null
  if (classId !== null && !(taxonomy?.classes || []).some((item) => item.id === classId && item.school_id === schoolId)) return null
  if (!saved.subject_id) return scopeOfBranch(taxonomy, schoolId, classId)
  if (!subject) return null
  if (!saved.term_id || !saved.phase_id) return scopeOfSubject(taxonomy, subject)
  if (!term || !phase || term.subject_id !== subject.id || phase.term_id !== term.id) return null
  return { school_id: schoolId, class_id: classId, subject_id: subject.id, term_id: term.id, phase_id: phase.id }
}

/** 科目下的学期与阶段各取题量最多的那一个，避免切科目后落在空范围上。 */
export function scopeOfSubject(taxonomy, subject, names = []) {
  const terms = taxonomy?.terms || []
  const phases = taxonomy?.phases || []
  const own = terms.filter((item) => item.subject_id === subject.id)
  const wanted = names.length ? own.filter((item) => names.includes(item.name)) : own
  const term = richest(wanted.length ? wanted : own)
  const phase = term ? richest(phases.filter((item) => item.term_id === term.id)) : null
  return {
    school_id: subject.school_id ?? null,
    class_id: subject.class_id ?? null,
    subject_id: subject.id,
    term_id: term ? term.id : null,
    phase_id: phase ? phase.id : null,
  }
}

export function scopeOfBranch(taxonomy, schoolId, classId = null) {
  const subject = richest(subjectsOfSchool(taxonomy, schoolId, classId))
  return subject ? scopeOfSubject(taxonomy, subject) : {
    school_id: schoolId, class_id: classId, subject_id: null, term_id: null, phase_id: null,
  }
}

export function defaultScope(taxonomy) {
  const schools = taxonomy?.schools || []
  const subjects = taxonomy?.subjects || []
  const ordered = schools.length
    ? schools.flatMap((school) => subjects.filter((subject) => subject.school_id === school.id))
    : subjects
  // sort 稳定：题量相同的科目保持原有顺序
  const byCount = [...ordered].sort((a, b) => (b.question_count || 0) - (a.question_count || 0))
  for (const subject of byCount) {
    const scope = scopeOfSubject(taxonomy, subject)
    if (scope.term_id && scope.phase_id) return scope
  }
  return scopeOfBranch(taxonomy, schools[0]?.id ?? null)
}
