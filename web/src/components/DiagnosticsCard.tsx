import { useEffect, useState } from 'react'
import type { DiagnosticsPayload } from '../protocol/types'
import { api } from '../lib/api'
import { LineChart, BarChart } from './Charts'
import { Icon } from './Icon'

function pct(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) ? Math.round(v * 1000) / 10 : 0
}

function biasText(direction: string): string {
  if (direction === 'fake_rise') return '难度结构造成虚高：最近题目更简单，原始正确率可能高估真实水平。'
  if (direction === 'fake_drop') return '难度结构造成虚低：最近题目更难，原始正确率可能低估真实水平。'
  if (direction === 'balanced') return '前后半程难度结构基本平衡。'
  return '作答样本不足 4 条，暂不能判断难度结构偏差。'
}

function convergenceText(status: string): string {
  return {
    improving: '错因正在收敛：硬缺口与执行失误都在减少。',
    hidden_progress: '隐藏进步：总分没涨，但执行类失误在减少。',
    plateau: '平台期：错因结构稳定，需要换练法或换难度。',
    volatile: '波动较大：先固定作息与作答题量，再看趋势。',
    insufficient_data: '数据还不够：至少 4 条错因、3 个日期、6 次作答后再看收敛。',
  }[status] || '数据还不够。'
}

function calibrationText(status: string): string {
  return {
    overconfident: '偏乐观：预测分明显高于盲测实际分，下次先按“不确定”处理。',
    underconfident: '偏保守：实际分高于预测，可以适当提高自信。',
    ok: '校准良好：预测与实际差距在 15 分以内。',
    insufficient_data: '缺少预测分或盲测汇总，暂不能校准。',
  }[status] || '暂不能校准。'
}

export function DiagnosticsCard({ pack, window: win = 5 }: { pack: string; window?: number }) {
  const [data, setData] = useState<DiagnosticsPayload | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [tick, setTick] = useState(0)

  useEffect(() => {
    let alive = true
    setLoading(true)
    api.diagnostics(pack, win).then((d) => { if (alive) { setData(d); setError('') } })
      .catch((e) => { if (alive) setError((e as Error).message) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [pack, win, tick])

  if (loading) return <div className="diag-card lf-skeleton" aria-busy="true">正在读取真实学习记录…</div>
  if (error) return <div className="diag-card"><div className="lf-inline-error">体检加载失败：{error}</div><button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setTick((t) => t + 1)}>重试</button></div>
  if (!data) return null
  const t = data.trajectory
  const hasDays = t.days.length >= 1
  const series = hasDays ? [
    { name: '滚动底线', points: t.days.map((d) => pct(d.rolling_floor)) },
    { name: '滚动中位', points: t.days.map((d) => pct(d.rolling_median)) },
    { name: '当日正确率', points: t.days.map((d) => pct(d.accuracy)) },
  ] : []
  const rubricEntries = Object.entries(data.rubric.dimensions || {})
  const skills = Object.entries(data.skills_ab.skills || {})
  return (
    <div className="diag-card">
      <div className="diag-head">
        <div>
          <div className="lf-eyebrow">学习状态与记忆体检</div>
          <h3 className="sim-title">{pack} · 真实账本</h3>
        </div>
        <button type="button" className="icon-btn" aria-label="刷新体检" onClick={() => setTick((x) => x + 1)}><Icon name="spark" size={16} /></button>
      </div>
      <div className="diag-kpis">
        <div><span>滚动底线</span><b>{pct(t.rolling_floor)}%</b></div>
        <div><span>滚动中位</span><b>{pct(t.rolling_median)}%</b></div>
        <div><span>标准化正确率</span><b>{pct(t.adjusted_accuracy)}%</b></div>
        <div><span>作答天数</span><b>{t.days.length}</b></div>
      </div>
      {t.topic_mix_bias.direction === 'fake_rise' || t.topic_mix_bias.direction === 'fake_drop' ? (
        <div className="simpson-banner"><b>辛普森悖论警示</b><span>{biasText(t.topic_mix_bias.direction)}</span></div>
      ) : <div className="diag-note">{biasText(t.topic_mix_bias.direction)}</div>}
      {hasDays ? <LineChart series={series} xLabels={t.days.map((d) => d.date.slice(5))} height={210} label="滚动底线与中位趋势" /> : (
        <div className="diag-empty">还没有按天的作答记录。先做几道题，这里会自动出现趋势，不会用 0% 假装有数据。</div>
      )}
      <div className="diag-grid">
        <div className="diag-panel">
          <h4>错因收敛</h4>
          <p>{convergenceText(t.error_convergence.status)}</p>
          <div className="diag-mini"><span>硬缺口斜率</span><b>{(t.error_convergence.hard_gap_slope * 100).toFixed(1)}</b><span>执行斜率</span><b>{(t.error_convergence.execution_slope * 100).toFixed(1)}</b></div>
        </div>
        <div className="diag-panel">
          <h4>盲测校准</h4>
          <p>{calibrationText(t.calibration_alert.status)}</p>
          <div className="diag-mini"><span>预测</span><b>{t.calibration_alert.predicted_score === null ? '—' : `${Math.round(t.calibration_alert.predicted_score)}%`}</b><span>实际</span><b>{t.calibration_alert.actual_score === null ? '—' : `${Math.round(t.calibration_alert.actual_score)}%`}</b></div>
        </div>
      </div>
      {rubricEntries.length > 0 ? (
        <div className="diag-panel">
          <h4>多维 Rubric 剖面</h4>
          <BarChart series={[{ name: '均值', points: rubricEntries.map(([, v]) => pct(v.mean)) }, { name: '底线', points: rubricEntries.map(([, v]) => pct(v.floor)) }]} xLabels={rubricEntries.map(([k]) => k)} height={190} label="Rubric 维度剖面" />
          {data.rubric.weakest_dimension && <p className="lf-muted">最弱维度：{data.rubric.weakest_dimension}。{data.rubric.recommendation}</p>}
        </div>
      ) : <div className="diag-note">还没有多维 Rubric 数据；用「工具」里的主观题批改导入后会出现剖面。</div>}
      {skills.length > 0 ? (
        <div className="diag-panel">
          <h4>技能 A/B 与 95% 置信区间</h4>
          <div className="skill-list">
            {skills.map(([id, s]) => {
              const ab = s.ab
              const effect = ab?.effect
              const ci = ab?.ci95
              const comparable = typeof effect === 'number' && Array.isArray(ci) && ci.length === 2 && ci.every((v: unknown) => typeof v === 'number')
              return <div key={id} className="skill-row"><span>{s.name || id}</span><span className={`lf-badge ${ab?.conclusion === 'winner' ? 'badge-ok' : 'badge-ghost'}`}>{ab?.conclusion === 'winner' ? '胜出' : ab?.conclusion === 'inconclusive' ? '不确定' : '观察中'}</span><span className="lf-muted">{comparable ? `差 ${(effect * 100).toFixed(1)} · CI [${(ci[0] * 100).toFixed(1)}, ${(ci[1] * 100).toFixed(1)}]` : '样本不足，不能比较'}</span></div>
            })}
          </div>
        </div>
      ) : <div className="diag-note">技能 A/B 样本不足：同一技能至少需要 12 次、跨 7 天的真实作答才比较。</div>}
      <div className="diag-foot"><span>数据来源：本机账本；盲测卷明细不进入前端。</span><button type="button" className="link-btn" onClick={() => setTick((x) => x + 1)}>重新读取</button></div>
    </div>
  )
}
