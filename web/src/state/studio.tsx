import {deepSeekHeaders,activeProvider,activeConfig,remember,routes,type Profile,type Provider} from '../lib/deepseek'
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type {
  ActionResult, ActionEnvelope, ChatMessage, ChatMode, Guide, LabSpec, ChunkCard, GenComponent,
  Overview, PublicQuestion, Session, View,
} from '../protocol/types'
import { validateEnvelope, extractJsonBlock, externalCards } from '../protocol/validate'
import { api, request, streamRealChat, uid, type ApiError } from '../lib/api'
import { applyTheme, loadSessions, saveAck, saveSessions, themePref, type ThemePref } from '../lib/storage'
import { simulateReply, variantAfterWrong, type TutorContext } from '../data/tutor'
import { PACK_LABELS } from '../data/resources'

export interface QuizItem {
  cardId: string
  qid: string
  kind: string
  given: unknown
  stem: string
  concept?: string
  hints?: number
}

export interface QuizResult {
  status: 'correct' | 'wrong' | 'pending' | 'invalid'
  score: number
  feedback: string
  answer?: unknown
  explain?: string
  pendingPrompt?: string
  reviewId?: string
  pendingId?: string
  breakdown?: { criterion?: string; comment?: string; points?: string }[]
}

interface StudioContextValue {
  sessions: Session[]
  activeSession: Session | null
  activeId: string | null
  view: View
  setView: (v: View) => void
  pack: string
  packName: string
  switchPack: (p: string) => void
  overview: Overview | null
  refreshOverview: () => Promise<void>
  questions: PublicQuestion[]
  chunks: ChunkCard[]
  questionsLoading: boolean
  theme: ThemePref
  cycleTheme: () => void
  remoteModel:string
  setRemoteModel:(v:string)=>void
  guide:Guide
  setGuide:(v:Guide)=>void
  mode: ChatMode
  setMode: (m: ChatMode) => void
  streaming: boolean
  sendMessage: (text: string, opts?: { appendUser?: boolean; guide?:Guide }) => Promise<void>
  stopStreaming: () => void
  retryLast: () => Promise<void>
  newSession: (packArg?: string) => string
  selectSession: (id: string) => void
  deleteSession: (id: string) => void
  dispatchAction: (action: Omit<ActionEnvelope, 'actionId' | 'sessionId' | 'at'> & { actionId?: string }) => Promise<ActionResult>
  gradeQuiz: (items: QuizItem[], submissionId?: string) => Promise<Record<string, QuizResult>>
  openImport: (prompt?: string, meta?: ImportMeta) => void
  importOpen: boolean
  importSeed: string
  importMeta: ImportMeta | null
  closeImport: () => void
  appendAssistant: (text: string, cards?: GenComponent[]) => void
  toast: string
  showToast: (text: string) => void
  freePrompt: () => string
  reloadPackData: () => Promise<void>
  sseStatus: 'connecting' | 'connected' | 'reconnecting'
}

export interface ImportMeta {
  mode: 'grading' | 'components' | 'any'
  qid?: string
  cardId?: string
  reviewId?: string
  pendingId?: string
  prompt?: string
}

const StudioContext = createContext<StudioContextValue | null>(null)

const SEEN_UI_KEY = 'lf.seen-ui-events.v1'
function loadSeenUiEvents(): Set<string> {
  try {
    const rows = JSON.parse(localStorage.getItem(SEEN_UI_KEY) || '[]')
    return new Set(Array.isArray(rows) ? rows.filter(x => typeof x === 'string').slice(-500) : [])
  } catch { return new Set() }
}
function saveSeenUiEvents(rows: Set<string>) {
  try { localStorage.setItem(SEEN_UI_KEY, JSON.stringify([...rows].slice(-500))) } catch { /* storage is optional */ }
}

function nowIso(): string {
  return new Date().toISOString()
}

function titleFrom(text: string): string {
  const t = text.replace(/\s+/g, ' ').trim()
  return t.length > 28 ? `${t.slice(0, 28)}…` : t || '新的学习会话'
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(resolve, ms)
    if (signal) {
      const abort = () => { window.clearTimeout(timer); reject(new DOMException('aborted', 'AbortError')) }
      if (signal.aborted) abort()
      else signal.addEventListener('abort', abort, { once: true })
    }
  })
}

