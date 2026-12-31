const TOKEN_KEY = 'exam_token'

export const getToken = () => localStorage.getItem(TOKEN_KEY) || ''
export const setToken = (t) => localStorage.setItem(TOKEN_KEY, t)
export const clearToken = () => localStorage.removeItem(TOKEN_KEY)

function authHeaders(extra = {}) {
  return { ...extra, Authorization: `Bearer ${getToken()}` }
}

async function parseError(res) {
  if (res.status === 401) {
    clearToken()
    window.dispatchEvent(new Event('exam-unauthorized'))
    throw new Error('登录已失效，请重新登录')
  }
  let detail = res.statusText
  try {
    const d = await res.json()
    if (d.detail) detail = typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail)
  } catch {}
  const error = new Error(detail)
  error.status = res.status
  throw error
}

// 登录本身不该触发「登录失效」的登出流程
async function authReq(path, body) {
  const res = await timedFetch(path, json('POST', body))
  if (!res.ok) {
    let detail = res.statusText
    try {
      const d = await res.json()
      if (d.detail) detail = typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail)
    } catch {}
    throw new Error(detail)
  }
  return res.json()
}

async function timedFetch(path, opts = {}) {
  try {
    return await fetch(path, { ...opts, signal: AbortSignal.timeout(opts.body instanceof FormData ? 60000 : 15000) })
  } catch (err) {
    if (err.name === 'TimeoutError' || err.name === 'AbortError') throw new Error('请求超时，请重试')
    throw new Error('无法连接服务，请检查网络后重试')
  }
}

async function req(path, opts = {}) {
  const res = await timedFetch(path, { ...opts, headers: authHeaders(opts.headers || {}) })
  if (!res.ok) await parseError(res)
  return res.status === 204 ? null : res.json()
}

const json = (method, body) => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function fetchWithAuth(path) {
  const res = await timedFetch(path, { headers: authHeaders() })
  if (!res.ok) await parseError(res)
  return res
}

async function upload(path, file, fields) {
  const fd = new FormData()
  fd.append('file', file)
  for (const [key, value] of Object.entries(fields || {})) {
    if (value !== undefined && value !== null) fd.append(key, String(value))
  }
  const res = await timedFetch(path, { method: 'POST', headers: authHeaders(), body: fd })
  if (!res.ok) await parseError(res)
  return res.json()
}

const scopeQuery = ({ branch_id, year_id, phase_id }) =>
  new URLSearchParams({ branch_id, year_id, phase_id })

function cleanParams(params = {}) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) {
      if (!value.length) continue
      qs.set(key, value.join(','))
      continue
    }
    qs.set(key, String(value))
  }
  return qs
}

