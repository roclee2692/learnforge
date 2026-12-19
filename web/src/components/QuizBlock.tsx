import { useEffect, useMemo, useRef, useState } from 'react'
import type { GenComponent } from '../protocol/types'
import { useStudio, type QuizItem, type QuizResult } from '../state/studio'
import { api, uid } from '../lib/api'
import { Icon } from './Icon'

interface Option { key: string; label: string }
interface Blank { id: string; label?: string; placeholder?: string }

function arr<T>(v: unknown): T[] { return Array.isArray(v) ? v as T[] : [] }
function str(v: unknown, fallback = ''): string { return typeof v === 'string' ? v : fallback }

function sourceBadge(card: GenComponent): { text: string; cls: string } {
  const source = card.meta?.source
  if (source === 'bank') return { text: card.meta?.label || '题库题', cls: 'badge-bank' }
  if (source === 'ai') return { text: card.meta?.label || 'AI 动态生成题', cls: 'badge-ai' }
  if (source === 'variant') return { text: card.meta?.label || '错因变式题', cls: 'badge-variant' }
  return { text: card.meta?.label || '教学演示题', cls: 'badge-curated' }
}

function blankValueToGiven(kind: string, blanks: Blank[], values: string[]): unknown {
  if (kind === 'fill') return values[0] || ''
  const isCalc = blanks.length > 0 && blanks.every((b) => b.label && !/^第\s*\d+\s*空/.test(b.label))
  if (isCalc) {
    const obj: Record<string, string> = {}
    blanks.forEach((b, i) => { obj[b.label || b.id] = values[i] || '' })
    return obj
  }
  return values
}

function pretty(v: unknown): string {
  if (typeof v === 'string') return v
  try { return JSON.stringify(v, null, 2) } catch { return String(v) }
}

function MetaRow({ card, result }: { card: GenComponent; result?: QuizResult }) {
  const badge = sourceBadge(card)
  const kind = str(card.props.kind)
  const kindLabel: Record<string, string> = {
    single: '单项选择', multi: '多项选择', judge: '判断题', fill: '单空填空', multiFill: '多空填空',
    match: '配对题', order: '排序题', short: '简答 / 论述', sql: 'SQL 查询', code: '代码沙箱', steps: '逐步推理',
  }
  return (
    <div className="quiz-meta">
      <span className={`lf-badge ${badge.cls}`}>{badge.text}</span>
      <span className="lf-badge badge-ghost">{kindLabel[kind] || '练习'}</span>
      {typeof card.props.score === 'number' && <span className="lf-muted">{card.props.score} 分</span>}
      {result?.status === 'correct' && <span className="lf-badge badge-ok">已判分 · 正确</span>}
      {result?.status === 'wrong' && <span className="lf-badge badge-bad">已判分 · 需订正</span>}
      {result?.status === 'pending' && <span className="lf-badge badge-warn">待 AI 批改</span>}
      {result?.status === 'invalid' && <span className="lf-badge badge-warn">未计分</span>}
    </div>
  )
}