function splitAssistant(text: string): { text: string; cards: GenComponent[] } {
  if (!text.includes('{')) return { text, cards: [] }
  const raw = extractJsonBlock(text)
  if (!raw || typeof raw !== 'object') return { text, cards: [] }
  const obj = raw as Record<string, unknown>
  const candidate = obj.version === '1.0'
    ? obj
    : Array.isArray(obj.components)
      ? { version: '1.0', components: obj.components }
      : null
  if (!candidate) return { text, cards: [] }
  const result = validateEnvelope(candidate)
  let clean = text
  const fence = text.match(/```(?:json)?\s*[\s\S]*?```/i)
  if (fence) clean = text.replace(fence[0], '').trim()
  else clean = (text.slice(0, text.indexOf('{')) + text.slice(text.lastIndexOf('}') + 1)).trim()
  if (!result.ok || !result.components.length) {
    return { text: '（AI 返回的组件未通过安全校验，已整体拦截；不会渲染脚本、答案或评分细则。可以换一种问法重试。）', cards: [] }
  }
  return { text: clean || '已为你生成下面的学习组件。', cards: externalCards(result.components) }
}

export function StudioProvider({ children }: { children: React.ReactNode }) {
  const [sessions, setSessions] = useState<Session[]>(() => {
    const list = loadSessions()
    const active = new URLSearchParams(location.search).get('session')
    const index = list.findIndex(s => s.id === active)
    if (index > 0) list.unshift(...list.splice(index, 1))
    return list
  })
  const [activeId, setActiveId] = useState<string | null>(() => {
    return sessions[0]?.id || null
  })
  const [view, setView] = useState<View>(() => {
    const params = new URLSearchParams(location.search)
    return location.hash === '#cards' ? 'cards' : location.hash === '#german' ? 'german' : location.hash === '#lenses' ? 'lenses' : location.hash === '#life' ? 'life' : location.hash === '#world' ? 'world' : location.hash === '#goals' || params.get('goal') ? 'goals' : location.hash === '#chat' || params.get('session') ? 'chat' : 'explore'
  })
  const [pack, setPack] = useState<string>(() => {
    return sessions[0]?.pack || 'os'
  })
  useEffect(() => {
    const url = new URL(location.href)
    if (view === 'chat' && activeId) url.searchParams.set('session', activeId)
    else url.searchParams.delete('session')
    if (view !== 'goals') url.searchParams.delete('goal')
    if (view !== 'explore') url.searchParams.delete('inquiry')
    url.hash = view === 'cards' ? 'cards' : view === 'german' ? 'german' : view === 'lenses' ? 'lenses' : view === 'life' ? 'life' : view === 'world' ? 'world' : view === 'chat' ? 'chat' : view === 'goals' ? 'goals' : ''
    window.history.replaceState(null, '', url)
  }, [view, activeId])
  const [overview, setOverview] = useState<Overview | null>(null)
  const [questions, setQuestions] = useState<PublicQuestion[]>([])
  const [chunks, setChunks] = useState<ChunkCard[]>([])
  const [questionsLoading, setQuestionsLoading] = useState(false)
  const [theme, setTheme] = useState<ThemePref>(() => themePref())
  const [remoteModel,setRemoteModel]=useState('')
  const [guide,setGuide]=useState<Guide>('normal')
  const [mode, updateMode] = useState<ChatMode>('sim')
  const [streaming, setStreaming] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [importSeed, setImportSeed] = useState('')
  const [importMeta, setImportMeta] = useState<ImportMeta | null>(null)
  const [toast, setToast] = useState('')
  const [sseStatus, setSseStatus] = useState<'connecting' | 'connected' | 'reconnecting'>('connecting')
  const abortRef = useRef<AbortController | null>(null)
  const streamingRef = useRef(false)
  const sessionsRef = useRef(sessions)
  const activeIdRef = useRef(activeId)
  const packRef = useRef(pack)
  const questionsRef = useRef(questions)
  const chunksRef = useRef(chunks)
  const modeRef = useRef(mode)
  const setMode=useCallback((m:ChatMode)=>{modeRef.current=m;updateMode(m)},[])
  const overviewRef = useRef(overview)
  const epochRef = useRef(0)
  const lastEventRefresh = useRef(0)
  const seenUiEvents = useRef<Set<string>>(loadSeenUiEvents())

  useEffect(() => { sessionsRef.current = sessions }, [sessions])
  useEffect(() => { activeIdRef.current = activeId }, [activeId])
  useEffect(() => { packRef.current = pack }, [pack])
  useEffect(() => { questionsRef.current = questions }, [questions])
  useEffect(() => { chunksRef.current = chunks }, [chunks])
  useEffect(() => { modeRef.current = mode }, [mode])
  useEffect(() => { overviewRef.current = overview }, [overview])
  useEffect(() => { saveSessions(sessions) }, [sessions])
  useEffect(() => { applyTheme(theme) }, [theme])
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = () => { if (theme === 'system') applyTheme('system') }
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [theme])

  const showToast = useCallback((text: string) => {
    setToast(text)
    window.setTimeout(() => setToast((cur) => (cur === text ? '' : cur)), 2600)
  }, [])

  const activeSession = useMemo(() => sessions.find((s) => s.id === activeId) || null, [sessions, activeId])

  const refreshOverview = useCallback(async () => {
    try {
      const o = await api.overview()
      setOverview(o)
    } catch (e) {
      showToast(`无法读取学习概览：${(e as Error).message}`)
    }
  }, [showToast])

  const reloadPackData = useCallback(async () => {
    const target = packRef.current
    const epoch = ++epochRef.current
    setQuestionsLoading(true)
    try {
      const [page, chunkRes] = await Promise.all([
        api.questions(target, { page_size: 100 }).catch(() => null),
        api.chunks(target).catch(() => ({ pack: target, count: 0, chunks: [] as ChunkCard[] })),
      ])
      if (epoch !== epochRef.current) return
      setQuestions(page?.questions || [])
      setChunks(chunkRes.chunks || [])
    } finally {
      if (epoch === epochRef.current) setQuestionsLoading(false)
    }
  }, [])

  useEffect(() => {
    let alive = true
    const syncDisconnected = () => {
      setRemoteModel('')
      if (modeRef.current === 'deepseek') setMode('sim')
    }
    const onPageHide = () => {
      syncDisconnected()
    }
    const onPageShow = (e: PageTransitionEvent) => {
      if (!e.persisted) return
      const provider = activeProvider()
      const cfg = activeConfig()
      if (provider && cfg?.model) {
        setRemoteModel(cfg.model)
        return
      }
      syncDisconnected()
      void request<{ available: boolean; profile?: { config?: Profile; provider: Provider; model: string } }>('/api/connection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ op: 'status' }),
      }).then((r) => {
        if (!alive || activeProvider() || !r.profile) return
        const p = r.profile
        const c = p.provider === 'custom' ? p.config : routes[p.provider]
        if (!c || c.model !== p.model) return
        remember('', p.provider, c)
        setRemoteModel(c.model)
        setMode('deepseek')
      }).catch(() => { /* stay disconnected if shared status check fails */ })
    }
    window.addEventListener('pagehide', onPageHide)
    window.addEventListener('pageshow', onPageShow)
    return () => {
      alive = false
      window.removeEventListener('pagehide', onPageHide)
      window.removeEventListener('pageshow', onPageShow)
    }
  }, [setMode])

  useEffect(() => {
    let alive = true
    api.overview().then((o) => {
      if (!alive) return
      setOverview(o)
      const saved = (() => { try { return localStorage.getItem('lf.studio.pack') } catch { return null } })()
      const first = sessionsRef.current[0]?.pack || saved || o.packs[0]?.pack || 'os'
      if (!sessionsRef.current.length && o.packs.some((p) => p.pack === first)) setPack(first)
    }).catch(() => { /* offline shell still works with mock driver */ })
    return () => { alive = false }
  }, [])

  useEffect(() => {
    if (!activeId && sessions.length) {
      setActiveId(sessions[0].id)
      setPack(sessions[0].pack)
    }
  }, [activeId, sessions])

  useEffect(() => {
    try { localStorage.setItem('lf.studio.pack', pack) } catch { /* ignore */ }
    void reloadPackData()
  }, [pack, reloadPackData])

  const newSession = useCallback((packArg?: string): string => {
    const p = packArg || packRef.current
    setGuide('normal')
    const id = uid('sess')
    const s: Session = {
      id, title: '新的学习会话', pack: p, messages: [], createdAt: nowIso(), updatedAt: nowIso(),
    }
    sessionsRef.current = [s, ...sessionsRef.current]
    setSessions(sessionsRef.current)
    setActiveId(id)
    activeIdRef.current = id
    if (p !== packRef.current) setPack(p)
    setView('chat')
    return id
  }, [])

  const switchPack = useCallback((p: string) => {
    abortRef.current?.abort()
    setStreaming(false)
    setPack(p)
    packRef.current = p
    setQuestions([])
    setChunks([])
    const existing = sessionsRef.current.filter((s) => s.pack === p).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))[0]
    if (existing) {
      setActiveId(existing.id)
      activeIdRef.current = existing.id
    } else {
      const id = uid('sess')
      const s: Session = { id, title: '新的学习会话', pack: p, messages: [], createdAt: nowIso(), updatedAt: nowIso() }
      sessionsRef.current = [s, ...sessionsRef.current]
      setSessions(sessionsRef.current)
      setActiveId(id)
      activeIdRef.current = id
    }
    setView('chat')
  }, [])

  const selectSession = useCallback((id: string) => {
    const s = sessionsRef.current.find((x) => x.id === id)
    if (!s) return
    abortRef.current?.abort()
    setStreaming(false)
    setActiveId(id)
    activeIdRef.current = id
    if (s.pack !== packRef.current) {
      setPack(s.pack)
      packRef.current = s.pack
    }
    setView('chat')
  }, [])

  const deleteSession = useCallback((id: string) => {
    setSessions((prev) => {
      const next = prev.filter((s) => s.id !== id)
      if (activeIdRef.current === id) {
        const fallback = next[0] || null
        setActiveId(fallback?.id || null)
        activeIdRef.current = fallback?.id || null
        if (fallback) {
          setPack(fallback.pack)
          packRef.current = fallback.pack
        }
      }
      return next
    })
  }, [])

  const updateSession = useCallback((id: string, fn: (s: Session) => Session) => {
    setSessions((prev) => prev.map((s) => (s.id === id ? { ...fn(s), updatedAt: nowIso() } : s)))
  }, [])

  const appendMessage = useCallback((sessionId: string, msg: ChatMessage) => {
    updateSession(sessionId, (s) => ({ ...s, messages: [...s.messages, msg] }))
  }, [updateSession])

  const appendAssistant = useCallback((text: string, cards?: GenComponent[]) => {
    const sid = activeIdRef.current || newSession()
    appendMessage(sid, {
      id: uid('msg'), role: 'assistant', text, cards: cards?.length ? cards : undefined,
      at: nowIso(), status: 'done', mode: 'sim',
    })
  }, [appendMessage, newSession])

  useEffect(() => {
    let es: EventSource | null = null
    let closed = false
    const onEvent = () => {
      const now = Date.now()
      if (now - lastEventRefresh.current < 900) return
      lastEventRefresh.current = now
      void refreshOverview()
    }
    const onComponent = (ev: MessageEvent) => {
      try {
        const d = JSON.parse(ev.data) as { session_id?: string; envelope?: unknown; event_id?: string }
        if (!d.envelope || !d.session_id) return
        const target = sessionsRef.current.find(s => s.id === d.session_id)
        if (!target) return
        const eventKey = d.session_id + ':' + (d.event_id || '')
        if (d.event_id) {
          if (seenUiEvents.current.has(eventKey)) return
        }
        const checked = validateEnvelope(d.envelope)
        if (checked.ok && checked.components.length) {
          appendMessage(d.session_id, {
            id: uid('msg'), role: 'assistant',
            text: '外部宿主下发的学习组件（已通过安全校验）。',
            cards: externalCards(checked.components), at: nowIso(), status: 'done', mode: 'sim',
          })
        }
        if (d.event_id) {
          seenUiEvents.current.add(eventKey)
          if (seenUiEvents.current.size > 500) {
            const first = seenUiEvents.current.values().next().value
            if (first) seenUiEvents.current.delete(first)
          }
          saveSeenUiEvents(seenUiEvents.current)
        }
      } catch { /* ignore malformed SSE */ }
    }
    const connect = () => {
      if (closed) return
      try {
        es = new EventSource('/api/events')
        es.onopen = () => setSseStatus('connected')
        es.onerror = () => setSseStatus('reconnecting')
        for (const name of ['attempt', 'session', 'chunk', 'tier', 'export', 'error_log']) {
          es.addEventListener(name, onEvent)
        }
        es.addEventListener('ui_component', onComponent as EventListener)
      } catch {
        setSseStatus('reconnecting')
      }
    }
    const onOffline = () => setSseStatus('reconnecting')
    const onOnline = () => {
      setSseStatus('connecting')
      es?.close()
      connect()
    }
    window.addEventListener('offline', onOffline)
    window.addEventListener('online', onOnline)
    connect()
    return () => {
      closed = true
      window.removeEventListener('offline', onOffline)
      window.removeEventListener('online', onOnline)
      es?.close()
    }
  }, [appendMessage, refreshOverview])

  const tutorContext = useCallback((): TutorContext => ({
    pack: packRef.current,
    packName: PACK_LABELS[packRef.current] || packRef.current,
    questions: questionsRef.current,
    chunks: chunksRef.current,
  }), [])

  const sendMessage = useCallback(async (text: string, opts?: { appendUser?: boolean; guide?:Guide }) => {
    const clean = text.trim()
    if (!clean || streamingRef.current) return
    let sid = activeIdRef.current
    if (!sid) sid = newSession()
    const sessionsNow = sessionsRef.current
    const existing = sessionsNow.find((s) => s.id === sid)
    if (!existing) return
    const appendUser = opts?.appendUser !== false
    if (appendUser) {
      appendMessage(sid, { id: uid('msg'), role: 'user', text: clean, at: nowIso(), status: 'done' })
      updateSession(sid, (s) => ({ ...s, title: s.messages.length <= 1 ? titleFrom(clean) : s.title }))
    }
    const assistantId = uid('msg')
    const useDeepSeek=modeRef.current==='deepseek'
    const strategy=opts?.guide||guide
    const useApi = modeRef.current === 'api'
    appendMessage(sid, {
      id: assistantId, role: 'assistant', text: '', at: nowIso(), status: 'streaming',
      guide:useDeepSeek?strategy:undefined,mode:useDeepSeek?'deepseek':useApi ? 'api' : 'sim', meta: useDeepSeek?{model:remoteModel}:useApi ? { model: overviewRef.current?.llm.model } : { simulated: true },
    })
    streamingRef.current = true
    setStreaming(true)
    const controller = new AbortController()
    abortRef.current = controller

    const patch = (fn: (m: ChatMessage) => ChatMessage) => {
      updateSession(sid!, (s) => ({ ...s, messages: s.messages.map((m) => (m.id === assistantId ? fn(m) : m)) }))
    }
    try {
      if(useDeepSeek){
        const history=existing.messages.filter(m=>m.role!=='system'&&m.status==='done'&&m.text).map(m=>({role:m.role,content:m.text+(m.lab?'\n实验模型 '+JSON.stringify(m.lab):'')}))
        if(!appendUser){while(history.length&&history[history.length-1].role!=='user')history.pop()}
        if(appendUser||history[history.length-1]?.content!==clean)history.push({role:'user',content:clean})
        const r=await request<{text:string,lab?:LabSpec,strategy?:string}>('/api/mentor',{method:'POST',headers:deepSeekHeaders(),signal:controller.signal,body:JSON.stringify({provider:activeProvider(),config:activeConfig(),messages:history.slice(-16),model:remoteModel,guide:strategy})})
        patch(m=>({...m,text:r.text,lab:r.lab,strategy:r.strategy,status:'done'}))
      }else if (useApi) {
        const history = existing.messages
          .filter(m => m.role !== 'system' && m.text && m.status === 'done')
          .map(m => ({ role: m.role, content: m.text }))
        if (appendUser) history.push({ role: 'user', content: clean })
        else {
          while (history.length && history[history.length - 1].role !== 'user') history.pop()
          if (!history.length || history[history.length - 1].content !== clean) history.push({ role: 'user', content: clean })
        }
        let acc = ''
        await streamRealChat(history.slice(-12), {}, {
          onDelta: (delta) => {
            acc += delta
            patch((m) => ({ ...m, text: acc }))
          },
          onDone: () => {
            const { text: cleanText, cards } = splitAssistant(acc)
            patch((m) => ({ ...m, text: cleanText, cards: cards.length ? cards : m.cards, status: 'done' }))
          },
          onError: (message) => {
            patch((m) => ({ ...m, status: 'error', error: message, text: acc || '真实 API 暂不可用。' }))
          },
        }, controller.signal)
      } else {
        const reply = simulateReply(clean, tutorContext())
        let acc = ''
        const chars = Array.from(reply.text)
        for (let i = 0; i < chars.length; i += 3) {
          if (controller.signal.aborted) throw new DOMException('aborted', 'AbortError')
          acc += chars.slice(i, i + 3).join('')
          patch((m) => ({ ...m, text: acc }))
          await sleep(12, controller.signal)
        }
        const checked = validateEnvelope({ version: '1.0', components: reply.cards })
        const cards = checked.ok ? checked.components : reply.cards.filter((c) => validateEnvelope({ version: '1.0', components: [c] }).ok)
        patch((m) => ({ ...m, text: reply.text, cards: cards.length ? cards : undefined, status: 'done' }))
      }
    } catch (e) {
      if (controller.signal.aborted || (e as Error).name === 'AbortError') {
        patch((m) => ({ ...m, status: 'interrupted', text: m.text || '已停止生成。' }))
      } else {
        patch((m) => ({ ...m, status: 'error', error: (e as Error).message, text: m.text || '生成失败，请重试。' }))
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      streamingRef.current = false
      setStreaming(false)
    }
  }, [appendMessage, newSession, streaming, tutorContext, updateSession,guide,remoteModel])

  const stopStreaming = useCallback(() => {
    abortRef.current?.abort()
  }, [])

  const retryLast = useCallback(async () => {
    const sid = activeIdRef.current
    if (!sid) return
    const s = sessionsRef.current.find((x) => x.id === sid)
    if (!s) return
    const lastUser = [...s.messages].reverse().find((m) => m.role === 'user')
    if (!lastUser) return
    const trimmed = [...s.messages]
    while (trimmed.length && trimmed[trimmed.length - 1].role !== 'user') trimmed.pop()
    if (trimmed.length && trimmed[trimmed.length - 1].role === 'user') trimmed.pop()
    updateSession(sid, (cur) => ({ ...cur, messages: [...trimmed, lastUser] }))
    await sendMessage(lastUser.text, { appendUser: false,guide:s.messages[s.messages.length-1]?.guide })
  }, [sendMessage, updateSession])

  const gradeQuiz = useCallback(async (items: QuizItem[], submissionId?: string): Promise<Record<string, QuizResult>> => {
    const sid = activeIdRef.current
    if (!sid) throw new Error('请先新建会话')
    const results: Record<string, QuizResult> = {}
    const candidates = items.filter((it) => it.qid)
    let bound: QuizItem[] = []
    if (candidates.length) {
      // Imported/model cards carry an untrusted candidate bankId. Resolve it
      // through the public, answer-free bank representation before grading.
      const binding = await api.call('lf_quiz', {
        pack: packRef.current, ids: [...new Set(candidates.map(it => it.qid))], count: candidates.length,
      })
      const publicQuestions = Array.isArray(binding.data.questions)
        ? binding.data.questions as { id?: string; stem?: string }[] : []
      bound = candidates.filter(it => publicQuestions.some(q => q.id === it.qid && q.stem === it.stem))
    }
    const verified = new Set(bound.map(it => it.cardId))
    for (const it of items) {
      if (!verified.has(it.cardId)) results[it.cardId] = {
        status: 'invalid', score: 0,
        feedback: it.qid ? '题库绑定或题面核验未通过。请核对题目来源，本题不计分。' : '这道练习没有绑定题库，无法核验答案。本题不计分，作答仅在当前浏览器暂存。',
      }
    }
    let wrong: { qid: string; concept?: string }[] = []
    let pendingCount = 0
    if (bound.length) {
      const key = submissionId || uid('grade')
      const res = await api.submitAnswers(packRef.current, bound.map((it) => ({
        q: it.qid, given: it.given, mode: 'studio', hints: it.hints || 0,
      })), key)
      const list = Array.isArray(res.data.results) ? res.data.results as Record<string, unknown>[] : []
      if (res.data.recorded !== bound.length || list.length !== bound.length ||
          list.some((r, i) => r.q !== bound[i].qid || !['correct', 'wrong', 'pending'].includes(String(r.status)))) {
        throw new Error('未收到完整判分回执，请到学习记录核对。')
      }
      bound.forEach((it, idx) => {
        const r = list[idx] || {}
        const status = String(r.status || 'invalid') as QuizResult['status']
        if (status === 'pending') pendingCount += 1
        results[it.cardId] = {
          status: ['correct', 'wrong', 'pending'].includes(status) ? status : 'invalid',
          score: Number(r.score || 0),
          feedback: status === 'pending' ? '已持久保存，等待按逐条依据批改；本组其他成绩不受影响。' : String(r.feedback || ''),
          answer: r.answer,
          explain: typeof r.explain === 'string' ? r.explain : undefined,
          pendingPrompt: status === 'pending' ? buildGradingPrompt(packRef.current, it, activeSessionTitle()) : undefined,
          pendingId: typeof r.pending_id === 'string' ? r.pending_id : undefined,
        }
        if (status === 'wrong') wrong.push({ qid: it.qid, concept: it.concept })
      })
      const got = Number(res.data.total_score || 0)
      const max = Number(res.data.total_max || 0)
      const wrongCount = wrong.length
      let text = wrongCount ? `本组判分：${got}/${max} 分，${wrongCount} 题需要订正。` : `本组判分：${got}/${max} 分。`
      if (pendingCount) text += ` ${pendingCount} 道主观题已保存到待评队列。`
      if (wrongCount && wrong[0]) {
        const v = variantAfterWrong(wrong[0].concept || '', wrong[0].qid, tutorContext())
        text += v.cards.length ? " 换一道同知识点的变式题。" : " 暂无匹配的变式题，先回看本题的关键条件。"
        appendMessage(sid, { id: uid('msg'), role: 'assistant', text, cards: v.cards, at: nowIso(), status: 'done', mode: 'sim' })
      } else {
        appendMessage(sid, { id: uid('msg'), role: 'assistant', text: wrongCount ? text : `${text} 可以继续下一组，或让我推荐更难的变式。`, at: nowIso(), status: 'done', mode: 'sim' })
      }
      await refreshOverview()
    }
    return results
  }, [activeSession, appendMessage, refreshOverview, tutorContext])

  const dispatchAction = useCallback(async (
    action: Omit<ActionEnvelope, 'actionId' | 'sessionId' | 'at'> & { actionId?: string },
  ): Promise<ActionResult> => {
    const sid = activeIdRef.current || ''
    const actionId = action.actionId || uid('act')
    if (sid) void api.submitUiAction(sid, { type: action.type, payload: action.payload }, actionId).catch(() => undefined)
    try {
      if (action.type === 'quiz.submit') {
        const items = Array.isArray(action.payload.items) ? action.payload.items as QuizItem[] : []
        const results = await gradeQuiz(items)
        const recorded = Object.values(results).filter(r => ['correct', 'wrong'].includes(r.status)).length
        return { actionId, ok: recorded > 0 || Object.values(results).some(r => r.status === 'pending'), message: `已记录 ${recorded} 题，其余请查看题卡`, data: { results } }
      }
      if (action.type === 'chunk.rate') {
        const packId = String(action.payload.pack || packRef.current)
        const chunkId = String(action.payload.chunkId || '')
        const rating = Number(action.payload.rating || 0)
        await api.chunkGrade(packId, chunkId, rating, actionId)
        appendAssistant(`语块复习已记录（评分 ${rating}/4），FSRS 已重新排期。`)
        await refreshOverview()
        void reloadPackData()
        return { actionId, ok: true, message: '已记录复习评分' }
      }
      if (action.type === 'resource.ack') {
        const id = String(action.payload.resourceId || '')
        saveAck(id, String(action.payload.status || 'ack'))
        return { actionId, ok: true, message: '已打卡' }
      }
      if (action.type === 'observation.answer' || action.type === 'simulator.observe') {
        const text = String(action.payload.answer || action.payload.text || '')
        if (text.trim()) await sendMessage(text, { appendUser: true })
        return { actionId, ok: true, message: '已记录你的观察' }
      }
      if (action.type === 'code.run' || action.type === 'sql.run') {
        const kind = action.type === 'sql.run' ? 'sql' : 'python'
        if (kind === 'sql') return { actionId, ok: false, message: 'SQL 题请通过题卡提交，由双数据集判分。' }
        const r = await api.sandbox('python', { code: String(action.payload.code || '') })
        return { actionId, ok: true, message: r.text, data: r.data }
      }
      if (action.type === 'quiz.hint') {
        const r = await api.call('lf_hint', { q: action.payload.qid, level: Number(action.payload.level || 1) })
        return { actionId, ok: true, message: r.text, data: r.data }
      }
      if (action.type === 'quiz.dispute') {
        if (action.payload.reviewId) {
          await api.call('lf_review_update', { review_id: String(action.payload.reviewId), action: 'dispute',
            reason: String(action.payload.reason || ''), idempotency_key: actionId })
        }
        const prompt = `请对这道主观题进行二次批改，并逐条说明依据。只返回 JSON：{"grading":{"qid":"${String(action.payload.qid || '')}","score":0.0,"breakdown":[{"criterion":"...","points":"...","comment":"..."}]}}。\n题目：${String(action.payload.stem || '')}\n学生作答：${typeof action.payload.given === 'string' ? action.payload.given : JSON.stringify(action.payload.given || '')}\n学生质疑：${String(action.payload.reason || '')}`
        openImportRef.current?.(prompt, { mode: 'grading', qid: String(action.payload.qid || ''), reviewId: String(action.payload.reviewId || '') || undefined })
        return { actionId, ok: true, message: '已记录争议并生成重评提示词' }
      }
      if (action.type === 'pronunciation.selfRate') {
        saveAck(`pron:${String(action.payload.word || '')}`, String(action.payload.level || 'done'))
        return { actionId, ok: true, message: '已记录跟读自评' }
      }
      if (action.type === 'contrast.ack') {
        return { actionId, ok: true, message: '已记录已理解' }
      }
      if (action.type === 'algorithm.step') {
        return { actionId, ok: true, message: `已到第 ${Number(action.payload.index || 0) + 1} 步` }
      }
      if (action.type === 'resource.open') {
        return { actionId, ok: true, message: '已打开资源' }
      }
      if (action.type === 'plan.ack') {
        return { actionId, ok: true, message: '已标记为开始' }
      }
      if (action.type === 'diagnostics.refresh') {
        await refreshOverview()
        return { actionId, ok: true, message: '已刷新' }
      }
      return { actionId, ok: false, message: '这个动作暂未实现' }
    } catch (e) {
      const err = e as ApiError
      return { actionId, ok: false, message: err.message || '操作失败' }
    }
  }, [appendAssistant, gradeQuiz, refreshOverview, reloadPackData, sendMessage])

  const openImportRef = useRef<((prompt?: string, meta?: ImportMeta) => void) | null>(null)
  const openImport = useCallback((prompt?: string, meta?: ImportMeta) => {
    setImportSeed(prompt || '')
    setImportMeta(meta || { mode: 'any' })
    setImportOpen(true)
  }, [])
  openImportRef.current = openImport
  const closeImport = useCallback(() => setImportOpen(false), [])

  const freePrompt = useCallback((): string => {
    const s = activeSession
    const recent = (s?.messages || []).slice(-8).map((m) => ({ role: m.role, text: m.text.slice(0, 1200) }))
    const pendingCards = (s?.messages || []).flatMap((m) => m.cards || [])
      .filter((c) => c.type === 'quiz')
      .slice(-4)
      .map((c) => ({
        kind: c.props.kind,
        stem: c.props.stem,
        options: c.props.options,
        blanks: c.props.blanks,
      }))
    const context = {
      pack: packRef.current,
      pack_name: PACK_LABELS[packRef.current] || packRef.current,
      recent_messages: recent,
      pending_questions: pendingCards,
      note: '这是用户可见上下文，已去除标准答案、解析、评分细则与盲测内容。',
    }
    return [
      '你是 LearnForge 的学习教练。请根据下面的学习上下文，用中文给出针对性讲解，并生成 1–3 个声明式学习组件。',
      '只返回一个 ```json 代码块，结构必须是：',
      '{"version":"1.0","components":[{"id":"c-01","type":"quiz","props":{"kind":"single","stem":"...","options":[{"key":"A","label":"..."}]},"meta":{"source":"ai","label":"AI 动态题"}}]}',
      '允许的 type：text, callout, resourceList, dataTable, chart, functionSimulator, algorithmPlayer, schemaDiagram, sqlCompare, quiz, pronunciation, chunkReview, errorContrast, observation, diagnostics, studyPlan。',
      '禁止输出 HTML、<script>、javascript: 链接、内联事件、标准答案/解析/评分细则/盲测内容；不要输出 answer/explain/rubric 字段。',
      '若你要批改主观题，返回：{"grading":{"qid":"...","score":0.0,"breakdown":[{"criterion":"...","comment":"..."}]}}，score 为 0~1。',
      '学习上下文：',
      JSON.stringify(context, null, 2),
    ].join('\n')
  }, [activeSession])

  const cycleTheme = useCallback(() => {
    setTheme((cur) => {
      if (cur === 'system') return 'light'
      if (cur === 'light') return 'dark'
      return 'system'
    })
  }, [])

  const value: StudioContextValue = {
    sessions, activeSession, activeId, view, setView, pack,
    packName: PACK_LABELS[pack] || pack,
    switchPack, overview, refreshOverview, questions, chunks, questionsLoading,
    theme, cycleTheme, mode, setMode, remoteModel,setRemoteModel,guide,setGuide,
    streaming, sendMessage, stopStreaming, retryLast, newSession, selectSession, deleteSession,
    dispatchAction, gradeQuiz, openImport, importOpen, importSeed, importMeta, closeImport,
    appendAssistant, toast, showToast, freePrompt, reloadPackData, sseStatus,
  }

  return <StudioContext.Provider value={value}>{children}</StudioContext.Provider>
}

function activeSessionTitle(): string {
  return '当前会话'
}

export function buildGradingPrompt(pack: string, item: QuizItem, extra: string): string {
  return [
    '你是 LearnForge 的主观题阅卷老师。请只返回一个 JSON 代码块：',
    '{"grading":{"qid":"' + item.qid + '","score":0.0,"breakdown":[{"criterion":"...","comment":"..."}]}}',
    'score 是 0~1 的得分率；breakdown 必须逐条说明依据，不要只给总分。',
    '禁止输出 HTML 或任何可执行内容；不要复述盲测内容。',
    `学科：${pack}；${extra}`,
    `题目：${item.stem}`,
    `学生作答：${typeof item.given === 'string' ? item.given : JSON.stringify(item.given)}`,
  ].join('\n')
}

export function useStudio(): StudioContextValue {
  const ctx = useContext(StudioContext)
  if (!ctx) throw new Error('useStudio 必须在 StudioProvider 内使用')
  return ctx
}
