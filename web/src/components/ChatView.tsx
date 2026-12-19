import {showProvider,activeProvider,activeLabel} from '../lib/deepseek'
import {LiveLab,MentorBar} from './LiveLab'
import {Dialogue} from './Dialogue'
import React, { useEffect, useRef, useState } from 'react'
import { useStudio } from '../state/studio'
import { LessonText, readableText } from '../lib/LessonText'
import { LESSON_DEMO } from '../lib/lesson'
import { GenUIList } from './GenUI'
import { Icon } from './Icon'
import { SymbolBar, insertAtCaret } from './SymbolBar'
import { loadDrafts, saveDraft } from '../lib/storage'

function timeLabel(iso: string): string {
  try { return new Date(iso).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) } catch { return '' }
}

function ModeBadge({ mode, simulated }: { mode?: string; simulated?: boolean }) {
  if (mode === 'deepseek') return <span className="lf-badge badge-ok">远程模型</span>
  if (mode === 'api') return <span className="lf-badge badge-ok">真实 API 流式</span>
  if (mode === 'import') return <span className="lf-badge badge-info">外部 AI 导入</span>
  return <span className="lf-badge badge-warn">{simulated ? '本地模拟演示模式' : '本地模拟'}</span>
}

type SpeechState = { id: string; rate: 1 | 0.8 } | null

const APS_EXAMINER_PROMPT =
  'Please act as an APS (Akademische Prüfstelle) English-language interviewer. ' +
  'Ask me one focused conceptual or experimental question at a time in clear academic English, ' +
  'wait for my answer, and point out technical gaps, imprecise terminology, or weak logic before moving on.\n\n' +
  'Course / Lab Notes:\n'

function isSpeechSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    typeof window.SpeechSynthesisUtterance === 'function'
  )
}

