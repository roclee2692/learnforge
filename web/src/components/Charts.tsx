import { useId, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

export interface Series { name: string; points: number[] }

const W = 640
const H = 260
const PAD = { l: 46, r: 16, t: 18, b: 38 }

function niceDomain(values: number[]): [number, number] {
  if (!values.length) return [0, 1]
  let lo = Math.min(...values)
  let hi = Math.max(...values)
  if (lo === 0 && hi === 0) return [0, 1]
  if (lo === hi) { lo -= 1; hi += 1 }
  const pad = (hi - lo) * 0.12
  return [values.every(v => v >= 0) ? Math.max(0, lo - pad) : lo - pad, hi + pad]
}

function ticks(lo: number, hi: number, count = 5): number[] {
  const span = hi - lo
  if (span <= 0) return [lo]
  const step = span / (count - 1)
  return Array.from({ length: count }, (_, i) => lo + step * i)
}

function fmt(n: number): string {
  if (Math.abs(n) >= 100) return n.toFixed(0)
  if (Math.abs(n) >= 10) return n.toFixed(1).replace(/\.0$/, '')
  return n.toFixed(2).replace(/\.?0+$/, '')
}

function xAt(i: number, n: number): number {
  if (n <= 1) return PAD.l + (W - PAD.l - PAD.r) / 2
  return PAD.l + (i / (n - 1)) * (W - PAD.l - PAD.r)
}

function yAt(v: number, lo: number, hi: number): number {
  const t = (v - lo) / (hi - lo || 1)
  return PAD.t + (1 - t) * (H - PAD.t - PAD.b)
}


function inlineSvg(svg: SVGSVGElement, background: string): string {
  const clone = svg.cloneNode(true) as SVGSVGElement
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  const originals = Array.from(svg.querySelectorAll('*'))
  const clones = Array.from(clone.querySelectorAll('*'))
  originals.forEach((el, i) => {
    const target = clones[i] as SVGElement | undefined
    if (!target) return
    const cs = window.getComputedStyle(el)
    for (const prop of ['fill', 'stroke', 'color', 'font-family', 'font-size', 'font-weight', 'opacity']) {
      const v = cs.getPropertyValue(prop)
      if (!v || v === 'none' || v === 'rgba(0, 0, 0, 0)') continue
      if (prop === 'opacity' && v === '1') continue
      target.setAttribute(prop, v)
    }
  })
  const vb = svg.viewBox.baseVal
  const w = vb && vb.width ? vb.width : 640
  const h = vb && vb.height ? vb.height : 260
  const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect')
  rect.setAttribute('x', '0'); rect.setAttribute('y', '0')
  rect.setAttribute('width', String(w)); rect.setAttribute('height', String(h))
  rect.setAttribute('fill', background)
  clone.insertBefore(rect, clone.firstChild)
  return new XMLSerializer().serializeToString(clone)
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = name
  document.body.appendChild(a); a.click(); a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1500)
}

export function ExportButtons({ name = 'learnforge-chart' }: { name?: string }) {
  const exportSvg = (theme: boolean, btn: HTMLElement) => {
    const root = btn.closest('.lf-chart-wrap, .sim-wrap')
    const svg = root?.querySelector('svg') as SVGSVGElement | null
    if (!svg) return
    const bg = theme ? getComputedStyle(document.body).backgroundColor : '#ffffff'
    const xml = inlineSvg(svg, bg)
    saveBlob(new Blob([xml], { type: 'image/svg+xml;charset=utf-8' }), `${name}-${theme ? 'theme' : 'white'}.svg`)
  }
  const exportPng = (btn: HTMLElement) => {
    const root = btn.closest('.lf-chart-wrap, .sim-wrap')
    const svg = root?.querySelector('svg') as SVGSVGElement | null
    if (!svg) return
    const xml = inlineSvg(svg, '#ffffff')
    const img = new Image()
    const url = URL.createObjectURL(new Blob([xml], { type: 'image/svg+xml;charset=utf-8' }))
    img.onload = () => {
      const vb = svg.viewBox.baseVal
      const w = (vb && vb.width ? vb.width : 640) * 2
      const h = (vb && vb.height ? vb.height : 260) * 2
      const canvas = document.createElement('canvas'); canvas.width = w; canvas.height = h
      const ctx = canvas.getContext('2d')
      if (ctx) { ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, w, h); ctx.drawImage(img, 0, 0, w, h) }
      canvas.toBlob((blob) => { if (blob) saveBlob(blob, `${name}-white.png`) }, 'image/png')
      URL.revokeObjectURL(url)
    }
    img.onerror = () => URL.revokeObjectURL(url)
    img.src = url
  }
  return (
    <div className="export-bar" role="group" aria-label="图表导出">
      <button type="button" className="link-btn" onClick={(e) => exportSvg(false, e.currentTarget)}>SVG（白底）</button>
      <button type="button" className="link-btn" onClick={(e) => exportSvg(true, e.currentTarget)}>SVG（当前主题）</button>
      <button type="button" className="link-btn" onClick={(e) => exportPng(e.currentTarget)}>PNG（白底）</button>
    </div>
  )
}

