import React, { useMemo, useRef, useState } from 'react'
import type { GenComponent, ResourceItem } from '../protocol/types'
import { Markdown } from '../lib/Markdown'
import { Icon } from './Icon'
import { DeclarativeChart } from './Charts'
import { FunctionSimulator, AlgorithmPlayer, SchemaDiagram } from './Simulators'
import { DiagnosticsCard } from './DiagnosticsCard'
import { QuizBlock } from './QuizBlock'
import { useStudio } from '../state/studio'
import { loadAcks, saveAck } from '../lib/storage'
import { MEDIA_LABEL, VERIFICATION_LABEL } from '../data/resources'

function str(v: unknown, fallback = ''): string { return typeof v === 'string' ? v : fallback }
function arr<T>(v: unknown): T[] { return Array.isArray(v) ? v as T[] : [] }
function obj(v: unknown): Record<string, unknown> { return v && typeof v === 'object' && !Array.isArray(v) ? v as Record<string, unknown> : {} }

function Cell({ value, type }: { value: unknown; type?: string }) {
  if (value === null || value === undefined || value === '') return <span className="lf-muted">—</span>
  if (typeof value === 'object') return <code className="cell-code">{JSON.stringify(value)}</code>
  if (type === 'code') return <code className="cell-code">{String(value)}</code>
  return <>{String(value)}</>
}

export function ResourceCard({ item }: { item: ResourceItem }) {
  const { showToast } = useStudio()
  const [ack, setAck] = useState(() => !!loadAcks()[item.id])
  const href = typeof item.url === 'string' && (item.url.startsWith('https://') || item.url.startsWith('/')) ? item.url : '#'
  const ver = VERIFICATION_LABEL[item.verification] || '无法充分验证'
  const verClass = item.verification === 'verified_original' ? 'badge-ok' : item.verification === 'summary_only' ? 'badge-warn' : 'badge-bad'
  return (
    <article className="resource-card">
      <div className="resource-head">
        <span className={`lf-badge ${verClass}`}>{ver}</span>
        {item.mediaType && <span className="lf-badge badge-ghost">{MEDIA_LABEL[item.mediaType]}</span>}
        <span className="lf-badge badge-ghost">{item.level}</span>
      </div>
      <h4 className="resource-title"><a href={href} target="_blank" rel="noopener noreferrer">{item.title}<Icon name="external" size={13} /></a></h4>
      <div className="resource-provider">{item.provider}</div>
      <p className="resource-reason">{item.reason}</p>
      {Array.isArray(item.segments) && item.segments.length > 0 && (
        <div className="resource-segments">
          {item.segments.map((s, i) => <span key={i} className="resource-seg"><b>{s.label}</b><span>{s.at}</span></span>)}
        </div>
      )}
      {item.note && <div className="resource-note">{item.note}</div>}
      <div className="resource-foot">
        <span className="lf-muted">{item.popularityNote || '播放量/热度不代表学习适配度。'}</span>
        <button type="button" className="link-btn" onClick={() => { saveAck(item.id, 'done'); setAck(true); showToast('已记录资源打卡') }}>{ack ? '✓ 已打卡' : '标记已学习'}</button>
      </div>
    </article>
  )
}

function ResourceList({ props }: { props: Record<string, unknown> }) {
  const items = arr<ResourceItem>(props.items)
  return (
    <div className="resource-block">
      {str(props.title) && <h4 className="block-title">{str(props.title)}</h4>}
      <div className="resource-grid">{items.map((item) => <ResourceCard key={item.id} item={item} />)}</div>
      <div className="resource-disclaimer">核查状态说明：<b>已核查原件</b> = 已对照官方页面/原文；<b>仅据简介</b> = 只核对了课程说明；<b>无法充分验证</b> = 不足以判断，谨慎使用。</div>
    </div>
  )
}