function cleanSpeechText(raw: string): string {
  return readableText(raw)
    .replace(/```[\s\S]*?```/g, (block) => block.replace(/```[^\n]*\n?|```/g, ''))
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s*>\s?/gm, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function detectSpeechLang(text: string): string {
  const zhCount = (text.match(/[\u4e00-\u9fff]/g) || []).length
  const latinCount = (text.match(/[A-Za-z]/g) || []).length
  const deSpecialCount = (text.match(/[äöüßÄÖÜ]/g) || []).length
  const deWordHits = (
    text.match(/\b(der|das|ein|eine|und|ist|sind|nicht|mit|für|auf|ich|wir|sie|von|aus|bei|über|unter|wenn|weil|aber|oder|dass|wird|werden|kann|können|muss|soll|haben|sein)\b/gi) || []
  ).length
  if (latinCount > zhCount && (deSpecialCount >= 1 || deWordHits >= 2)) {
    return 'de-DE'
  }
  const total = zhCount + latinCount
  if (total > 0 && latinCount / total >= 0.55) {
    return 'en-US'
  }
  return 'zh-CN'
}

function MessageBubble({
  message,
  onRetry,
  insert,
  speaking,
  ttsSupported,
  onToggleSpeech,
}: {
  insert: (text: string) => void
  message: import('../protocol/types').ChatMessage
  onRetry: () => void
  speaking: SpeechState
  ttsSupported: boolean
  onToggleSpeech: (id: string, text: string, rate: 1 | 0.8) => void
}) {
  const isUser = message.role === 'user'
  const playingNormal = speaking?.id === message.id && speaking.rate === 1
  const playingSlow = speaking?.id === message.id && speaking.rate === 0.8
  return (
    <div className={`msg-row ${isUser ? 'is-user' : 'is-assistant'}`}>
      {!isUser && <div className="msg-avatar" aria-hidden="true">LF</div>}
      <div className="msg-main">
        <div className="msg-head">
          <span className="msg-name">{isUser ? '你' : '学习教练'}</span>
          {!isUser && <ModeBadge mode={message.mode} simulated={message.meta?.simulated} />}
          {message.strategy&&<span className="lf-badge badge-info">{message.strategy}</span>}
          {message.meta?.model && <span className="lf-muted">{message.meta.model}</span>}
          <time className="msg-time" dateTime={message.at}>{timeLabel(message.at)}</time>
        </div>
        <div className={`msg-bubble ${message.status === 'error' ? 'is-error' : ''}`}>
          {message.text ? (isUser ? <div className="user-text">{message.text}</div> : <LessonText text={message.text} streaming={message.status === 'streaming'} />) : null}
          {message.status === 'streaming' && <span className="stream-caret" aria-label="正在生成" />}
          {message.status === 'streaming' && !message.text && message.mode==='deepseek' && <small>{message.guide==='lab'?'正在构造实验并检查参数范围…':'模型正在思考…'}</small>}
          {message.status === 'streaming' && !message.text && <span className="typing-dots" aria-hidden="true"><i /><i /><i /></span>}
          {message.error && <div className="lf-inline-error">{message.error}<button type="button" className="link-btn" onClick={onRetry}>重试</button></div>}
          {message.status === 'interrupted' && <div className="msg-note">已停止生成；已生成内容保留。</div>}
        </div>
        {!isUser && message.text && message.status!=='streaming' && (
          <>
            <Dialogue message={message} insert={insert}/>
            <div className="tts-bar" role="group" aria-label="语音朗读">
              <button
                type="button"
                className={`tts-btn ${playingNormal ? 'is-playing' : ''}`}
                disabled={!ttsSupported}
                aria-pressed={playingNormal}
                title={ttsSupported ? '按自动识别语种朗读本条回复' : '当前浏览器不支持语音朗读'}
                onClick={() => onToggleSpeech(message.id, message.text, 1)}
              >
                <Icon name={playingNormal ? 'stop' : 'audio'} size={13} />
                {playingNormal ? '停止' : '朗读'}
              </button>
              <button
                type="button"
                className={`tts-btn ${playingSlow ? 'is-playing' : ''}`}
                disabled={!ttsSupported}
                aria-pressed={playingSlow}
                title={ttsSupported ? '以 0.8 倍慢速朗读（适合精听外语）' : '当前浏览器不支持语音朗读'}
                onClick={() => onToggleSpeech(message.id, message.text, 0.8)}
              >
                {playingSlow ? '停止' : '0.8× 慢速'}
              </button>
            </div>
          </>
        )}
        {message.mode==='deepseek'&&message.status==='done'&&message.guide!=='normal'&&!message.lab&&<div className="help-turn">
          <button onClick={()=>insert('给我一点提示，举个具体例子，示范第一步。')}>给点提示</button>
          <button onClick={()=>insert('请直接讲清楚这个概念，给出一个例子和它的边界。')}>直接讲解</button>
          <button onClick={()=>insert('请收束这段讨论。分清我的观点、你的判断和我们尚未验证的假设。')}>收束讨论</button>
        </div>}
        {message.lab&&<LiveLab id={message.id} spec={message.lab} insert={insert}/>}
        {message.cards && message.cards.length > 0 && <div className="msg-cards"><GenUIList scope={message.id} components={message.cards} /></div>}
      </div>
    </div>
  )
}

function Composer({ onOpenConn, onOpenImport, bridge }: { bridge:React.MutableRefObject<(value:string)=>void>; onOpenConn: () => void; onOpenImport: () => void }) {
  const { sendMessage, appendAssistant, streaming, stopStreaming, mode, setMode, activeSession, freePrompt, showToast, packName,overview } = useStudio()
  const draftKey = `chat:${activeSession?.id || 'new'}`
  const [text, setText] = useState(() => loadDrafts()[draftKey] || '')
  const [showSymbols, setShowSymbols] = useState(false)
  const ref = useRef<HTMLTextAreaElement>(null)
  useEffect(() => { setText(loadDrafts()[draftKey] || '') }, [draftKey])
  useEffect(() => { const el = ref.current; if (!el) return; el.style.height = 'auto'; el.style.height = `${Math.min(180, Math.max(52, el.scrollHeight))}px` }, [text])
  useEffect(()=>{
    bridge.current=(value)=>{
      const next=text+(text?'\n\n':'')+value
      setText(next)
      saveDraft(draftKey,next)
      requestAnimationFrame(()=>{ref.current?.focus();ref.current?.setSelectionRange(next.length,next.length)})
    }
  },[bridge,text,draftKey])
  const submit = async () => {
    if (!text.trim() || streaming) return
    const value = text
    setText('')
    saveDraft(draftKey, '')
    await sendMessage(value)
  }
  const quick = [
    '先让我自己试一道题',
    '用关系代数讲清自然连接',
    '德语冠词总错，帮我练',
    '给我看一个可拖动参数的分布',
  ]
  const copyPrompt = async () => {
    const prompt = freePrompt()
    try {
      await navigator.clipboard.writeText(prompt)
      showToast('已复制脱敏提示词，可粘贴到任意免费 AI')
    } catch {
      const ta = document.createElement('textarea')
      ta.value = prompt
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      ta.remove()
      showToast('已复制脱敏提示词')
    }
  }
  const applyApsPreset = () => {
    const trimmed = text.trim()
    let next = text
    if (!trimmed) {
      next = APS_EXAMINER_PROMPT
    } else if (!text.includes('APS (Akademische Prüfstelle)')) {
      next = `${APS_EXAMINER_PROMPT}${text}`
    }
    if (next !== text) {
      setText(next)
      saveDraft(draftKey, next)
    }
    requestAnimationFrame(() => {
      const el = ref.current
      if (!el) return
      el.focus()
      el.setSelectionRange(next.length, next.length)
    })
  }
  return (
    <div className="composer-wrap">
      <MentorBar draft={text} clear={()=>{setText('');saveDraft(draftKey,'')}}/>
      <div className="lesson-tools">
        <button type="button" className="lesson-demo" disabled={streaming} onClick={()=>appendAssistant(JSON.stringify(LESSON_DEMO))}>一键精排示例</button>
        <span>无需 API · 试着说「请用精排讲解……」</span>
      </div>
      {mode!=='deepseek'&&<div className="quick-row">
        {quick.map((q) => <button key={q} type="button" className="quick-chip" onClick={() => { void sendMessage(q) }}>{q}</button>)}
      </div>}
      <div className={`composer ${streaming ? 'is-streaming' : ''}`}>
        <div className="composer-top">
          <span className="composer-context">{mode==='deepseek'?activeLabel():packName} · {activeSession?.title || '新会话'}</span>
          <div className="composer-top-actions">
            <button
              type="button"
              className="preset-pill"
              data-testid="aps-preset-btn"
              onMouseDown={(e) => e.preventDefault()}
              onClick={applyApsPreset}
              title="填入 APS 英文审核官开场模板（不自动发送，可先贴入课程笔记）"
            >
              APS 英文考官
            </button>
            <div className="composer-modes" role="group" aria-label="会话模式">
              <button type="button" className={`mode-pill ${mode === 'sim' ? 'is-active' : ''}`} onClick={() => setMode('sim')}>本地模拟</button>
              {overview?.llm.configured&&<button type="button" className={`mode-pill ${mode === 'api' ? 'is-active' : ''}`} onClick={() => setMode('api')}>服务端 API</button>}
              <button type="button" className="mode-pill" onClick={onOpenConn} aria-label="打开模型连接设置"><Icon name="settings" size={13} /> {activeProvider()?(activeLabel()):'API 密钥'}</button>
            </div>
          </div>
        </div>
        <textarea ref={ref} className="composer-input" rows={2} value={text} placeholder={mode==="deepseek"?"想聊什么？直接输入问题…":"输入问题，或先点上方「连接 API」…"}
          onChange={(e) => { setText(e.target.value); saveDraft(draftKey, e.target.value) }}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit() } }}
          aria-label="学习请求输入框" />
        <div className="composer-foot">
          <div className="composer-tools">
            <button type="button" className={`tool-btn ${showSymbols ? 'is-active' : ''}`} aria-label="快捷符号" onClick={() => setShowSymbols((s) => !s)}>π</button>
            <button type="button" className="tool-btn" onClick={copyPrompt} aria-label="复制免费 AI 提示词"><Icon name="copy" size={15} /> 复制提示词</button>
            <button type="button" className="tool-btn" onClick={onOpenImport} aria-label="粘贴外部 AI 结果"><Icon name="link" size={15} /> 粘贴导入</button>
            {mode === 'sim' && <span className="sim-note">本地模拟演示模式：不会调用外部模型</span>}
          </div>
          <div className="composer-send">
            {streaming ? <button type="button" className="lf-btn lf-btn-danger lf-btn-sm" onClick={stopStreaming}><Icon name="stop" size={14} /> 停止</button> : <button type="button" className="lf-btn lf-btn-primary" onClick={submit} disabled={!text.trim()}><Icon name="send" size={15} /> 发送</button>}
          </div>
        </div>
      </div>
      {showSymbols && <SymbolBar onInsert={(s) => { if (!insertAtCaret(s)) { setText((t) => t + s); ref.current?.focus() } }} />}
      <div className="composer-hint">Enter 发送 · Shift+Enter 换行 · 符号条插入不抢焦点</div>
    </div>
  )
}

