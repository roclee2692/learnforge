import { useEffect, useRef, useState } from 'react'
import { request, uid } from '../lib/api'
import { useStudio } from '../state/studio'
import { CapabilityPanel } from './CapabilityPanel'
import { saveDraft } from '../lib/storage'
import './goals.css'

type Summary = { id: string; goal: string; revision: number; total: number; self_check?: {feedback:string}; next: string }
type Goal = Summary & {
  retest_of?: string; source: string; steps: string[]; strategy: string
  method: { name: string; reason: string; limits?: string; skill_id: string; version: number; evidence_refs?: string[] }
  history: { task: string; note: string; at: string }[]
}
const methods = [
  ['try', '先自己试', '找出第一个卡点'],
  ['compare', '对比两个例子', '分清相似概念'],
  ['example', '跟着示例做', '逐步撤去提示'],
]
async function call<T>(op: string, args: object) {
  const r = await request<{data:T}>('/api/call', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:'lf_goal_' + op, arguments:args})})
  return r.data
}
const goalParam = () => new URLSearchParams(location.search).get('goal') || ''

export function GoalsView() {
  const { sendMessage, mode, newSession, streaming, overview } = useStudio()
  const [hint, setHint] = useState(false)
  const [maps,setMaps] = useState<{id:string;title:string}[]>([])
  const [rows, setRows] = useState<Summary[]>([])
  const [goal, setGoal] = useState<Goal>()
  const [title, setTitle] = useState('')
  const [task, setTask] = useState('')
  const [pack, setPack] = useState('')
  const [bottleneck, setBottleneck] = useState('')
  const [source, setSource] = useState('')
  const [equipment,setEquipment] = useState('phone')
  const photo = /摄影|拍照|人像|静物|纹理|窗边|反光|曝光|机位|photography/i.test(title) && !pack
  const [strategy, setStrategy] = useState('try')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [workspace, setWorkspace] = useState('')
  const lock = useRef(false)
  const startId = useRef(uid('goal'))
  const refresh = async () => {
    const list = await call<{goals:Summary[];workspace:string;maps:{id:string;title:string}[]}>('list', {})
    setMaps(list.maps || [])
    setRows(list.goals)
    setWorkspace(list.workspace)
  }
  const show = (item?: Goal) => {
    setHint(false)
    setGoal(item)
    const url = new URL(location.href)
    if (item) url.searchParams.set('goal', item.id)
    else url.searchParams.delete('goal')
    url.hash = ''
    window.history.replaceState(null, '', url)
    setNote(item ? localStorage.getItem('observation:' + item.id + ':' + item.revision) || '' : '')
  }
  const run = async (fn:()=>Promise<void>) => {
    if (lock.current) return
    lock.current = true
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError((e as Error).message) }
    finally { lock.current = false; setBusy(false) }
  }
  const open = (id:string) => run(async () => { show(await call<Goal>('resume',{goal_id:id})); await refresh() })
  useEffect(() => {
    if (goalParam()) void open(goalParam())
    else void run(refresh)
    const focus = () => { if (!lock.current) void run(refresh) }
    window.addEventListener('focus',focus)
    return () => window.removeEventListener('focus',focus)
  }, [])
  const start = () => run(async () => {
    const item = await call<Goal>('start', {goal:title.trim(),strategy,equipment:photo?equipment:"",task:task.trim(),pack,bottleneck:pack ? bottleneck.trim() : "",source:source.trim(),request_id:startId.current})
    startId.current = uid('goal')
    show(item); setTitle(''); setSource(''); setTask(''); setPack(''); setBottleneck(''); await refresh()
  })
  const retest = () => run(async () => {
    if (!goal) return
    const item = await call<Goal>('start',{goal:goal.goal,retest_of:goal.id,request_id:startId.current})
    startId.current=uid('goal')
    show(item); await refresh()
  })
  const save = () => run(async () => {
    if (!goal) return
    const key = 'observation:' + goal.id + ':' + goal.revision
    const next = await call<Goal>('observe',{goal_id:goal.id,revision:goal.revision,note,request_id:key})
    localStorage.removeItem(key)
    show(next); await refresh()
  })
  const recent = rows.find(r => r.next)
  const changed = goal && rows.some(r => r.id === goal.id && r.revision !== goal.revision)
  return <section className="goals">
    <header><span className="lf-eyebrow">LEARNFORGE　/　学习目标</span>
      <button className="link-btn" disabled={busy} onClick={()=>goal ? open(goal.id) : run(refresh)}>刷新进度</button>
    </header>
    {error && <p role="alert" className="lf-inline-error">{error}</p>}
    {!goal ? <>
      <h1>你想学会做什么？</h1>
      <p>从一个具体问题、一件作品，或一次练习开始。</p>
      {recent && <button className="resume" disabled={busy} onClick={()=>open(recent.id)}>
        <small>继续上次　·　已记录 {recent.revision} 步</small><strong>{recent.goal}　→</strong>
      </button>}
      <div className="goal-sheet">
        <textarea aria-label="学习目标" placeholder="例如，用手机在窗边拍一张自然光人像" maxLength={240} value={title} disabled={busy}
          onChange={e=>{setTitle(e.target.value); startId.current=uid('goal')}} />
        <div className="methods">{methods.map(([key,name,why])=><button key={key} aria-pressed={strategy===key} disabled={busy}
          onClick={()=>{setStrategy(key);startId.current=uid('goal')}}><strong>{name}</strong><small>{why}</small></button>)}</div>
        {photo && <label>手边的器材
          <select className="lf-input" aria-label="摄影器材" disabled={busy} value={equipment} onChange={e=>{setEquipment(e.target.value);startId.current=uid('goal')}}>
            <option value="eyes">只有眼睛，先观察</option><option value="phone">手机或相机</option><option value="both">手机和白纸</option>
          </select></label>}
        <details ><summary>自定第一步、原始资料与经验匹配（可选）</summary>
          <input className="lf-input" placeholder="第一步想做什么？留空自动建议" aria-label="第一步" maxLength={1000} value={task} disabled={busy} onChange={e=>{setTask(e.target.value);startId.current=uid('goal')}}/>
          <select className="lf-input" aria-label="关联学科" value={pack} disabled={busy} onChange={e=>{setPack(e.target.value);setBottleneck('');startId.current=uid('goal')}}>
            <option value="">不关联学科包</option>
            {overview?.packs.map(p=><option key={p.pack} value={p.pack}>{p.name}</option>)}
          </select>
          {pack && <><input className="lf-input" aria-label="知识点编号" placeholder="卡住的知识点编号" value={bottleneck} maxLength={160} disabled={busy} onChange={e=>{setBottleneck(e.target.value);startId.current=uid('goal')}}/>
            <small>选择对比或示例时，优先匹配学科经验。自定第一步始终优先。</small></>}
          
          <input type="url" className="lf-input" placeholder="https://" aria-label="原文链接" value={source} onChange={e=>{setSource(e.target.value);startId.current=uid('goal')}}/>
        </details>
        <footer><button className="link-btn" disabled={busy||streaming} onClick={()=>{
          const id=newSession()
          saveDraft('chat:'+id,[title.trim(),task.trim()].filter(Boolean).join('\n'))
        }}>普通对话</button>
          <button className="lf-btn lf-btn-primary" disabled={busy||!title.trim()} onClick={start}>创建练习　→</button></footer>
      </div>
      <CapabilityPanel goal={title} maps={maps} reload={refresh} />
      <h2>最近的目标</h2>
      {!rows.length && !busy && <p>试试这些起点</p>}
      {!rows.length && ['拍一张有层次的室内照片，练习摄影用光','听懂德语点餐对话，并能自己点餐','用 SQL 分析每月订单变化'].map(t=>
        <button className="goal-row" key={t} onClick={()=>{setTitle(t);startId.current=uid('goal')}}>{t}<span>选用</span></button>)}
      {rows.map(r=><button className="goal-row" key={r.id} onClick={()=>open(r.id)} disabled={busy}>{r.goal}<span>{r.revision}/{r.total}　→</span></button>)}
    </> : <>
      <button className="link-btn" disabled={busy} onClick={()=>{show();setError('')}}>← 全部目标</button>
      <h1>{goal.goal}</h1>
      <p>{goal.history[goal.history.length-1]?.task || goal.next}</p>
      <button className="lf-btn lf-btn-primary" disabled={busy||streaming} onClick={()=>{
        const last=goal.history[goal.history.length-1]
        const id=newSession()
        saveDraft('chat:'+id,[
          '请直接解释下面的问题和我的疑惑，不用追问或布置练习。',
          '学习背景：'+goal.goal,
          '问题：'+(last?.task||goal.next),
          last && '上次记录：'+last.note,
        ].filter(Boolean).join('\n'))
      }}>普通对话 · 继续聊这个问题</button>
      <p className="lf-muted">问题和最近一条记录会放进草稿，可编辑后再发送。</p>
      <details key={goal.id} open={!!goal.retest_of||!!goal.method.skill_id.match(/photo/)}>
      <summary>自己练习（可选） · 已记录 {goal.revision} / {goal.steps.length} 步</summary>
      <p>{goal.method.name} · {goal.method.reason}</p>
      <details><summary>方法依据与适用范围</summary>
        <p>{goal.method.skill_id} · 第 {goal.method.version} 版</p>
        <p>{goal.method.limits || '暂未记录适用边界。'}</p>
        <p>{goal.method.evidence_refs?.length ? '经验记录编号 '+goal.method.evidence_refs.join('、') : '当前方法没有关联个人经验记录，效果待复测。'}</p>
      </details>
      {goal.source && <a href={goal.source} target="_blank" rel="noopener noreferrer">查看原始资料 ↗（未核查）</a>}
      {goal.retest_of && goal.revision > 0 && <a href={'?goal='+goal.retest_of+'#goals'} target="_blank" rel="noopener noreferrer">对照上次记录 ↗</a>}
      <ol>{goal.steps.map((step,i)=><li key={i} aria-current={i===goal.revision?'step':undefined}>{i<goal.revision?'已记录 · ':''}{step}</li>)}</ol>
      {changed && <p role="alert">另一端已更新这项目标。请先保留当前文字，再刷新进度。</p>}
      {goal.next ? <div className="goal-sheet">
        <label htmlFor="note">第 {goal.revision+1} 步 · 记录你的观察</label>
        <textarea id="note" disabled={busy} value={note} maxLength={4000} placeholder="你尝试了什么？结果和预测有什么不同？"
          onChange={e=>{setNote(e.target.value);localStorage.setItem('observation:'+goal.id+':'+goal.revision,e.target.value)}}/>
        {hint && <p role="status">{goal.retest_of ? (goal.revision ? '对照两次记录，圈出还需提示的地方。' : '先写出成功标准，再做一个以前没见过的例子。') : goal.method.skill_id==='photo:contrast' ? ['先看物体的边缘，猜一猜阴影会落在哪边。','用“保持___不变，只改变___”记录这次实验。','选一个小细节，写下第一次和第二次的区别。','试试把粗糙的物体换成光滑的，看看原来的判断还能不能用。'][goal.revision] : goal.revision===goal.steps.length-1 ? '保留原来的成功标准，只改变一个条件。写下在哪种情况下原方法不再有效。'
          : goal.revision===1 ? '盖住上一步的笔记，先从记忆写出最关键的一步，再对照检查。'
          : goal.strategy==='compare' ? '把两次尝试并排记录。先写唯一改变的条件，再写看得见的差异。'
          : goal.strategy==='example' ? '先找出示例里最意外的一步。省掉这一步，结果会怎样？'
          : '先做一个两分钟能完成的小版本。停下来时，写出你还缺的第一条信息。'}</p>}
        <footer><button className="link-btn" disabled={streaming} onClick={()=>{
          if (mode!=='api') { setHint(!hint); return }
          newSession()
          void sendMessage('我想学会'+goal.goal+'。请只帮我完成当前步骤，先给一条提示：'+goal.next)
        }}>{mode==='api'?'请模型提示':hint?'收起提示':'给我一点提示'}</button>
          <button className="lf-btn lf-btn-primary" disabled={busy||changed||!note.trim()} onClick={save}>保存并继续</button></footer>
      </div> : <div className="goal-sheet"><strong>本轮记录完成 · 待独立复测</strong>
        <p>{goal.self_check?.feedback || '这些是你的观察，尚未验证掌握程度。'}</p>
        <button className="lf-btn lf-btn-primary" disabled={busy} onClick={retest}>用新例子再练一次</button></div>}
      </details>
      <h2>学习记录</h2>
      <small>保存记录只表示尝试过，不代表答对或掌握。</small>
      {goal.history.map((h,i)=><article key={i}><small>{h.at}　{h.task}</small><p>{h.note}</p></article>)}
      <a download="LearnForge-goal.json" href={'data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(goal,null,2))}>导出目标与记录</a>
    </>}
    <p className="lf-muted">本机学习库 {workspace} · 观察记录不计入考试成绩</p>
  </section>
}
