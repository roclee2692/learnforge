import { useEffect, useMemo, useId, useState } from 'react'
import { Icon } from './Icon'
import { useStudio } from '../state/studio'
import { ExportButtons } from './Charts'

function num(v: unknown, fallback = 0): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback
}

function str(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : fallback
}

function arr<T>(v: unknown): T[] {
  return Array.isArray(v) ? v as T[] : []
}

function binomPMF(k: number, n: number, p: number): number {
  let c = 1;
  for (let i = 0; i < k; i++) c = (c * (n - i)) / (i + 1);
  return c * Math.pow(p, k) * Math.pow(1 - p, n - k);
}

const W = 640
const H = 280
const PAD = 42

function sx(x: number, x0: number, x1: number): number {
  return PAD + ((x - x0) / (x1 - x0 || 1)) * (W - PAD * 2)
}

function sy(y: number, y0: number, y1: number): number {
  return H - PAD - ((y - y0) / (y1 - y0 || 1)) * (H - PAD * 2)
}

function pathFrom(points: { x: number; y: number }[], x0: number, x1: number, y0: number, y1: number): string {
  return points.map((p, i) => `${i ? 'L' : 'M'}${sx(p.x, x0, x1).toFixed(2)},${sy(p.y, y0, y1).toFixed(2)}`).join(' ')
}

function PlotAxes({ x0, x1, y0, y1, xLabel, yLabel }: { x0: number; x1: number; y0: number; y1: number; xLabel?: string; yLabel?: string }) {
  const xticks = 6
  const yticks = 4
  const xs = Array.from({ length: xticks + 1 }, (_, i) => x0 + (x1 - x0) * i / xticks)
  const ys = Array.from({ length: yticks + 1 }, (_, i) => y0 + (y1 - y0) * i / yticks)
  return (
    <g aria-hidden="true">
      {ys.map((v, i) => <line key={`y${i}`} x1={PAD} x2={W - PAD} y1={sy(v, y0, y1)} y2={sy(v, y0, y1)} stroke="var(--lf-line)" strokeDasharray={i ? '3 5' : ''} />)}
      {xs.map((v, i) => <line key={`x${i}`} x1={sx(v, x0, x1)} x2={sx(v, x0, x1)} y1={PAD} y2={H - PAD} stroke="var(--lf-line)" strokeDasharray="3 5" opacity="0.55" />)}
      <line x1={PAD} x2={W - PAD} y1={sy(0, y0, y1)} y2={sy(0, y0, y1)} stroke="var(--lf-line-strong)" />
      <line x1={sx(0, x0, x1)} x2={sx(0, x0, x1)} y1={PAD} y2={H - PAD} stroke="var(--lf-line-strong)" />
      {xs.map((v, i) => <text key={`xt${i}`} x={sx(v, x0, x1)} y={H - PAD + 16} textAnchor="middle" fontSize="10" fill="var(--lf-ink-3)">{v.toFixed(Math.abs(v) < 10 ? 1 : 0)}</text>)}
      {ys.map((v, i) => <text key={`yt${i}`} x={PAD - 8} y={sy(v, y0, y1) + 3} textAnchor="end" fontSize="10" fill="var(--lf-ink-3)">{v.toFixed(Math.abs(v) < 10 ? 1 : 0)}</text>)}
      {xLabel && <text x={W / 2} y={H - 4} textAnchor="middle" fontSize="10" fill="var(--lf-ink-3)">{xLabel}</text>}
      {yLabel && <text x={12} y={H / 2} textAnchor="middle" fontSize="10" fill="var(--lf-ink-3)" transform={`rotate(-90 12 ${H / 2})`}>{yLabel}</text>}
    </g>
  )
}