function DataTable({ props }: { props: Record<string, unknown> }) {
  const columns = arr<{ key: string; label: string; type?: string }>(props.columns)
  const rows = arr<Record<string, unknown>>(props.rows)
  const [sortKey, setSortKey] = useState('')
  const [dir, setDir] = useState<1 | -1>(1)
  const [filter, setFilter] = useState('')
  const [selected, setSelected] = useState<number | null>(typeof props.highlightRow === 'number' ? props.highlightRow : null)
  const view = useMemo(() => {
    let list = rows.map((r, i) => ({ r, i }))
    if (filter.trim()) {
      const needle = filter.trim().toLowerCase()
      list = list.filter(({ r }) => columns.some((c) => String(r[c.key] ?? '').toLowerCase().includes(needle)))
    }
    if (sortKey) {
      list = [...list].sort((a, b) => {
        const av = a.r[sortKey]
        const bv = b.r[sortKey]
        if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir
        return String(av ?? '').localeCompare(String(bv ?? ''), 'zh-CN') * dir
      })
    }
    return list
  }, [rows, columns, filter, sortKey, dir])
  return (
    <div className="table-block">
      {str(props.caption) && <div className="block-title">{str(props.caption)}</div>}
      {!!props.filterable && <div className="table-tools"><input className="lf-input lf-input-sm" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="筛选行（关键词）" aria-label="筛选表格行" /><span className="lf-muted">{view.length}/{rows.length} 行</span></div>}
      <div className="table-scroll">
        <table className="lf-table">
          <thead><tr>{columns.map((c) => (
            <th key={c.key} aria-sort={sortKey === c.key ? (dir === 1 ? 'ascending' : 'descending') : 'none'}>
              {props.sortable ? <button type="button" className="th-sort" onClick={() => { if (sortKey === c.key) setDir((d) => d === 1 ? -1 : 1); else { setSortKey(c.key); setDir(1) } }}>{String(c.label ?? '')}{sortKey === c.key ? (dir === 1 ? ' ↑' : ' ↓') : ''}</button> : String(c.label ?? '')}
            </th>
          ))}</tr></thead>
          <tbody>{view.map(({ r, i }) => (
            <tr key={i} className={selected === i ? 'is-selected' : ''} onClick={() => setSelected(i)} tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter') setSelected(i) }}>
              {columns.map((c) => <td key={c.key}><Cell value={r[c.key]} type={c.type} /></td>)}
            </tr>
          ))}</tbody>
        </table>
      </div>
      {selected !== null && rows[selected] && <div className="table-detail">已选第 {selected + 1} 行：<code>{JSON.stringify(rows[selected])}</code></div>}
      <div className="lf-muted table-hint">点击表头排序；点击行查看原始值。高亮行是题目指定的观察对象。</div>
    </div>
  )
}

function Callout({ props }: { props: Record<string, unknown> }) {
  const tone = ['info', 'success', 'warn', 'danger'].includes(str(props.tone)) ? str(props.tone) : 'info'
  return (
    <div className={`callout callout-${tone}`} role="note">
      {str(props.title) && <div className="callout-title">{str(props.title)}</div>}
      <Markdown text={str(props.text)} />
    </div>
  )
}

