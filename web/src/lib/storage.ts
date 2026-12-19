import type { Session } from '../protocol/types'

const SESSIONS_KEY = 'lf.studio.sessions.v1'
const THEME_KEY = 'lf.theme'
const DRAFTS_KEY = 'lf.studio.drafts.v1'
const ACK_KEY = 'lf.studio.resources.v1'

export type ThemePref = 'system' | 'light' | 'dark'

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    return JSON.parse(raw) as T
  } catch {
    try { localStorage.setItem(`${key}.corrupt.${Date.now()}`, localStorage.getItem(key) || '') } catch { /* ignore */ }
    return fallback
  }
}

function writeJson(key: string, value: unknown): void {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* quota or private mode */ }
}

export function loadSessions(): Session[] {
  const raw = readJson<unknown>(SESSIONS_KEY, [])
  if (!Array.isArray(raw)) return []
  return raw.filter((s): s is Session => !!s && typeof s === 'object'
    && typeof (s as Session).id === 'string' && Array.isArray((s as Session).messages))
}

export function saveSessions(sessions: Session[]): void {
  // 会话截断会丢失练习恢复所需的消息编号。
  writeJson(SESSIONS_KEY, sessions)
}

export function themePref(): ThemePref {
  try {
    const v = localStorage.getItem(THEME_KEY)
    if (v === 'light' || v === 'dark') return v
  } catch { /* ignore */ }
  return 'system'
}

export function applyTheme(pref: ThemePref): void {
  const root = document.documentElement
  if (pref === 'system') {
    root.removeAttribute('data-theme')
    try { localStorage.removeItem(THEME_KEY) } catch { /* ignore */ }
  } else {
    root.setAttribute('data-theme', pref)
    try { localStorage.setItem(THEME_KEY, pref) } catch { /* ignore */ }
  }
}

export function systemDark(): boolean {
  return typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches
}

export function loadDrafts(): Record<string, string> {
  return readJson<Record<string, string>>(DRAFTS_KEY, {})
}

export function saveDraft(key: string, value: string): void {
  const drafts = loadDrafts()
  if (value) drafts[key] = value
  else delete drafts[key]
  writeJson(DRAFTS_KEY, drafts)
}

export function loadAcks(): Record<string, { status: string; at: string }> {
  return readJson<Record<string, { status: string; at: string }>>(ACK_KEY, {})
}

export function saveAck(id: string, status: string): void {
  const acks = loadAcks()
  acks[id] = { status, at: new Date().toISOString() }
  writeJson(ACK_KEY, acks)
}
