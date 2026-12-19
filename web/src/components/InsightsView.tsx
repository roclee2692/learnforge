import { useEffect, useState } from 'react'
import { useStudio } from '../state/studio'
import { api } from '../lib/api'
import { DiagnosticsCard } from './DiagnosticsCard'
import { Icon } from './Icon'

function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function ScoreBar({ label, value }: { label: string; value: number }) {
  const pct = Math.max(0, Math.min(100, value * 100))
  return <div className="score-bar"><span>{label}</span><div className="score-track"><i style={{ width: `${pct}%` }} /></div><b>{pct.toFixed(0)}%</b></div>
}

export function InsightsView() {
  const { pack, packName, overview, setView } = useStudio()
  const [windowSize, setWindowSize] = useState(5)
  const [prov, setProv] = useState<Record<string, unknown> | null>(null)
  const [briefing, setBriefing] = useState('')
  const [err, setErr] = useState('')

  useEffect(() => {
    let alive = true
    Promise.all([
      api.provenance(pack).catch(() => null),
      api.briefing(pack, 420).catch(() => null),
    ]).then(([p, b]) => {
      if (!alive) return
      setProv(p)
      setBriefing(b?.text || '')
    }).catch((e) => { if (alive) setErr((e as Error).message) })
    return () => { alive = false }
  }, [pack])

  const p = overview?.packs.find((x) => x.pack === pack)
  const integrity = num(prov?.integrity_score)
  const unique = num(prov?.unique_sources)
  const unverified = num(prov?.unverified_count)
  const downgraded = num(prov?.downgraded_count)
  const conflicts = Array.isArray(prov?.conflict_groups) ? prov.conflict_groups.length : 0

  return (
    <div className="zone-view insights-view">
      <div className="zone-head">
        <div>
          <div className="lf-eyebrow">③ 学习状态与记忆体检区</div>
          <h2>{packName} · 真实记录，不催学</h2>
          <p className="zone-sub">这里只读本机账本与派生索引；盲测卷明细分层隔离，不进入前端。没有“连续打卡”压力，只有可解释的趋势与下一步建议。</p>
        </div>
        <div className="zone-actions">
          <label className="select-wrap">窗口
            <select className="lf-input lf-input-sm" value={windowSize} onChange={(e) => setWindowSize(Number(e.target.value))} aria-label="滚动窗口">
              {[3, 5, 7, 10].map((n) => <option key={n} value={n}>{n} 次</option>)}
            </select>
          </label>
          <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setView('chat')}><Icon name="chat" size={15} /> 问教练</button>
        </div>
      </div>
      <div className="insight-kpis">
        <div><span>累计作答</span><b>{overview?.attempts ?? 0}</b></div>
        <div><span>待订正</span><b>{overview?.open_errors ?? 0}</b></div>
        <div><span>到期语块</span><b>{p?.due_chunks ?? 0}</b></div>
        <div><span>独立来源</span><b>{unique ?? '—'}</b></div>
        <div><span>来源完整性</span><b>{integrity === null ? '—' : `${Math.round(integrity * 100)}%`}</b></div>
      </div>
      <DiagnosticsCard pack={pack} window={windowSize} />
      <div className="insight-grid">
        <div className="lf-card">
          <div className="card-title-row"><h3>来源硬审计</h3><span className="lf-badge badge-ghost">{pack}</span></div>
          {err && <div className="lf-inline-error">{err}</div>}
          {prov ? (
            <>
              <ScoreBar label="完整性评分" value={integrity ?? 0} />
              <div className="audit-grid">
                <div><b>{unique ?? 0}</b><span>独立来源</span></div>
                <div><b>{unverified ?? 0}</b><span>未核验</span></div>
                <div><b>{downgraded ?? 0}</b><span>被降级</span></div>
                <div><b>{conflicts}</b><span>反证冲突组</span></div>
              </div>
              <p className="lf-muted">商业软文、伪官方、无原文摘录的来源会被强制降级；这里展示的是审计后的结果，不做平滑。</p>
            </>
          ) : <div className="empty-inline">这个学科还没有来源审计数据。导入带来源的学习记录后再看。</div>}
        </div>
        <div className="lf-card">
          <div className="card-title-row"><h3>复习与下一步</h3><span className="lf-badge badge-soft">无催学</span></div>
          {briefing ? <pre className="briefing-text">{briefing}</pre> : <div className="empty-inline">还没有足够的作答数据生成零上下文简报。</div>}
          <div className="insight-actions">
            <button type="button" className="lf-btn lf-btn-soft lf-btn-sm" onClick={() => setView('tools')}>去工具与沙箱</button>
            <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setView('chat')}>让教练安排下一步</button>
          </div>
        </div>
      </div>
      <div className="zone-foot-note">数据口径：滚动底线/中位、双层辛普森警示、Rubric 剖面、盲测校准与技能 A/B 均来自既有诊断接口；样本不足时显示“数据还不够”，不伪造趋势。</div>
    </div>
  )
}