export function QuizBlock({ cards, scope }: { cards: GenComponent[]; scope: string }) {
  const { activeId, gradeQuiz, dispatchAction, openImport, showToast } = useStudio()
  const slot = JSON.stringify(['lf31', activeId, scope, cards.map(c => c.id)])
  const [initial] = useState(() => {
    try { return JSON.parse(localStorage.getItem(slot) || '{}') || {} } catch { return {} }
  })
  const [answers, setAnswers] = useState<Record<string, unknown>>(initial.answers || {})
  const [results, setResults] = useState<Record<string, QuizResult>>(initial.results || {})
  const [hints, setHints] = useState<Record<string, string[]>>(initial.hints || {})
  const attempt = useRef<string>(initial.attempt || uid('grade'))
  const pendingBatch = useRef<string>(initial.pending || '')
  const busy = useRef(false)
  useEffect(() => {
    if (scope === 'preview') return
    try {
      localStorage.setItem(slot, JSON.stringify({ answers, results, hints, attempt: attempt.current, pending: pendingBatch.current }))
    } catch { setError('浏览器存储不可用，暂时无法恢复练习。') }
  }, [slot, answers, results, hints, scope])
  const [history, setHistory] = useState<Record<string, { at: string; score?: number; note: string; breakdown?: QuizResult['breakdown'] }[]>>(() => {
    try { return JSON.parse(localStorage.getItem(slot + ':history') || '{}') } catch { return {} }
  })

  const logHistory = (cardId: string, entry: { at: string; score?: number; note: string; breakdown?: QuizResult['breakdown'] }) => {
    setHistory((prev) => {
      const next = { ...prev, [cardId]: [...(prev[cardId] || []), entry].slice(-12) }
      try { localStorage.setItem(slot + ':history', JSON.stringify(next)) } catch { /* ignore */ }
      return next
    })
  }
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const groupRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onExternal = (e: Event) => {
      const d = (e as CustomEvent).detail as { cardId?: string; qid?: string; score?: number; reviewId?: string; pendingId?: string; breakdown?: QuizResult['breakdown'] }
      if (!d || !d.cardId || !d.cardId.startsWith(slot + "/")) return
      d.cardId = d.cardId.slice(slot.length + 1)
      const score = Number(d.score)
      if (!Number.isFinite(score)) return
      setResults((prev) => ({ ...prev, [d.cardId as string]: {
        status: score >= 0.999 ? 'correct' : 'wrong', score,
        feedback: '外部 AI 已按逐条依据完成批改。', breakdown: d.breakdown || [],
        reviewId: d.reviewId, pendingId: d.pendingId,
      } }))
      logHistory(d.cardId as string, { at: new Date().toISOString(), score, note: '外部 AI 批改入库', breakdown: d.breakdown || [] })
    }
    window.addEventListener('lf:external-grade', onExternal)
    return () => window.removeEventListener('lf:external-grade', onExternal)
  }, [slot])

  const setAnswer = (id: string, value: unknown) => {
    setAnswers((prev) => ({ ...prev, [id]: value }))

    setError('')
  }

  const items = useMemo<QuizItem[]>(() => cards.map((card) => {
    const p = card.props
    const kind = str(p.kind, 'short')
    const blanks = arr<Blank>(p.blanks)
    let given: unknown = answers[card.id]
    if (kind === 'multiFill' || kind === 'fill') {
      const values = Array.isArray(answers[card.id]) ? answers[card.id] as string[] : [str(answers[card.id])]
      given = blankValueToGiven(kind, blanks, values)
    }
    if (kind === 'single' || kind === 'multi' || kind === 'judge' || kind === 'sql' || kind === 'code' || kind === 'short' || kind === 'steps' || kind === 'match' || kind === 'order') {
      given = answers[card.id]
    }
    return {
      cardId: card.id,
      qid: str(p.bankId),
      kind,
      given,
      stem: str(p.stem),
      concept: str(p.concept),
    }
  }), [cards, answers])

  const answeredCount = cards.filter((c) => {
    const kind = str(c.props.kind)
    const v = answers[c.id]
    if (kind === 'multiFill' || kind === 'fill') return Array.isArray(v) && v.some((x) => String(x || '').trim()) || (typeof v === 'string' && v.trim().length > 0)
    if (kind === 'multi') return Array.isArray(v) && v.length > 0
    if (kind === 'order') return Array.isArray(v) && v.length > 0
    if (kind === 'match') return v && typeof v === 'object' && Object.keys(v).length > 0
    return typeof v === 'string' ? v.trim().length > 0 : v !== undefined && v !== null
  }).length

  const submit = async () => {
    if (busy.current || scope === 'preview' || submitting || Object.values(results).some(r => r.status !== 'invalid')) return
    setError('')
    const missing = cards.filter((c) => {
      const kind = str(c.props.kind)
      const v = answers[c.id]
      if (kind === 'multiFill' || kind === 'fill') return !(Array.isArray(v) && v.some((x) => String(x || '').trim())) && !(typeof v === 'string' && v.trim())
      if (kind === 'multi') return !Array.isArray(v) || !v.length
      if (kind === 'match') return !v || typeof v !== 'object' || !Object.keys(v).length
      if (kind === 'order') return !Array.isArray(v) || !v.length
      return typeof v === 'string' ? !v.trim() : v === undefined || v === null
    })
    if (missing.length) { setError(`还有 ${missing.length} 题没有作答；请补全后再提交。`); return }
    busy.current = true
    setSubmitting(true)
    try {
      const batch = items.map(it => ({ ...it, hints: hints[it.cardId]?.length || 0 }))
      const signature = JSON.stringify(batch)
      if (pendingBatch.current && pendingBatch.current !== signature) throw new Error('上一次提交尚未核对，请恢复原作答重试，或重置本组另开一次练习。')
      pendingBatch.current = signature
      localStorage.setItem(slot, JSON.stringify({ answers, results, hints, pending: signature, attempt: attempt.current }))
      const graded = await gradeQuiz(batch, attempt.current)
      pendingBatch.current = ''
      localStorage.setItem(slot, JSON.stringify({ answers, results: graded, hints, attempt: attempt.current }))
      setResults(graded)
      const wrong = Object.values(graded).filter((r) => r.status === 'wrong').length
      const pending = Object.values(graded).filter((r) => r.status === 'pending').length
      const recorded = Object.values(graded).filter(r => ['correct', 'wrong'].includes(r.status)).length
      showToast(`已记录 ${recorded} 题 · 需订正 ${wrong} 题 · 待批改 ${pending} 题 · 未计分 ${items.length - recorded - pending} 题`)
    } catch (e) {
      setError((e as Error).message || '判分失败，请稍后重试')
    } finally {
      busy.current = false
      setSubmitting(false)
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const group = groupRef.current
      if (!group || e.defaultPrevented || e.isComposing || group.closest('[inert]')) return
      const focused = target?.closest('.quiz-block')
      if (focused ? focused !== group : target !== document.body || group !== Array.from(document.querySelectorAll('.chat-scroll .quiz-block')).pop()) return
      const editing = !!target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault()
        void submit()
        return
      }
      if (editing || e.ctrlKey || e.metaKey || e.altKey) return
      if (!/^[1-9]$/.test(e.key)) return
      const activeCard = (document.activeElement as HTMLElement | null)?.closest('.quiz-card') as HTMLElement | null
      const card = activeCard || group.querySelector('.quiz-card') as HTMLElement | null
      if (!card) return
      const choices = Array.from(card.querySelectorAll<HTMLButtonElement>('.choice'))
      const idx = Number(e.key) - 1
      if (choices[idx]) { e.preventDefault(); choices[idx].click() }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [submit])

  const askHint = async (card: GenComponent) => {
    const qid = str(card.props.bankId)
    if (!qid) { showToast('这道演示题没有后端提示；先写下你的思路，提交后让 AI 针对卡点讲。'); return }
    const level = (hints[card.id]?.length || 0) + 1
    const r = await dispatchAction({ type: 'quiz.hint', componentId: card.id, payload: { qid, level } })
    if (r.ok) {
      setHints((prev) => ({ ...prev, [card.id]: [...(prev[card.id] || []), r.message] }))
    } else showToast(r.message)
  }

  const reset = () => {
    if (busy.current) return
    attempt.current = uid('grade')
    pendingBatch.current = ''
    setAnswers({})
    setResults({})
    setHints({})
    setError('')
  }

  return (
    <div className="quiz-block" ref={groupRef}>
      <div className="quiz-block-head">
        <div>
          <div className="lf-eyebrow">本页练习</div>
          <div className="quiz-block-title">{cards.length} 道题 · 已作答 {answeredCount}/{cards.length}</div>
        </div>
        <div className="quiz-block-actions">
          <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={reset}>重置本组</button>
          <button type="button" className="lf-btn lf-btn-primary lf-btn-sm" onClick={submit} disabled={submitting || Object.values(results).some(r => r.status !== 'invalid')}>
            {submitting ? '判分中…' : '提交本组'}
          </button>
        </div>
      </div>
      {error && <div className="lf-inline-error" role="alert">{error}</div>}
      <div className="quiz-list">
        {cards.map((card) => (
          <QuizCard key={card.id} card={card} value={answers[card.id]} onChange={(v) => setAnswer(card.id, v)}
            result={results[card.id]} hints={hints[card.id] || []} gradeHistory={history[card.id] || []} onHint={() => askHint(card)}
            onDispute={() => { logHistory(card.id, { at: new Date().toISOString(), note: '已发起质疑重评' }); void dispatchAction({ type: 'quiz.dispute', componentId: card.id, payload: { qid: str(card.props.bankId), reviewId: results[card.id]?.reviewId, reason: '我认为评分依据有遗漏，请重新逐条核对。', stem: str(card.props.stem), given: answers[card.id] } }) }}
            onRevoke={results[card.id]?.reviewId ? async () => {
              const reviewId = results[card.id]?.reviewId
              if (!reviewId) return
              try {
                await api.call('lf_review_update', { review_id: reviewId, action: 'revoke', reason: '学习者要求撤回本次评审', idempotency_key: uid('revoke') })
                setResults(prev => ({ ...prev, [card.id]: { ...prev[card.id], status: 'pending', score: 0,
                  feedback: '原评审已撤销，当前成绩为未知；请按依据重新评审。' } }))
                logHistory(card.id, { at: new Date().toISOString(), note: '原评审已撤销，回到待评' })
                showToast('评审已撤销；原始作答与历史均已保留')
              } catch (e) { setError((e as Error).message) }
            } : undefined}
            onImport={() => {
              const r = results[card.id]
              if (r?.pendingPrompt || r?.reviewId) openImport(r.pendingPrompt || '', { mode: 'grading', qid: str(card.props.bankId), cardId: slot + '/' + card.id,
                reviewId: r.reviewId, pendingId: r.pendingId })
              else showToast('还没有可导入的批改任务。')
            }} />
        ))}
      </div>
      <div className="quiz-block-foot">
        <span className="lf-muted">客观题由确定性引擎判分；主观题转入待批改，不阻塞其他题。</span>
        <button type="button" className="lf-btn lf-btn-primary" onClick={submit} disabled={submitting || Object.values(results).some(r => r.status !== 'invalid')}>{submitting ? '判分中…' : '提交本组'}</button>
      </div>
    </div>
  )
}