export const api = {
  health: () => req('/api/health'),
  updateCheck: (force = false) => req('/api/update/check' + (force ? '?force=true' : '')),
  updateStatus: () => req('/api/update/status'),
  applyUpdate: () => req('/api/update/apply', { method: 'POST' }),
  login: (name, password) => authReq('/api/auth/login', { name, password }),
  register: (name, password) => authReq('/api/auth/register', { name, password }),
  me: () => req('/api/auth/me'),
  logout: () => req('/api/auth/logout', { method: 'POST' }),
  users: () => req('/api/users'),
  taxonomy: () => req('/api/taxonomy'),
  createTaxonomy: (data) => req('/api/taxonomy', json('POST', data)),
  renameTaxonomy: (kind, id, name) => req(`/api/taxonomy/${kind}/${id}`, json('PATCH', { name })),
  moveTaxonomy: (kind, id, parentId) =>
    req(`/api/taxonomy/${kind}/${id}/move`, json('PATCH', { parent_id: parentId })),
  orderTaxonomy: (kind, id, direction) =>
    req(`/api/taxonomy/${kind}/${id}/order`, json('PATCH', { direction })),
  deleteTaxonomy: (kind, id, force = false) =>
    req(`/api/taxonomy/${kind}/${id}${force ? '?force=true' : ''}`, { method: 'DELETE' }),

  search: (params) => req('/api/questions?' + cleanParams(params)),
  questionSections: (scope) => req('/api/questions/sections?' + new URLSearchParams(scope)),
  createQuestion: (scope, body) =>
    req('/api/questions?' + scopeQuery(scope), json('POST', body)),
  updateQuestion: (id, body) => req(`/api/questions/${id}`, json('PATCH', body)),
  uploadQuestionMedia: (file) => upload('/api/media/upload', file),
  deleteQuestion: (id) => req(`/api/questions/${id}`, { method: 'DELETE' }),
  copyQuestions: (body) => req('/api/questions/copy', json('POST', body)),
  clearQuestions: (scope) => req('/api/questions?' + scopeQuery(scope) + '&force=true', { method: 'DELETE' }),
  exportSchoolUrl: (schoolId, classId) => '/api/export?' + new URLSearchParams({
    school_id: schoolId,
    ...(classId == null ? {} : { class_id: classId }),
  }),
  exportScopeUrl: (scope) => '/api/export?' + scopeQuery(scope),

  quiz: (params) => req('/api/quiz?' + cleanParams(params)),
  recordProgress: (body) => req('/api/progress', json('POST', body)),
  overview: (scope) => req('/api/study/overview?' + scopeQuery(scope)),
  progressSummary: (params = {}) =>
    req('/api/progress/summary' + (Object.keys(params).length ? '?' + new URLSearchParams(params) : '')),
  wrongQuestions: (params) => req('/api/wrong-questions?' + cleanParams(params)),
  setMastered: (id, mastered = true) =>
    req(`/api/wrong-questions/${id}/mastered`, json('POST', { mastered })),

  createSimulation: (body) => req('/api/simulations', json('POST', body)),
  simulations: (params = {}) =>
    req('/api/simulations' + (Object.keys(params).length ? '?' + new URLSearchParams(params) : '')),
  simulation: (id) => req(`/api/simulations/${id}`),
  selfGradeSimulation: (id, body) =>
    req(`/api/simulations/${id}/self-grade`, json('POST', body)),
  deleteSimulation: (id) => req(`/api/simulations/${id}`, { method: 'DELETE' }),

  stats: () => req('/api/stats'),
  changePassword: (old_password, new_password) =>
    req('/api/auth/password', json('POST', { old_password, new_password })),
  setUserDisabled: (userId, disabled) =>
    req(`/api/users/${userId}/disabled`, json('PATCH', { disabled })),
  resetUserPassword: (userId, new_password) =>
    req(`/api/users/${userId}/reset-password`, json('POST', { new_password })),

  analyzeImportFile: (file, params) => upload('/api/import/analyze?' + cleanParams(params), file),
  importFile: (file, params) => upload('/api/import?' + cleanParams(params), file),
  previewDocx: (file, params) => upload('/api/import/docx/preview', file, params),
  confirmDocx: (body) => req('/api/import/docx/confirm', json('POST', body)),
  replaceDocxAttachment: (stageId, index, issueId, file) =>
    upload(`/api/import/docx/stage/${stageId}/row/${index}/attachment/${issueId}`, file),
  stagedAsset: async (stageId, assetId) => {
    const res = await fetchWithAuth(`/api/import/docx/stage/${encodeURIComponent(stageId)}/asset/${encodeURIComponent(assetId)}`)
    return res.blob()
  },
  media: async (id) => {
    const res = await fetchWithAuth(`/api/media/${encodeURIComponent(id)}`)
    return res.blob()
  },
  backup: async () => {
    const res = await timedFetch('/api/backup', { headers: authHeaders() })
    if (!res.ok) await parseError(res)
    return res.blob()
  },
  restore: (file) => upload('/api/restore', file),
  downloadExportSchool: async (schoolId, filename, classId) =>
    saveBlob(await (await fetchWithAuth(api.exportSchoolUrl(schoolId, classId))).blob(), filename),
  downloadExportScope: async (scope, filename) =>
    saveBlob(await (await fetchWithAuth(api.exportScopeUrl(scope))).blob(), filename),
  downloadBackup: async () => saveBlob(await api.backup(), 'exam-backup.db'),
}
