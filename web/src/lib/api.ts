import type { ChunkCard, DiagnosticsPayload, Overview, QuestionPage } from '../protocol/types'

export interface ApiError extends Error {
  status?: number
  code?: string
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), 20000)
  let res: Response
  try {
    res = await fetch(path, { credentials: 'same-origin', ...init, signal: init?.signal || ctrl.signal })
  } catch (e) {
    window.clearTimeout(timer)
    if ((e as Error).name === 'AbortError') throw new Error('请求超时：本地服务暂时没有响应，请稍后重试。')
    throw e
  } finally {
    window.clearTimeout(timer)
  }
  const text = await res.text()
  let body: unknown = null
  try { body = text ? JSON.parse(text) : null } catch { body = text }
  if (!res.ok) {
    const fallback: Record<number, string> = {
      401: '权限不足，请检查本地会话或环境变量。',
      403: '操作被拒绝。',
      409: '状态冲突，请刷新后重试。',
      412: '内容已被其他窗口修改（ETag 冲突），请刷新后重试。',
      413: '载荷超过本地服务上限，请缩小内容后重试。',
      500: '本地服务暂时出错；你的草稿已保留，可重试。',
    }
    const msg = body && typeof body === 'object' && 'error' in body
      ? String((body as { error: unknown }).error)
      : (fallback[res.status] || `请求失败（HTTP ${res.status}）`)
    const err = new Error(msg) as ApiError
    err.status = res.status
    err.code = body && typeof body === 'object' && 'code' in body ? String((body as { code: unknown }).code) : undefined
    throw err
  }
  return body as T
}

export function uid(prefix = 'id'): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return `${prefix}-${crypto.randomUUID()}`
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export const api = {
  overview: () => request<Overview>('/api/overview'),
  briefing: (pack: string, maxChars = 300) => request<{ text: string; data: Record<string, unknown> }>(
    `/api/briefing?pack=${encodeURIComponent(pack)}&max_chars=${maxChars}`),
  questions: (pack: string, params: { page?: number; page_size?: number; concept?: string; type?: string; q?: string } = {}) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') qs.set(k, String(v))
    return request<QuestionPage>(`/api/packs/${encodeURIComponent(pack)}/questions?${qs}`)
  },
  chunks: (pack: string) => request<{ pack: string; count: number; chunks: ChunkCard[] }>(`/api/packs/${encodeURIComponent(pack)}/chunks`),
  chunkReview: (pack: string, count = 10) => request<{ pack: string; due_count: number; count: number; chunks: ChunkCard[] }>(
    `/api/packs/${encodeURIComponent(pack)}/chunks/review`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ count }),
    }),
  chunkGrade: (pack: string, chunkId: string, rating: number, key: string) => request<Record<string, unknown>>(
    `/api/packs/${encodeURIComponent(pack)}/chunks/grade`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify({ chunk_id: chunkId, rating, idempotency_key: key }),
    }),
  submitAnswers: (pack: string, answers: { q: string; given?: unknown; mode?: string; seconds?: number; hints?: number; cause?: string; breakdown?: unknown; feedback?: string; score?: number; correct?: boolean }[], key: string) =>
    request<{ text: string; data: Record<string, unknown> }>('/api/sessions', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify({ pack, answers }),
    }),
  diagnostics: async (pack: string, window = 5) => {
    const r = await request<{ text: string; data: DiagnosticsPayload }>(
      `/api/packs/${encodeURIComponent(pack)}/diagnostics?window=${window}`)
    return r.data
  },
  provenance: (pack: string) => request<Record<string, unknown>>(`/api/packs/${encodeURIComponent(pack)}/provenance`),
  skillsAb: async (pack: string) => {
    const r = await request<{ text: string; data: Record<string, unknown> }>(`/api/packs/${encodeURIComponent(pack)}/skills-ab`)
    return r.data
  },
  sandbox: (kind: 'python' | 'shell', payload: Record<string, unknown>) => request<{ text: string; data: Record<string, unknown> }>(
    '/api/sandbox/run', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, ...payload }),
    }),
  call: (name: string, args: Record<string, unknown>) => request<{ text: string; data: Record<string, unknown> }>(
    '/api/call', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, arguments: args }),
    }),
  explain: (mode: string, text: string, q?: string) => request<{ text?: string; prompt?: string; note?: string }>(
    '/api/explain', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode, text, q }),
    }),
  validate: (payload: unknown) => request<{ ok: boolean; components?: unknown[]; rejected?: unknown[]; issues?: unknown[]; error?: string }>(
    '/api/studio/genui/validate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    }),
  exportNotebook: (pack: string) => request<{ text: string; data: Record<string, unknown> }>(
    `/api/packs/${encodeURIComponent(pack)}/export/notebooklm`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}),
    }),
  health: () => request<{ ok: boolean; version: string }>('/health'),
  curation: (params: { pack?: string; concept?: string; task_type?: string; goal?: string; level?: string; limit?: number }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') qs.set(k, String(v))
    return request<{ pack: string; task_type: string; count: number; total: number; items: Record<string, unknown>[]; recommendation: Record<string, unknown>[] }>(`/api/studio/curation?${qs}`)
  },
  script: (pack: string, scenario?: string, task_type?: string) => {
    const qs = new URLSearchParams({ pack })
    if (scenario) qs.set('scenario', scenario)
    if (task_type) qs.set('task_type', task_type)
    return request<Record<string, unknown>>(`/api/studio/script?${qs}`)
  },
  mediaCapabilities: () => request<Record<string, unknown>>('/api/studio/media'),
  renderInteractive: (sessionId: string, envelope: unknown, pack?: string) => request<Record<string, unknown>>('/api/studio/render', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, envelope, pack }),
  }),
  submitUiAction: (sessionId: string, action: Record<string, unknown>, key?: string) => request<Record<string, unknown>>('/api/studio/actions', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, action, idempotency_key: key }),
  }),
  uiActions: (sessionId: string, after = 0) => request<Record<string, unknown>>(`/api/studio/ui/actions?session_id=${encodeURIComponent(sessionId)}&after=${after}`),

}

export interface StreamCallbacks {
  onDelta: (text: string) => void
  onDone: () => void
  onError: (message: string) => void
}

export async function streamRealChat(
  messages: { role: string; content: string }[],
  _opts: { baseUrl?: string; model?: string },
  cb: StreamCallbacks,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch('/api/studio/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ messages }),
    signal,
  })
  if (!res.ok) {
    let msg = `真实 API 请求失败（HTTP ${res.status}）`
    try {
      const j = await res.json() as { error?: string }
      if (j.error) msg = j.error
    } catch { /* keep default */ }
    cb.onError(msg)
    return
  }
  if (!res.body) { cb.onError('当前浏览器不支持流式响应'); return }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let completed = false
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const events = buffer.split('\n\n')
    buffer = events.pop() || ''
    for (const evt of events) {
      for (const line of evt.split('\n')) {
        if (!line.startsWith('data:')) continue
        const data = line.slice(5).trim()
        if (!data) continue
        if (data === '[DONE]') { continue }
        try {
          const j = JSON.parse(data) as { delta?: string; text?: string; error?: string; done?: boolean }
          if (j.done) completed = true
          if (j.error) { cb.onError(j.error); return }
          const delta = j.delta ?? j.text ?? ''
          if (delta) cb.onDelta(delta)
        } catch { /* ignore malformed keepalive */ }
      }
    }
  }
  if (completed) cb.onDone()
  else cb.onError('连接中断，请重试')
}
