import { useState } from 'react'
import { useStudio } from '../state/studio'
import type { View } from '../protocol/types'
import { Icon } from './Icon'

const NAV: { key: View; label: string; icon: string; hint: string }[] = [
  { key: 'explore', label: '探索', icon: 'compass', hint: '拆解难题 · 独立验证' },
  { key: 'goals', label: '学习目标', icon: 'spark', hint: '开始探索 · 继续上次' },
  { key: 'chat', label: 'AI 学习会话', icon: 'chat', hint: '自然语言开始，动态组件' },
  { key: 'resources', label: '资料与资源', icon: 'book', hint: '课程 / 文档 / 真题' },
  { key: 'insights', label: '学习体检', icon: 'chart', hint: '真实账本与去偏诊断' },
  { key: 'tools', label: '工具与沙箱', icon: 'tools', hint: 'SQL / Python / 抽题' },
]

const THEME_LABEL: Record<string, string> = { system: '跟随系统', light: '浅色', dark: '深色' }

export function Sidebar({ onHelp, open, onClose }: { onHelp: () => void; open: boolean; onClose: () => void }) {
  const {
    view, setView, pack, switchPack, overview, sessions, activeId, selectSession, newSession,
    deleteSession, theme, cycleTheme, packName, sseStatus,mode,
  } = useStudio()
  const [confirmId, setConfirmId] = useState<string | null>(null)
  const packs = overview?.packs || []
  const go = (v: View) => { setView(v); onClose() }
  return (
    <>
      {open && <div className="sidebar-scrim" onClick={onClose} aria-hidden="true" />}
      <aside className={`sidebar ${open ? 'is-open' : ''}`} aria-label="主导航">
        <div className="sidebar-brand">
          <span className="brand-mark">LF</span>
          <div><b>LearnForge</b><span>Studio · 3.8.1</span></div>
          <button type="button" className="icon-btn sidebar-close" aria-label="收起导航" onClick={onClose}><Icon name="x" size={16} /></button>
        </div>
        <div className="pack-switch">
          <label className="lf-eyebrow" htmlFor="pack-select">{view === 'goals' ? '题库与会话学科' : '当前学科'}</label>
          <select id="pack-select" className="lf-input lf-input-sm" value={pack} onChange={(e) => switchPack(e.target.value)} aria-label="切换学科包">
            {packs.length === 0 && <option value={pack}>{packName}</option>}
            {packs.map((p) => <option key={p.pack} value={p.pack}>{p.name || p.pack}</option>)}
          </select>
        </div>
        <nav className="sidebar-nav" aria-label="工作台导航">
          {NAV.map((n) => (
            <button key={n.key} type="button" className={`nav-item ${view === n.key ? 'is-active' : ''}`} onClick={() => go(n.key)} aria-current={view === n.key ? 'page' : undefined}>
              <span className="nav-icon"><Icon name={n.icon} size={18} /></span>
              <span className="nav-text"><b>{n.label}</b><span>{n.hint}</span></span>
            </button>
          ))}
        </nav>
        <div className="sidebar-sessions">
          <div className="sidebar-section-head"><span className="lf-eyebrow">会话</span><button type="button" className="icon-btn" aria-label="新建会话" onClick={() => { newSession(); onClose() }}><Icon name="plus" size={15} /></button></div>
          <div className="session-list">
            {sessions.slice(0, 8).map((s) => (
              <div key={s.id} className={`session-item ${s.id === activeId ? 'is-active' : ''}`}>
                <button type="button" className="session-main" onClick={() => { selectSession(s.id); onClose() }} title={s.title}>
                  <span className="session-title">{s.title}</span>
                  <span className="session-sub">{s.messages.length} 条 · {s.pack}</span>
                </button>
                <button type="button" className="session-del" aria-label={`删除会话 ${s.title}`} onClick={() => setConfirmId(s.id)}><Icon name="trash" size={13} /></button>
                {confirmId === s.id && (
                  <div className="session-confirm" role="alertdialog" aria-label="确认删除会话">
                    <span>删除？</span>
                    <button type="button" className="link-btn" onClick={() => { deleteSession(s.id); setConfirmId(null) }}>删除</button>
                    <button type="button" className="link-btn" onClick={() => setConfirmId(null)}>取消</button>
                  </div>
                )}
              </div>
            ))}
            {sessions.length === 0 && <div className="lf-muted session-empty">还没有会话。点右上角 + 或直接在输入框提问。</div>}
          </div>
        </div>
        <div className="sidebar-foot">
          <div className="sidebar-model">
            <span className={`status-dot sse-${sseStatus}`} />
            <span>{sseStatus === 'connected' ? '实时同步已连接' : sseStatus === 'reconnecting' ? '实时同步重连中' : '实时同步连接中'} · {mode==='deepseek'?'模型已连接':mode==='api'?'服务端 API':'模拟/导入模式'}</span>
          </div>
          <div className="sidebar-actions">
            <button type="button" className="sidebar-action" onClick={cycleTheme} title={`主题：${THEME_LABEL[theme]}`}>
              <Icon name={theme === 'system' ? 'system' : theme === 'light' ? 'sun' : 'moon'} size={16} /><span>{THEME_LABEL[theme]}</span>
            </button>
            <button type="button" className="sidebar-action" onClick={onHelp}><Icon name="keyboard" size={16} /><span>帮助</span></button>
          </div>
          <div className="sidebar-privacy">本机保存 · 模型连接可选</div>
        </div>
      </aside>
    </>
  )
}

export function MobileNav() {
  const { view, setView } = useStudio()
  return (
    <nav className="mobile-nav" aria-label="学习导航">
      {NAV.map((n) => (
        <button key={n.key} type="button" className={view === n.key ? 'is-active' : ''} onClick={() => setView(n.key)}>
          <Icon name={n.icon} size={19} /><span>{n.label.replace('AI ', '').replace('工具与沙箱', '工具')}</span>
        </button>
      ))}
    </nav>
  )
}
