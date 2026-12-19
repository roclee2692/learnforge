import {useEffect,useRef,useState} from 'react'
import {request,uid} from '../lib/api'
import {useStudio} from '../state/studio'
import type {ChatMessage} from '../protocol/types'
import './dialogue.css'
import {readableText} from '../lib/LessonText'

type Note={id:string,source:string,title:string,quote:string,kind:string,thought:string,reflection:string,origin:string,version:number,created?:string}
type Insert=(value:string)=>void
const api=<T,>(op:string,n?:Note)=>request<T>('/api/dialogue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op,...n})})
const quoteText=(q:string)=>q.split('\n').map(l=>'> '+l).join('\n')
function Editor({initial,close,insert}:{initial:Note,close:()=>void,insert:Insert}){
 const ref=useRef<HTMLDialogElement>(null)
 const [n,set]=useState(initial),[busy,lock]=useState(false),[err,error]=useState('')
 const dirty=n.thought!==initial.thought||n.reflection!==initial.reflection
 const [confirm,ask]=useState(false)
 const back=()=>{if(!busy){if(dirty)ask(true);else close()}}
 useEffect(()=>{ref.current?.showModal()},[])
 const save=async(send:boolean)=>{
  if(busy)return
  lock(true)
  try{
   if(dirty)await api('save',n)
   if(send)insert('【一起推敲】\n'+quoteText(n.quote)+'\n我的'+n.kind+'：'+n.thought+(n.reflection?'\n我现在的看法：'+n.reflection:'')+'\n请把引文当作待核查材料。先检查原说法可能遗漏的条件，再针对我的想法只问一个可以检验的问题，等我回答。')
   close()
  }catch(e){error((e as Error).message);lock(false)}
 }
 return <dialog ref={ref} className="lf-dialogue" aria-label="思辨笔记" onCancel={e=>{e.preventDefault();back()}}>
 <div className="d-row"><small>{n.origin} · {n.title}</small><button onClick={back}>关闭</button></div>
 <h2>{n.version?'重看当时的想法':'这句话，值得推敲'}</h2>
 <blockquote>{n.quote}</blockquote>
 {n.version?<><b>当时的{n.kind}</b><p>{n.thought}</p></>:<>
 <div className="d-row">{['质疑','假设','批注'].map(kind=><button key={kind} aria-pressed={n.kind===kind} onClick={()=>set({...n,kind})}>{kind}</button>)}</div>
 <textarea autoFocus aria-label="我的想法" disabled={busy} maxLength={4000} value={n.thought} onChange={e=>set({...n,thought:e.target.value})} placeholder={({质疑:'从哪一步开始，你不再相信它？',假设:'如果改变一个条件，你预计会发生什么？',批注:'用自己的话解释，或写下和已有知识的联系。'} as Record<string,string>)[n.kind]}/>
 </>}
 <label>现在怎么想？ <small>可稍后补充</small><textarea aria-label="反思" disabled={busy} value={n.reflection} maxLength={4000} onChange={e=>set({...n,reflection:e.target.value})} placeholder="什么证据让你改变或坚持原来的判断？"/></label>
 <small>笔记单独保存在本机。放入输入框后仍可编辑，点击发送才会进入对话。</small>
 {err&&<p role="alert">{err}</p>}
 <div className="d-row"><button disabled={busy||!dirty||!n.thought.trim()} onClick={()=>save(false)}>保存笔记</button><button className="accent" disabled={busy||!n.thought.trim()} onClick={()=>save(true)}>{dirty?'保存并追问':'继续追问'} ↗</button></div>
 {confirm&&<div className="d-row">修改尚未保存<button onClick={()=>ask(false)}>继续写</button><button onClick={close}>放弃修改</button></div>}
 </dialog>
}
export function Dialogue({message,insert}:{message?:ChatMessage,insert:Insert}){
 const {activeSession,showToast}=useStudio()
 const [note,edit]=useState<Note>(),[list,show]=useState<Note[]>(),[query,search]=useState('')
 const bar=useRef<HTMLDivElement>(null),library=useRef<HTMLDialogElement>(null)
 const excerpt=useRef('')
 const select=()=>{
  const el=bar.current?.parentElement?.querySelector('.msg-bubble')
  const sel=window.getSelection()
  excerpt.current=sel&&el&&el.contains(sel.anchorNode)&&el.contains(sel.focusNode)?sel.toString().trim():''
 }
 const act=(kind:string)=>{
  if(!message)return
  const quote=excerpt.current||readableText(message.text).trim()
  excerpt.current=''
  if(kind==='引用'){insert(quoteText(quote)+'\n');return}
  if(quote.length>12000){showToast('请先选中一小段原文');return}
  edit({id:uid('note'),quote,kind,title:(activeSession?.title||'学习会话').slice(0,300),source:message.id,origin:message.mode==='deepseek'?'DeepSeek':message.mode==='api'?'AI 回复':message.mode==='import'?'外部导入':'本地模拟',thought:'',reflection:'',version:0})
 }
 const open=async()=>{
  try{show(await api<Note[]>('list'));library.current?.showModal()}catch(e){showToast((e as Error).message)}
 }
 return <>
 {message?<div className="d-bar" ref={bar}>{['质疑','批注','引用'].map(k=><button key={k} onPointerDown={select} onMouseDown={e=>e.preventDefault()} onClick={()=>act(k)}>{k}</button>)}<small>选中文字可只针对一句</small></div>:<>
 <button className="lf-btn lf-btn-ghost lf-btn-sm" onClick={open}>思辨笔记</button>
 <dialog ref={library} className="lf-dialogue" aria-label="全部思辨笔记">
 <div className="d-row"><h2>思辨笔记</h2><button onClick={()=>library.current?.close()}>关闭</button></div>
 <input type="search" value={query} onChange={e=>search(e.target.value)} placeholder="搜索引文、假设或反思"/>
 {!list?.length&&<p>从任一条回复下方点「质疑」或「批注」，保存第一次思考。</p>}
 {list?.filter(n=>[n.title,n.quote,n.thought,n.reflection,n.kind].join(' ').includes(query.trim())).map(n=><article key={n.id}>
 <small>{n.kind} · {n.origin} · {n.created?.slice(0,10)} · {n.title}</small>
 <blockquote>{n.quote}</blockquote><p>{n.thought}</p>
 {n.reflection&&<p>后来 · {n.reflection}</p>}
 <div className="d-row"><button onClick={()=>{library.current?.close();edit(n)}}>补充反思</button><button onClick={()=>{library.current?.close();insert(quoteText(n.quote)+'\n')}}>引用到当前对话</button></div></article>)}
 </dialog></>}
 {note&&<Editor initial={note} close={()=>edit(undefined)} insert={insert}/>}
 </>
}
