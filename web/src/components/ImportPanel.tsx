import { useEffect, useMemo, useState } from 'react'
import { parseImport, validateEnvelope, externalCards } from '../protocol/validate'
import { api, uid } from '../lib/api'
import { useStudio } from '../state/studio'
import { useDialog } from '../lib/useDialog'
import { GenUIList } from './GenUI'
import { Icon } from './Icon'

type Parsed =
  | { kind: 'envelope'; result: ReturnType<typeof validateEnvelope> }
  | { kind: 'grading'; grading: Record<string, unknown> }
  | { kind: 'text' }

function typeLabel(t: unknown): string {
  const map: Record<string, string> = {
    text: '文本', callout: '提示', resourceList: '资源卡', dataTable: '数据表', chart: '图表',
    functionSimulator: '参数模拟器', algorithmPlayer: '算法播放器', schemaDiagram: '关系模式图',
    sqlCompare: 'SQL 对照', quiz: '题目卡', pronunciation: '发音卡', chunkReview: '语块卡',
    errorContrast: '错因对照', observation: '观察题', diagnostics: '学习体检', studyPlan: '学习建议',
  }
  return map[String(t)] || String(t)
}

export function ImportPanel() {
  const { importOpen, importSeed, importMeta, closeImport, appendAssistant, refreshOverview, showToast } = useStudio()
  const [text, setText] = useState(importSeed)
  const [parsed, setParsed] = useState<Parsed | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [serverChecked, setServerChecked] = useState(false)
  const dialogRef = useDialog(importOpen, closeImport)

  useEffect(() => { if (importOpen) { setText(importSeed); setParsed(null); setError(''); setServerChecked(false) } }, [importOpen, importSeed])

  const preview = useMemo(() => parsed && parsed.kind === 'envelope' && parsed.result.ok ? externalCards(parsed.result.components) : [], [parsed])

  const analyze = () => {
    setError('')
    setServerChecked(false)
    if (!text.trim()) { setError('请先粘贴外部 AI 返回的内容。'); return }
    const p = parseImport(text)
    if (p.kind === 'envelope') {
      if (!p.result.ok) {
        setParsed(p)
        setError('Schema 校验未通过：' + p.result.issues.map((i) => i.message).join('；'))
        return
      }
      setParsed(p)
      return
    }
    setParsed(p)
  }

  const confirmEnvelope = async () => {
    if (!parsed || parsed.kind !== 'envelope' || !parsed.result.ok) return
    setBusy(true)
    setError('')
    try {
      const checked = await api.validate({ version: '1.0', components: parsed.result.components })
      if (!checked.ok) {
        setError('服务端二次校验未通过：' + (checked.issues as { message?: string }[] | undefined)?.map((i) => i.message).filter(Boolean).join('；'))
        return
      }
      setServerChecked(true)
      appendAssistant('已从外部 AI 导入并渲染下面的学习组件。卡片仍遵循同一套安全校验与交互回传规则。', externalCards(parsed.result.components))
      showToast('已导入到当前会话')
      closeImport()
    } catch (e) {
      setError(`服务端校验失败：${(e as Error).message}`)
    } finally { setBusy(false) }
  }

  const confirmGrading = async () => {
    if (!parsed || parsed.kind !== 'grading') return
    const g = parsed.grading
    const qid = String(g.qid || importMeta?.qid || '')
    const score = Number(g.score)
    if (!importMeta?.qid || qid !== importMeta.qid) { setError('请从对应的待批改题卡导入，并核对题号。'); return }
    if (!Number.isFinite(score) || score < 0 || score > 1) { setError('score 必须是 0~1 的得分率。'); return }
    setBusy(true)
    try {
      const key = uid('import')
      const r = importMeta?.reviewId
        ? await api.call('lf_review_update', { review_id: importMeta.reviewId, action: 'revise', score,
            basis: { breakdown: g.breakdown || [], feedback: String(g.feedback || '') },
            feedback: String(g.feedback || ''), idempotency_key: key })
        : await api.call('lf_external_grade', { q: qid, given: String(g.given || ''), score,
            breakdown: g.breakdown, feedback: String(g.feedback || ''),
            cause: typeof g.cause === 'string' ? g.cause : undefined,
            pending_id: importMeta?.pendingId || undefined, idempotency_key: key })
      appendAssistant(`外部 AI 批改已写入真实账本：${qid} 得分率 ${Math.round(score * 100)}%。${r.text}`)
      window.dispatchEvent(new CustomEvent('lf:external-grade', { detail: {
        cardId: importMeta?.cardId, qid, score, reviewId: String(r.data.review_id || importMeta?.reviewId || ''),
        pendingId: String(r.data.pending_id || ''), breakdown: Array.isArray(g.breakdown) ? g.breakdown : [],
      } }))
      showToast('批改结果已入账')
      await refreshOverview()
      closeImport()
    } catch (e) {
      setError(`写入账本失败：${(e as Error).message}`)
    } finally { setBusy(false) }
  }

  const confirmText = () => {
    if (!text.trim()) return
    appendAssistant(text.trim())
    closeImport()
  }

  if (!importOpen) return null
  return (
    <div className="drawer-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) closeImport() }}>
      <section ref={dialogRef} className="drawer import-drawer" role="dialog" aria-modal="true" aria-labelledby="import-title">
        <div className="drawer-head">
          <div><div className="lf-eyebrow">免费 AI 兼容桥接</div><h2 id="import-title">粘贴外部 AI 结果</h2></div>
          <button type="button" className="icon-btn" aria-label="关闭导入面板" onClick={closeImport}><Icon name="x" /></button>
        </div>
        <p className="lf-muted">支持 Markdown、混合文本或 ```json 代码块。组件会先经客户端 Schema 校验，再由服务端二次校验；未通过的载荷只会降级为文本，不会执行。</p>
        <textarea className="lf-textarea import-input" rows={9} value={text} onChange={(e) => { setText(e.target.value); setParsed(null); setError('') }}
          placeholder={'把外部 AI 的回复整段粘贴到这里……\n\n例如：```json\n{"version":"1.0","components":[...]}\n```'} />
        {importMeta?.prompt && <div className="import-prompt-hint">已为你带入了批改提示词；请把外部 AI 返回的 JSON 粘贴到上方。</div>}
        <div className="drawer-actions">
          <button type="button" className="lf-btn lf-btn-primary" onClick={analyze}>识别并预览</button>
          <button type="button" className="lf-btn lf-btn-ghost" onClick={confirmText} disabled={!text.trim()}>作为普通文本插入</button>
        </div>
        {error && <div className="lf-inline-error" role="alert">{error}</div>}
        {parsed?.kind === 'envelope' && parsed.result.ok && (
          <div className="import-preview">
            <div className="import-preview-head"><b>校验通过</b><span className="lf-badge badge-ok">{preview.length} 个组件</span>{serverChecked && <span className="lf-badge badge-ok">服务端已复核</span>}</div>
            <ul className="import-type-list">{preview.map((c) => <li key={c.id}><span className="lf-badge badge-ghost">{typeLabel(c.type)}</span><span>{c.meta?.label || c.type}</span></li>)}</ul>
            <div className="import-preview-render" inert><GenUIList components={preview} /></div>
            <button type="button" className="lf-btn lf-btn-primary" disabled={busy} onClick={confirmEnvelope}>{busy ? '复核中…' : '确认并渲染进会话'}</button>
          </div>
        )}
        {parsed?.kind === 'grading' && (
          <div className="import-preview">
            <div className="import-preview-head"><b>识别到主观题批改结果</b><span className="lf-badge badge-warn">写入前请核对</span></div>
            <div className="grading-box">
              <div><span>题号</span><b>{String(parsed.grading.qid || importMeta?.qid || '—')}</b></div>
              <div><span>得分率</span><b>{typeof parsed.grading.score === 'number' ? Math.round(parsed.grading.score * 100) + '%' : String(parsed.grading.score)}</b></div>
              {Array.isArray(parsed.grading.breakdown) && <ul>{(parsed.grading.breakdown as Record<string, unknown>[]).map((b, i) => <li key={i}><b>{String(b.criterion || `依据 ${i + 1}`)}</b>{String(b.comment || b.points || '')}</li>)}</ul>}
            </div>
            <button type="button" className="lf-btn lf-btn-primary" disabled={busy} onClick={confirmGrading}>{busy ? '写入中…' : '确认写入真实学习记录'}</button>
          </div>
        )}
        {parsed?.kind === 'text' && <div className="import-note">没有识别到 JSON；确认后会作为普通消息插入，不会执行任何内容。</div>}
      </section>
    </div>
  )
}