export function FunctionSimulator({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction } = useStudio()
  const fillId = useId()
  const mode = str(props.mode, 'function')
  const expression = str(props.expression, 'quadratic')
  const paramDefs = arr<{ key: string; label: string; min: number; max: number; step: number; value: number }>(props.params)
  const [values, setValues] = useState<Record<string, number>>(() => Object.fromEntries(paramDefs.map((p) => [p.key, num(p.value)])))
  const [answer, setAnswer] = useState('')
  const [saved, setSaved] = useState(false)
  const [snapA, setSnapA] = useState<Record<string, number> | null>(null)
  const [snapB, setSnapB] = useState<Record<string, number> | null>(null)
  const params = useMemo(() => paramDefs.map((p) => ({ ...p, value: values[p.key] ?? p.value })), [paramDefs, values])
  const get = (key: string, fallback: number) => values[key] ?? fallback

  const plot = useMemo(() => {
    if (mode === 'normal') {
      const mu = get('mu', 0)
      const sigma = Math.max(0.1, get('sigma', 1))
      const x0 = -Math.max(6, Math.abs(mu) + 4.2 * sigma)
      const x1 = -x0
      const points: { x: number; y: number }[] = []
      for (let i = 0; i <= 160; i += 1) {
        const x = x0 + (x1 - x0) * i / 160
        const y = Math.exp(-((x - mu) ** 2) / (2 * sigma * sigma)) / (sigma * Math.sqrt(2 * Math.PI))
        points.push({ x, y })
      }
      return { kind: 'curve', points, x0, x1, y0: 0, y1: Math.max(0.55, 0.45 / sigma), xLabel: 'x', yLabel: '概率密度', tangent: null }
    }
    if (mode === 'binomial') {
      const n = Math.round(Math.max(1, Math.min(40, get('n', 10))))
      const p = Math.max(0, Math.min(1, get('p', 0.5)))
      const points = Array.from({ length: n + 1 }, (_, k) => {
        return { x: k, y: binomPMF(k, n, p) }
      })
      return { kind: 'bars', points, x0: -0.5, x1: n + 0.5, y0: 0, y1: Math.max(...points.map((q) => q.y)) * 1.2, xLabel: '成功次数 k', yLabel: 'P(X=k)', tangent: null }
    }
    const a = get('a', 1)
    const b = get('b', 0)
    const c = get('c', 0)
    const x0 = -6
    const x1 = 6
    const points: { x: number; y: number }[] = []
    for (let i = 0; i <= 200; i += 1) {
      const x = x0 + (x1 - x0) * i / 200
      let y = 0
      if (expression === 'cubic') y = a * x ** 3 + b * x ** 2 + c * x
      else if (expression === 'sine') y = a * Math.sin(b * x) + c
      else if (expression === 'logistic') y = a / (1 + Math.exp(-b * (x - c)))
      else y = a * x * x + b * x + c
      points.push({ x, y })
    }
    const tangent = expression === 'quadratic'
      ? (() => {
          const x0 = Math.max(-6, Math.min(6, get('x0', 1)))
          const slope = 2 * a * x0 + b
          const yy = a * x0 * x0 + b * x0 + c
          return { slope, x0, points: [{ x: x0 - 1.5, y: yy - slope * 1.5 }, { x: x0 + 1.5, y: yy + slope * 1.5 }] }
        })()
      : null
    return { kind: 'curve', points, x0, x1, y0: Math.min(...points.map((q) => q.y)), y1: Math.max(...points.map((q) => q.y)), xLabel: 'x', yLabel: 'y', tangent }
  }, [mode, expression, values])

  const observe = async () => {
    if (!answer.trim()) return
    const r = await dispatchAction({ type: 'simulator.observe', componentId: `sim-${mode}`, payload: { answer } })
    if (r.ok) setSaved(true)
  }

  return (
    <div className="sim-wrap">
      <div className="sim-head">
        <div>
          <div className="lf-eyebrow">可拖动参数模拟器</div>
          <h3 className="sim-title">{str(props.title, mode === 'normal' ? '正态分布' : mode === 'binomial' ? '二项分布' : '函数曲线')}</h3>
        </div>
        <span className="lf-badge badge-ghost">{mode === 'normal' ? '连续分布' : mode === 'binomial' ? '离散分布' : '函数实验'}</span>
      </div>
      <div className="sim-plot">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="参数可调的数学函数或概率分布图" preserveAspectRatio="xMidYMid meet">
          <defs>
            <linearGradient id={fillId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--lf-accent)" stopOpacity="0.28" />
              <stop offset="100%" stopColor="var(--lf-accent)" stopOpacity="0.02" />
            </linearGradient>
          </defs>
          <PlotAxes x0={plot.x0} x1={plot.x1} y0={plot.y0} y1={plot.y1} xLabel={plot.xLabel} yLabel={plot.yLabel} />
          {plot.kind === 'bars' ? plot.points.map((p, i) => (
            <rect key={i} x={sx(p.x - 0.35, plot.x0, plot.x1)} y={sy(p.y, plot.y0, plot.y1)} width={Math.max(2, sx(p.x + 0.35, plot.x0, plot.x1) - sx(p.x - 0.35, plot.x0, plot.x1))} height={Math.max(0, sy(0, plot.y0, plot.y1) - sy(p.y, plot.y0, plot.y1))} rx="2" fill="var(--lf-accent)" opacity="0.85">
              <title>{`k=${p.x}, P=${p.y.toFixed(4)}`}</title>
            </rect>
          )) : (
            <>
              <path d={`${pathFrom(plot.points, plot.x0, plot.x1, plot.y0, plot.y1)} L${sx(plot.x1, plot.x0, plot.x1)},${sy(0, plot.y0, plot.y1)} L${sx(plot.x0, plot.x0, plot.x1)},${sy(0, plot.y0, plot.y1)} Z`} fill={`url(#${fillId})`} />
              <path d={pathFrom(plot.points, plot.x0, plot.x1, plot.y0, plot.y1)} fill="none" stroke="var(--lf-accent)" strokeWidth="2.4" strokeLinecap="round" />
              {plot.tangent && (
                <>
                  <line x1={sx(plot.tangent.points[0].x, plot.x0, plot.x1)} y1={sy(plot.tangent.points[0].y, plot.y0, plot.y1)} x2={sx(plot.tangent.points[1].x, plot.x0, plot.x1)} y2={sy(plot.tangent.points[1].y, plot.y0, plot.y1)} stroke="var(--lf-amber)" strokeWidth="1.8" strokeDasharray="5 4" />
                  <circle cx={sx(plot.tangent.x0, plot.x0, plot.x1)} cy={sy(get('a', 1) * plot.tangent.x0 * plot.tangent.x0 + get('b', 0) * plot.tangent.x0 + get('c', 0), plot.y0, plot.y1)} r="4" fill="var(--lf-amber)" />
                </>
              )}
            </>
          )}
        </svg>
      </div>
      {plot.kind === 'bars' && <div className="sim-tangent" aria-live="polite">
        众数 k = {plot.points.filter(q => Math.abs(q.y - plot.y1 / 1.2) < 1e-10).map(q => q.x).join('、')} · 峰值 {(plot.y1 / 1.2 * 100).toFixed(1)}%
      </div>}
      {plot.tangent && <div className="sim-tangent">切线斜率 = <b>{plot.tangent.slope.toFixed(2)}</b>（在 x = {plot.tangent.x0.toFixed(1)} 处；虚线为切线）</div>}
      <div className="sim-plot-export"><ExportButtons name="learnforge-simulator" /></div>
      <div className="sim-snap-row">
        <span className="lf-muted">参数快照：</span>
        <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setSnapA({ ...values })}>存为 A</button>
        <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setSnapB({ ...values })}>存为 B</button>
        <button type="button" className="lf-btn lf-btn-soft lf-btn-sm" onClick={() => setValues(Object.fromEntries(paramDefs.map((p) => [p.key, p.value])))}>重置参数</button>
        {snapA && snapB && <span className="lf-badge badge-info">A/B 已就绪</span>}
      </div>
      {snapA && snapB && <div className="sim-snap-compare">{paramDefs.map((p) => <span key={p.key}>{p.label.split('（')[0]}：A {snapA[p.key]?.toFixed(2)} → B {snapB[p.key]?.toFixed(2)}</span>)}</div>}
      <div className="sim-controls">
        {params.map((p) => (
          <label key={p.key} className="sim-control">
            <span className="sim-control-label">{p.label}<b>{Number(p.value).toFixed(2).replace(/\.00$/, '')}</b></span>
            <input type="range" min={p.min} max={p.max} step={p.step} value={p.value} aria-label={p.label}
              onChange={(e) => setValues((prev) => ({ ...prev, [p.key]: Number(e.target.value) }))} />
            <span className="sim-range"><i>{p.min}</i><i>{p.max}</i></span>
          </label>
        ))}
      </div>
      {str(props.question) && (
        <div className="sim-question">
          <div className="sim-question-text">{str(props.question)}</div>
          <label className="field">
            <textarea className="lf-textarea" rows={2} value={answer} onChange={(e) => { setAnswer(e.target.value); setSaved(false) }} placeholder="写下你拖动后观察到的规律……" />
          </label>
          <button type="button" className="lf-btn lf-btn-soft lf-btn-sm" onClick={observe} disabled={!answer.trim()}>{saved ? '已记录观察' : '记录观察，继续追问'}</button>
        </div>
      )}
    </div>
  )
}

