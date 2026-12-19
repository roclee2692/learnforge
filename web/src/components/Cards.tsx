import {useEffect, useLayoutEffect, useRef, useState} from 'react'
import {useStudio} from '../state/studio'
import {request, type ApiError} from '../lib/api'
import {activeConfig, activeProvider, deepSeekHeaders, showProvider} from '../lib/deepseek'
import type {ThemePref} from '../lib/storage'
import type {CardsAction, CardsItem, CardsKind, CardsSheet} from '../protocol/types'
import './cards.css'

const kinds: Record<CardsKind, string> = {single:'单选题', multi:'多选题', fill:'填空题', open:'主观题'}
const themeLabels: Record<ThemePref, string> = {system:'跟随系统', light:'浅色', dark:'深色'}
const validKinds = new Set<CardsKind>(['single', 'multi', 'fill', 'open'])

const answered = (row: unknown): boolean =>
  Array.isArray(row) && row.some(s => typeof s === 'string' && s.trim().length > 0)

function correct(item: CardsItem, answer: string[]) {
  const row = Array.isArray(answer) ? answer : []
  if (item.kind === 'fill') return Boolean(item.key?.some(k => k.toLowerCase() === row[0]?.trim().toLowerCase()))
  return Boolean(item.key?.length === row.length && item.key.every(k => row.includes(k)))
}

function normalizeSheet(raw: unknown): CardsSheet {
  const obj = raw && typeof raw === 'object' ? raw as Record<string, unknown> : {}
  const rawItems = Array.isArray(obj.items) ? obj.items : []
  const items: CardsItem[] = rawItems.map((entry) => {
    const it = entry && typeof entry === 'object' ? entry as Record<string, unknown> : {}
    const kind: CardsKind = typeof it.kind === 'string' && validKinds.has(it.kind as CardsKind)
      ? it.kind as CardsKind
      : 'open'
    return {
      kind,
      q: typeof it.q === 'string' ? it.q : '',
      options: Array.isArray(it.options) ? it.options.map(v => String(v ?? '')) : undefined,
      key: Array.isArray(it.key) ? it.key.map(v => String(v ?? '')) : undefined,
      why: typeof it.why === 'string' ? it.why : undefined,
    }
  })
  const rawAnswers = Array.isArray(obj.answers) ? obj.answers : []
  const answers: string[][] = Array.from({length: items.length}, (_, i) => {
    const row = rawAnswers[i]
    return Array.isArray(row) ? row.map(v => (typeof v === 'string' ? v : String(v ?? ''))) : []
  })
  let feedback: CardsSheet['feedback'] = undefined
  if (obj.feedback && typeof obj.feedback === 'object') {
    const fb = obj.feedback as Record<string, unknown>
    const rawSegments = Array.isArray(fb.segments) ? fb.segments : []
    feedback = {
      segments: rawSegments.map((seg) => {
        const s = seg && typeof seg === 'object' ? seg as Record<string, unknown> : {}
        return {
          original: typeof s.original === 'string' ? s.original : '',
          replacement: typeof s.replacement === 'string' ? s.replacement : '',
          reason: typeof s.reason === 'string' ? s.reason : '',
        }
      }),
      summary: typeof fb.summary === 'string' ? fb.summary : '',
    }
  }
  return {
    rev: typeof obj.rev === 'number' && Number.isFinite(obj.rev) ? obj.rev : 0,
    items,
    answers,
    submitted: Boolean(obj.submitted),
    score: typeof obj.score === 'number' && Number.isFinite(obj.score) ? obj.score : undefined,
    gold: typeof obj.gold === 'string' ? obj.gold : undefined,
    feedback,
  }
}

