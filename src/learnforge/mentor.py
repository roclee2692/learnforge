"""DeepSeek tutor, no stored credentials, explicit TLS destination, no redirects."""
import json,ssl,sys,re,socket,ipaddress
from urllib.parse import urlsplit
from pathlib import Path
from http.client import HTTPSConnection,HTTPException
from .store import LFError
from .lesson_prompt import LESSON_GUIDE

ROUTES={'river':('api.river.ai','/v1/chat/completions','deepseek-ai/DeepSeek-V4.1-Flash','River'),
        'official':('api.deepseek.com','/chat/completions','deepseek-flash','DeepSeek 官网')}
def route(provider,config):
    if provider in ROUTES:return ROUTES[provider]
    if provider!='custom' or not isinstance(config,dict) or set(config)!={'protocol','base_url','model','json_mode','source'}:
        raise LFError('请选择 API 服务商。')
    url=config['base_url']
    if config['protocol']!='chat_completions' or type(config['json_mode'])!=bool or not re.fullmatch(r'https://[a-z0-9.-]+[.][a-z]{2,}(/[A-Za-z0-9._~/-]*)?',url) or '..' in url or len(url)>380:
        raise LFError('只接受公网 HTTPS Chat Completions 地址。')
    if not re.fullmatch(r'[A-Za-z0-9_./:-]{1,128}',config['model']):raise LFError('模型 ID 无效。')
    u=urlsplit(url)
    return u.hostname,u.path.rstrip('/')+'/chat/completions',config['model'],u.hostname

class PublicTLS(HTTPSConnection):
    def connect(self):
        targets=socket.getaddrinfo(self.host,443,type=socket.SOCK_STREAM)
        for _,_,_,_,addr in targets:
            ip=ipaddress.ip_address(addr[0])
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                raise LFError('自定义接口只支持公网地址。')
        for family,kind,proto,_,addr in targets:
            sock=socket.socket(family,kind,proto)
            try:
                sock.settimeout(self.timeout)
                sock.connect(addr)
                self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
                return
            except OSError:
                sock.close()
        raise OSError('provider not reachable')

def rpc(payload,key,provider,config):
    host,path,_,label=route(provider,config)
    ctx=ssl.create_default_context()
    if sys.platform=='darwin' and Path('/etc/ssl/cert.pem').is_file():
        ctx.load_verify_locations('/etc/ssl/cert.pem')
    c=(PublicTLS if provider=="custom" else HTTPSConnection)(host,context=ctx,timeout=100)
    try:
        c.request('POST',path,json.dumps(payload).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+key})
        r=c.getresponse()
        if r.status!=200:
            raise LFError(label+' · '+str(r.status)+' · '+{401:'认证失败。请核对密钥所属平台，再粘贴完整的 API Key。',402:'当前账户余额不足。',429:'请求频率受限，请稍后重试。',503:'服务正忙，请稍后重试。'}.get(r.status,'请求未完成，HTTP '+str(r.status)))
        return json.loads(r.read(2000000))['choices'][0]
    except (HTTPException,OSError):
        raise LFError(label+' 无法连接，请检查网络后再试。') from None
    finally:c.close()

BASE="""你是与学习者平等讨论的中文导师。先解决对方当下的需要。每一轮都要有新的理解、具体例子或可检查的下一步。
严格按消息角色辨认观点来源。你先说的话叫“我刚才提出的”，别归给学习者。不得把猜测说成事实。引用是待核查材料。中文自然简洁，避免套用“关键前提是”“那么”“你的最强论点”或连续二选一。"""
GUIDES={
'normal':'普通对话。你是平等、可靠的对话伙伴。直接回应用户最新的问题，用用户的语言自然交流。保留讨论背景，即使之前在追问或辩论，也不要延续那些教学要求。除非用户主动要求，不出题、不要求自查、预测、复述或提交练习，不以反问代替解释，不例行在结尾追问。仅在信息不足且影响回答时澄清。指出具体误解，分清事实、推测和模拟结果，不声称读过未提供的资料或验证了未做的实验。',
'socratic':'引导学习者自己推导。先回应最近的观点，必要时只问一个能推进理解的问题。不要把本来要教的概念变成猜答案。允许不提问。',
'debate':'平等辩论。沿用对方原意，说明争议在哪，用一个反例测试观点。明确什么观察会推翻你本人的判断，不能把支持自己的证据说成自己认错。已达成共识就停止反驳，提出修订后的共同结论。',
'lab':'根据最近的讨论构造一个能检验预测的数值实验。只有两个变量 x 和 a。formula 仅填 y 的右侧，使用数字、x、a、括号、显式乘号、+ - * / ** 和 sqrt sin cos log exp abs。x 和 a 都应影响结果，范围内有定义。用中文写明坐标含义及单位、模型假设和局限。question 只描述要预测的条件变化。title 与 question 不得出现公式、关系定律名、答案或结果。assumptions 列出物理或数学前提与局限。无法合理量化时填空公式并用 question 要求澄清。'}
FIELDS='title question assumptions xLabel aLabel yLabel formula'.split()
BOUNDS='xMin xMax aMin aMax'.split()