export function QuizCard({ card, value, onChange, result, hints, gradeHistory = [], onHint, onImport, onDispute, onRevoke }: {
  card: GenComponent
  value: unknown
  onChange: (v: unknown) => void
  result?: QuizResult
  hints: string[]
  gradeHistory?: { at: string; score?: number; note: string; breakdown?: QuizResult['breakdown'] }[]
  onHint: () => void
  onImport: () => void
  onDispute: () => void
  onRevoke?: () => void
}) {
  const p = card.props
  const kind = str(p.kind, 'short')
  const options = arr<Option>(p.options)
  const blanks = arr<Blank>(p.blanks)
  const pairs = arr<{ left: string; right: string }>(p.pairs)
  const items = arr<string>(p.items)
  const steps = arr<string>(p.steps)
  const disabled = result?.status === 'correct' || result?.status === 'wrong'
  const [matchLeft, setMatchLeft] = useState<string | null>(null)
  const [order, setOrder] = useState<string[]>(() => items)
  const [revealed, setRevealed] = useState(1)
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const baseId = `q-${card.id}`

  const blankValues = Array.isArray(value) ? value as string[] : []
  const setBlank = (i: number, v: string) => {
    const next = [...blankValues]
    next[i] = v
    onChange(next)
  }

  const multiValues = Array.isArray(value) ? value as string[] : []
  const toggleMulti = (key: string) => {
    const next = multiValues.includes(key) ? multiValues.filter((k) => k !== key) : [...multiValues, key]
    onChange(next)
  }

  const matches = value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, string> : {}

  return (
    <article className={`quiz-card ${result ? `is-${result.status}` : ''}`} aria-labelledby={`${baseId}-stem`}>
      <MetaRow card={card} result={result} />
      <div className="quiz-stem" id={`${baseId}-stem`}>{str(p.stem, '（题目内容缺失）')}</div>
      {str(p.concept) && <div className="lf-muted quiz-concept">知识点：{str(p.concept)}</div>}

      {kind === 'single' && (
        <div className="choice-list" role="radiogroup" aria-label="单项选择" onKeyDown={(e) => {
          if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return
          e.preventDefault()
          const buttons = Array.from((e.currentTarget as HTMLElement).querySelectorAll<HTMLButtonElement>('button[role="radio"]'))
          const idx = buttons.indexOf(document.activeElement as HTMLButtonElement)
          const dir = e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : -1
          buttons[(idx + dir + buttons.length) % buttons.length]?.focus()
        }}>
          {options.map((o) => (
            <button key={o.key} type="button" role="radio" aria-checked={value === o.key} disabled={disabled}
              className={`choice ${value === o.key ? 'is-selected' : ''}`} onClick={() => onChange(o.key)}>
              <span className="choice-key">{o.key}</span><span className="choice-label">{o.label}</span>
            </button>
          ))}
        </div>
      )}

      {kind === 'multi' && (
        <div className="choice-list" role="group" aria-label="多项选择">
          {options.map((o) => (
            <button key={o.key} type="button" role="checkbox" aria-checked={multiValues.includes(o.key)} disabled={disabled}
              className={`choice ${multiValues.includes(o.key) ? 'is-selected' : ''}`} onClick={() => toggleMulti(o.key)}>
              <span className="choice-key">{multiValues.includes(o.key) ? '✓' : o.key}</span><span className="choice-label">{o.label}</span>
            </button>
          ))}
        </div>
      )}

      {kind === 'judge' && (
        <div className="judge-row" role="radiogroup" aria-label="判断题">
          <button type="button" role="radio" aria-checked={value === true} disabled={disabled}
            className={`judge-btn ${value === true ? 'is-selected' : ''}`} onClick={() => onChange(true)}>
            <Icon name="check" size={18} /> 正确
          </button>
          <button type="button" role="radio" aria-checked={value === false} disabled={disabled}
            className={`judge-btn ${value === false ? 'is-selected' : ''}`} onClick={() => onChange(false)}>
            <Icon name="x" size={18} /> 错误
          </button>
        </div>
      )}

      {(kind === 'fill' || kind === 'multiFill') && (
        <div className={`fill-grid ${blanks.length > 1 ? 'is-multi' : ''}`}>
          {(blanks.length ? blanks : [{ id: 'b1' }]).map((b, i) => (
            <label key={b.id || i} className="field">
              {b.label && <span>{b.label}</span>}
              <input className="lf-input" type="text" value={blankValues[i] || ''} disabled={disabled}
                placeholder={b.placeholder || '输入答案'} aria-label={b.label || `第 ${i + 1} 空`}
                onChange={(e) => setBlank(i, e.target.value)} />
            </label>
          ))}
        </div>
      )}

      {kind === 'match' && (
        <div className="match-grid">
          <div className="match-col" aria-label="左侧概念">
            {pairs.map((pair, i) => (
              <button key={`l-${i}`} type="button" disabled={disabled}
                className={`match-item ${matchLeft === pair.left ? 'is-active' : ''} ${Object.prototype.hasOwnProperty.call(matches, pair.left) ? 'is-linked' : ''}`}
                onClick={() => setMatchLeft(pair.left)}>{pair.left}</button>
            ))}
          </div>
          <div className="match-col" aria-label="右侧匹配项">
            {pairs.map((pair, i) => (
              <button key={`r-${i}`} type="button" disabled={disabled}
                className={`match-item ${Object.values(matches).includes(pair.right) ? 'is-linked' : ''}`}
                onClick={() => { if (matchLeft) { onChange({ ...matches, [matchLeft]: pair.right }); setMatchLeft(null) } }}>{pair.right}</button>
            ))}
          </div>
          <div className="match-status">
            {Object.entries(matches).map(([l, r]) => <div key={l} className="match-pair"><b>{l}</b> → {r} <button type="button" className="link-btn" onClick={() => { const next = { ...matches }; delete next[l]; onChange(next) }}>撤销</button></div>)}
            {!Object.keys(matches).length && <span className="lf-muted">先点左侧概念，再点右侧含义完成配对。</span>}
          </div>
        </div>
      )}

      {kind === 'order' && (
        <div className="order-list" aria-label="排序题">
          {(order.length ? order : items).map((item, i, list) => (
            <div key={`${item}-${i}`} className={`order-item ${dragIndex === i ? 'is-dragging' : ''}`} draggable={!disabled}
              tabIndex={0} role="listitem" aria-label={`第 ${i + 1} 项 ${item}`}
              onKeyDown={(e) => {
                if (disabled || !['ArrowUp', 'ArrowDown', ' '].includes(e.key)) return
                e.preventDefault()
                const next = [...list]
                if (e.key === 'ArrowUp' && i > 0) { [next[i - 1], next[i]] = [next[i], next[i - 1]]; setOrder(next); onChange(next) }
                if (e.key === 'ArrowDown' && i < list.length - 1) { [next[i], next[i + 1]] = [next[i + 1], next[i]]; setOrder(next); onChange(next) }
                if (e.key === ' ') { const el = e.currentTarget; el.classList.toggle('is-picked'); }
              }}
              onDragStart={() => setDragIndex(i)}
              onDragOver={(e) => e.preventDefault()}
              onDrop={() => {
                if (dragIndex === null || dragIndex === i) return
                const next = [...list]
                const [moved] = next.splice(dragIndex, 1)
                next.splice(i, 0, moved)
                setOrder(next); onChange(next); setDragIndex(null)
              }}>
              <span className="order-index">{i + 1}</span>
              <span className="order-text">{item}</span>
              <span className="order-actions">
                <button type="button" className="icon-btn" aria-label="上移" disabled={disabled || i === 0} onClick={() => {
                  const next = [...list]; [next[i - 1], next[i]] = [next[i], next[i - 1]]; setOrder(next); onChange(next)
                }}>↑</button>
                <button type="button" className="icon-btn" aria-label="下移" disabled={disabled || i === list.length - 1} onClick={() => {
                  const next = [...list]; [next[i], next[i + 1]] = [next[i + 1], next[i]]; setOrder(next); onChange(next)
                }}>↓</button>
              </span>
            </div>
          ))}
        </div>
      )}

      {kind === 'short' && (
        <label className="field">
          <textarea className="lf-textarea" value={typeof value === 'string' ? value : ''} disabled={disabled}
            placeholder="先写结论，再写依据；不需要填写分数。" onChange={(e) => onChange(e.target.value)} rows={5} />
          <span className="lf-muted">{(typeof value === 'string' ? value.length : 0)} 字 · 提交后进入待 AI 批改，不阻塞客观题</span>
        </label>
      )}

      {kind === 'sql' && (
        <div className="editor-wrap">
          {str(p.schema) && <pre className="editor-schema" aria-label="数据库模式">{str(p.schema)}</pre>}
          <div className="editor-toolbar">
            {['SELECT', 'FROM', 'WHERE', 'JOIN', 'GROUP BY', 'HAVING', 'ORDER BY'].map((token) => (
              <button key={token} type="button" className="hint-chip" onClick={() => onChange(`${typeof value === 'string' ? value : ''}${typeof value === 'string' && value ? ' ' : ''}${token} `)}>{token}</button>
            ))}
          </div>
          <textarea className="lf-textarea code" spellCheck={false} value={typeof value === 'string' ? value : str(p.starter)} disabled={disabled}
            aria-label="SQL 查询编辑器" onChange={(e) => onChange(e.target.value)} rows={7} />
          <div className="editor-foot"><span className="lf-muted">提交后在教材数据与边界数据两套数据集上判分；不要写 DROP/UPDATE。</span></div>
        </div>
      )}

      {kind === 'code' && (
        <div className="editor-wrap">
          <div className="editor-toolbar">
            <span className="lf-badge badge-ghost">{str(p.language) === 'shell' ? 'Shell 沙箱' : 'Python 沙箱'}</span>
            <button type="button" className="hint-chip" onClick={() => onChange(`${typeof value === 'string' ? value : ''}${typeof value === 'string' && value ? '\n' : ''}print("hello")`)}>插入 print</button>
            <button type="button" className="hint-chip" onClick={() => onChange('')}>清空</button>
          </div>
          <textarea className="lf-textarea code" spellCheck={false} value={typeof value === 'string' ? value : str(p.starter)} disabled={disabled}
            aria-label="代码编辑器" onChange={(e) => onChange(e.target.value)} rows={8} />
          <div className="editor-foot"><span className="lf-muted">沙箱会限制 CPU、内存与输出；被拦截时会说明原因，不会执行危险操作。</span></div>
        </div>
      )}

      {kind === 'steps' && (
        <div className="steps-wrap">
          <div className="steps-progress">第 {Math.min(revealed, Math.max(1, steps.length))} / {Math.max(1, steps.length)} 步</div>
          {(steps.length ? steps : ['先说结论', '再写依据']).slice(0, revealed).map((step, i) => (
            <label key={i} className="field step-field">
              <span><b>{i + 1}.</b> {step}</span>
              <textarea className="lf-textarea" rows={2} disabled={disabled} value={(() => {
                const v = value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, string> : {}
                return v[String(i)] || ''
              })()} onChange={(e) => {
                const v = value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, string> : {}
                onChange({ ...v, [String(i)]: e.target.value })
              }} />
            </label>
          ))}
          {revealed < Math.max(1, steps.length) && (
            <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setRevealed((r) => Math.min(steps.length, r + 1))}>展开下一步</button>
          )}
        </div>
      )}

      {result && (result.status === 'correct' || result.status === 'wrong' || result.status === 'invalid') && (
        <div className={`quiz-feedback ${result.status}`} role="status">
          <div className="quiz-feedback-head">
            <Icon name={result.status === 'correct' ? 'check' : 'x'} size={16} />
            <b>{result.status === 'correct' ? '正确' : result.status === 'wrong' ? '需要订正' : '未计分'}</b>
            {typeof result.score === 'number' && result.status === 'wrong' && <span>得分 {Math.round(result.score * 100)}%</span>}
          </div>
          {result.feedback && <div>{result.feedback}</div>}
          {result.answer !== undefined && result.answer !== null && (
            <div className="quiz-answer"><span className="lf-muted">参考答案：</span><code>{pretty(result.answer)}</code></div>
          )}
          {result.explain && <div className="quiz-explain">{result.explain}</div>}
          {Array.isArray(result.breakdown) && result.breakdown.length > 0 && (
            <ul className="quiz-breakdown">{result.breakdown.map((b, i) => <li key={i}><b>{b.criterion || `依据 ${i + 1}`}</b>{b.comment || b.points || ''}</li>)}</ul>
          )}
          {(gradeHistory.length > 0) && (
            <details className="grade-history"><summary>批改 / 质疑时间线（{gradeHistory.length}）</summary>
              <ol>{gradeHistory.map((h, i) => <li key={i}><time>{new Date(h.at).toLocaleString('zh-CN')}</time><span>{h.note}{typeof h.score === 'number' ? ` · ${Math.round(h.score * 100)}%` : ''}</span></li>)}</ol>
            </details>
          )}
          {onRevoke && <button type="button" className="link-btn" onClick={onRevoke}>撤销这次评审</button>}
        </div>
      )}

      {result?.status === 'pending' && (
        <div className="quiz-pending" role="status">
          <div><b>待 AI 批改</b>：{result.feedback}</div>
          <div className="row-gap">
            <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => { void navigator.clipboard?.writeText(result.pendingPrompt || ''); }}>复制批改提示词</button>
            <button type="button" className="lf-btn lf-btn-soft lf-btn-sm" onClick={onImport}>粘贴导入批改结果</button>
            <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={onDispute}>质疑重评</button>
          </div>
        </div>
      )}

      <div className="quiz-tools">
        {typeof p.hintCount === 'number' && p.hintCount > 0 && (
          <button type="button" className="link-btn" onClick={onHint} disabled={disabled}>要一级提示（{hints.length}/{p.hintCount}）</button>
        )}
        {hints.map((h, i) => <div key={i} className="quiz-hint">提示 {i + 1}：{h}</div>)}
      </div>
    </article>
  )
}
