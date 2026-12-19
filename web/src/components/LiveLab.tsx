import {loadDrafts,saveDraft} from '../lib/storage'
import {useState,useEffect} from 'react'
import {request} from '../lib/api'
import {useStudio} from '../state/studio'
import type {LabSpec} from '../protocol/types'
import './livelab.css'

type Grid={xs:number[],aa:number[],ys:number[][]}
const num=(n:number)=>String(Number(n.toPrecision(5)))
function Dial({axis,values,index,change}:{axis:string,values:number[],index:number,change:(i:number)=>void}){
 const [edit,set]=useState<string>(),[hint,note]=useState('')
 const max=values.length-1
 const commit=()=>{
  if(edit===undefined)return
  const v=Number(edit)
  set(undefined)
  if(!edit.trim()||!Number.isFinite(v)||v<values[0]||v>values[max]){note('范围 '+num(values[0])+' 到 '+num(values[max])+'，已保留原值');return}
  const j=Math.round((v-values[0])/(values[max]-values[0])*max)
  change(j);note(Math.abs(values[j]-v)>Math.abs(values[max]-values[0])*1e-10?'采用最近采样值 '+num(values[j]):'')
 }
 return <div className="dial">
 <label>{axis}<input type="number" aria-label={'输入 '+axis} step="any" min={values[0]} max={values[max]} value={edit??num(values[index])} onChange={e=>set(e.target.value)} onBlur={commit} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur();if(e.key==='Escape')set(undefined)}}/></label>
 <input type="range" aria-label={axis} aria-valuetext={num(values[index])} max={max} value={index} onChange={e=>{change(+e.target.value);note('')}}/>
 {hint&&<small role="status">{hint}</small>}
 </div>
}
export function LiveLab({spec,insert,id}:{id:string,spec:LabSpec,insert:(s:string)=>void}){
 const [data,set]=useState<Grid>(),[err,error]=useState('')
 const [ix,x]=useState(20),[ia,a]=useState(20),[hyp,h]=useState(()=>loadDrafts()['hyp:'+id]||''),[run,start]=useState(false)
 const [base,pin]=useState([20,20])
 const {showToast}=useStudio()
 useEffect(()=>{
  request<Grid>('/api/labgrid',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(spec)}).then(set).catch(e=>error(e.message))
 },[spec])
 if(!data)return <p>{err||'正在计算采样点…'}</p>
 const {aa,xs,ys}=data
 const samples=ys[ia].concat(ys[base[1]])
 const lo=Math.min(...samples),hi=Math.max(...samples)
 const px=(i:number)=>52+i*5.25
 const py=(v:number)=>hi===lo?100:172-(v-lo)/(hi-lo)*146
 const line=(j:number)=>ys[j].map((v,i)=>px(i)+','+py(v)).join(' ')
 const describe=(i:number,j:number)=>'x='+num(xs[i])+'，a='+num(aa[j])+'，y='+num(ys[j][i])
 const both=base[0]!==ix&&base[1]!==ia
 const ratio=(a:number,b:number)=>b===0?'基准为零，不计算倍数':num(a/b)+' 倍'
 const compare=both?'两个变量同时变化，无法单独判断哪一项造成变化。':(base[0]!==ix?'x 为基准的 '+ratio(xs[ix],xs[base[0]]):'a 为基准的 '+ratio(aa[ia],aa[base[1]]))+' · y 为基准的 '+ratio(ys[ia][ix],ys[base[1]][base[0]])
 const twice=xs[base[0]]*2
 const target=xs.findIndex(v=>Math.abs(v-twice)<=Math.abs(xs[80]-xs[0])*1e-10)
 const report=()=>{insert('【模型实验】'+spec.title+'\n条件：'+spec.assumptions+'\nx 为'+spec.xLabel+'，a 为'+spec.aLabel+'，y 为'+spec.yLabel+'\ny = '+spec.formula+'\n我原先预测：'+hyp+'\n基准：'+describe(base[0],base[1])+'\n对照：'+describe(ix,ia)+'\n请先核对是否真的按预测改变了变量，再判断数值能说明什么。区分模型计算与现实证据。');showToast('实验记录已放入输入框，确认后发送')}
 return <section className="live-lab">
 <small>模型实验　/　计算模拟</small><h3>{spec.title}</h3>
 {!run&&<p>调整 {spec.xLabel} 或 {spec.aLabel}，观察 {spec.yLabel}。</p>}
 {!run?<><label>先写一个可以检验的预测<textarea maxLength={700} value={hyp} onChange={e=>{h(e.target.value);saveDraft("hyp:"+id,e.target.value)}} placeholder={'如果改变'+spec.xLabel+'，我预计…因为…'}/></label>
 <button disabled={!hyp.trim()} onClick={()=>start(true)}>开始验证 →</button></>:<>
 <blockquote>我的预测 · {hyp}</blockquote>
 <p>{spec.assumptions}</p>
 <code>y = {spec.formula}</code>
 <div className="lab-read">{spec.yLabel} <b>{num(ys[ia][ix])}</b></div>
 <svg role="img" aria-label={describe(ix,ia)} viewBox="0 0 500 212">
 {[0,1,2,3,4].map(i=><path key={i} d={'M52 '+(26+i*36.5)+'H472'} stroke="var(--lf-line)"/>)}
 <g fill="var(--lf-ink-2)" fontSize="12">
 <text x="1" y="18">{num(hi)}</text><text x="1" y="180">{num(lo)}</text>
 <text x="52" y="197">{num(xs[0])}</text><text x="472" textAnchor="end" y="197">{num(xs[80])}</text></g>
 <polyline points={line(base[1])} fill="none" stroke="#f38845" strokeWidth="2" strokeDasharray="4 4"/>
 <polyline points={line(ia)} fill="none" stroke="var(--lf-accent)" strokeWidth="3"/>
 <path d={'M'+px(ix)+' 26V172'} stroke="var(--lf-ink-3)" strokeDasharray="3 3"/>
 <circle cx={px(base[0])} cy={py(ys[base[1]][base[0]])} r="6" fill="#f38845"/>
 <circle cx={px(ix)} cy={py(ys[ia][ix])} r="4" fill="var(--lf-accent)"/>
 </svg>
 <Dial axis={'x · '+spec.xLabel} values={xs} index={ix} change={x}/>
 <Dial axis={'a · '+spec.aLabel} values={aa} index={ia} change={a}/>
 <div className="compare-live"><small>基准　{describe(base[0],base[1])}</small><b>当前　{describe(ix,ia)}</b>
 {(ix!==base[0]||ia!==base[1])&&<span>{compare}</span>}</div>
 {target>=0&&target!==base[0]&&<button onClick={()=>{x(target);a(base[1])}}>x 翻倍，保持 a 不变</button>}
 <small>每条曲线取 81 个点。计算仅反映上述公式，不能单独证明现实因果。</small>
 <div><button onClick={()=>pin([ix,ia])}>设为基准</button><button onClick={()=>start(false)}>修改预测</button><button disabled={ix===base[0]&&ia===base[1]} onClick={report}>引用结果追问 ↗</button></div>
 </>}
 </section>
}