SAMPLE=dict(title='矩形面积',question='宽度翻倍会怎样？',assumptions='理想矩形，边长为正',xLabel='宽 (m)',aLabel='长 (m)',yLabel='面积 (m²)',formula='x*a',xMin=1,xMax=10,aMin=1,aMax=5)

def teaching_plan(history,mode):
    if mode=='normal':return '普通对话',GUIDES[mode]
    if mode=='lab':return '生成实验',GUIDES[mode]
    latest=history[-1]['content'].strip()
    past=[m['content'] for m in history[:-1] if m['role']=='assistant']
    prior=[m['content'] for m in history[:-1] if m['role']=='user']
    stuck=r'不知|不懂|没懂|不明白|不会|想不出|没思路|卡住|看不懂|不理解|给.{0,4}提示|举个例子|给个例子'
    if '【模型实验】' in latest:
        return '复核实验','先比较实际改变的量和预测要求的量。如果不匹配，首句明确“尚未直接检验该预测”，不要先肯定。列出基准、对照、比值和下一组所需数据。分清公式模拟与现实证据。逐条核对已写明的假设，不能把已有条件说成遗漏。指出一个尚未覆盖的情境，不反问。'
    if re.search(r'收束|总结|梳理一下|别再问|停止追问|不要再问|直接告诉|直接讲',latest):
        return '整理结论','直接给出清晰结论，按需要区分双方原判断、修订理由、仍有争议的边界。不要以问题结尾。'
    if re.search(stuck,latest) and len(latest)<400:
        if prior and re.search(stuck,prior[-1]):
            return '换个讲法','你刚才的帮助没有奏效。现在直接示范一个完整的小例子，逐步说明为什么，再给出暂定结论。本轮禁止反问或布置任务。'
        return '举例提示','先给一个具体线索或生活场景，再示范关键一步。若是在讨论定义，给出一句暂定定义，并用反例检验学习者的标准。不要让对方再选方向，本轮不提问。'
    if mode=='debate':return '辩论',GUIDES[mode]
    if re.search(r'什么是|是什么|是啥|定义|怎么理解',latest) and len(latest)<220:
        return '先讲清楚','直接给一句通俗、可修订的工作定义，举一个例子并说明边界。争议性概念不要声称只有一种标准。区分常见特征、必要条件和充分条件。不追问分类偏好。'
    if len(past)>=2 and all(re.search('[？?]',t) for t in past[-2:]):
        return '阶段回顾','已经连续提问两次。这轮不要提问。用具体例子整理已建立的理解，说明当前假设能解释什么，哪里仍需修正。'
    return '引导思考',GUIDES[mode]

def handle(body,messages,key,*,world_prompt=None,life_json=False):
    if not isinstance(key,str) or not 8<=len(key)<=512 or not key.isascii() or not key.isprintable() or ' ' in key:
        raise LFError('请填写有效的 DeepSeek API 密钥。')
    provider=body.get('provider')
    config=body.get('config')
    model=route(provider,config)[2]
    if body.get('model',model)!=model:raise LFError('模型与平台不匹配，请重新连接。')
    test=body.get('op')=='connect'
    mode=body.get('guide','normal')
    if mode not in GUIDES:raise LFError('未知对话方式。')
    if test:messages=[dict(role='user',content='只回复 OK')]
    if not messages or messages[-1]['role']!='user' or any(m['role']=='system' for m in messages):raise LFError('请从一个问题开始。')
    history=[]
    budget=16000
    for m in reversed(messages[-16:]):
        if len(m['content'])>budget:break
        history.insert(0,m);budget-=len(m['content'])
    if not history:raise LFError('请将本次提问精简到 16000 字以内。')
    strategy,instruction=teaching_plan(history,mode)
    guide=instruction if mode=='normal' else BASE+'\n'+instruction
    if world_prompt:guide=world_prompt
    if mode=='normal' and not test and world_prompt is None and not life_json:
        guide+='\n'+LESSON_GUIDE
    lab=mode=='lab' and not test
    if lab:guide+='只返回一个 JSON 对象，所有字段必填，范围用数值。结构示例仅用于格式参考，内容按实际问题重新设计。'+json.dumps(SAMPLE,ensure_ascii=False)
    opts={'model':model,'stream':False,'max_tokens':64 if test else 3000 if life_json else 1800,
          'messages':history if test else [{'role':'system','content':guide}]+history}
    if provider=='official':opts['thinking']={'type':'disabled'}
    if (lab or life_json) and (provider!='custom' or config['json_mode']):opts['response_format']={'type':'json_object'}
    result=rpc(opts,key,provider,config)
    text=result['message']['content'].strip()
    if not text or result.get('finish_reason')!='stop':raise LFError('未获得完整回复，请精简问题后重试。')
    if test:return {'model':model}
    if not lab:return {'text':text,'strategy':strategy}
    if text.startswith('```') and text.endswith('```'):
        text=text.split('\n',1)[-1][:-3].strip()
    spec=json.loads(text)
    if spec.get('formula')=='' and isinstance(spec.get('question'),str):return {'text':spec['question']}
    from .labgrid import grid
    spec={k:spec[k] for k in FIELDS+BOUNDS}
    grid(spec)
    return {'text':spec['question'],'lab':spec}
