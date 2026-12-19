import {Cards} from './components/Cards'
import {German} from './components/German'
import {Lenses} from './components/Lenses'
import {Life} from './components/Life'
import {World} from './components/World'
import {ProviderDialog} from './components/Provider'
import { Component, type ErrorInfo, type ReactNode, useEffect, useState } from 'react'
import { StudioProvider, useStudio } from './state/studio'
import { Sidebar, MobileNav } from './components/Sidebar'
import { GoalsView } from './components/GoalsView'
import { ChatView } from './components/ChatView'
import { ResourcesView } from './components/ResourcesView'
import { InsightsView } from './components/InsightsView'
import { ToolsView } from './components/ToolsView'
import { ImportPanel } from './components/ImportPanel'
import { HelpModal } from './components/HelpModal'
import { SymbolDock } from './components/SymbolBar'
import { Icon } from './components/Icon'
import { Explore } from './components/Explore'
import type { View } from './protocol/types'

const WORKBENCH_VIEWS = new Set<View>(['goals', 'chat', 'resources', 'insights', 'tools'])

interface ErrorBoundaryProps {
  children: ReactNode
  onBackToExplore?: () => void
}

interface ErrorBoundaryState {
  error: Error | null
}

class ShellErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('LearnForge UI render error:', error, info)
  }

  private handleBack = () => {
    this.props.onBackToExplore?.()
    this.setState({ error: null })
  }

  private handleRetry = () => {
    this.setState({ error: null })
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <main
        role="alert"
        style={{
          minHeight: '100dvh',
          display: 'grid',
          placeItems: 'center',
          padding: '24px',
          background: 'var(--lf-bg)',
          color: 'var(--lf-ink)',
        }}
      >
        <section
          style={{
            width: 'min(520px, 100%)',
            padding: '24px',
            borderRadius: '16px',
            background: 'var(--lf-surface)',
            border: '1px solid var(--lf-line-strong)',
          }}
        >
          <h1 style={{ fontSize: '20px', marginBottom: '10px' }}>页面渲染遇到异常</h1>
          <p style={{ color: 'var(--lf-ink-2)', marginBottom: '14px' }}>
            当前视图发生未预期错误，你的本地学习记录未被清除。请刷新页面或返回探索台继续使用。
          </p>
          {this.state.error.message && (
            <p style={{ fontSize: '13px', color: 'var(--lf-danger)', marginBottom: '16px', overflowWrap: 'anywhere' }}>
              {this.state.error.message}
            </p>
          )}
          <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                padding: '8px 14px',
                borderRadius: '10px',
                border: '1px solid transparent',
                background: 'var(--lf-ink)',
                color: 'var(--lf-bg)',
                fontWeight: 600,
              }}
            >
              刷新页面
            </button>
            <button
              type="button"
              onClick={this.handleBack}
              style={{
                padding: '8px 14px',
                borderRadius: '10px',
                border: '1px solid var(--lf-line-strong)',
                background: 'var(--lf-surface-2)',
                color: 'var(--lf-ink)',
              }}
            >
              返回探索台
            </button>
            <button
              type="button"
              onClick={this.handleRetry}
              style={{
                padding: '8px 14px',
                borderRadius: '10px',
                border: '1px solid var(--lf-line-strong)',
                background: 'transparent',
                color: 'var(--lf-ink)',
              }}
            >
              重试当前视图
            </button>
          </div>
        </section>
      </main>
    )
  }
}

function Shell() {
  const { view, toast, packName, overview, pack } = useStudio()
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [focusReading, setFocusReading] = useState(false)
  const isWorkbench = WORKBENCH_VIEWS.has(view)

  useEffect(() => {
    const onToggle = () => setFocusReading((v) => !v)
    window.addEventListener('lf:toggle-focus-reading', onToggle)
    return () => window.removeEventListener('lf:toggle-focus-reading', onToggle)
  }, [])

  useEffect(() => {
    if (view !== 'chat') setFocusReading(false)
  }, [view])

  useEffect(() => {
    if (!focusReading) return
    const onEsc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (document.querySelector('dialog[open], .modal-backdrop, .drawer-backdrop')) return
      setFocusReading(false)
    }
    document.addEventListener('keydown', onEsc)
    return () => document.removeEventListener('keydown', onEsc)
  }, [focusReading])

  useEffect(() => {
    if (!isWorkbench) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        const input = document.querySelector('.composer-input') as HTMLTextAreaElement | null
        input?.focus()
        return
      }
      if (e.altKey && e.key.toLowerCase() === 's') {
        e.preventDefault()
        window.dispatchEvent(new CustomEvent('lf:toggle-symbols'))
        return
      }
      if (e.key !== '?' || e.metaKey || e.ctrlKey || e.altKey) return
      const tag = (document.activeElement?.tagName || '').toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || (document.activeElement as HTMLElement)?.isContentEditable) return
      e.preventDefault()
      setHelpOpen(true)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [isWorkbench])

  const toastNode = toast ? <div className="toast" role="status" aria-live="polite">{toast}</div> : null

  const content =
    view === 'cards' ? <Cards /> :
    view === 'german' ? <German /> :
    view === 'lenses' ? <Lenses /> :
    view === 'life' ? <Life /> :
    view === 'world' ? <World /> :
    view === 'explore' ? <Explore /> : (
      <div className={`app-root${focusReading && view === 'chat' ? ' focus-reading' : ''}`}>
        <a className="skip-link" href="#lf-main">跳到主内容</a>
        <Sidebar onHelp={() => setHelpOpen(true)} open={sidebarOpen} onClose={() => setSidebarOpen(false)} />
        <div className="app-main">
          <header className="mobile-topbar">
            <button type="button" className="icon-btn" aria-label="打开导航" onClick={() => setSidebarOpen(true)}><Icon name="menu" /></button>
            <div className="mobile-brand"><span className="brand-mark">LF</span><b>LearnForge</b><span>{packName}</span></div>
            <button type="button" className="icon-btn" aria-label="帮助" onClick={() => setHelpOpen(true)}><Icon name="keyboard" size={17} /></button>
          </header>
          <main id="lf-main" className="zone-main" tabIndex={-1}>
            {view === 'goals' && <GoalsView />}
            {view === 'chat' && <ChatView focusReading={focusReading} onToggleFocusReading={() => setFocusReading((v) => !v)} />}
            {view === 'resources' && <ResourcesView />}
            {view === 'insights' && <InsightsView />}
            {view === 'tools' && <ToolsView />}
          </main>
        </div>
        <MobileNav />
        <ImportPanel />
        <HelpModal open={helpOpen} onClose={() => setHelpOpen(false)} />
        <SymbolDock />
        <span className="sr-only" data-testid="pack-status">{pack} {overview?.version || ''}</span>
      </div>
    )

  return <>{content}{toastNode}</>
}

function GuardedShell() {
  const { setView } = useStudio()
  return (
    <ShellErrorBoundary onBackToExplore={() => setView('explore')}>
      <Shell />
    </ShellErrorBoundary>
  )
}

export default function App() {
  return <StudioProvider><GuardedShell /><ProviderDialog/></StudioProvider>
}