export function ChartFrame({ children, height = H, label }: { children: ReactNode; height?: number; label?: string }) {
  return (
    <svg className="lf-chart" viewBox={`0 0 ${W} ${H}`} style={{ height }} role="img" aria-label={label || '数据图表'} preserveAspectRatio="xMidYMid meet">
      {children}
    </svg>
  )
}

export function Axis({ lo, hi, xLabels }: { lo: number; hi: number; xLabels?: string[] }) {
  const ys = ticks(lo, hi)
  return (
    <g aria-hidden="true">
      {ys.map((t, i) => (
        <g key={i}>
          <line x1={PAD.l} x2={W - PAD.r} y1={yAt(t, lo, hi)} y2={yAt(t, lo, hi)} stroke="var(--lf-line)" strokeWidth="1" strokeDasharray={i === 0 ? '' : '3 5'} />
          <text x={PAD.l - 8} y={yAt(t, lo, hi) + 4} textAnchor="end" fontSize="10" fill="var(--lf-ink-3)">{fmt(t)}</text>
        </g>
      ))}
      {xLabels && xLabels.map((label, i) => {
        if (xLabels.length > 9 && i % 2 === 1) return null
        return <text key={i} x={xAt(i, xLabels.length)} y={H - 14} textAnchor="middle" fontSize="10" fill="var(--lf-ink-3)">{label}</text>
      })}
      <line x1={PAD.l} x2={W - PAD.r} y1={H - PAD.b} y2={H - PAD.b} stroke="var(--lf-line-strong)" />
    </g>
  )
}