export function AlgorithmPlayer({ props }: { props: Record<string, unknown> }) {
  const { dispatchAction } = useStudio()
  const steps = arr<{ title: string; state: string[]; note?: string }>(props.steps)
  const [index, setIndex] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const max = Math.max(1, steps.length)
  useEffect(() => {
    if (!playing || !steps.length) return
    if (index >= steps.length - 1) { setPlaying(false); return }
    const t = window.setTimeout(() => setIndex(i => Math.min(steps.length - 1, i + 1)), 1300 / speed)
    return () => window.clearTimeout(t)
  }, [playing, index, steps.length, speed])
  const go = (next: number) => {
    const n = Math.max(0, Math.min(steps.length - 1, next))
    setIndex(n)
    void dispatchAction({ type: 'algorithm.step', componentId: 'algo', payload: { index: n } })
  }
  const current = steps[index]
  const prev = steps[index - 1]
  return (
    <div className="algo-wrap">
      <div className="algo-head">
        <div>
          <div className="lf-eyebrow">算法执行轨迹</div>
          <h3 className="sim-title">{str(props.title, '算法步骤')}</h3>
          {str(props.subtitle) && <div className="lf-muted">{str(props.subtitle)}</div>}
        </div>
        <span className="lf-badge badge-ghost">第 {index + 1}/{max} 步</span>
      </div>
      <div className="algo-state" aria-live="polite">
        {(current?.state || []).map((cell, i) => {
          const changed = !prev || prev.state?.[i] !== cell
          return <div key={i} className={`algo-cell ${changed ? 'is-changed' : ''}`}>{cell}</div>
        })}
      </div>
      {current?.note && <div className="algo-note">{current.note}</div>}
      <div className="algo-controls">
        <button type="button" className="icon-btn" aria-label="上一步" onClick={() => go(index - 1)} disabled={index === 0}><Icon name="back" size={18} /></button>
        <button type="button" className="lf-btn lf-btn-primary lf-btn-sm" onClick={() => { if (index >= max - 1) setIndex(0); setPlaying(p => !p) }} aria-label={playing ? '暂停' : index >= max - 1 ? '重播' : '播放'}>
          <Icon name={playing ? 'pause' : 'play'} size={16} /> {playing ? '暂停' : index >= max - 1 ? '重播' : '播放'}
        </button>
        <button type="button" className="icon-btn" aria-label="下一步" onClick={() => go(index + 1)} disabled={index >= steps.length - 1}><Icon name="step" size={18} /></button>
        <button type="button" className="link-btn" onClick={() => { setIndex(0); setPlaying(false) }}>回到开头</button>
        <select aria-label="播放速度" value={speed} onChange={e => setSpeed(Number(e.target.value))}>
          {[0.5, 1, 2, 4].map(v => <option key={v} value={v}>{v}×</option>)}
        </select>
      </div>
      <div className="algo-timeline" aria-label="选择步骤">
        {steps.map((s, i) => <button key={i} type="button" className={`algo-tick ${i === index ? 'is-current' : ''} ${i < index ? 'is-past' : ''}`} onClick={() => go(i)} title={s.title} />)}
      </div>
    </div>
  )
}

