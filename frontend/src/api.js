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
  throw new Error(detail)
}

// 登录/注册本身不该触发「登录失效」的登出流程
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

async function upload(path, file) {
  const fd = new FormData()
  fd.append('file', file)
  const res = await timedFetch(path, { method: 'POST', headers: authHeaders(), body: fd })
  if (!res.ok) await parseError(res)
  return res.json()
}

const scopeQuery = ({ subject_id, term_id, phase_id }) =>
  new URLSearchParams({ subject_id, term_id, phase_id })

export const api = {
  health: () => req('/api/health'),
  login: (name, password) => authReq('/api/auth/login', { name, password }),
  register: (name, password) => authReq('/api/auth/register', { name, password }),
  me: () => req('/api/auth/me'),
  logout: () => req('/api/auth/logout', { method: 'POST' }),
  users: () => req('/api/users'),
  updateUser: (id, body) => req(`/api/users/${id}`, json('PATCH', body)),
  taxonomy: () => req('/api/taxonomy'),
  createTaxonomy: (data) => req('/api/taxonomy', json('POST', data)),
  deleteTaxonomy: (kind, id, force = false) =>
    req(`/api/taxonomy/${kind}/${id}${force ? '?force=true' : ''}`, { method: 'DELETE' }),

  search: (params) => req('/api/questions?' + new URLSearchParams(params)),
  createQuestion: (scope, body) =>
    req('/api/questions?' + scopeQuery(scope), json('POST', body)),
  updateQuestion: (id, body) => req(`/api/questions/${id}`, json('PATCH', body)),
  deleteQuestion: (id) => req(`/api/questions/${id}`, { method: 'DELETE' }),
  copyQuestions: (body) => req('/api/questions/copy', json('POST', body)),
  clearQuestions: (scope) => req('/api/questions?' + scopeQuery(scope) + '&force=true', { method: 'DELETE' }),
  exportUrl: (scope) => '/api/export' + (scope ? '?' + scopeQuery(scope) : ''),

  quiz: (params) => req('/api/quiz?' + new URLSearchParams(params)),
  recordProgress: (body) => req('/api/progress', json('POST', body)),
  review: (question_id, known) => req('/api/review', json('POST', { question_id, known })),
  flag: (id, flagged) => req(`/api/questions/${id}/flag`, json('POST', { flagged })),
  overview: (scope) => req('/api/study/overview?' + scopeQuery(scope)),
  progressSummary: (params = {}) =>
    req('/api/progress/summary' + (Object.keys(params).length ? '?' + new URLSearchParams(params) : '')),
  wrongQuestions: (params) => req('/api/wrong-questions?' + new URLSearchParams(params)),
  setMastered: (id, mastered = true) =>
    req(`/api/wrong-questions/${id}/mastered`, json('POST', { mastered })),

  createSimulation: (body) => req('/api/simulations', json('POST', body)),
  simulations: (params = {}) =>
    req('/api/simulations' + (Object.keys(params).length ? '?' + new URLSearchParams(params) : '')),
  simulation: (id) => req(`/api/simulations/${id}`),
  deleteSimulation: (id) => req(`/api/simulations/${id}`, { method: 'DELETE' }),

  stats: () => req('/api/stats'),

  importFile: (file, scope) => upload('/api/import?' + scopeQuery(scope), file),
  backup: async () => {
    const res = await timedFetch('/api/backup', { headers: authHeaders() })
    if (!res.ok) await parseError(res)
    return res.blob()
  },
  restore: (file) => upload('/api/restore', file),
  downloadExport: async (scope) =>
    saveBlob(
      await (await fetchWithAuth(api.exportUrl(scope))).blob(),
      scope ? 'exam-questions.json' : 'exam-questions-all.json',
    ),
  downloadBackup: async () => saveBlob(await api.backup(), 'exam-backup.db'),
}
