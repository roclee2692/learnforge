import { useEffect, useRef, useState } from 'react'
import { useStudio } from '../state/studio'
import { api } from '../lib/api'
import type { PublicQuestion } from '../protocol/types'
import { Icon } from './Icon'
import { questionCards } from '../data/tutor'

const TYPE_LABEL: Record<string, string> = {
  choice: '选择', judge: '判断', fill: '填空', calc: '计算', sql: 'SQL', short: '简答', sandbox: '沙箱', design: '设计', explain: '论述',
}

const PY_OK = `def add(a, b):
    return a + b

def square(x):
    return x * x
`
const PY_BAD = `import os
os.system("rm -rf /tmp/learnforge-demo")
`
const SHELL_OK = 'cat scores.txt | grep -v "^$" | sort -k2 -nr'
const SHELL_BAD = 'cat /etc/passwd | head'

function QuestionRow({ q, onUse }: { q: PublicQuestion; onUse: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <article className="q-row">
      <div className="q-row-main">
        <div className="q-row-top"><span className="lf-badge badge-bank">题库题</span><span className="lf-badge badge-ghost">{TYPE_LABEL[q.type] || q.type}</span><span className="lf-badge badge-ghost">{q.score} 分</span><span className="q-id">{q.id}</span></div>
        <div className="q-stem">{q.stem}</div>
        <div className="q-meta">{(q.concept || []).join(' · ') || '未标注知识点'}</div>
        {open && q.options && <div className="q-options-preview">{Object.entries(q.options).map(([k, v]) => <div key={k}><b>{k}</b>{v}</div>)}</div>}
      </div>
      <div className="q-row-actions">
        {q.options && <button type="button" className="link-btn" onClick={() => setOpen((o) => !o)}>{open ? '收起' : '看选项'}</button>}
        <button type="button" className="lf-btn lf-btn-soft lf-btn-sm" onClick={onUse}>放入会话</button>
      </div>
    </article>
  )
}

