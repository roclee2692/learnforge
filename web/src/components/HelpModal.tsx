import { useEffect, useRef } from 'react'
import { Icon } from './Icon'

export function HelpModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const previous = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (!open) return
    previous.current = document.activeElement as HTMLElement
    window.setTimeout(() => closeRef.current?.focus(), 0)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose() }
      if (e.key !== 'Tab' || !ref.current) return
      const nodes = Array.from(ref.current.querySelectorAll<HTMLElement>('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter((n) => !n.hasAttribute('disabled'))
      if (!nodes.length) return
      const first = nodes[0]
      const last = nodes[nodes.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      previous.current?.focus?.()
    }
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="modal help-modal" role="dialog" aria-modal="true" aria-labelledby="help-title" ref={ref}>
        <div className="modal-head">
          <div><div className="lf-eyebrow">LearnForge Studio</div><h2 id="help-title">帮助与键盘</h2></div>
          <button ref={closeRef} type="button" className="icon-btn" aria-label="关闭帮助" onClick={onClose}><Icon name="x" /></button>
        </div>
        <div className="help-grid">
          <section>
            <h3>四区导航</h3>
            <ul>
              <li><b>AI 学习会话</b>：默认首屏；自然语言发起，动态组件与练习同屏。</li>
              <li><b>资料与资源</b>：经核查的课程、文档、真题与视频；三级核查徽章。</li>
              <li><b>学习体检</b>：真实账本、去偏诊断、Rubric、盲测校准与技能 A/B。</li>
              <li><b>工具与沙箱</b>：SQL/Python/Shell、按条件抽题、NotebookLM 导出。</li>
            </ul>
          </section>
          <section>
            <h3>键盘</h3>
            <ul className="kbd-list">
              <li><kbd>Tab</kbd> 移动焦点 · <kbd>Shift</kbd>+<kbd>Tab</kbd> 反向</li>
              <li><kbd>Enter</kbd> 发送 / 激活；<kbd>Shift</kbd>+<kbd>Enter</kbd> 换行</li>
              <li>单选组内 <kbd>↑</kbd><kbd>↓</kbd><kbd>←</kbd><kbd>→</kbd> 移动</li>
              <li><kbd>Esc</kbd> 关闭弹层 / 停止生成</li>
              <li><kbd>?</kbd> 打开本帮助（输入框外）</li>
            </ul>
          </section>
          <section>
            <h3>三种模式</h3>
            <ul>
              <li><b>真实 API</b>：服务端环境变量持有密钥，流式返回。</li>
              <li><b>本地模拟演示</b>：确定性规则，页面显著标注，不冒充模型。</li>
              <li><b>免费 AI 复制/导入</b>：结构化提示词 → 外部 AI → 粘贴校验后渲染/入账。</li>
            </ul>
          </section>
          <section>
            <h3>安全与隐私</h3>
            <ul>
              <li>AI 下发的组件只经白名单渲染；不执行 HTML/脚本/内联事件。</li>
              <li>作答前不下发答案、解析、评分细则；盲测内容不进入前端。</li>
              <li>密钥不写入 localStorage、URL、日志或导出物；页面零外部 CDN。</li>
              <li>深/浅色首开跟随系统，手动切换后才记忆。</li>
            </ul>
          </section>
        </div>
        <div className="help-symbols"><b>快捷符号</b><span>π σ ⋈ ∪ ∩ − ρ ≥ ≤ ≠ ä ö ü ß → ∀ ∃ ∈ ⊆ × ÷ √ ∑ ∫ ≈</span><span className="lf-muted">点右下角 π 打开，插入当前光标且不抢焦点。</span></div>
        <div className="modal-foot"><button type="button" className="lf-btn lf-btn-primary" onClick={onClose}>知道了</button></div>
      </div>
    </div>
  )
}