function EmptyState() {
  const { sendMessage, packName } = useStudio()
  const cards = [
    { icon: 'spark', title: '讲清一个概念', text: '先定义、再讲机制、给例子，最后用一个“为什么”检查我。', prompt: '请用一个具体例子讲清这个学科里最容易混淆的概念，并向我提一个检查问题。' },
    { icon: 'check', title: '先让我自己试', text: '不要先讲答案；给我一道题，答错再针对具体步骤讲。', prompt: '先让我自己试一道题，不要先讲解。' },
    { icon: 'chart', title: '打开可视化', text: '拖动参数观察规律，再回答一个观察题。', prompt: '用正态分布和二项分布做可拖动的概率实验。' },
    { icon: 'book', title: '推荐优质资源', text: '查找适合当前阶段的课程、文档和练习。', prompt: '推荐这个学科经核查的优质外部资源，并说明适用水平与理由。' },
  ]
  return (
    <div className="empty-state">
      <div className="empty-hero">
        <span className="lf-badge badge-soft">AI 原生学习工作台</span>
        <h1>今天想学什么？</h1>
        <p>说说你的学习目标，或从下面选一个起点。题库练习提交后会记录成绩。</p>
        <div className="empty-pack">当前学科：<b>{packName}</b> · 可在左上角切换</div>
      </div>
      <div className="empty-grid">
        {cards.map((c) => (
          <button key={c.title} type="button" className="empty-card" onClick={() => { void sendMessage(c.prompt) }}>
            <span className="empty-icon"><Icon name={c.icon} size={20} /></span>
            <b>{c.title}</b><span>{c.text}</span><span className="empty-go">开始 →</span>
          </button>
        ))}
      </div>
    </div>
  )
}