function QuestionBrowser() {
  const { pack, appendAssistant, setView, showToast } = useStudio()
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(10)
  const [q, setQ] = useState('')
  const [type, setType] = useState('')
  const [data, setData] = useState<{ total: number; pages: number; questions: PublicQuestion[] } | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const epoch = useRef(0)
  useEffect(() => {
    const my = ++epoch.current
    setLoading(true)
    const timer = window.setTimeout(() => {
      api.questions(pack, { page, page_size: size, q, type }).then((res) => {
        if (my === epoch.current) { setData(res); setError('') }
      }).catch((e) => { if (my === epoch.current) setError((e as Error).message) })
        .finally(() => { if (my === epoch.current) setLoading(false) })
    }, q ? 260 : 0)
    return () => { window.clearTimeout(timer); window.clearTimeout(timer) }
  }, [pack, page, size, q, type])
  useEffect(() => { setPage(1) }, [pack, q, type, size])
  useEffect(() => { setQ(''); setType(''); setPage(1); setData(null) }, [pack])
  const use = (question: PublicQuestion) => {
    appendAssistant(`从题库选取：${question.id}。这道题不会在作答前显示答案，提交后由确定性引擎判分。`, questionCards(question, pack, 'bank'))
    setView('chat')
    showToast('已放入当前会话')
  }
  return (
    <div className="lf-card">
      <div className="card-title-row"><h3>按条件即时抽题</h3><span className="lf-badge badge-ghost">题库公开字段 · 无答案</span></div>
      <div className="filters-row">
        <input className="lf-input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索题干 / 题号 / 题型 / 知识点…" aria-label="搜索题库" />
        <select className="lf-input" value={type} onChange={(e) => setType(e.target.value)} aria-label="题型">
          <option value="">全部题型</option>
          {Object.entries(TYPE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="lf-input" value={size} onChange={(e) => setSize(Number(e.target.value))} aria-label="每页数量">
          {[10, 20, 50].map((n) => <option key={n} value={n}>{n} 条/页</option>)}
        </select>
        <span className="lf-muted">{loading ? '加载中…' : data ? `${data.total} 条 · 第 ${page}/${data.pages} 页` : ''}</span>
      </div>
      {error && <div className="lf-inline-error">{error}</div>}
      <div className="q-list">
        {(data?.questions || []).map((question) => <QuestionRow key={question.id} q={question} onUse={() => use(question)} />)}
        {!loading && data?.questions.length === 0 && <div className="empty-inline">没有匹配的题。换关键词，或在会话里让我生成一道变式题。</div>}
      </div>
      <div className="pager-row">
        <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>上一页</button>
        <span className="lf-muted">第 {page} / {data?.pages || 1} 页</span>
        <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" disabled={!data || page >= data.pages} onClick={() => setPage((p) => p + 1)}>下一页</button>
      </div>
    </div>
  )
}

function SandboxPanel() {
  const [kind, setKind] = useState<'python' | 'shell'>('python')
  const [code, setCode] = useState(PY_OK)
  const [fixtures, setFixtures] = useState('{"scores.txt":"Alice 90\\nBob 78\\n\\nCara 95\\n"}')
  const [expected, setExpected] = useState('Cara 95\nAlice 90\nBob 78')
  const [result, setResult] = useState<Record<string, unknown> | null>(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (kind === 'python') { setCode(PY_OK); setExpected('') } else { setCode(SHELL_OK); setExpected('Cara 95\nAlice 90\nBob 78') }
    setResult(null); setMsg('')
  }, [kind])
  const run = async () => {
    setBusy(true); setMsg(''); setResult(null)
    try {
      const payload: Record<string, unknown> = kind === 'python'
        ? { code, test_cases: [{ expr: 'add(2, 3)', expected: 5 }, { expr: 'square(4)', expected: 16 }] }
        : { command: code, fixture_files: (() => { try { return JSON.parse(fixtures) } catch { return {} } })(), expected_stdout: expected }
      const r = await api.sandbox(kind, payload)
      setResult(r.data)
      setMsg(r.text)
    } catch (e) {
      setMsg(`运行失败：${(e as Error).message}`)
    } finally { setBusy(false) }
  }
  const load = (bad: boolean) => {
    if (kind === 'python') { setCode(bad ? PY_BAD : PY_OK); setExpected('') } else { setCode(bad ? SHELL_BAD : SHELL_OK); setExpected(bad ? '' : 'Cara 95\nAlice 90\nBob 78') }
    setResult(null); setMsg('')
  }
  return (
    <div className="lf-card sandbox-card">
      <div className="card-title-row"><h3>代码与命令沙箱</h3><span className="lf-badge badge-ghost">真实受限执行</span></div>
      <ol className="sandbox-steps">
        <li><b>选类型</b>：Python AST 白名单，或 Shell 结构化管道。</li>
        <li><b>点预设</b>：先看「合法预设」如何通过，再看「非法预设」如何被拦截。</li>
        <li><b>运行</b>：查看逐用例结果、stdout/stderr 与拦截原因。</li>
      </ol>
      <div className="filters-row">
        <select className="lf-input" value={kind} onChange={(e) => setKind(e.target.value as 'python' | 'shell')} aria-label="沙箱类型">
          <option value="python">Python</option><option value="shell">Shell</option>
        </select>
        <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => load(false)}>合法预设</button>
        <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => load(true)}>非法预设</button>
        <button type="button" className="lf-btn lf-btn-primary lf-btn-sm" onClick={run} disabled={busy}>{busy ? '运行中…' : '运行沙箱'}</button>
      </div>
      <label className="field"><span>{kind === 'python' ? 'Python 代码' : 'Shell 命令（结构化管道，无 shell=True）'}</span>
        <textarea className="lf-textarea code" rows={kind === 'python' ? 8 : 4} value={code} onChange={(e) => setCode(e.target.value)} spellCheck={false} />
      </label>
      {kind === 'shell' && <label className="field"><span>样例文件 JSON</span><textarea className="lf-textarea code" rows={3} value={fixtures} onChange={(e) => setFixtures(e.target.value)} spellCheck={false} /></label>}
      {kind === 'shell' && <label className="field"><span>期望 stdout</span><textarea className="lf-textarea code" rows={3} value={expected} onChange={(e) => setExpected(e.target.value)} spellCheck={false} /></label>}
      {msg && <div className={`sandbox-result ${String(result?.correct) === 'true' ? 'is-ok' : 'is-bad'}`}>{msg}</div>}
      {result && (
        <div className="sandbox-detail">
          <div className="sandbox-kv"><span>通过</span><b>{String(result.passed_cases ?? 0)}/{String(result.total_cases ?? 0)}</b><span>耗时</span><b>{Math.round(Number(result.duration_ms || 0))}ms</b></div>
          {result.blocked_reason ? <div className="lf-inline-error">拦截原因：{String(result.blocked_reason)}</div> : null}
          {result.error ? <div className="lf-inline-error">执行错误：{String(result.error)}</div> : null}
          {typeof result.stdout === 'string' && result.stdout && <pre className="sandbox-out">{result.stdout}</pre>}
          {typeof result.stderr === 'string' && result.stderr && <pre className="sandbox-out is-err">{result.stderr}</pre>}
        </div>
      )}
      <div className="lf-muted">沙箱不是装饰：它真的在子进程中执行，并限制 CPU、内存、输出与文件系统；合法/非法预设都来自真实执行结果。</div>
    </div>
  )
}