function Pronunciation({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction } = useStudio()
  const [msg, setMsg] = useState('')
  const [rated, setRated] = useState('')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const source = str(props.source)
  const sourceLabel = source === 'dictionary' ? '词典录音' : source === 'tts' ? '浏览器合成语音' : '无可用发音源'
  const sourceClass = source === 'dictionary' ? 'badge-ok' : source === 'tts' ? 'badge-warn' : 'badge-bad'
  const play = () => {
    setMsg('')
    if (props.audioUrl && audioRef.current) {
      audioRef.current.play().catch(() => setMsg('音频播放失败：请检查本地音频文件是否可用。'))
      return
    }
    if (source === 'tts' && 'speechSynthesis' in window) {
      try {
        const u = new SpeechSynthesisUtterance(str(props.speechText, str(props.word)))
        u.lang = str(props.lang, 'de-DE')
        u.rate = 0.9
        u.onerror = () => setMsg('浏览器语音引擎不可用或已被禁用；这不影响继续学习。')
        window.speechSynthesis.cancel()
        window.speechSynthesis.speak(u)
      } catch {
        setMsg('浏览器语音引擎不可用；这不影响继续学习。')
      }
      return
    }
    setMsg('当前环境没有可用的词典录音或浏览器语音引擎。可以继续看音标与例句，或换一个支持语音的浏览器。')
  }
  const rate = async (level: string) => {
    setRated(level)
    await dispatchAction({ type: 'pronunciation.selfRate', componentId: 'pron', payload: { word: str(props.word), level } })
  }
  return (
    <div className="pron-card">
      <div className="pron-head">
        <div>
          <div className="pron-word">{str(props.word)}</div>
          {str(props.ipa) && <div className="pron-ipa">{str(props.ipa)}</div>}
        </div>
        <span className={`lf-badge ${sourceClass}`}>{sourceLabel}</span>
      </div>
      <div className="pron-meaning">{str(props.meaning)}</div>
      {str(props.example) && <div className="pron-example">“{str(props.example)}”</div>}
      {props.audioUrl ? <audio ref={audioRef} src={str(props.audioUrl)} preload="none" controls className="pron-audio" /> : null}
      <div className="pron-actions">
        <button type="button" className="lf-btn lf-btn-primary lf-btn-sm" onClick={play}><Icon name="audio" size={16} /> 播放发音</button>
        <span className="lf-muted">{sourceLabel}</span>
      </div>
      {msg && <div className="lf-inline-note">{msg}</div>}
      {str(props.note) && <div className="lf-muted pron-note">{str(props.note)}</div>}
      <div className="pron-self">
        <span>跟读自评：</span>
        {['还不稳', '基本准确', '熟练'].map((label) => <button key={label} type="button" className={`lf-btn lf-btn-ghost lf-btn-sm ${rated === label ? 'is-active' : ''}`} onClick={() => rate(label)}>{label}</button>)}
        {rated && <span className="lf-badge badge-ok">已记录：{rated}</span>}
      </div>
    </div>
  )
}

function ChunkReview({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction, showToast } = useStudio()
  const chunk = obj(props.chunk)
  const pack = str(props.pack, str(chunk.pack))
  const [revealed, setRevealed] = useState(false)
  const [rated, setRated] = useState<number | null>(null)
  const word = str(chunk.chunk, '（语块内容缺失）')
  const sentence = str(chunk.sentence)
  const meaning = str(chunk.meaning) || [str(chunk.article), str(chunk.plural) ? `复数 ${str(chunk.plural)}` : '', str(chunk.case_hint)].filter(Boolean).join(' · ')
  const rate = async (r: number) => {
    setRated(r)
    const res = await dispatchAction({ type: 'chunk.rate', componentId: str(chunk.id, 'chunk'), payload: { pack, chunkId: str(chunk.id), rating: r } })
    if (!res.ok) { setRated(null); showToast(res.message) }
  }
  return (
    <div className="chunk-card">
      <div className="chunk-head"><span className="lf-badge badge-ghost">FSRS 语块</span><span className="lf-muted">{str(chunk.due) ? `到期 ${str(chunk.due)}` : '主动回忆'}</span></div>
      <div className="chunk-word">{word}</div>
      {sentence && <div className="chunk-sentence">{sentence.replace(word, '______')}</div>}
      {!revealed ? (
        <button type="button" className="lf-btn lf-btn-soft lf-btn-sm" onClick={() => setRevealed(true)}>先回忆，再展开释义</button>
      ) : (
        <div className="chunk-answer">
          {meaning && <div><b>释义：</b>{meaning}</div>}
          {Array.isArray(chunk.paraphrases) && chunk.paraphrases.length > 0 && <div><b>同义替换：</b>{chunk.paraphrases.join('、')}</div>}
          {Array.isArray(chunk.collocations) && chunk.collocations.length > 0 && <div><b>搭配：</b>{chunk.collocations.join('、')}</div>}
          {sentence && <div><b>例句：</b>{sentence}</div>}
        </div>
      )}
      <div className="chunk-rate">
        <span>回忆质量：</span>
        {[['1', '忘了'], ['2', '困难'], ['3', '记得'], ['4', '轻松']].map(([v, label]) => (
          <button key={v} type="button" className={`lf-btn lf-btn-ghost lf-btn-sm ${rated === Number(v) ? 'is-active' : ''}`} onClick={() => rate(Number(v))} disabled={rated !== null}>{label} {v}</button>
        ))}
      </div>
      {rated !== null && <div className="lf-inline-note">已写入复习排期：评分 {rated}/4。</div>}
      <div className="lf-muted">评分会直接更新 FSRS 稳定度与下次到期日，不是模拟数据。</div>
    </div>
  )
}