function RightRail({ onOpenConn }: { onOpenConn: () => void }) {
  const { overview, pack, packName, setView, activeSession, newSession, refreshOverview } = useStudio()
  const p = overview?.packs.find((x) => x.pack === pack)
  return (
    <aside className="right-rail" aria-label="学习脉搏">
      <div className="rail-card">
        <div className="rail-head"><span className="lf-eyebrow">学习脉搏</span><button type="button" className="icon-btn" aria-label="刷新" onClick={() => { void refreshOverview() }}><Icon name="spark" size={14} /></button></div>
        <div className="rail-pack">{packName}<span>{p ? `${p.questions} 题 · ${p.concepts} 个知识点` : '正在读取…'}</span></div>
        <div className="rail-stats">
          <div><b>{overview?.attempts ?? 0}</b><span>累计作答</span></div>
          <div><b>{overview?.open_errors ?? 0}</b><span>待订正</span></div>
          <div><b>{p?.due_chunks ?? 0}</b><span>到期语块</span></div>
        </div>
        <button type="button" className="lf-btn lf-btn-soft lf-btn-sm rail-btn" onClick={() => setView('insights')}>查看学习体检 →</button>
      </div>
      <div className="rail-card">
        <div className="rail-head"><span className="lf-eyebrow">会话</span><button type="button" className="icon-btn" aria-label="新建会话" onClick={() => newSession()}><Icon name="plus" size={14} /></button></div>
        {activeSession ? <div className="rail-session"><b>{activeSession.title}</b><span>{activeSession.messages.length} 条消息 · {packName}</span></div> : <div className="lf-muted">还没有会话。发一句话就开始。</div>}
        <div className="rail-tip">提示：切换学科会新建/切换到该学科的独立会话，旧学科筛选与交卷结果不会残留。</div>
      </div>
      <div className="rail-card rail-mode">
        <div className="lf-eyebrow">模型与隐私</div>
        <p>请选择密钥所属平台。切换服务商需重新填写密钥。</p>
        <button type="button" className="link-btn" onClick={onOpenConn}>API 密钥与连接 →</button>
      </div>
    </aside>
  )
}