export function Cards(){
  const {setView,cycleTheme,theme,remoteModel}=useStudio()
  const [sheet,setSheet]=useState<CardsSheet>()
  const [index,select]=useState(0)
  const [error,setError]=useState('')
  const [errorStatus,setErrorStatus]=useState<number|undefined>(undefined)
  const [saveFailed,setSaveFailed]=useState(false)
  const [busy,lock]=useState<CardsAction>()
  const [dirty,mark]=useState(false)
  const box=useRef<HTMLDivElement>(null)
  const question=useRef<HTMLHeadingElement>(null)
  const navigationFocus=useRef<HTMLButtonElement|null>(null)
  const latest=useRef<CardsSheet|undefined>(undefined)
  const saving=useRef<Promise<boolean>|undefined>(undefined)
  const timer=useRef<number|undefined>(undefined)
  const unsaved=useRef(false)
  const pending=useRef(false)
  const alive=useRef(true)
  const opSeq=useRef(0)
  const inflight=useRef<Set<{ctrl:AbortController,timeout:number}>>(new Set())

  function warn(message:string,status?:number){
    if(!alive.current)return
    setError(message)
    setErrorStatus(message?status:undefined)
  }
  function reportError(e:unknown){
    const err=e as ApiError
    warn(err?.message||'请求失败，请重试。',err?.status)
  }
  function jump(i:number,source?:HTMLButtonElement){
    navigationFocus.current=source===document.activeElement?source:null
    select(i)
    if(box.current) box.current.scrollTop=0
  }
  useLayoutEffect(()=>{
    const source=navigationFocus.current
    navigationFocus.current=null
    // A boundary disables the focused navigation button during this commit.
    if(source?.disabled)question.current?.focus()
  },[index])
  function changeDirty(value:boolean){
    unsaved.current=value
    if(alive.current){
      mark(value)
      if(!value)setSaveFailed(false)
    }
  }
  async function post(op:CardsAction){
    const live=op==='review'
    const ctrl=new AbortController()
    const timeout=window.setTimeout(()=>ctrl.abort(),live?115000:20000)
    const entry={ctrl,timeout}
    if(op!=='save')inflight.current.add(entry)
    try {
      return await request<unknown>('/api/cards',{
        method:'POST',signal:ctrl.signal,keepalive:op==='save',
        headers:live?deepSeekHeaders():{'Content-Type':'application/json'},
        body:JSON.stringify({op,rev:latest.current?.rev,
          ...((op==='save'||op==='submit')?{answers:latest.current?.answers}:{}),
          ...(live?{provider:activeProvider(),config:activeConfig(),model:remoteModel}:{})})
      })
    } finally {
      window.clearTimeout(timeout)
      inflight.current.delete(entry)
    }
  }
  // Coalesce edits during each request. Only advance the revision on save.
  function flush():Promise<boolean>{
    window.clearTimeout(timer.current)
    if(saving.current) return saving.current
    if(!unsaved.current) return Promise.resolve(true)
    warn('')
    if(alive.current)setSaveFailed(false)
    saving.current=(async()=>{
      try {
        while(unsaved.current && latest.current){
          const seq=opSeq.current
          const sent=latest.current.answers
          const saved=await post('save') as Partial<CardsSheet>|null
          if(opSeq.current!==seq) break
          if(latest.current && typeof saved?.rev==='number' && Number.isFinite(saved.rev)){
            latest.current={...latest.current,rev:saved.rev}
          }
          if(latest.current?.answers===sent) changeDirty(false)
        }
        return true
      } catch(e){
        if(alive.current)setSaveFailed(true)
        reportError(e)
        return false
      }
      finally {saving.current=undefined}
    })()
    return saving.current
  }
  async function act(op:Exclude<CardsAction,'save'>|'leave'){
    if(pending.current)return
    const seq=++opSeq.current
    pending.current=true
    lock(op==='leave'?'save':op)
    warn('')
    try{
      if(op!=='read'&&!await flush()){
        if(op==='leave'&&alive.current&&window.confirm('暂存失败，是否放弃未保存的更改并返回探索台？')){
          window.clearTimeout(timer.current)
          changeDirty(false)
          setView('explore')
        }
        return
      }
      if(!alive.current||opSeq.current!==seq)return
      if(op==='leave'){setView('explore');return}
      const result=normalizeSheet(await post(op))
      if(!alive.current||opSeq.current!==seq)return
      latest.current=result
      setSheet(result)
      if(op!=='review')jump(0)
      else select(cur=>result.items.length?Math.min(cur,result.items.length-1):0)
    }catch(e){
      if(!alive.current||opSeq.current!==seq)return
      reportError(e)
    }
    finally{
      if(opSeq.current===seq){
        pending.current=false
        if(alive.current)lock(undefined)
      }
    }
  }
  function reload(){
    window.clearTimeout(timer.current)
    changeDirty(false)
    void act('read')
  }
  useEffect(()=>{
    alive.current=true
    void act('read')
    function protect(e:BeforeUnloadEvent){
      if(unsaved.current){void flush();e.preventDefault();e.returnValue=true}
    }
    function hide(){if(document.hidden)void flush()}
    window.addEventListener('beforeunload',protect)
    document.addEventListener('visibilitychange',hide)
    return ()=>{
      alive.current=false
      opSeq.current+=1
      pending.current=false
      window.clearTimeout(timer.current)
      for(const entry of inflight.current){
        window.clearTimeout(entry.timeout)
        entry.ctrl.abort()
      }
      inflight.current.clear()
      window.removeEventListener('beforeunload',protect)
      document.removeEventListener('visibilitychange',hide)
      if(unsaved.current)void flush()
    }
  },[])
  function edit(row:string[]){
    const current=latest.current
    if(!current||current.submitted||pending.current)return
    latest.current={...current,answers:current.answers.map((a,i)=>i===index?row:a)}
    setSheet(latest.current)
    setSaveFailed(false)
    changeDirty(true)
    warn('')
    window.clearTimeout(timer.current)
    timer.current=window.setTimeout(flush,350)
  }
  const item=sheet?.items[index]
  const answer=sheet?.answers[index]||[]
  const done=sheet?.submitted
  const count=sheet?.answers.filter(answered).length||0
  const total=sheet?.items.length||0
  const open=item?.kind==='open'
  const feedback=sheet?.feedback
  const aiReady=Boolean(remoteModel&&activeProvider())
  const themeLabel=themeLabels[theme]
  const verdict=(i:number)=> sheet && done && sheet.items[i] && sheet.items[i].kind!=='open'
    ? correct(sheet.items[i],sheet.answers[i])?'right':'wrong' : ''
  return <div className="cards-page" ref={box}>
    <header>
      <button type="button" disabled={!!busy} onClick={()=>void act('leave')}>← 探索台</button>
      <button type="button" onClick={cycleTheme} title={`切换主题（当前：${themeLabel}）`} aria-label={`主题：${themeLabel}，点击切换主题`}>主题：{themeLabel}</button>
      <button type="button" onClick={showProvider}>{aiReady?'● AI 已连接':'连接 API'}</button>
    </header>
    <main className="cards-body">
      <div className="cards-row">
        <div><small>英语语法练习</small><h1>互动答题卡</h1></div>
        <div className="cards-status" role="status">{busy==='review'?'批改中…':busy?'处理中…':done?'已交卷':dirty?(error||saveFailed)?'未保存':'暂存中…':sheet?'已暂存':''}</div>
      </div>
      {sheet && item && <>
        <div className="cards-row">
          {done?<strong className="cards-score">客观题 {sheet.score} / {sheet.items.filter(q=>q.kind!=='open').length}</strong>
            :<span>已答 {count} / {total}</span>}
          <nav aria-label="切换题目" className="cards-index">{sheet.items.map((q,i)=>
            <button type="button" key={i} aria-current={index===i?'step':undefined} onClick={()=>jump(i)}
              className={verdict(i)||(answered(sheet.answers[i])?'answered':'')}
              aria-label={`第 ${i+1} 题 · ${kinds[q.kind]} · ${verdict(i)==='right'?'正确':verdict(i)==='wrong'?'错误':answered(sheet.answers[i])?'已答':'未答'}`}>
              {i+1}{verdict(i)==='right'?' ✓':verdict(i)==='wrong'?' ×':''}</button>)}</nav>
        </div>
        <section>
          <small>第 {index+1} 题　/　{kinds[item.kind]}</small>
          <h2 id="cards-question" ref={question} tabIndex={-1}>{item.q}</h2>
          {item.options?.map((text,i)=>{
            const letter=String.fromCharCode(65+i)
            const picked=answer.includes(letter)
            const right=done&&item.key?.includes(letter)
            return <button type="button" key={letter} data-letter={letter} aria-pressed={picked} disabled={done||!!busy}
              className={'cards-option '+(right?'right':picked?done?'wrong':'answered':'')}
              onClick={()=>edit(item.kind==='multi'?picked?answer.filter(a=>a!==letter):[...answer,letter].sort():[letter])}>
              <b>{letter}</b><span>{text}</span><strong>{right?picked?'✓ 已选':'✓ 正解':picked?done?'× 已选':'✓':''}</strong>
            </button>
          })}
          {item.kind==='fill'&&<input className={'cards-fill '+verdict(index)} aria-labelledby="cards-question" readOnly={done||!!busy}
            placeholder="填写答案" maxLength={100} value={answer[0]||''} onChange={e=>edit(e.target.value?[e.target.value]:[])}/>}
          {open&&<textarea className="cards-open" aria-labelledby="cards-question" readOnly={done||!!busy}
            placeholder="写下你的英文回答…" maxLength={1000} value={answer[0]||''} onChange={e=>edit(e.target.value?[e.target.value]:[])}/>}
          {done&&<div className="cards-explanation">
            {open?<strong>参考答案</strong>:<strong className={verdict(index)}>{!answered(answer)?'未作答':correct(item,answer)?'回答正确':'回答有误'}　正确答案 {item.key?.join('、')}</strong>}
            {open&&<p>{sheet.gold}</p>}
            {item.why&&<p>解析　{item.why}</p>}
            {open&&answered(answer)&&!feedback&&<button type="button" className="cards-review" disabled={!!busy}
              onClick={()=>aiReady?void act('review'):showProvider()}>{aiReady?'将本题和回答发送给已连接模型批改':'连接模型后可选批改'}</button>}
            {open&&feedback&&<div className="cards-feedback"><strong>AI 批改</strong>
              {feedback.segments.map((s,i)=><p key={i}><del>{s.original}</del> {s.replacement?<ins>{s.replacement}</ins>:<ins className="cards-del-note">（删去）</ins>}<br/>{s.reason}</p>)}
              <p>{feedback.summary}</p></div>}
          </div>}
          <footer>
            <button type="button" disabled={!index} onClick={e=>jump(index-1,e.currentTarget)}>上一题</button>
            <button type="button" className="cards-next" disabled={index===total-1} onClick={e=>jump(index+1,e.currentTarget)}>下一题</button>
            {done?<button type="button" className="cards-reset" disabled={!!busy} onClick={()=>void act('reset')}>重新作答</button>
              :<button type="button" className="cards-submit" disabled={!!busy} onClick={()=>{
                if(count===total||window.confirm('还有 '+(total-count)+' 题未答，确定交卷？'))void act('submit')
              }}>交卷</button>}
          </footer>
        </section>
        <small>{done?'主观题单独点评，不计入客观题分数。重新作答会保留本次记录。':'自动暂存到本地服务。交卷后查看解析，主观题可自行选择 AI 批改。'}</small>
      </>}
      {error&&<div role="alert" className="cards-alert">
        <span>{error}</span>
        <span className="cards-alert-actions">
          {(!sheet||(dirty&&errorStatus!==409))&&<button type="button" disabled={!!busy} onClick={()=>sheet?void flush():void act('read')}>重试</button>}
          {sheet&&<button type="button" disabled={!!busy} onClick={reload}>重新载入</button>}
          {sheet&&<button type="button" onClick={()=>warn('')}>关闭</button>}
        </span>
      </div>}
    </main>
  </div>
}