function DiffLine({ text, compare, tone }: { text: string; compare: string; tone: 'bad' | 'good' }) {
  const a = text.split(/(\s+)/)
  const b = compare.split(/(\s+)/)
  return <div className="diff-line">{a.map((tok, i) => {
    if (!tok.trim()) return <span key={i}>{tok}</span>
    const changed = a.length !== b.length || tok !== b[i]
    return changed ? <mark key={i} className={`diff-${tone}`}>{tok}</mark> : <span key={i}>{tok}</span>
  })}</div>
}

function ErrorContrast({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction } = useStudio()
  const [acked, setAcked] = useState(false)
  const notes = arr<string>(props.notes)
  return (
    <div className="contrast-card">
      {str(props.title) && <div className="block-title">{str(props.title)}</div>}
      <div className="contrast-grid">
        <div className="contrast-wrong"><span className="lf-badge badge-bad">错误表达</span><DiffLine text={str(props.wrong)} compare={str(props.right)} tone="bad" /></div>
        <div className="contrast-right"><span className="lf-badge badge-ok">正确表达</span><DiffLine text={str(props.right)} compare={str(props.wrong)} tone="good" /></div>
      </div>
      {notes.length > 0 && <ul className="contrast-notes">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul>}
      <button type="button" className="link-btn" onClick={async () => { setAcked(true); await dispatchAction({ type: 'contrast.ack', componentId: 'contrast', payload: {} }) }}>{acked ? '✓ 已理解这个差异' : '我理解了这个差异'}</button>
    </div>
  )
}

function Observation({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction } = useStudio()
  const [text, setText] = useState('')
  const [saved, setSaved] = useState(false)
  const min = typeof props.minChars === 'number' ? props.minChars : 0
  const submit = async () => {
    if (text.trim().length < min) return
    const r = await dispatchAction({ type: 'observation.answer', componentId: 'obs', payload: { answer: text } })
    if (r.ok) setSaved(true)
  }
  return (
    <div className="obs-card">
      {str(props.title) && <div className="block-title">{str(props.title)}</div>}
      <div className="obs-prompt">{str(props.prompt)}</div>
      <textarea className="lf-textarea" rows={3} value={text} onChange={(e) => { setText(e.target.value); setSaved(false) }} placeholder={str(props.placeholder, '写下你的观察与理由……')} />
      <div className="obs-foot"><span className="lf-muted">{text.length} 字{min ? `（至少 ${min} 字）` : ''}</span><button type="button" className="lf-btn lf-btn-soft lf-btn-sm" disabled={text.trim().length < min} onClick={submit}>{saved ? '已记录，等待下一轮' : '提交观察'}</button></div>
    </div>
  )
}