export function ChatView({
  focusReading = false,
  onToggleFocusReading,
}: {
  focusReading?: boolean
  onToggleFocusReading?: () => void
}) {
  const bridge=useRef<(value:string)=>void>(()=>{})
  const insert=(v:string)=>bridge.current(v)
  const { activeSession, streaming, retryLast, newSession, setView } = useStudio()

  const { openImport } = useStudio()
  const scrollRef = useRef<HTMLDivElement>(null)
  const [speaking, setSpeaking] = useState<SpeechState>(null)
  const activeUtteranceRef = useRef<SpeechSynthesisUtterance | null>(null)
  const ttsSupported = isSpeechSupported()

  const stopSpeech = () => {
    activeUtteranceRef.current = null
    if (ttsSupported) {
      try { window.speechSynthesis.cancel() } catch {}
    }
    setSpeaking(null)
  }

  const toggleSpeech = (messageId: string, rawText: string, rate: 1 | 0.8) => {
    if (!ttsSupported) return
    if (speaking?.id === messageId && speaking.rate === rate) {
      stopSpeech()
      return
    }
    const plain = cleanSpeechText(rawText)
    if (!plain) return
    try {
      window.speechSynthesis.cancel()
      const lang = detectSpeechLang(plain)
      const utterance = new window.SpeechSynthesisUtterance(plain)
      utterance.lang = lang
      utterance.rate = rate
      const voices = typeof window.speechSynthesis.getVoices === 'function' ? window.speechSynthesis.getVoices() : []
      const prefix = lang.slice(0, 2).toLowerCase()
      const matched =
        voices.find((v) => v.lang.toLowerCase() === lang.toLowerCase()) ||
        voices.find((v) => v.lang.toLowerCase().startsWith(prefix))
      if (matched) utterance.voice = matched
      activeUtteranceRef.current = utterance
      utterance.onend = () => {
        if (activeUtteranceRef.current === utterance) {
          activeUtteranceRef.current = null
          setSpeaking(null)
        }
      }
      utterance.onerror = () => {
        if (activeUtteranceRef.current === utterance) {
          activeUtteranceRef.current = null
          setSpeaking(null)
        }
      }
      setSpeaking({ id: messageId, rate })
      window.speechSynthesis.speak(utterance)
    } catch {
      activeUtteranceRef.current = null
      setSpeaking(null)
    }
  }

  useEffect(() => {
    stopSpeech()
  }, [activeSession?.id])

  useEffect(() => () => {
    activeUtteranceRef.current = null
    if (isSpeechSupported()) {
      try { window.speechSynthesis.cancel() } catch {}
    }
  }, [])

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    if (!activeSession || activeSession.messages.length === 0) { el.scrollTop = 0; return }
    el.scrollTop = el.scrollHeight
  }, [activeSession?.messages, streaming, activeSession])

  return (
    <div className="chat-view">
      <div className="chat-main">
        <div className="chat-header">
          <div>
            <div className="lf-eyebrow">对话 · 质疑 · 反思</div>
            <h2>{activeSession?.title || 'AI 学习会话'}</h2>
          </div>
          <div className="chat-header-actions">
            <Dialogue insert={insert}/>
            <button
              type="button"
              className={`lf-btn lf-btn-sm ${focusReading ? 'lf-btn-soft is-active' : 'lf-btn-ghost'}`}
              aria-pressed={focusReading}
              data-testid="focus-reading-btn"
              title={focusReading ? '退出专注阅读 (Esc)' : '专注阅读：收起左右栏，加宽讲义阅读区'}
              onClick={() => (onToggleFocusReading ? onToggleFocusReading() : window.dispatchEvent(new CustomEvent('lf:toggle-focus-reading')))}
            >
              {focusReading ? (
                <Icon name="x" size={15} />
              ) : (
                <svg width={15} height={15} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" />
                </svg>
              )}
              {focusReading ? '退出专注' : '专注阅读'}
            </button>
            <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => newSession()}><Icon name="plus" size={15} /> 新会话</button>
            <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setView('resources')}><Icon name="book" size={15} /> 资源</button>
          </div>
        </div>
        <div className="chat-scroll" ref={scrollRef} aria-live="polite">
          {!activeSession || activeSession.messages.length === 0 ? <EmptyState /> : (
            <div className="msg-list">
              {activeSession.messages.map((m) => (
                <MessageBubble
                  insert={insert}
                  key={m.id}
                  message={m}
                  speaking={speaking}
                  ttsSupported={ttsSupported}
                  onToggleSpeech={toggleSpeech}
                  onRetry={() => { void retryLast() }}
                />
              ))}
            </div>
          )}
        </div>
        <Composer bridge={bridge} onOpenConn={showProvider} onOpenImport={() => openImport(undefined, { mode: 'any' })} />
      </div>
      <RightRail onOpenConn={showProvider} />

    </div>
  )
}