function ExportPanel() {
  const { pack, showToast } = useStudio()
  const [data, setData] = useState<Record<string, unknown> | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const run = async () => {
    setBusy(true); setErr('')
    try {
      const r = await api.exportNotebook(pack)
      setData(r.data)
      showToast('NotebookLM 离线包已导出')
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="lf-card">
      <div className="card-title-row"><h3>NotebookLM 离线包</h3><span className="lf-badge badge-ghost">导出不含盲测</span></div>
      <p className="lf-muted">把当前学科的概念图、体验记录与错题摘要导出为离线包，方便在 NotebookLM 等工具里继续整理；导出路径不包含 <code>holdout/</code>。</p>
      <button type="button" className="lf-btn lf-btn-primary lf-btn-sm" onClick={run} disabled={busy}>{busy ? '导出中…' : '一键导出'}</button>
      {err && <div className="lf-inline-error">{err}</div>}
      {data && <pre className="briefing-text export-preview">{JSON.stringify(data, null, 2)}</pre>}
    </div>
  )
}

export function ToolsView() {
  const { packName, setView } = useStudio()
  return (
    <div className="zone-view tools-view">
      <div className="zone-head">
        <div>
          <div className="lf-eyebrow">④ 工具与沙箱实验区</div>
          <h2>{packName} · 实验与检索</h2>
          <p className="zone-sub">这里保留传统按条件抽题、SQL/Python/Shell 沙箱与 NotebookLM 导出；所有判分仍走同一套确定性引擎。</p>
        </div>
        <div className="zone-actions"><button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setView('chat')}><Icon name="chat" size={15} /> 回到会话</button></div>
      </div>
      <div className="tool-grid">
        <QuestionBrowser />
        <SandboxPanel />
        <ExportPanel />
        <div className="lf-card type-lab">
          <div className="card-title-row"><h3>题型覆盖</h3><span className="lf-badge badge-ok">11 类控件</span></div>
          <p className="lf-muted">题目卡不会把选择题做成文本框，也不需要你手写 JSON。以下控件都由声明式协议下发，支持键盘与移动端：</p>
          <div className="type-chips">
            {['单项选择', '多项选择', '判断题', '单空填空', '多空填空', '点击配对', '拖拽/上下键排序', '简答论述', 'SQL 编辑器', 'Python/Shell 沙箱', '逐步推理'].map((t) => <span key={t} className="type-chip">{t}</span>)}
          </div>
          <div className="type-lab-note">在 AI 会话里说「先让我自己试一道 SQL 题」即可看到真实题卡；也可在上面的题库里点「放入会话」。</div>
        </div>
      </div>
    </div>
  )
}