function SqlCompare({ props }: { props: Record<string, unknown> }) {
  const columns = arr<{ key: string; label: string }>(props.columns)
  const before = arr<Record<string, unknown>>(props.before)
  const after = arr<Record<string, unknown>>(props.after)
  return (
    <div className="sqlcmp-card">
      {str(props.title) && <div className="block-title">{str(props.title)}</div>}
      {str(props.schema) && <pre className="editor-schema">{str(props.schema)}</pre>}
      <pre className="sqlcmp-query"><code>{str(props.query)}</code></pre>
      <div className="sqlcmp-grid">
        <div><div className="sqlcmp-label">查询前（全表）</div><div className="table-scroll"><table className="lf-table lf-table-sm"><thead><tr>{columns.map((c) => <th key={c.key}>{c.label}</th>)}</tr></thead><tbody>{before.map((r, i) => <tr key={i}>{columns.map((c) => <td key={c.key}><Cell value={r[c.key]} /></td>)}</tr>)}</tbody></table></div></div>
        <div><div className="sqlcmp-label">查询后（结果）</div><div className="table-scroll"><table className="lf-table lf-table-sm"><thead><tr>{columns.map((c) => <th key={c.key}>{c.label}</th>)}</tr></thead><tbody>{after.map((r, i) => <tr key={i}>{columns.map((c) => <td key={c.key}><Cell value={r[c.key]} /></td>)}</tr>)}</tbody></table></div></div>
      </div>
      {str(props.note) && <div className="lf-muted sqlcmp-note">{str(props.note)}</div>}
    </div>
  )
}

function Flowchart({ props }: { props: Record<string, unknown> }) {
  const nodes = arr<{ id: string; label: string; x?: number; y?: number; kind?: string }>(props.nodes)
  const edges = arr<{ from: string; to: string; label?: string }>(props.edges)
  const [focus, setFocus] = useState(str(props.focus, nodes[0]?.id || ''))
  const linked = new Set<string>()
  edges.forEach((e) => { if (e.from === focus) linked.add(e.to); if (e.to === focus) linked.add(e.from) })
  const pos = new Map(nodes.map((n, i) => [n.id, { x: typeof n.x === 'number' ? n.x : 30 + (i % 4) * 160, y: typeof n.y === 'number' ? n.y : 30 + Math.floor(i / 4) * 110 }]))
  const height = Math.max(220, ...nodes.map((n, i) => (typeof n.y === 'number' ? n.y : 30 + Math.floor(i / 4) * 110) + 70))
  return <div className="flow-wrap">{str(props.title) && <div className="block-title">{str(props.title)}</div>}<svg viewBox={`0 0 680 ${height}`} role="img" aria-label="流程图与知识结构图" preserveAspectRatio="xMidYMid meet">
    <defs><marker id="flow-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="var(--lf-line-strong)" /></marker></defs>
    {edges.map((e, i) => { const a = pos.get(e.from); const b = pos.get(e.to); if (!a || !b) return null; const active = e.from === focus || e.to === focus; return <g key={i}><line x1={a.x + 70} y1={a.y + 24} x2={b.x + 70} y2={b.y + 24} stroke={active ? 'var(--lf-accent)' : 'var(--lf-line-strong)'} strokeWidth={active ? 2 : 1.2} markerEnd="url(#flow-arrow)" />{e.label && <text x={(a.x + b.x) / 2 + 70} y={(a.y + b.y) / 2 + 16} textAnchor="middle" fontSize="9" fill="var(--lf-ink-3)">{e.label}</text>}</g> })}
    {nodes.map((n) => { const p = pos.get(n.id)!; const active = n.id === focus; const dim = focus && !active && !linked.has(n.id); return <g key={n.id} tabIndex={0} role="button" aria-label={`节点 ${n.label}`} onClick={() => setFocus(n.id)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setFocus(n.id) } }} opacity={dim ? 0.5 : 1}><rect x={p.x} y={p.y} width="140" height="48" rx="10" fill={active ? 'var(--lf-accent-soft)' : 'var(--lf-surface-2)'} stroke={active ? 'var(--lf-accent)' : 'var(--lf-line-strong)'} strokeWidth={active ? 2 : 1} /><text x={p.x + 70} y={p.y + 20} textAnchor="middle" fontSize="11" fontWeight="650" fill="var(--lf-ink)">{n.label}</text><text x={p.x + 70} y={p.y + 36} textAnchor="middle" fontSize="9" fill="var(--lf-ink-3)">{n.kind === 'decision' ? '判断' : n.kind === 'start' ? '起点' : n.kind === 'end' ? '终点' : '步骤'}</text></g> })}
  </svg><div className="schema-hint">点击节点查看直接前置/后续依赖；只高亮关系，不包含答案。</div></div>
}

