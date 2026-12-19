import {useEffect,useRef,useState} from 'react'
import {useStudio} from '../state/studio'
import {request} from '../lib/api'
import {deepSeekHeaders,remember,activeProvider,activeConfig,Provider,Profile,parseConfig,routes,helperPrompt} from '../lib/deepseek'
const names={river:'River',official:'DeepSeek 官网',custom:'自定义'}
export function ProviderDialog(){
 const {remoteModel,setRemoteModel,setMode,streaming,showToast}=useStudio()
 const modal=useRef<HTMLDialogElement>(null),input=useRef<HTMLInputElement>(null),copyArea=useRef<HTMLTextAreaElement>(null)
 const [busy,wait]=useState(false),[err,error]=useState(''),[provider,pick]=useState<Provider>('river')
 const [custom,apply]=useState<Profile>(),[vendor,name]=useState(''),[raw,write]=useState(''),[feedback,info]=useState('')
 const [accepted,accept]=useState(false)
 const [available,allow]=useState(false),[share,opt]=useState(true),[saved,stored]=useState(false)
 const config=provider==='custom'?custom:routes[provider]
 const label=names[provider]
 const abort=useRef<AbortController|null>(null)
 const reset=()=>{error('');info('');accept(false);if(input.current)input.current.value=''}
 useEffect(()=>{
  let live=true
  void request<{available:boolean,profile?:{config?:Profile,provider:Provider,model:string}}>('/api/connection',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op:'status'})}).then(r=>{
   if(!live)return
   allow(r.available)
   if(r.profile&&!activeProvider()){
    const p=r.profile
    const c=p.provider==='custom'?p.config:routes[p.provider]
    if(!c||c.model!==p.model)return
    remember('',p.provider,c);stored(true);pick(p.provider);apply(c)
    setRemoteModel(c.model);setMode('deepseek')
   }
  }).catch(()=>{if(live)error('共享连接未能恢复。仍可临时连接。')})
  const open=()=>{reset();pick(activeProvider()||'river');apply(activeConfig());modal.current?.showModal()}
  window.addEventListener('lf-connect',open)
  const u=new URL(location.href)
  if(u.searchParams.get('connect')==='river'){u.searchParams.delete('connect');history.replaceState(null,'',u);open()}
  return ()=>{live=false;window.removeEventListener('lf-connect',open);abort.current?.abort()}
 },[])
 const connect=async()=>{
  if(!config||busy||streaming||provider==='custom'&&!accepted)return
  const key=input.current?.value.trim()||''
  error('')
  if(!/^[!-~]{8,512}$/.test(key)){error('请粘贴完整密钥，不需要 Bearer 前缀。');return}
  wait(true)
  const controller=new AbortController()
  abort.current=controller
  const t=setTimeout(()=>controller.abort(),45000)
  try{
   const r=await request<{model:string,shared?:boolean}>('/api/mentor',{method:'POST',headers:deepSeekHeaders(key),signal:controller.signal,body:JSON.stringify({op:'connect',share:available&&share,provider,model:config.model,config})})
   if(!modal.current?.open||controller.signal.aborted)return
   remember(r.shared?'':key,provider,config);stored(!!r.shared);setRemoteModel(r.model);setMode('deepseek')
   if(input.current)input.current.value=''
   if(r.shared===false){error('已连接，但钥匙串保存失败。本次连接仅限当前窗口。');return}
   modal.current.close();showToast(label+' 已连接，可进入 AI 会话')
  }catch(e){error((e as Error).message)}finally{clearTimeout(t);wait(false)}
 }
 const copy=async()=>{
  if(!copyArea.current)return
  try{await navigator.clipboard.writeText(copyArea.current.value);info('已复制，粘贴到可联网的 AI 对话中。')}
  catch{copyArea.current.select();info('已选中文字，请按 ⌘C 或 Ctrl+C。')}
 }
 return <dialog className="lf-dialogue api-dialog" ref={modal} aria-label="连接 API" onClose={()=>{abort.current?.abort();reset();write('')}}>
 <div className="d-row"><h2>{remoteModel?'模型连接':'连接 API'}</h2><button onClick={()=>modal.current?.close()}>关闭</button></div>
 {!remoteModel&&<><b>密钥是在哪个平台创建的？</b>
 <div className="provider-choices">{(['river','official','custom'] as const).map(k=><button key={k} aria-pressed={provider===k} disabled={busy} onClick={()=>{if(provider!==k){reset();pick(k);apply(undefined)}}}>{names[k]}<small>{k==='custom'?'AI 配置助手':routes[k].base_url.slice(8)}</small></button>)}</div></>}
 {provider==='custom'&&!config&&<>
 <label>① 让 AI 帮你找参数<input value={vendor} onChange={e=>name(e.target.value)} placeholder="服务商、官网或目标模型，勿填密钥"/></label>
 <textarea ref={copyArea} readOnly value={helperPrompt(vendor)} aria-label="完整提示词"/>
 <button onClick={copy}>复制完整提示词</button><small role="status">{feedback}</small>
 <label>② 粘贴 AI 给出的 JSON<textarea value={raw} maxLength={4096} onChange={e=>write(e.target.value)} placeholder="支持直接粘贴带代码围栏的 JSON。请勿粘贴密钥。"/></label>
 <button onClick={()=>{reset();try{apply(parseConfig(raw))}catch(e){error((e as Error).message)}}}>检查配置 · 暂不联网</button>
 </>}
 {config&&<>
 <p>{label} · {config.model}</p>
 <details open={provider==='custom'}><summary>API 参数与可复制配置</summary>
 <p>POST {config.base_url}/chat/completions</p>
 <small>来源供核实 · {config.source}</small>
 <textarea aria-label="无密钥配置" readOnly onFocus={e=>e.target.select()} value={JSON.stringify(config,null,2)}/></details>
 {remoteModel?<><p>已连接至 {new URL(config.base_url).hostname}。{saved?'已通过 macOS 钥匙串共享。断开仅在此窗口生效。':'本次连接仅在内存中。'}</p><button disabled={streaming} onClick={()=>{remember('');setRemoteModel('');setMode('sim');reset()}}>断开并更换密钥</button>
 {saved&&<button onClick={async()=>{
  try{await request('/api/connection',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op:'forget'})})
  stored(false);remember('');setRemoteModel('');setMode('sim');reset()}catch(e){error((e as Error).message)}
 }}>移除本机共享连接并断开</button>}</>:<>
 {provider==='custom'&&<><button disabled={busy} onClick={()=>{reset();apply(undefined)}}>返回编辑</button><label className="accept-host"><input type="checkbox" checked={accepted} disabled={busy} onChange={e=>accept(e.target.checked)}/>我已对照官网核实，允许将密钥和对话发往 {new URL(config.base_url).hostname}</label></>}
 <label>{label} API Key<input type="password" ref={input} disabled={busy||provider==='custom'&&!accepted} autoComplete="off" spellCheck={false} placeholder={'粘贴 '+label+' 的密钥'} /></label>
 {available&&<label className="accept-host"><input type="checkbox" checked={share} onChange={e=>opt(e.target.checked)}/>存到 Mac 钥匙串，供各模块和后续版本共用（替换已存连接）</label>}
 <p>仅发送给 <b>{new URL(config.base_url).hostname}</b>。{available&&share?'启动时自动恢复。':'仅本次窗口使用，重载即清除。'}</p>
 <small>测试只发「只回复 OK」。后续请求包含本会话最近最多 16 条消息，共 16000 字，含已引用的笔记及实验。测试与对话均可能计费。</small>
 <button className="accent" onClick={connect} disabled={busy||streaming||provider==='custom'&&!accepted}>{busy?'正在验证…':'测试并连接 '+label}</button>
 </>}</>}
 {err&&<p role="alert">{err}</p>}
 </dialog>
}