export function MentorBar({draft,clear}:{draft:string,clear:()=>void}){
 const {remoteModel,mode,setMode,guide,setGuide,sendMessage,streaming,activeSession}=useStudio()
 const canRun=!!draft.trim()||activeSession?.messages.some(m=>m.role==='user')
 return <div className="mentor-bar">
 {mode!=='deepseek'?remoteModel?<button disabled={streaming} onClick={()=>setMode('deepseek')}>恢复模型对话</button>:<button className="connect-api" onClick={showProvider}>连接 API · River / DeepSeek</button>:<>
 <button aria-pressed={guide==='normal'} onClick={()=>setGuide('normal')}>普通对话</button>
 <button aria-pressed={guide==='socratic'} onClick={()=>setGuide(guide==='socratic'?'normal':'socratic')}>苏格拉底追问</button>
 <button aria-pressed={guide==='debate'} onClick={()=>setGuide(guide==='debate'?'normal':'debate')}>辩论</button>
 <button title="将当前输入和最近讨论发送至已连接服务，按 API 计费" disabled={!canRun||streaming} onClick={()=>{clear();void sendMessage(draft.trim()||'请将当前讨论转化为可交互的实验。',{guide:'lab'})}}>生成实验 ↗</button></>}
 </div>
}
import {showProvider} from '../lib/deepseek'
