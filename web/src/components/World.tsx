import {useEffect,useRef,useState} from 'react'
import {useStudio} from '../state/studio'
import {request} from '../lib/api'
import {activeConfig,activeProvider,deepSeekHeaders,showProvider} from '../lib/deepseek'
import './world.css'

type Branch={id:number,parent:number,depth:number,label:string,state:number[],end:string}
type RecordRow={date:string,title:string,story:string,note:string,delta:number[]}
type Frame={rev:number,active:number,branches:Branch[],state:number[],names:string[],log:RecordRow[],end:string,
 roles:string[],chat:{q:string,who:string,answer:string}[],dates:string[],date:string,title:string,
 background:string[],scene:string,fact:string,url:string,opts:string[][],brief:string[],skill:string,
 review:{history:string,url:string,card:{title:string,limits:string,source:string,step:string,skill_id:string,version:number,level:string}}[]}

function Phone(){
 return <svg className="handset" aria-hidden="true" viewBox="0 0 280 210" fill="none">
 <g transform="translate(147 111) rotate(24) skewY(-9)" stroke="currentColor" strokeWidth="1.25">
 {[12,6,0].map(x=><rect key={x} x={-53+x} y={-109+x} width="106" height="218" rx="21" fill="#1639ac"/>)}
 <rect x="-46" y="-87" width="92" height="106" rx="5" fill="#4464d1"/>
 <path d="M-45 -5L-11 -60L4 -28L12 -38L46 8M-46 -1H46M-46 -12H46M-46 -23H46M-46 -34H46M-46 -45H46M-46 -56H46M-46 -67H46" opacity=".65"/>
 <rect x="-12" y="-98" rx="2" width="24" height="3"/>
 <rect x="-13" y="24" width="26" height="19" rx="6"/><path d="M-42 29h22m40 0h22M-42 38h22m40 0h22"/>
 {Array.from({length:12},(_,i)=><rect key={i} x={-43+(i%3)*30} y={49+13*Math.floor(i/3)} width="26" height="9" rx="4"/>)}
 </g></svg>
}
const diff=(v:number)=>v>0?'+'+v:String(v)
export function World(){
 const {setView,remoteModel,theme,cycleTheme}=useStudio()
 const [w,set]=useState<Frame>(),[err,error]=useState(''),[busy,lock]=useState('')
 const [pick,select]=useState(-1),[note,write]=useState(''),[q,ask]=useState(''),[role,hire]=useState(0)
 const [compare,pin]=useState(-1),[archive,expand]=useState(false)
 const top=useRef<HTMLDivElement>(null)
 async function act(op:string,id?:number){
  if(busy)return
  lock(op);error('')
  const ai=op==='ask',ctrl=new AbortController()
  const timeout=setTimeout(()=>ctrl.abort(),112000)
  try{
   const frame=await request<Frame>('/api/world',{method:'POST',signal:ctrl.signal,
    headers:ai?deepSeekHeaders():{'Content-Type':'application/json'},
    body:JSON.stringify({op,id,rev:w?.rev,...(ai?{q,role,provider:activeProvider(),config:activeConfig(),model:remoteModel}:op==='choose'?{pick,note}:{})})})
   set(frame)
   if(ai)ask('')
   else{
    if(op==='switch'&&w)pin(w.active)
    select(-1);write('');ask('');hire(0);expand(false)
    if(top.current)top.current.scrollTop=0
   }
  }catch(e){error((e as Error).message)}finally{clearTimeout(timeout);lock('')}
 }
 useEffect(()=>{void act('read')},[])
 const i=w?.log.length||0,last=w?.log[i-1],other=w?.branches[compare]
 const route:number[]=[]
 if(w)for(let j=w.active;j>=0;j=w.branches[j].parent)route.unshift(j)
 return <div className="pw" ref={top}>
 <header><button disabled={!!busy} onClick={()=>setView('explore')}>←　探索台</button><b>LearnForge　/　平行世界</b>
 <div><button className="theme-toggle" onClick={cycleTheme} title="切换主题">{theme==='system'?'跟随系统':theme==='dark'?'暗色':'浅色'}</button><button disabled={!!busy} className="plug" onClick={showProvider}>{remoteModel?'● 已连接 AI':'连接 API'}</button></div></header>
 <main>
 {err&&<div role="alert">{err}　<button onClick={()=>act('read')}>重新读取</button></div>}
 {!w&&!err&&<p>读取世界…</p>}
 {w&&<>
 <div className="strip"><span>01　/　诺基亚　·　CEO 模拟</span><button className="archive" onClick={()=>expand(!archive)}>{archive?'收起':'分支档案'}　{w.branches.length} ↗</button></div>
 {archive&&<section className="paths"><b>从任一节点继续，原路线会保留</b><p>点击节点回到决策后。选择「对比」可将该节点固定在右侧指标旁。</p>
 {w.branches.map(b=><div key={b.id}><button disabled={!!busy||b.id===w.active} onClick={()=>act('switch',b.id)}>#{b.id}　{b.depth?('来自 #'+b.parent+' · '+w.dates[b.depth-1]):''}　{b.label} {b.id===w.active?' · 当前':''} {b.end}</button>
 <button onClick={()=>pin(b.id)}>对比 #{b.id}</button></div>)}</section>}
 <div className="pw-grid"><article key={w.active}>
 <div className="cover"><div><small>ESPOO　/　FINLAND　　 {w.end?'DEBRIEF':('0'+(i+1)+'　/　05')}</small>
 <h1>{w.end?'平行结局':w.date}</h1><h2>{w.end||w.title}</h2></div><Phone/></div>
 <div className="copy">
 {last&&<div className="result" role="status"><b>{last.date}　·　{last.title}　/　模拟后果</b><p>{last.story}</p>
 <small>本轮净变化　{last.delta.map((v,k)=>v?w.names[k]+' '+diff(v):'').filter(Boolean).join('　')}</small></div>}
 {!w.end?<><p className="scene">{w.scene}</p>
 <div className="dossier"><small>董事会材料　 /　 情境模拟</small>{w.background.map((item,k)=><p key={k}><b>{k===w.background.length-1?'今天要决定':k===0?'前因':k===1?'测试报告':'合作条件'}</b>　{item}</p>)}</div>
 <p className="wire">{w.url&&<a href={w.url} target="_blank" rel="noreferrer">当年公告 ↗　</a>}{w.fact}</p>
 <div className="decisions">{w.opts.map(([t,d],k)=><button key={k} aria-pressed={pick===k} disabled={!!busy} onClick={()=>select(k)}>
 <span>{'ABC'[k]}</span><div><b>{t}</b><small>{d}</small></div><i>{pick===k?'●':'○'}</i></button>)}</div>
 <input placeholder="可选 · 你在赌什么？记下此刻的理由，留给未来的自己" aria-label="决策理由" value={note} maxLength={600} disabled={!!busy} onChange={e=>write(e.target.value)}/>
 <button className="commit" disabled={pick<0||!!busy} onClick={()=>act('choose')}>{busy==='choose'?'存档中…':i===4?'提交表决，揭晓结局 →':'签署决策，进入 '+w.dates[i+1]+' →'}</button>
 <details><summary>Human Skill　·　听一条经验</summary><p>{w.skill}</p><small>从事后资料提炼的方法。来源与局限会在结局揭示。</small></details>
 </>:<>
 <h2>如果再来一次</h2><p>这是规则推演。对照当时能看到的信息，区分判断质量、执行代价与结果。</p>
 <button className="commit" disabled={!!busy} onClick={()=>act('switch',0)}>回到 2007，保留这条时间线</button>
 {w.review.map(({history,url,card},k)=><section className="review" key={k}>
 <h3>{w.dates[k]}　{w.log[k].title}</h3>
 {w.log[k].note&&<blockquote>当时的理由　{w.log[k].note}</blockquote>}
 <p>模拟　{w.log[k].story}</p>
 <p><a href={url} target="_blank" rel="noreferrer">{k?'历史公告':'访谈研究'} ↗</a>　{history}</p>
 <div className="lesson"><small>HUMAN SKILL　/　{card.skill_id}　v{card.version}</small><h3>{card.title}</h3>{card.step}<p>{card.limits}　<a href={card.source} target="_blank" rel="noreferrer">依据 ↗</a></p></div>
 <button disabled={!!busy} onClick={()=>act('switch',route[k])}>↶ 从这次表决前重选</button></section>)}</>}
 </div></article>
 <aside>
 <section className="metrics"><div className="strip"><b>经营仪表</b><small>模拟指数　/　100</small></div>
 {other&&<button onClick={()=>pin(-1)}>对比 #{other.id} · {other.label}　×</button>}
 {w.names.map((name,k)=><div key={name}><div className="meter"><span>{name}</span><div><i style={{width:w.state[k]+'%'}}/></div><b>{w.state[k]}</b>{other&&<small>比 {other.state[k]}　{diff(w.state[k]-other.state[k])}</small>}</div></div>)}
 <details><summary>推演规则与边界</summary><p>同一选择可重现。指数为虚构，范围 0–100。行动直接改变五项资源，先前积累还会触发延迟影响，例如互信过低会增加后续返工。未引入随机事件。理由、咨询和真实历史不改写数值。</p></details></section>
 <section className="board">
 <div className="strip"><b>{w.end?'独立复盘员':'董事会咨询'}</b><small>{remoteModel?'远程 AI':'未连接 AI'}</small></div>
 {!w.end&&<><div className="roles">{w.roles.map((name,k)=><button key={name} disabled={!!busy} aria-pressed={role===k} onClick={()=>hire(k)}>{name}</button>)}</div><p className="script">模拟简报　{w.brief[role]}</p></>}
 {w.chat.map((m,k)=><div key={k} className="exchange"><b>你　{m.q}</b><p>{m.who} · AI 模拟　{m.answer}</p></div>)}
 <textarea rows={3} maxLength={1200} disabled={!!busy} aria-label="咨询" placeholder={w.end?'我的判断有哪一处过于乐观？':'直接问，或提出自拟方案，让顾问分析取舍…'} value={q} onChange={e=>ask(e.target.value)}/>
 <button className="consult" disabled={!!busy||!!remoteModel&&!q.trim()} onClick={()=>remoteModel?act('ask'):showProvider()}>{busy==='ask'?'正在讨论…':remoteModel?'发送给'+(w.end?'复盘员':w.roles[role])+' ↗':'连接 API 咨询 ↗'}</button>
 <small>按 API 计费。发送案例背景、当前路线与理由、所在节点最近四轮和提问。虚构顾问可能出错，后果按表决选项计算。</small>
 </section>
 <section className="timeline"><b>当前时间线　#{w.active}</b>{route.map((j,k)=><button key={j} disabled={!!busy||j===w.active} onClick={()=>act('switch',j)}>#{j}　{k?w.dates[k-1]:''}　{w.branches[j].label}</button>)}
 <small>每次表决自动保存在本机。选旧节点即可重走。</small></section>
 </aside></div>
 </>}
 </main></div>
}
