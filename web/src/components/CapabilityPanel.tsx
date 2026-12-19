import { useState } from 'react'
import { request, uid } from '../lib/api'

type Task = { capability_id: string; capability: string; action: string; completion_criterion: string; reason: string }
type Capability = { id: string; name: string; status: string; prereqs?: string[] }
type Result = {
  status?: string; goal_id?: string; task?: Task; next_task?: Task; reason?: string
  capabilities?: Record<string, Capability>; state?: { capabilities: Record<string, Capability>; success_criterion?: string }
  changed?: boolean; diff?: unknown[]; current_version?: number; pack?: unknown
}

async function call<T>(name: string, args: object): Promise<T> {
  const r = await request<{ data: T }>('/api/call', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, arguments: args }) })
  return r.data
}

export function CapabilityPanel({ goal, maps, reload }: { goal: string; maps:{id:string;title:string}[]; reload:()=>Promise<void> }) {
  const [mapId,setMapId] = useState(() => uid('map'))
  const [observation,setObservation] = useState('')
  const clear = () => {setObservation(''); setCapability(''); setValue(''); setResult(undefined); setMapId(uid('map')); setMessage(''); setError('')}
  const [known, setKnown] = useState('')
  const [materials, setMaterials] = useState('')
  const [minutes, setMinutes] = useState(20)
  const [criterion, setCriterion] = useState('')
  const [result, setResult] = useState<Result>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [action, setAction] = useState('revise_criterion')
  const [capability, setCapability] = useState('')
  const [value, setValue] = useState('')
  const [packId, setPackId] = useState('my-learning-pack')
  const [message, setMessage] = useState('')
  const run = async (fn: () => Promise<void>) => {
    if (busy) return
    setBusy(true); setError(''); setMessage('')
    try { await fn() } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const start = () => run(async () => {
    const r = await call<Result>('lf_capability_start', { goal: goal.trim(), known_parts: known ? known.split(/[,，]/) : [],
      minutes, materials: materials ? materials.split(/[,，]/) : [], success_criterion: criterion.trim(), goal_id: mapId })
    if (!r.task && !r.capabilities) throw new Error(r.reason || '请补充目标和可用材料。')
    setResult(r)
    await reload()
  })
  const refresh = async () => setResult(await call<Result>('lf_capability_status', { goal_id: mapId }))
  const record = (id: string, passed: boolean) => run(async () => {
    await call('lf_capability_edit', { goal_id: mapId, action: 'record_result', capability_id: id,
      value: { passed, observation: observation.trim() } })
    setObservation('')
    await refresh()
  })
  const edit = () => run(async () => {
    let parsed: unknown = value
    if (action === 'material_loss') parsed = {material:value.trim()}
    else if (action === 'revise_budget') parsed = Number(value)
    else if (['split', 'merge'].includes(action)) {
      try { parsed = JSON.parse(value) } catch { throw new Error('此操作需要 JSON 值，例如 ["部分一","部分二"]') }
    }
    await call('lf_capability_edit', { goal_id: mapId, action, capability_id: capability, value: parsed })
    await refresh()
  })
  const pack = (kind: string) => run(async () => {
    const r = await call<Result>('lf_capability_pack', { goal_id: mapId, action: kind, pack_id: packId, value: kind === 'preview' ? {} : undefined })
    if (kind === 'export') {
      const blob = new Blob([JSON.stringify(r, null, 2)], { type: 'application/json' })
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `${packId}.json`; a.click()
      URL.revokeObjectURL(a.href); setMessage('公开包已导出；不含个人作答、作品或偏好')
    } else { setMessage(kind === 'preview' ? `差异 ${r.diff?.length || 0} 项；确认后才写入` : `已发布版本 ${r.current_version || ''}`) }
  })
  const capabilities = Object.values(result?.capabilities || result?.state?.capabilities || {})
  const task = result?.task || result?.next_task
  return <details className="capability-panel" open={!!result}>
    <summary>从目标生成可调整的能力地图</summary>
    <div className="goal-sheet">
      {!result && <>
        {maps.map(m=><button key={m.id} className="goal-row" disabled={busy} onClick={()=>run(async()=>{
          const saved = await call<Result>('lf_capability_status',{goal_id:m.id})
          setMapId(m.id); setResult(saved)
        })}>继续地图 · {m.title}</button>)}
        <div className="row-gap"><input className="lf-input" aria-label="已会部分" placeholder="已会部分（逗号分隔，可留空）" value={known} onChange={e => setKnown(e.target.value)} />
          <input className="lf-input" aria-label="可用材料" placeholder="可用材料（逗号分隔，可留空）" value={materials} onChange={e => setMaterials(e.target.value)} />
          <input className="lf-input" aria-label="分钟预算" type="number" min={1} max={480} value={minutes} onChange={e => setMinutes(Number(e.target.value))} /></div>
        <input className="lf-input" aria-label="成功标准" placeholder="成功标准（留空则根据目标生成，可稍后修改）" value={criterion} onChange={e => setCriterion(e.target.value)} />
        <button className="lf-btn lf-btn-primary" disabled={busy || !goal.trim()} onClick={start}>生成首项任务与能力地图</button>
      </>}
      {error && <p role="alert" className="lf-inline-error">{error}</p>}
      {message && <p role="status" className="lf-inline-note">{message}</p>}
      {result && <>
        {task ? <article className="resume"><small>立即执行 · {task.capability}</small><strong>{task.action}</strong>
          <span>完成标准：{task.completion_criterion}</span><span>选择原因：{task.reason}</span></article> : <p>{result.reason || result.status}</p>}
        <button className="link-btn" disabled={busy} onClick={clear}>返回地图列表</button>
        <h3>能力分支与证据</h3>
        <textarea aria-label="本次自查" disabled={busy} value={observation} maxLength={2000} placeholder="先写下你做了什么、看到了什么，再为对应能力记录自查结果。" onChange={e=>setObservation(e.target.value)}/>
        {capabilities.map(c => <div className="goal-row" key={c.id}><span>{c.name} · {c.status}</span><span>
          <button className="link-btn" disabled={busy || !observation.trim()} onClick={() => record(c.id, true)}>自查通过</button>
          <button className="link-btn" disabled={busy || !observation.trim()} onClick={() => record(c.id, false)}>自查未通过</button></span></div>)}
        <details><summary>调整标准、结构、先修或材料</summary>
          <div className="row-gap"><select className="lf-input" aria-label="能力地图操作" value={action} onChange={e => setAction(e.target.value)}>
            {[['revise_criterion', '修改成功标准'], ['skip_known', '跳过已会部分'], ['split', '拆分能力'], ['merge', '合并能力'],
              ['add_prerequisite', '补充先修'], ['pause', '暂停'], ['resume', '恢复'], ['revise_budget', '缩短/调整预算'],
              ['material_loss', '失去材料'], ['failed_retest', '复测失败'], ['counterexample', '新增反例']].map(([k, n]) => <option key={k} value={k}>{n}</option>)}
          </select><select className="lf-input" aria-label="目标能力" value={capability} onChange={e => setCapability(e.target.value)}>
            <option value="">整个目标/按操作需要</option>{capabilities.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select></div>
          <input className="lf-input" aria-label="操作值" placeholder="新标准、先修 ID、分钟，或 JSON 列表/对象" value={value} onChange={e => setValue(e.target.value)} />
          <button className="lf-btn lf-btn-soft" disabled={busy} onClick={edit}>预览影响并保存调整</button>
        </details>
        <details><summary>提升为可复用学科包</summary>
          <p className="lf-muted">只有当前实际练习通过的能力可进入包；公开导出会移除个人作答、作品和偏好。</p>
          <div className="row-gap"><input className="lf-input" aria-label="学科包编号" value={packId} onChange={e => setPackId(e.target.value)} />
            <button className="lf-btn lf-btn-soft" disabled={busy} onClick={() => pack('preview')}>预览差异</button>
            <button className="lf-btn lf-btn-primary" disabled={busy} onClick={() => pack('promote')}>发布</button>
            <button className="link-btn" disabled={busy} onClick={() => pack('export')}>导出公开包</button></div>
        </details>
        <button className="link-btn" disabled={busy} onClick={() => run(refresh)}>刷新能力与证据</button>
      </>}
    </div>
  </details>
}