export function LineChart({ series, xLabels, height = H, label, yDomain }: { series: Series[]; xLabels?: string[]; height?: number; label?: string; yDomain?: [number, number] }) {
  const id = useId().replace(/:/g, '')
  const [hover, setHover] = useState<number | null>(null)
  const all = series.flatMap((s) => s.points)
  const [lo, hi] = yDomain || niceDomain(all)
  const n = Math.max(1, ...series.map((s) => s.points.length))
  const colors = ['var(--lf-accent)', 'var(--lf-amber)', 'var(--lf-info)', 'var(--lf-danger)']
  return (
    <div className="lf-chart-wrap">
      <ChartFrame height={height} label={label || '折线图'}>
        <defs>
          {series.map((_s, si) => (
            <linearGradient key={si} id={`${id}-g${si}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={colors[si % colors.length]} stopOpacity="0.22" />
              <stop offset="100%" stopColor={colors[si % colors.length]} stopOpacity="0" />
            </linearGradient>
          ))}
        </defs>
        <Axis lo={lo} hi={hi} xLabels={xLabels} />
        {series.map((s, si) => {
          const pts = s.points.map((v, i) => `${xAt(i, n)},${yAt(v, lo, hi)}`).join(' ')
          const area = `${PAD.l},${H - PAD.b} ${pts} ${xAt(Math.max(0, s.points.length - 1), n)},${H - PAD.b}`
          return (
            <g key={si}>
              {si === 0 && <polygon points={area} fill={`url(#${id}-g${si})`} />}
              <polyline points={pts} fill="none" stroke={colors[si % colors.length]} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />
              {s.points.map((v, i) => (
                <circle key={i} cx={xAt(i, n)} cy={yAt(v, lo, hi)} r={hover === i ? 5 : 2.6} fill="var(--lf-surface)" stroke={colors[si % colors.length]} strokeWidth="2" />
              ))}
            </g>
          )
        })}
        {hover !== null && (
          <g>
            <line x1={xAt(hover, n)} x2={xAt(hover, n)} y1={PAD.t} y2={H - PAD.b} stroke="var(--lf-ink-3)" strokeDasharray="3 4" />
            {series.map((s, si) => s.points[hover] === undefined ? null : (
              <g key={si}>
                <circle cx={xAt(hover, n)} cy={yAt(s.points[hover], lo, hi)} r="5" fill={colors[si % colors.length]} stroke="var(--lf-surface)" strokeWidth="2" />
              </g>
            ))}
            <g transform={`translate(${Math.min(W - 170, Math.max(PAD.l, xAt(hover, n) - 75))}, ${PAD.t + 6})`}>
              <rect width="150" height={18 + series.length * 16} rx="8" fill="var(--lf-ink)" opacity="0.92" />
              {xLabels?.[hover] && <text x="10" y="16" fontSize="10" fill="var(--lf-bg)">{xLabels[hover]}</text>}
              {series.map((s, si) => (
                <text key={si} x="10" y={31 + si * 16} fontSize="10" fill="var(--lf-bg)">{s.name}: {s.points[hover] === undefined ? '—' : fmt(s.points[hover])}</text>
              ))}
            </g>
          </g>
        )}
        {Array.from({ length: n }, (_, i) => (
          <rect key={i} x={xAt(i, n) - 8} y={PAD.t} width={n > 1 ? (W - PAD.l - PAD.r) / (n - 1) : 16} height={H - PAD.t - PAD.b} fill="transparent" onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onTouchStart={() => setHover(i)} />
        ))}
      </ChartFrame>
      <div className="lf-legend" aria-hidden="true">
        {series.map((s, si) => <span key={si}><i style={{ background: colors[si % colors.length] }} />{s.name}</span>)}
      </div>
      <ExportButtons name="learnforge-line" />
    </div>
  )
}

export function BarChart({ series, xLabels, height = H, label }: { series: Series[]; xLabels?: string[]; height?: number; label?: string }) {
  const all = series.flatMap((s) => s.points)
  const [lo, hi] = niceDomain([0, ...all])
  const n = xLabels?.length || Math.max(...series.map((s) => s.points.length), 1)
  const colors = ['var(--lf-accent)', 'var(--lf-amber)', 'var(--lf-info)', 'var(--lf-danger)']
  const groupW = (W - PAD.l - PAD.r) / Math.max(1, n)
  const barW = Math.max(4, (groupW * 0.7) / Math.max(1, series.length))
  return (
    <div className="lf-chart-wrap">
      <ChartFrame height={height} label={label || '柱状图'}>
        <Axis lo={lo} hi={hi} xLabels={xLabels} />
        {series.map((s, si) => s.points.map((v, i) => {
          const x = PAD.l + groupW * i + groupW * 0.15 + si * barW
          const y = yAt(v, lo, hi)
          return (
            <g key={`${si}-${i}`}>
              <rect x={x} y={y} width={Math.max(2, barW - 2)} height={Math.max(1, H - PAD.b - y)} rx="3" fill={colors[si % colors.length]} opacity="0.9">
                <title>{`${xLabels?.[i] || i}: ${fmt(v)}`}</title>
              </rect>
            </g>
          )
        }))}
      </ChartFrame>
      <div className="lf-legend" aria-hidden="true">
        {series.map((s, si) => <span key={si}><i style={{ background: colors[si % colors.length] }} />{s.name}</span>)}
      </div>
      <ExportButtons name="learnforge-line" />
    </div>
  )
}

export function ScatterChart({ series, xLabels, height = H, label }: { series: Series[]; xLabels?: string[]; height?: number; label?: string }) {
  const all = series.flatMap((s) => s.points)
  const [lo, hi] = niceDomain(all)
  const n = Math.max(1, ...series.map((s) => s.points.length))
  const colors = ['var(--lf-accent)', 'var(--lf-amber)', 'var(--lf-info)']
  return (
    <div className="lf-chart-wrap">
      <ChartFrame height={height} label={label || '散点图'}>
        <Axis lo={lo} hi={hi} xLabels={xLabels} />
        {series.map((s, si) => s.points.map((v, i) => (
          <circle key={`${si}-${i}`} cx={xAt(i, n)} cy={yAt(v, lo, hi)} r="5" fill={colors[si % colors.length]} opacity="0.82" stroke="var(--lf-surface)" strokeWidth="1.5">
            <title>{`${s.name} ${xLabels?.[i] || i}: ${fmt(v)}`}</title>
          </circle>
        )))}
      </ChartFrame>
      <div className="lf-legend" aria-hidden="true">
        {series.map((s, si) => <span key={si}><i style={{ background: colors[si % colors.length] }} />{s.name}</span>)}
      </div>
      <ExportButtons name="learnforge-line" />
    </div>
  )
}

export function DeclarativeChart(props: { kind: string; series: Series[]; xLabels?: string[]; title?: string; label?: string }) {
  const series = useMemo(() => props.series || [], [props.series])
  if (!series.length) return <div className="lf-muted">没有可绘制的数据。</div>
  if (props.kind === 'bar') return <BarChart series={series} xLabels={props.xLabels} label={props.title} />
  if (props.kind === 'scatter') return <ScatterChart series={series} xLabels={props.xLabels} label={props.title} />
  return <LineChart series={series} xLabels={props.xLabels} label={props.title} />
}