export function SchemaDiagram({ props }: { props: Record<string, unknown> }) {
  const tables = arr<{ name: string; x?: number; y?: number; columns: { name: string; type: string; pk?: boolean; fk?: boolean }[] }>(props.tables)
  const relations = arr<{ from: string; to: string; label?: string }>(props.relations)
  const [focus, setFocus] = useState<string>(str(props.focus, tables[0]?.name || ''))
  const connected = new Set<string>()
  relations.forEach((r) => { if (r.from === focus) connected.add(r.to); if (r.to === focus) connected.add(r.from) })
  const positions = new Map(tables.map((t, i) => [t.name, { x: num(t.x, 20 + (i % 3) * 210), y: num(t.y, 20 + Math.floor(i / 3) * 170) }]))
  const height = Math.max(260, ...tables.map((t, i) => num(t.y, 20 + Math.floor(i / 3) * 170) + 110))
  return (
    <div className="schema-wrap">
      {str(props.title) && <div className="schema-title">{str(props.title)}</div>}
      <svg viewBox={`0 0 700 ${height}`} role="img" aria-label="数据库关系模式图" preserveAspectRatio="xMidYMid meet">
        {relations.map((r, i) => {
          const a = positions.get(r.from)
          const b = positions.get(r.to)
          if (!a || !b) return null
          const active = r.from === focus || r.to === focus
          return (
            <g key={i}>
              <line x1={a.x + 90} y1={a.y + 30} x2={b.x + 90} y2={b.y + 30} stroke={active ? 'var(--lf-accent)' : 'var(--lf-line-strong)'} strokeWidth={active ? 2.2 : 1.2} strokeDasharray={active ? '' : '4 4'} />
              {r.label && <text x={(a.x + b.x) / 2 + 90} y={(a.y + b.y) / 2 + 24} textAnchor="middle" fontSize="10" fill="var(--lf-ink-3)">{r.label}</text>}
            </g>
          )
        })}
        {tables.map((t, _i) => {
          const pos = positions.get(t.name) || { x: 20, y: 20 }
          const active = t.name === focus
          const dim = focus && !active && !connected.has(t.name)
          return (
            <g key={t.name} className="schema-table" opacity={dim ? 0.55 : 1} tabIndex={0} role="button"
              aria-label={`关系表 ${t.name}，${t.columns.length} 列`} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setFocus(t.name) } }}
              onClick={() => setFocus(t.name)}>
              <rect x={pos.x} y={pos.y} width="190" height={40 + t.columns.length * 21} rx="9" fill="var(--lf-surface)" stroke={active ? 'var(--lf-accent)' : 'var(--lf-line-strong)'} strokeWidth={active ? 2 : 1} />
              <rect x={pos.x} y={pos.y} width="190" height="30" rx="9" fill={active ? 'var(--lf-accent-soft)' : 'var(--lf-surface-2)'} />
              <text x={pos.x + 12} y={pos.y + 20} fontSize="12" fontWeight="700" fill="var(--lf-ink)">{t.name}</text>
              {t.columns.map((c, j) => (
                <g key={c.name}>
                  <text x={pos.x + 12} y={pos.y + 46 + j * 21} fontSize="10.5" fill="var(--lf-ink-2)">{c.name}{c.pk ? ' 🔑' : ''}{c.fk ? ' ↗' : ''}</text>
                  <text x={pos.x + 120} y={pos.y + 46 + j * 21} fontSize="9.5" fill="var(--lf-ink-3)">{c.type}</text>
                </g>
              ))}
            </g>
          )
        })}
      </svg>
      <div className="schema-hint">点击表名查看直接关联；高亮的是前置/后续依赖，不是答案。</div>
    </div>
  )
}
