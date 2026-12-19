import {useEffect,useRef,useState} from 'react'
import {useStudio} from '../state/studio'
import {request} from '../lib/api'
import {activeConfig,activeProvider,deepSeekHeaders,showProvider} from '../lib/deepseek'
import {stageLens} from '../lib/lensSeed'
import './life.css'

type Line={scene:string,cause:string,wonder:string,state:number[],shift:number[]}
type Moment={id:number,parent:number,age:number,choice:string,engine:string,lines:Line[],base:number[]}
type Frame={active:number,rev:number,path:Moment[],axes:string[],ages:number[],worlds:string[][],start:number[],
 chapter:string[],origin:string,wish:string,archive:Pick<Moment,'id'|'parent'|'age'|'choice'>[]}
const palettes=[
 ['#fbdfae','#f3ac72','#fff9d8','#d47950','#843e34','#542c33'],
 ['#ffe4cc','#dca3ae','#fff8cf','#ad738a','#654667','#352c50'],
 ['#b4dfde','#72acbd','#fff4c0','#518da2','#28526b','#19364d']]
function Landscape({n,age}:{n:number,age:number}){
 const c=palettes[n],id='sunset'+n
 const x=52+(age-18)*3.8
 return <svg aria-hidden="true" viewBox="0 0 360 112" preserveAspectRatio="none">
 <defs><linearGradient id={id} x2="0%" y2="100%"><stop stopColor={c[0]}/><stop offset="1" stopColor={c[1]}/></linearGradient></defs>
 <path fill={'url(#'+id+')'} d="M0 0h360v112H0z"/>
 <circle cx={x} cy={62-30*Math.sin((age-18)/64*Math.PI)} r="24" fill={c[2]}/>
 <path fill={c[2]} opacity=".6" d="M26 27h115l-23 -2 -12 -4 -20 2 -5 -3 -8 3 -11 -1zM212 43h110l-47 -3 -12 -4 -12 4z"/>
 <path fill={c[3]} d={['M0 58Q70 12 154 66T360 35V112H0','M0 55L52 32 117 74 176 55 213 75 304 44 360 63V112H0','M0 43L95 76 171 59 225 65 320 27 360 34V112H0'][n]}/>
 {n===1&&Array.from({length:23},(_,j)=><rect key={j} fill={c[4]} x={70+j*12} y={70-(j*37)%28} width={7+j%6} height="44"/>)}
 <path fill={c[4]} d="M0 70Q60 57 152 82Q209 96 278 68Q333 48 360 59V112H0"/>
 {n===2&&<g stroke={c[2]} fill="none"><ellipse cx="260" cy="47" rx="55" ry="8" transform="rotate(-17 260 47)"/><path d="M257 45l-3 30h6z"/></g>}
 <path fill={c[5]} d="M0 80Q48 65 137 95T360 78V112H0"/>
 <g stroke={c[5]} strokeWidth="2" strokeLinecap="round" fill="none"><path d="M94 86v-13m-4 16 4-7 4 7m-9-11 5-4 5 3"/><circle cx="94" cy="70" r="2" fill={c[5]}/><path strokeWidth="1.2" d="M168 27q4 0 6 3 2-4 6-4m10-9q3 0 4 2 2-3 5-3"/></g>
 </svg>
}
const signed=(n:number)=>n>0?'+'+n:String(n)
export function Life(){
 const {setView,remoteModel,theme,cycleTheme}=useStudio()
 const [f,frame]=useState<Frame>(),[busy,lock]=useState(''),[err,error]=useState('')
 const [origin,start]=useState(''),[wish,want]=useState(''),[choice,write]=useState('')
 const [archive,toggle]=useState(false),[at,seek]=useState(-2),[sample,pick]=useState(-1)
 const shell=useRef<HTMLDivElement>(null),input=useRef<HTMLTextAreaElement>(null)
 const pending=useRef(false)
 async function act(op:string,id?:number){
  if(pending.current)return
  pending.current=true;lock(op);error('')
  const ai=op==='live',ctrl=new AbortController()
  const timer=setTimeout(()=>ctrl.abort(),115000)
  try{
   const data=await request<Frame>('/api/life',{method:'POST',signal:ctrl.signal,headers:ai?deepSeekHeaders():{'Content-Type':'application/json'},
    body:JSON.stringify({op,rev:f?.rev,...(op==='switch'?{id}:ai?{origin,wish,choice,provider:activeProvider(),config:activeConfig(),model:remoteModel}:op==='demo'?{origin,wish,k:sample}:{})})})
   frame(data);toggle(false);seek(-2);pick(-1)
   start(data.origin);want(data.wish)
   if(op==='switch'&&id===0&&f){start(f.origin);want(f.wish)}
   if(op!=='read')write('')
   if(shell.current)shell.current.scrollTop=0
  }catch(e){error((e as Error).message)}finally{pending.current=false;lock('');clearTimeout(timer)}
 }
 useEffect(()=>{void act('read')},[])
 const i=f?.path.length||0,j=at>=-1?at:i-1,m=f?.path[j],age=m?.age||18,done=i===7
 const editable=at===-2||at===i-1
 const source=!!remoteModel
 return <div className="lives" ref={shell}>
 <header><button disabled={!!busy} onClick={()=>setView('explore')}>←　探索台</button><b>LearnForge　 /　 平行人生</b>
 <div><button className="theme-toggle" onClick={cycleTheme} title="切换主题">{theme==='system'?'跟随系统':theme==='dark'?'暗色':'浅色'}</button><button className="saves" disabled={!!busy} onClick={()=>toggle(!archive)}>人生档案</button><button disabled={!!busy} className="connect" onClick={showProvider}>{source?'● AI 已连接':'连接 API'}</button></div></header>
 <main>
 {err&&<div role="alert">{err}　<button onClick={()=>act('read')}>重新读取</button></div>}
 {!f&&!err&&<p>正在翻开人生档案…</p>}
 {f&&<>
 {archive&&<section className="tree"><h2>所有分支</h2><p>回到旧节点重新选择，原来的经历会保留。切换会清空未提交的草稿。</p>
 {f.archive.slice().reverse().map(a=><button key={a.id} disabled={a.id===f.active||!!busy} onClick={()=>act('switch',a.id)}>#{a.id}　{a.parent>=0?'来自 #'+a.parent:''}　{a.age} 岁　{a.choice}　{a.id===f.active?'当前':'↗'}</button>)}</section>}
 <div className="life-intro"><div><small>PARALLEL LIVES　 /　 {2008+age} 年　·　{age} 岁</small>
 <h1>{!m?'一生，三种未来。':age===82?'八十二岁，再看这一生。':age+' 岁的你，走到了哪里？'}</h1></div>
 <div className="agebar">{f.ages.map((a,k)=><button key={a} disabled={k>i||!!busy} aria-pressed={a===age} onClick={()=>seek(k===i?-2:k-1)}>{a}</button>)}</div></div>
 {!m?<p className="opening">同一个你，做同一个决定。在三个不同的时代，看见选择的回声。</p>:
 <div className="chosen"><small>{f.ages[j]} 岁时的决定　 /　{m.engine}　·　虚构推演　 #{m.id}</small>{m.choice}</div>}
 <div className="futures">{f.worlds.map(([name,premise],n)=><section key={name}>
 <Landscape n={n} age={age}/><div><h2><em>0{n+1}</em>{name}</h2>
 {m?<><p className="story">{m.lines[n].scene}</p><p className="reason">{m.lines[n].cause}</p>
 <div className="wonder"><small>对世界的新认识</small>{m.lines[n].wonder}</div>
 <button className="revisit" disabled={!!busy} onClick={()=>{stageLens([name,premise,m.choice,m.lines[n].scene].join('\n'));setView('lenses')}}>换位重看 ↗</button>
 <details><summary>这个世界的假设</summary>{premise}</details></>:<p className="premise">{premise}</p>}</div></section>)}</div>
 {m&&<details className="measure"><summary>十个生活维度　·　对照这次选择带来的变化</summary>
 <p>三个世界从同一刻度出发。每格显示当前值和本轮净变化。共享影响来自同一个决定，差异来自各线处境。0–12 是叙事刻度，不代表能力测评。</p>
 {m.base.every(v=>v===0)&&m.lines.every(l=>l.shift.every(v=>v===0))&&<p>本章模型未给出任何维度变化。请结合故事判断，刻度没有变化不代表生活没有改变。</p>}
 <table><thead><tr><th>维度</th><th>共享影响</th>{f.worlds.map(w=><th key={w[0]}>{w[0]}</th>)}</tr></thead>
 <tbody>{f.axes.map((a,k)=><tr key={a}><th>{a}</th><td>{signed(m.base[k])}</td>{m.lines.map((l,n)=>{
 const d=l.state[k]-(f.path[j-1]?.lines[n].state[k]??f.start[k])
 return <td key={n}>{l.state[k]} <small>{signed(d)}</small></td>})}</tr>)}</tbody></table></details>}
 {!m&&i>0&&<div className="replay"><button disabled={!!busy} onClick={()=>act('switch',0)}>从 18 岁重选</button><button onClick={()=>seek(-2)}>返回当前进度 →</button></div>}
 {m&&<div className="replay"><button disabled={!!busy} onClick={()=>act('switch',m.parent)}>↶　回到 {f.ages[j]} 岁重选，保留原路线</button>
 {!editable&&<button onClick={()=>seek(-2)}>返回当前进度 →</button>}</div>}
 {editable&&!done&&<section className="decision">
 <div className="event"><small>第 {i+1} 章　 /　 {age} → {f.ages[i+1]} 岁</small><h2>{f.chapter[0]}</h2>
 <p>{f.chapter[1]}</p>
 <details><summary>{i?'查看最初的愿望':'设定我的起点和愿望'}</summary>
 <label>18 岁的背景<textarea disabled={!!i||!!busy} maxLength={300} value={origin} onChange={e=>start(e.target.value)}/></label>
 <label>一生想弄懂的事<textarea disabled={!!i||!!busy} maxLength={300} value={wish} onChange={e=>want(e.target.value)}/></label></details>
 </div>
 <div className="write-life"><textarea ref={input} aria-label="我的决定" maxLength={1000} disabled={!!busy} value={choice} onChange={e=>{write(e.target.value);pick(-1)}} placeholder="接下来，你想怎么过？比如，我想学物理，和朋友搭一台望远镜，每周留一晚给家人。"/>
 <div className="samples">{f.chapter.slice(2).map((v,k)=><button disabled={!!busy} aria-pressed={k===sample} key={v} onClick={()=>{pick(k);write(v);input.current?.focus()}}>{v}</button>)}</div>
 <div className="submit"><small>{source?'一次请求 · 三个世界':'自由决定需连接远程 AI'}</small>
 {sample>=0&&<button className="demo" disabled={!!busy} onClick={()=>act('demo')}>仅跑规则示例</button>}
 <button className="advance" disabled={!!busy||source&&!choice.trim()} onClick={()=>source?act('live'):showProvider()}>{busy==='live'?'正在推演三条人生…':source?'推演到 '+f.ages[i+1]+' 岁　→':'连接 AI，自由推演 ↗'}</button></div>
 <small>AI 按服务商计费，发送背景、愿望、决定和本分支经历摘要。请用化名。点示例后可离线演示，规则示例不理解自定义背景。</small></div>
 </section>}
 {done&&editable&&<section className="letters"><small>写给十八岁的自己</small><h2>{f.wish}</h2><p>从每条人生带走七个发现。点年龄可以回看当时的生活。</p>
 <div className="futures">{f.worlds.map(([name],n)=><section key={name}><div><h2>{name}</h2>{f.path.map((r,k)=><button key={k} onClick={()=>{seek(k);if(shell.current)shell.current.scrollTop=0}}>{r.age} 岁　{r.lines[n].wonder}</button>)}</div></section>)}</div>
 <button className="advance" disabled={!!busy} onClick={()=>act('switch',0)}>从十八岁再活一次 →</button></section>}
 <footer>三种假想社会，非未来预测　·　已提交的章节保存在本机　·　不计算人生总分</footer>
 </>}
 </main></div>
}

