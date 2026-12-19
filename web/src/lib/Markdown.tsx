import React from 'react'

type InlineNode = { type: 'text'; value: string } | { type: 'strong'; value: string } | { type: 'em'; value: string } | { type: 'code'; value: string }

function parseInline(text: string): InlineNode[] {
  const out: InlineNode[] = []
  let i = 0
  let buffer = ''
  const flush = () => { if (buffer) { out.push({ type: 'text', value: buffer }); buffer = '' } }
  while (i < text.length) {
    if (text.startsWith('**', i)) {
      const end = text.indexOf('**', i + 2)
      if (end > i + 2) { flush(); out.push({ type: 'strong', value: text.slice(i + 2, end) }); i = end + 2; continue }
    }
    if (text[i] === '`') {
      const end = text.indexOf('`', i + 1)
      if (end > i + 1) { flush(); out.push({ type: 'code', value: text.slice(i + 1, end) }); i = end + 1; continue }
    }
    if (text[i] === '*' && text[i + 1] !== '*') {
      const end = text.indexOf('*', i + 1)
      if (end > i + 1) { flush(); out.push({ type: 'em', value: text.slice(i + 1, end) }); i = end + 1; continue }
    }
    buffer += text[i]
    i += 1
  }
  flush()
  return out
}

function Inline({ text }: { text: string }) {
  return <>{parseInline(text).map((node, i) => {
    if (node.type === 'strong') return <strong key={i}>{node.value}</strong>
    if (node.type === 'em') return <em key={i}>{node.value}</em>
    if (node.type === 'code') return <code key={i} className="md-code">{node.value}</code>
    return <React.Fragment key={i}>{node.value}</React.Fragment>
  })}</>
}

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const blocks: React.ReactNode[] = []
  let list: { ordered: boolean; items: string[] } | null = null
  let code: { lang: string; lines: string[] } | null = null
  const flushList = () => {
    if (!list) return
    const Tag = list.ordered ? 'ol' : 'ul'
    blocks.push(<Tag key={`l-${blocks.length}`}>{list.items.map((item, i) => <li key={i}><Inline text={item} /></li>)}</Tag>)
    list = null
  }
  for (const line of lines) {
    if (code) {
      if (line.trim().startsWith('```')) {
        blocks.push(
          <pre key={`c-${blocks.length}`} className="md-pre" data-lang={code.lang || 'text'}>
            <code>{code.lines.join('\n')}</code>
          </pre>,
        )
        code = null
      } else {
        code.lines.push(line)
      }
      continue
    }
    const fence = line.match(/^\s*```([\w-]*)\s*$/)
    if (fence) { flushList(); code = { lang: fence[1] || 'text', lines: [] }; continue }
    if (!line.trim()) { flushList(); continue }
    const heading = line.match(/^(#{1,3})\s+(.*)$/)
    if (heading) {
      flushList()
      const level = heading[1].length
      const content = <Inline text={heading[2]} />
      blocks.push(level === 1 ? <h2 key={blocks.length}>{content}</h2> : level === 2 ? <h3 key={blocks.length}>{content}</h3> : <h4 key={blocks.length}>{content}</h4>)
      continue
    }
    const quote = line.match(/^>\s?(.*)$/)
    if (quote) { flushList(); blocks.push(<blockquote key={blocks.length}><Inline text={quote[1]} /></blockquote>); continue }
    const ordered = line.match(/^\s*(\d+)[.)]\s+(.*)$/)
    if (ordered) {
      if (!list || !list.ordered) { flushList(); list = { ordered: true, items: [] } }
      list.items.push(ordered[2])
      continue
    }
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/)
    if (bullet) {
      if (!list || list.ordered) { flushList(); list = { ordered: false, items: [] } }
      list.items.push(bullet[1])
      continue
    }
    flushList()
    blocks.push(<p key={blocks.length}><Inline text={line} /></p>)
  }
  if (code) blocks.push(<pre key={`c-${blocks.length}`} className="md-pre"><code>{code.lines.join('\n')}</code></pre>)
  flushList()
  return <div className="md">{blocks}</div>
}
