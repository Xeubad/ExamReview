export function subjectsOfSchool(taxonomy, schoolId) {
  return (taxonomy?.subjects || []).filter((subject) => subject.school_id === schoolId)
}

export function normalizeScope(taxonomy, saved) {
  if (!saved) return null
  const subjects = taxonomy?.subjects || []
  const terms = taxonomy?.terms || []
  const phases = taxonomy?.phases || []
  const subject = subjects.find((item) => item.id === saved.subject_id)
  const term = terms.find((item) => item.id === saved.term_id)
  const phase = phases.find((item) => item.id === saved.phase_id)
  if (!subject || !term || !phase) return null
  if (term.subject_id !== subject.id || phase.term_id !== term.id) return null
  const schoolId = subject.school_id ?? null
  if (!schoolId) return null
  if (saved.school_id != null && saved.school_id !== schoolId) return null
  return { school_id: schoolId, subject_id: subject.id, term_id: term.id, phase_id: phase.id }
}

export function defaultScope(taxonomy) {
  const schools = taxonomy?.schools || []
  const subjects = taxonomy?.subjects || []
  const terms = taxonomy?.terms || []
  const phases = taxonomy?.phases || []
  const ordered = schools.length
    ? schools.flatMap((school) => subjects.filter((subject) => subject.school_id === school.id))
    : subjects
  for (const subject of ordered) {
    const term = terms.find((item) => item.subject_id === subject.id)
    if (!term) continue
    const phase = phases.find((item) => item.term_id === term.id)
    if (!phase) continue
    return {
      school_id: subject.school_id ?? null,
      subject_id: subject.id,
      term_id: term.id,
      phase_id: phase.id,
    }
  }
  return { school_id: null, subject_id: null, term_id: null, phase_id: null }
}
