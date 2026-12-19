import { useEffect, useRef, useState } from 'react'
import { useStudio } from '../state/studio'

export const SYMBOLS = ['π', 'σ', '⋈', '∪', '∩', '−', 'ρ', '≥', '≤', '≠', 'ä', 'ö', 'ü', 'ß', '→', '∀', '∃', '∈', '⊆', '×', '÷', '√', '∑', '∫', '≈', '∞', '∧', '∨', '¬']

export function insertAtCaret(sym: string): boolean {
  const el = document.activeElement as HTMLInputElement | HTMLTextAreaElement | null
  if (!el || !('value' in el) || typeof el.selectionStart !== 'number') return false
  const start = el.selectionStart
  const end = el.selectionEnd ?? start
  const before = el.value.slice(0, start)
  const after = el.value.slice(end)
  const next = `${before}${sym}${after}`
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
  if (setter) setter.call(el, next)
  else el.value = next
  el.dispatchEvent(new Event('input', { bubbles: true }))
  const pos = start + sym.length
  el.setSelectionRange(pos, pos)
  el.focus()
  return true
}

export function SymbolBar({ compact = false, onInsert }: { compact?: boolean; onInsert?: (sym: string) => void }) {
  return (
    <div className={`symbol-bar ${compact ? 'is-compact' : ''}`} role="toolbar" aria-label="快捷符号输入">
      <span className="symbol-label">快捷符号</span>
      {SYMBOLS.map((s) => (
        <button key={s} type="button" className="symbol-btn" title={`插入 ${s}`} aria-label={`插入 ${s}`}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => { if (onInsert) onInsert(s); else insertAtCaret(s) }}>{s}</button>
      ))}
    </div>
  )
}

export function SymbolDock() {
  const { view } = useStudio()
  const [open, setOpen] = useState(false)
  const [hasEditable, setHasEditable] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const toggle = () => setOpen((o) => !o)
    window.addEventListener('lf:toggle-symbols', toggle)
    return () => window.removeEventListener('lf:toggle-symbols', toggle)
  }, [])
  useEffect(() => {
    const onFocus = (e: FocusEvent) => {
      const el = e.target as HTMLElement
      setHasEditable(el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')
    }
    const onBlur = (e: FocusEvent) => {
      const el = e.target as HTMLElement
      if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') setHasEditable(false)
    }
    document.addEventListener('focusin', onFocus)
    document.addEventListener('focusout', onBlur)
    return () => { document.removeEventListener('focusin', onFocus); document.removeEventListener('focusout', onBlur) }
  }, [])
  if (view !== 'chat') return null
  return (
    <div className={`symbol-dock ${hasEditable ? 'has-editable' : ''}`} ref={ref}>
      {open && (
        <div className="symbol-dock-panel">
          <div className="symbol-dock-head"><b>快捷符号</b><button type="button" className="icon-btn" aria-label="关闭符号面板" onClick={() => setOpen(false)}>×</button></div>
          <SymbolBar compact />
          <div className="lf-muted">点击后插入到当前光标处，不抢焦点；支持关系代数、数学与德语变音。</div>
        </div>
      )}
      <button type="button" className={`symbol-dock-toggle ${open ? 'is-open' : ''}`} aria-label="打开快捷符号面板" aria-expanded={open} onMouseDown={(e) => e.preventDefault()} onClick={() => setOpen((o) => !o)}>π</button>
    </div>
  )
}