function StudyPlan({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction } = useStudio()
  const items = arr<{ id: string; title: string; why: string; minutes?: number; action?: string }>(props.items)
  const [acked, setAcked] = useState<Record<string, boolean>>({})
  return (
    <div className="plan-card">
      {str(props.title) && <div className="block-title">{str(props.title)}</div>}
      <div className="plan-list">
        {items.map((item) => (
          <div key={item.id} className={`plan-row ${acked[item.id] ? 'is-done' : ''}`}>
            <div className="plan-main"><b>{item.title}</b><span>{item.why}</span></div>
            <div className="plan-side">{typeof item.minutes === 'number' && <span className="lf-muted">{item.minutes} 分钟</span>}
              <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={async () => { setAcked((a) => ({ ...a, [item.id]: true })); await dispatchAction({ type: 'plan.ack', componentId: item.id, payload: { itemId: item.id } }) }}>{acked[item.id] ? '✓ 已开始' : '开始'}</button>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export function ComponentRenderer({ component }: { component: GenComponent }) {
  switch (component.type) {
    case 'text': return <div className="gen-text"><Markdown text={str(component.props.text)} /></div>
    case 'callout': return <Callout props={component.props} />
    case 'resourceList': return <ResourceList props={component.props} />
    case 'dataTable': return <DataTable props={component.props} />
    case 'chart': return <div className="chart-card"><DeclarativeChart kind={str(component.props.kind, 'line')} series={arr(component.props.series)} xLabels={arr<string>(component.props.xLabels)} title={str(component.props.title)} /></div>
    case 'functionSimulator': return <FunctionSimulator props={component.props} />
    case 'algorithmPlayer': return <AlgorithmPlayer props={component.props} />
    case 'schemaDiagram': return <SchemaDiagram props={component.props} />
    case 'sqlCompare': return <SqlCompare props={component.props} />
    case 'quiz': return null
    case 'pronunciation': return <Pronunciation props={component.props} />
    case 'chunkReview': return <ChunkReview props={component.props} />
    case 'errorContrast': return <ErrorContrast props={component.props} />
    case 'observation': return <Observation props={component.props} />
    case 'diagnostics': return <DiagnosticsCard pack={str(component.props.pack, 'os')} window={typeof component.props.window === 'number' ? component.props.window : 5} />
    case 'studyPlan': return <StudyPlan props={component.props} />
    case 'flowchart': return <Flowchart props={component.props} />
    default: return <div className="lf-fallback-card">这个组件未通过安全校验或暂不支持，已安全降级，不会执行任何脚本。</div>
  }
}

export function GenUIList({ components, scope = 'preview' }: { components: GenComponent[]; scope?: string }) {
  const blocks: React.ReactNode[] = []
  let quizzes: GenComponent[] = []
  const flush = () => {
    if (quizzes.length) {
      blocks.push(<QuizBlock scope={scope} key={`quiz-${quizzes[0].id}`} cards={quizzes} />)
      quizzes = []
    }
  }
  components.forEach((c) => {
    if (c.type === 'quiz') { quizzes.push(c); return }
    flush()
    blocks.push(<div key={c.id} className={`gen-block gen-${c.type}`}><ComponentRenderer component={c} /></div>)
  })
  flush()
  return <div className="genui-list">{blocks}</div>
}
