export type Provider='river'|'official'|'custom'
export type Profile={base_url:string,model:string,json_mode:boolean,source:string,protocol:'chat_completions'}
export const routes:Record<'river'|'official',Profile>={
 river:{protocol:'chat_completions',base_url:'https://api.river.ai/v1',model:'deepseek-ai/DeepSeek-V4.1-Flash',json_mode:true,source:'https://docs.river.ai/guides/inference/'},
 official:{protocol:'chat_completions',base_url:'https://api.deepseek.com',model:'deepseek-flash',json_mode:true,source:'https://api-docs.deepseek.com/'}
}
let active='',bound:Provider|undefined,profile:Profile|undefined
export const activeProvider=()=>bound
export const activeConfig=()=>profile
export const activeLabel=()=>bound==='river'?'River':bound==='official'?'DeepSeek':bound==='custom'?'自定义 API':'未连接'
export const remember=(key:string,provider?:Provider,config?:Profile)=>{active=key;bound=provider;profile=config}
export function deepSeekHeaders(key=active):Record<string,string>{
 if(!key&&bound)return {'Content-Type':'application/json','X-LF-Shared':'1'}
 if(!key)throw Error('请先连接 API')
 return {'Content-Type':'application/json','X-LF-DeepSeek':key}
}
export function showProvider(){window.dispatchEvent(new Event('lf-connect'))}
window.addEventListener('pagehide',()=>remember(''))
export function parseConfig(raw:string):Profile{
 if(raw.length>4096)throw Error('内容过长，只粘贴配置代码块即可。')
 const input=raw.trim().replace(/^```(?:json)?\s*/i,'').replace(/\s*```$/,'')
 let p
 try{p=JSON.parse(input)}catch{throw Error('请粘贴完整 JSON，保留开头和结尾的大括号。')}
 if(!p||Object.keys(p).sort().join(',')!=='base_url,json_mode,model,protocol,source')throw Error('只允许模板中的五个字段，请移除密钥、请求头和其他字段。')
 if(p.protocol!=='chat_completions'||typeof p.json_mode!=='boolean')throw Error('仅支持 Chat Completions，json_mode 填 true 或 false。')
 if(typeof p.model!=='string'||!/^[a-zA-Z0-9_.:/-]{1,128}$/.test(p.model)||/^sk-/i.test(p.model))throw Error('请检查模型 ID。')
 for(const v of [p.base_url,p.source]){
  if(typeof v!=='string'||!/^https:\/\/[a-z0-9.-]+\.[a-z]{2,}(?:\/[A-Za-z0-9._~/-]*)?$/.test(v)||v.includes('..')||v.length>380)throw Error('仅接受公开 HTTPS 地址，不允许参数、密钥或端口。')
 }
 p.base_url=p.base_url.replace(/\/+$/,'').replace(/\/chat\/completions$/,'')
 if(new URL(p.base_url).href.replace(/\/$/,'')!==p.base_url)throw Error('请检查 API 地址格式。')
 return p
}
export function helperPrompt(vendor:string){
 return `请为 LearnForge 查证服务商「${vendor.trim()||'请先问我服务商名称和官网'}」的对话 API 配置。我会自己在应用里填写密钥。不要索要、生成、复述或测试任何密钥。
1. 先查服务商自己的最新公开开发文档和模型目录，不采用搜索摘要或第三方转载。同名服务无法确定时先询问官网域名。区分模型开发者与实际收款、签发密钥的托管平台。
2. 核实支持 HTTPS POST，OpenAI Chat Completions 协议，Authorization Bearer，stream=false，messages 的 system/user/assistant 多轮输入、max_tokens 和 choices[0].message.content 输出。如只支持 Responses 或其他协议，停止并解释不兼容。
3. 查到准确的 API Base URL，保留 /v1 等必要前缀，不附加 /chat/completions、查询参数或端口。核实可用于普通多轮对话的精确模型 ID，保留大小写和组织前缀。优先我指定的型号，否则优先支持中文与结构化输出的低成本稳定型号。若只能登录后查到 ID，请教我去哪里看，等我提供公开型号，不能编造。
4. 核实是否支持 response_format 的 json_object。只有官方明确支持才填 true，其余填 false。source 填官方文档 HTTPS 链接，去掉跟踪参数和锚点。无法确认关键字段时先问我，不返回占位配置。
5. 查证成功只返回一个可复制的 JSON 代码块，恰好包含下面五个字段。禁止密钥、请求头、脚本及注释。下例只演示格式，目标不是 River 时请替换所有对应值。
${JSON.stringify(routes.river,null,2)}`
}
