import {useEffect,useRef,useState} from 'react'
import {useStudio} from '../state/studio'
import {request} from '../lib/api'
import {getSeed,stageLens} from '../lib/lensSeed'
import {activeConfig,activeProvider,deepSeekHeaders,showProvider} from '../lib/deepseek'
import './lenses.css'

type Case={place:string,title:string,roles:string[],stakes:string[],events:string[],scene:string,source?:string,book?:string,motif?:string,step?:string,example?:string,voices?:string[][]}
type Page={id:number,parent:number,case:number,actor:number,round:number,roles:string[],scene:string,action:string,event:string,link:string,ref:number,voices:string[][],model:string}
type Data={rev:number,catalog:Case[],archive:Pick<Page,'id'|'case'|'round'|'action'>[],path?:Page[]}

function Voices({roles,lines}:{roles:string[],lines:string[][]}){
 return <div className="voices">{lines.map(([voice,blind],i)=><article key={i}>
 <b>{roles[i]}</b><p>{voice}</p><small>我的局限与疑问</small><div>{blind}</div></article>)}</div>
}
function Print({i}:{i:number}){
 return <svg viewBox="0 0 240 64" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
 <rect width="240" height="64" fill={['#47776e','#384365','#705047','#466378'][i]}/>
 <circle cx={[173,76,202,119][i]} cy="27" r="17" fill="#ffe0aa"/>
 <path fill="#ffffff35" d="M0 52L68 16l52 27 35-15 85 31v5H0"/>
 <path fill="#101a2e80" d="M0 39Q60 67 122 45T240 35v29H0"/>
 <g stroke="#fff1ce" fill="none" strokeWidth="1.5"><path d={[
 'M0 50q85 12 144 2t96 1M69 37l11-4 10 4v13H69zM80 33V17m-6 5h12M120 59h45',
 'M140 56l12-23 12 23m-12-23-16 3-2-5 34-15 5 11-21 6M32 12v6m-3-3h6m170 8v6m-3-3h6',
 'M79 55V23h72v32H79m0-32 8-10h56l8 10m-60 9h24v14H91zm35 23V32h14v23M54 4l-6 10m-9 12-6 10m146-23-6 10m50 13-6 10',
 'M89 25q14-4 30 7 16-11 30-7v25q-16-4-30 6-14-10-30-6zM119 32v24m37-41 3-7 3 7 7 3-7 3-3 7-3-7-7-3z'
 ][i]}/></g></svg>
}
export function Lenses(){
 const {setView,remoteModel,cycleTheme}=useStudio()
 const [data,set]=useState<Data>(),[scene,edit]=useState(getSeed),[ci,choose]=useState(scene?3:0)
 const [names,rename]=useState(['我','同行者','旁观者']),[actor,pick]=useState(0),[action,write]=useState('')
 const [error,warn]=useState(''),[busy,lock]=useState(false),pending=useRef(false)
 const box=useRef<HTMLDivElement>(null)
 const path=data?.path||[],last=path[path.length-1],c=data?.catalog[ci]
 function reset(i:number){
  choose(i);pick(0);write('');warn('');set(d=>d&&({...d,path:[]}))
 }
 async function send(op:string,parent=0){
  if(pending.current)return
  pending.current=true;lock(true);warn('')
  const live=op==='play',ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),115000)
  try{
   const res=await request<Data>('/api/lenses',{method:'POST',signal:ctrl.signal,headers:live?deepSeekHeaders():{'Content-Type':'application/json'},
    body:JSON.stringify({op,parent,...(live?{rev:data?.rev,case:ci,actor,action,...(ci===3&&!parent?{roles:names,scene}:{}),provider:activeProvider(),config:activeConfig(),model:remoteModel}:{})})})
   if(op==='list'&&data){set({...res,path});return}
   set(res)
   const first=res.path?.[0]
   if(first){
    choose(first.case)
    if(first.case===3){edit(first.scene);rename(first.roles)}
   }
   write('');pick(0)
   if(box.current)box.current.scrollTop=0
  }catch(e){warn((e as Error).message)}finally{pending.current=false;lock(false);clearTimeout(timer)}
 }
 useEffect(()=>{stageLens('');void send('list')},[])
 const roles=last?.roles||(ci===3?names:c?.roles)||[]
 return <div className="lens" ref={box}>
 <header><button disabled={busy} onClick={()=>setView('explore')}>← 探索台</button>
 <button disabled={busy} onClick={()=>setView('life')}>平行人生</button>
 <button onClick={cycleTheme}>切换主题</button><button className="connect" disabled={busy} onClick={showProvider}>{remoteModel?'● AI 已连接':'连接 API'}</button></header>
 <div className="lens-body">
 <div className="lens-row"><h1>换位 <span>一件事，三种视角</span></h1>
 <select aria-label="重读档案" disabled={busy||!data?.archive.length} value="" onChange={e=>void send('read',Number(e.target.value))}>
 <option value="" disabled>重读档案 · {data?.archive.length||0}</option>
 {data?.archive.slice().reverse().map(m=><option key={m.id} value={m.id}>#{m.id} {data.catalog[m.case].title} · 第{m.round}幕 · {m.action.slice(0,16)}</option>)}</select></div>
 <div className="lens-cases">{data?.catalog.map((item,i)=><button key={i} disabled={busy} aria-pressed={i===ci} onClick={()=>{if(i!==ci)reset(i)}}>
 <Print i={i}/><small>{item.place}</small><b>{item.title}</b></button>)}</div>
 {c&&<section key={ci+'-'+(last?.id||0)}>
 {last?<><div className="lens-row"><b>回到这一刻，另走一条路</b>
 <button disabled={busy} onClick={()=>reset(ci)}>开局</button>{path.map(m=><button key={m.id} disabled={busy||m===last} onClick={()=>void send('read',m.id)}>第{m.round}幕</button>)}</div>
 <details><summary>当初的处境与选择</summary>{last.scene}{path.map(m=><p key={m.id}>{m.round} · {roles[m.actor]}　{m.action}</p>)}</details>
 <h2>第{last.round}幕 · {roles[last.actor]}</h2><blockquote>{last.action}</blockquote>
 <b>共同经历</b><p>{last.event}</p>
 <details open><summary>{last.ref?'从第'+last.ref+'幕延续下来':'从开局延续下来'} · 模型推演</summary>
 {last.ref>0&&<blockquote>{path[last.ref-1].action}</blockquote>}{last.link}</details>
 <h3>他们可能这样想</h3><Voices roles={roles} lines={last.voices}/><small>{last.model} · 虚构视角，真实想法仍需问本人</small>
 </>:ci===3?<><h2>写一件让你想听听另一方怎么说的事</h2>
 <textarea disabled={busy} aria-label="背景" maxLength={1200} value={scene} placeholder="发生了什么？哪些条件无法改变？" onChange={e=>edit(e.target.value)}/>
 <div className="voices">{names.map((v,i)=><input disabled={busy} key={i} aria-label={'身份'+(i+1)} value={v} maxLength={24} onChange={e=>rename(names.map((x,j)=>i===j?e.target.value:x))}/>)}</div>
 <small>可改写背景和三个身份。请隐去真人信息，点击推演才会发送给已连接的模型。{scene.length}/1200</small>
 </>:<><p className="opening">{c.scene}</p>
 <details><summary>先读一版 · 离线示例</summary><blockquote>{roles[0]}　{c.example}</blockquote><Voices roles={roles} lines={c.voices!}/></details></>}
 {path.length<3?<><h2>第{path.length+1}幕　{c.events[path.length]}</h2>
 <div className="lens-row actors"><b>这一幕，我是</b>{roles.map((v,i)=><button key={i} aria-pressed={actor===i} disabled={busy} onClick={()=>pick(i)}>{v||'身份'+(i+1)}</button>)}</div>
 <p>{c.stakes[actor]}</p>
 <textarea disabled={busy} className="act" value={action} onChange={e=>write(e.target.value)} maxLength={700} placeholder="我会说什么，做什么？也可以选择不行动。"/>
 <div className="lens-row"><small>每幕可换人 · 推演后自动存档 · 共三幕</small>
 <button className="play" disabled={busy||!!remoteModel&&(!action.trim()||ci===3&&(!scene.trim()||scene.length>1200||names.some(n=>!n.trim())||new Set(names.map(n=>n.trim())).size!==3))} onClick={()=>remoteModel?void send('play',last?.id||0):showProvider()}>{busy?'正在推演…':remoteModel?'推演这一幕 →':'连接 AI 开始推演 ↗'}</button></div></>:<h2>三幕落下。再回头看，谁承担了当初没看见的代价？</h2>}
 {c.book&&<details open={path.length===3}><summary>回到经典 · {c.book}</summary><p>{c.motif}</p><b>换个角度试试</b>　{c.step}　<a href={c.source} target="_blank" rel="noreferrer">读原文 ↗</a><p>现代情境为虚构改编，文学类比仅供参考。</p></details>}
 </section>}
 {error&&<div role="alert">{error} <button onClick={()=>void send('list')}>刷新档案</button></div>}
 </div></div>
}
