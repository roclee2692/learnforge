import { useEffect, useMemo, useState } from 'react'
import { useStudio } from '../state/studio'
import { CURATED, MEDIA_LABEL, PACK_LABELS, VERIFICATION_LABEL, resourcesFor } from '../data/resources'
import { api } from '../lib/api'
import type { ResourceItem } from '../protocol/types'
import { ResourceCard } from './GenUI'
import { Icon } from './Icon'

export function ResourcesView() {
  const { pack, setView } = useStudio()
  const [topic, setTopic] = useState(pack)
  const [taskType, setTaskType] = useState('final_exam')
  const [engineItems, setEngineItems] = useState<ResourceItem[] | null>(null)
  useEffect(() => { setTopic(pack); setQ(''); setVer('all'); setMedia('all') }, [pack])
  useEffect(() => {
    let alive = true
    api.curation({ pack: topic, task_type: taskType, limit: 30 }).then((r) => {
      if (!alive) return
      const mapped = (r.items || []).map((x) => ({
        id: String(x.id || ''), title: String(x.title || ''), url: String(x.url || '/studio'),
        provider: String(x.provider || 'curated'), level: (x.level as ResourceItem['level']) || '通用',
        reason: String(x.reason || ''), verification: (x.verification as ResourceItem['verification']) || 'unverified',
        segments: Array.isArray(x.segments) ? x.segments as ResourceItem['segments'] : [],
        mediaType: (x.media_type as ResourceItem['mediaType']) || undefined,
        note: typeof x.note === 'string' ? x.note : undefined,
      })).filter((x) => x.id && x.title)
      setEngineItems(mapped.length ? mapped : null)
    }).catch(() => { if (alive) setEngineItems(null) })
    return () => { alive = false }
  }, [topic, taskType])
  const all = useMemo(() => engineItems?.length ? engineItems : resourcesFor(topic), [engineItems, topic])
  const [q, setQ] = useState('')
  const [ver, setVer] = useState('all')
  const [media, setMedia] = useState('all')
  const list = useMemo(() => all.filter((r) => {
    if (ver !== 'all' && r.verification !== ver) return false
    if (media !== 'all' && r.mediaType !== media) return false
    if (!q.trim()) return true
    const hay = `${r.title} ${r.provider} ${r.reason} ${(r.segments || []).map((s) => s.label).join(' ')}`.toLowerCase()
    return hay.includes(q.trim().toLowerCase())
  }), [all, ver, media, q])
  const mediaTypes = Array.from(new Set(all.map((r) => r.mediaType).filter(Boolean))) as string[]
  return (
    <div className="zone-view resources-view">
      <div className="zone-head">
        <div>
          <div className="lf-eyebrow">② 学习资料与资源策展区</div>
          <h2>{PACK_LABELS[topic] || topic} · 学习效果优先</h2>
          <p className="zone-sub">先看经核查的原始课程、官方文档、真题与视频；卡壳时再回到 AI 会话。播放量与热度不代表适配度。</p>
        </div>
        <div className="zone-actions">
          <button type="button" className="lf-btn lf-btn-ghost lf-btn-sm" onClick={() => setView('chat')}><Icon name="chat" size={15} /> 回到会话</button>
        </div>
      </div>
      <div className="callout callout-info resource-principle">
        <b>三级核查状态</b>
        <div className="ver-grid">
          <span><i className="ver-dot ok" />已核查原件：已对照官方页面/原文</span>
          <span><i className="ver-dot warn" />仅据简介：只核对了课程说明</span>
          <span><i className="ver-dot bad" />无法充分验证：谨慎使用</span>
        </div>
      </div>
      <div className="filters-row">
        <select className="lf-input" value={topic} onChange={(e) => setTopic(e.target.value)} aria-label="资源主题">
          {Array.from(new Set([pack, ...Object.keys(CURATED)])).map((k) => <option key={k} value={k}>{PACK_LABELS[k] || k}</option>)}
        </select>
        <select className="lf-input" value={taskType} onChange={(e) => setTaskType(e.target.value)} aria-label="学习任务">
          <option value="final_exam">期末备考</option>
          <option value="coding">编程工程</option>
          <option value="language_exam">语言考试</option>
          <option value="study_method">学习方法研究</option>
        </select>
        <input className="lf-input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索资源、提供方或推荐理由…" aria-label="搜索资源" />
        <select className="lf-input" value={ver} onChange={(e) => setVer(e.target.value)} aria-label="核查状态">
          <option value="all">全部核查状态</option>
          {Object.entries(VERIFICATION_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="lf-input" value={media} onChange={(e) => setMedia(e.target.value)} aria-label="媒介类型">
          <option value="all">全部媒介</option>
          {mediaTypes.map((m) => <option key={m} value={m}>{MEDIA_LABEL[m as keyof typeof MEDIA_LABEL] || m}</option>)}
        </select>
        <span className="lf-muted">{list.length} / {all.length} 条 · {engineItems ? '策展引擎' : '本地目录'}</span>
      </div>
      <div className="resource-grid resource-grid-page">
        {list.map((r) => <ResourceCard key={r.id} item={r} />)}
        {list.length === 0 && <div className="empty-inline">没有匹配的资源。清空筛选，或切回 AI 会话让我按你的目标重新策展。</div>}
      </div>
      <div className="media-slots">
        <h3>统一媒介展示位（预留）</h3>
        <div className="slot-grid">
          <div className="media-slot"><Icon name="audio" size={18} /><b>音频 / 发音</b><span>词典录音优先，TTS 明确标注；可接真实音频文件。</span></div>
          <div className="media-slot"><Icon name="play" size={18} /><b>教学动画</b><span>预留 Manim 等动画产物位，展示前先标来源与核查状态。</span></div>
          <div className="media-slot"><Icon name="book" size={18} /><b>视频 + 字幕评论分析</b><span>预留 VideoTranscript / CommentMiner 分析产物位；播放量不参与适配度评分。</span></div>
        </div>
      </div>
      <div className="zone-foot-note">资源链接均为站外直链（<code>rel="noopener noreferrer"</code>）；页面本身不加载任何外部字体、脚本或图表 CDN。</div>
    </div>
  )
}
