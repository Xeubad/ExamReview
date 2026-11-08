const TOKEN_KEY = 'exam_token'

export const getToken = () => localStorage.getItem(TOKEN_KEY) || ''
export const setToken = (t) => localStorage.setItem(TOKEN_KEY, t)
export const clearToken = () => localStorage.removeItem(TOKEN_KEY)

async function req(path, opts = {}) {
  const headers = { ...(opts.headers || {}), Authorization: `Bearer ${getToken()}` }
  const res = await fetch(path, { ...opts, headers })
  if (res.status === 401) {
    clearToken()
    throw new Error('token 无效，请重新输入')
  }
  if (!res.ok) {
    let detail = res.statusText
    try {
      const d = await res.json()
      detail = d.detail || detail
    } catch {}
    throw new Error(detail)
  }
  return res.status === 204 ? null : res.json()
}

export const api = {
  health: () => req('/api/health'),
  taxonomy: () => req('/api/taxonomy'),
  createTaxonomy: (data) => req('/api/taxonomy', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }),
  search: (p) => req('/api/questions?' + new URLSearchParams(p)),

  async importFile(file, { subject_id, term_id, phase_id }) {
    const fd = new FormData()
    fd.append('file', file)
    const qs = new URLSearchParams({ subject_id, term_id, phase_id })
    const res = await fetch(`/api/import?${qs}`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${getToken()}` },
      body: fd,
    })
    if (res.status === 401) {
      clearToken()
      throw new Error('token 无效')
    }
    if (!res.ok) {
      let detail = res.statusText
      try {
        const d = await res.json()
        detail = d.detail || detail
      } catch {}
      throw new Error(detail)
    }
    return res.json()
  },

  async backup() {
    const res = await fetch('/api/backup', { headers: { Authorization: `Bearer ${getToken()}` } })
    if (res.status === 401) { clearToken(); throw new Error('token 无效，请重新输入') }
    if (!res.ok) throw new Error('备份下载失败')
    return res.blob()
  },
  restore(file) {
    const body = new FormData()
    body.append('file', file)
    return req('/api/restore', { method: 'POST', body })
  },
  deleteQuestion: (id) => req(`/api/questions/${id}`, { method: 'DELETE' }),
}
