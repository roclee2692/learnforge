import { useEffect, useRef } from 'react'

/** Focus trap, Escape close and focus return for modal/drawer dialogs. */
export function useDialog(open: boolean, onClose: () => void) {
  const ref = useRef<HTMLElement | null>(null)
  const previous = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (!open) return
    previous.current = document.activeElement as HTMLElement
    const timer = window.setTimeout(() => {
      const node = ref.current
      if (!node) return
      const first = node.querySelector<HTMLElement>('textarea, input, button, [href], select, [tabindex]:not([tabindex="-1"])')
      first?.focus()
    }, 0)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose() }
      if (e.key !== 'Tab' || !ref.current) return
      const nodes = Array.from(ref.current.querySelectorAll<HTMLElement>('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter((n) => !n.hasAttribute('disabled') && n.offsetParent !== null)
      if (!nodes.length) return
      const first = nodes[0]
      const last = nodes[nodes.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('keydown', onKey)
      previous.current?.focus?.()
    }
  }, [open, onClose])
  return ref
}
