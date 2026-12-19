import { useState } from 'react'
import { streamRealChat } from '../lib/api'
import { useStudio } from '../state/studio'
import { useDialog } from '../lib/useDialog'
import { Icon } from './Icon'

export function ConnectionPanel({ onClose }: { onClose: () => void }) {
  const { overview, mode, setMode, setView, showToast, openImport } = useStudio()
  const [testing, setTesting] = useState(false)
  const [testMsg, setTestMsg] = useState('')
  const dialogRef = useDialog(true, onClose)
  const llm = overview?.llm

  const test = async () => {
    setTesting(true)
    setTestMsg('')
    const ctrl = new AbortController()
    const timer = window.setTimeout(() => ctrl.abort(), 12000)
    try {
      let reply = ''
      await streamRealChat([{ role: 'user', content: '只回复 OK' }], {}, {
        onDelta: chunk => { reply += chunk },
        onDone: () => setTestMsg(reply.trim() ? '已收到完整模型响应' : '模型未返回内容'),
        onError: error => setTestMsg('未连通 · ' + error),
      }, ctrl.signal)
    } catch (e) {
      setTestMsg(`未连通：${(e as Error).name === 'AbortError' ? '请求超时' : (e as Error).message}`)
    } finally {
      window.clearTimeout(timer)
      setTesting(false)
    }
  }

  return (
    <div className="drawer-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <section ref={dialogRef} className="drawer conn-drawer" role="dialog" aria-modal="true" aria-labelledby="conn-title">
        <div className="drawer-head">
          <div><div className="lf-eyebrow">模型接入</div><h2 id="conn-title">云端与演示设置</h2></div>
          <button type="button" className="icon-btn" aria-label="关闭连接面板" onClick={onClose}><Icon name="x" /></button>
        </div>
        <p>使用 DeepSeek 请在会话输入框上方点「连接 DeepSeek」。以下是独立的服务端配置。</p><div className="conn-status">
          <div className={`conn-dot ${llm?.configured ? 'is-ok' : 'is-warn'}`} />
          <div>
            <b>{llm?.configured ? '服务端已检测到 API Key' : '未检测到 API Key'}</b>
            <div className="lf-muted">环境变量：<code>{llm?.env || 'DEEPSEEK_API_KEY'}</code> · 配置模型：{llm?.model || '未设置'}</div>
          </div>
        </div>
        {!llm?.configured && <div className="callout callout-warn"><b>没有 Key 也能完整学习</b><p>你可以继续使用「本地模拟演示模式」，或把结构化提示词复制到任意外部免费 AI，再把结果粘贴回来。</p></div>}
        <div className="mode-grid">
          <button type="button" className={`mode-card ${mode === 'sim' ? 'is-active' : ''}`} onClick={() => { setMode('sim'); showToast('已切换到本地模拟演示模式') }}>
            <span className="lf-badge badge-warn">本地模拟</span><b>确定性演示驱动</b><span>无需网络；完整多轮、组件下发与动作闭环。页面会显著标注“本地模拟演示模式”，不冒充模型。</span>
          </button>
          <button type="button" disabled={!llm?.configured} className={`mode-card ${mode === 'api' ? 'is-active' : ''}`} onClick={() => { setMode('api'); showToast('已切换到真实 API 模式') }}>
            <span className="lf-badge badge-ok">真实 API</span><b>OpenAI Compatible 流式</b><span>经本地服务端代理转发，Key 只在服务端环境变量；使用 DeepSeek 时请在启动服务前设置 DEEPSEEK_API_KEY。离线启动器不读取密钥。</span>
          </button>
        </div>
        <div className="conn-form">
          <p className="lf-muted">地址、模型与凭证由本机服务绑定。测试会发送一次简短请求。</p>
          <div className="drawer-actions"><button type="button" className="lf-btn lf-btn-ghost" onClick={test} disabled={testing || !llm?.configured}>{testing ? '测试中…' : '测试真实连接'}</button></div>
          {testMsg && <div className="lf-inline-note">{testMsg}</div>}
        </div>
        <div className="conn-free">
          <div><b>免费 AI 复制 / 导入</b><p className="lf-muted">无 Key 时仍可完成讲解、出题与主观题批改：复制脱敏提示词 → 外部 AI 返回 → 粘贴导入 → 校验后入账。</p></div>
          <button type="button" className="lf-btn lf-btn-soft" onClick={() => { onClose(); openImport(undefined, { mode: 'any' }) }}>打开导入面板</button>
        </div>
        <button type="button" className="link-btn" onClick={() => { onClose(); setView('insights') }}>查看学习体检与复习建议 →</button>
      </section>
    </div>
  )
}
