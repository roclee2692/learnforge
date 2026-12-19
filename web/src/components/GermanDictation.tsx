import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { request, uid } from '../lib/api'
import './germanDictation.css'

interface DictationCard {
  id: string
  sentence: string
  chunk: string
  lang: string
  meaning?: string
  ipa?: string
  article?: string
  plural?: string
  case_hint?: string
  context_note?: string
  audio_file?: string
  concepts?: string[]
  due?: string
  review_state?: {
    reps?: number
    stability?: number | null
    difficulty?: number | null
    interval_days?: number
    due?: string | null
  }
}

interface FieldVerdict {
  required: boolean
  skipped: boolean
  ok: boolean
  given: string
  expected: string
  capitalization_error?: boolean
  used_umlaut_fallback?: boolean
  reason: string
}

interface DictationCheckResult {
  ok: boolean
  score: number
  fields: {
    article: FieldVerdict
    word: FieldVerdict
    plural: FieldVerdict
  }
  expected: {
    chunk_id: string
    article: string
    word: string
    plural: string
    sentence: string
    meaning: string
    ipa: string
    case_hint: string
    context_note: string
    audio_file?: string
  }
  tips: string[]
  suggested_rating: 1 | 3 | 4
  offlineFallback?: boolean
}

interface FsrsReceipt {
  rating: number
  rating_name: string
  interval_days?: number
  due?: string
  offline?: boolean
}

type QueueMode = 'due' | 'all' | 'wrong'
type ActiveInput = 'word' | 'plural'

const UMLAUT_KEYS = ['ä', 'ö', 'ü', 'ß', 'Ä', 'Ö', 'Ü'] as const
const ARTICLES: { value: 'der' | 'die' | 'das'; label: string; gender: string }[] = [
  { value: 'der', label: 'der', gender: '阳性 · 蓝' },
  { value: 'die', label: 'die', gender: '阴性 · 红' },
  { value: 'das', label: 'das', gender: '中性 · 绿' },
]

// 为原有 de-chunk-0001..0008 补充词义与 IPA 显示，不改动原 JSONL 记录
const LEGACY_META: Record<string, { meaning: string; ipa: string }> = {
  'de-chunk-0001': { meaning: '一杯咖啡（第四格）', ipa: 'ˈaɪ̯nən ˈkafe' },
  'de-chunk-0002': { meaning: '桌子（复数）', ipa: 'diː ˈtɪʃə' },
  'de-chunk-0003': { meaning: '乘坐 / 驾驶（第三人称单数）', ipa: 'fɛːɐ̯t' },
  'de-chunk-0004': { meaning: '看见（第二分词）', ipa: 'ɡəˈzeːən' },
  'de-chunk-0005': { meaning: '期待……（反身动词搭配）', ipa: 'ˈfʁɔʏ̯ə mɪç aʊ̯f' },
  'de-chunk-0006': { meaning: '孩子们（复数）', ipa: 'diː ˈkɪndɐ' },
  'de-chunk-0007': { meaning: '邻居（第三格）', ipa: 'deːm ˈnaxbaːɐ̯n' },
  'de-chunk-0008': { meaning: '街道', ipa: 'ˈʃtʁaːsə' },
}

const OFFLINE_SAMPLE_CARDS: DictationCard[] = [
  {
    id: 'de-chunk-0009',
    sentence: 'Das kleine Tier schläft ruhig im Garten.',
    chunk: 'Tier',
    lang: 'de',
    article: 'das',
    plural: 'die Tiere',
    meaning: '动物',
    ipa: 'tiːɐ̯',
    case_hint: '中性名词 das Tier，复数加 -e（die Tiere）；长音 ie [iː]',
    context_note: '与 die Tür（门）构成 iː/yː 最小对立，听写时注意 ie 与 ü 区分。',
    audio_file: '/studio/assets/de-20.mp3',
  },
  {
    id: 'de-chunk-0010',
    sentence: 'Bitte schließ die Tür, es ist draußen kalt.',
    chunk: 'Tür',
    lang: 'de',
    article: 'die',
    plural: 'die Türen',
    meaning: '门',
    ipa: 'tyːɐ̯',
    case_hint: '阴性名词 die Tür，复数加 -en（die Türen）；圆唇长音 ü [yː]',
    context_note: '变音 ü 不能漏写两点；与 das Tier 对比唇形是否收圆。',
    audio_file: '/studio/assets/de-19.mp3',
  },
  {
    id: 'de-chunk-0018',
    sentence: 'Das alte Haus steht neben dem Park.',
    chunk: 'Haus',
    lang: 'de',
    article: 'das',
    plural: 'die Häuser',
    meaning: '房子',
    ipa: 'haʊ̯s',
    case_hint: '中性名词 das Haus，复数双元音变音加 -er（die Häuser）',
    context_note: '双元音 au [aʊ̯] 变复数时写为 äu [ɔʏ̯]，注意同步变音。',
    audio_file: '/studio/assets/de-16.mp3',
  },
  {
    id: 'de-chunk-0019',
    sentence: 'Die Stadt ist groß und sehr lebendig.',
    chunk: 'Stadt',
    lang: 'de',
    article: 'die',
    plural: 'die Städte',
    meaning: '城市',
    ipa: 'ʃtat',
    case_hint: '阴性名词 die Stadt，复数变音加 -e（die Städte）；词尾 dt 只发 [t]',
    context_note: '与 der Staat（国家，长音 aː）对比，Stadt 元音短且拼写含 dt。',
    audio_file: '/studio/assets/de-5.mp3',
  },
]

function cleanTerm(raw: string | undefined): string {
  return (raw || '')
    .normalize('NFKC')
    .trim()
    .replace(/\s+/g, ' ')
    .replace(/[.。!！?？,，;；]+$/, '')
    .trim()
}

function foldGerman(text: string): string {
  return text
    .replace(/ä/g, 'ae')
    .replace(/ö/g, 'oe')
    .replace(/ü/g, 'ue')
    .replace(/ß/g, 'ss')
    .replace(/Ä/g, 'Ae')
    .replace(/Ö/g, 'Oe')
    .replace(/Ü/g, 'Ue')
}

function firstAlpha(text: string): string {
  const m = text.match(/\p{L}/u)
  return m ? m[0] : ''
}

function isUpperLetter(ch: string): boolean {
  return Boolean(ch) && ch === ch.toLocaleUpperCase('de-DE') && ch !== ch.toLocaleLowerCase('de-DE')
}

function isLowerLetter(ch: string): boolean {
  return Boolean(ch) && ch === ch.toLocaleLowerCase('de-DE') && ch !== ch.toLocaleUpperCase('de-DE')
}

function hasUpperLetter(text: string): boolean {
  return [...text].some(isUpperLetter)
}

function hasLowercasedNounToken(given: string, expected: string): boolean {
  const gTokens = given.split(' ')
  const eTokens = expected.split(' ')
  if (gTokens.length !== eTokens.length) {
    return isUpperLetter(firstAlpha(expected)) && isLowerLetter(firstAlpha(given))
  }
  return eTokens.some((et, i) => isUpperLetter(firstAlpha(et)) && isLowerLetter(firstAlpha(gTokens[i] || '')))
}

function stripArticlePrefix(text: string): [string, string] {
  const idx = text.indexOf(' ')
  if (idx > 0) {
    const head = text.slice(0, idx).toLowerCase()
    if (head === 'der' || head === 'die' || head === 'das') {
      return [head, text.slice(idx + 1).trim()]
    }
  }
  return ['', text]
}

function localCheckTerm(
  givenRaw: string,
  expectedRaw: string,
  requireCap: boolean,
  allowFallback: boolean,
  label: string,
): Omit<FieldVerdict, 'required' | 'skipped'> {
  const g = cleanTerm(givenRaw)
  const exp = cleanTerm(expectedRaw)
  if (!g) {
    return {
      ok: false,
      given: '',
      expected: exp,
      capitalization_error: false,
      used_umlaut_fallback: false,
      reason: `未填写${label}，参考：${exp}`,
    }
  }
  const gLower = g.toLocaleLowerCase('de-DE')
  const expLower = exp.toLocaleLowerCase('de-DE')
  const capNeeded = requireCap && hasUpperLetter(exp)

  if (gLower === expLower) {
    if (capNeeded) {
      if (hasLowercasedNounToken(g, exp)) {
        return {
          ok: false,
          given: g,
          expected: exp,
          capitalization_error: true,
          used_umlaut_fallback: false,
          reason: `德语名词首字母必须大写（应为 ${exp}）`,
        }
      }
      if (g !== exp) {
        return {
          ok: false,
          given: g,
          expected: exp,
          capitalization_error: true,
          used_umlaut_fallback: false,
          reason: `大小写不规范，标准拼写为 ${exp}`,
        }
      }
    }
    return {
      ok: true,
      given: g,
      expected: exp,
      capitalization_error: false,
      used_umlaut_fallback: false,
      reason: `${label}完全正确`,
    }
  }

  if (foldGerman(gLower) === foldGerman(expLower)) {
    if (!allowFallback) {
      if (capNeeded && hasLowercasedNounToken(g, exp)) {
        return {
          ok: false,
          given: g,
          expected: exp,
          capitalization_error: true,
          used_umlaut_fallback: false,
          reason: `德语名词首字母必须大写，且严格模式需使用标准变音/ß（应为 ${exp}）`,
        }
      }
      return {
        ok: false,
        given: g,
        expected: exp,
        capitalization_error: false,
        used_umlaut_fallback: false,
        reason: `严格模式要求使用标准变音/ß 拼写：${exp}`,
      }
    }
    if (capNeeded) {
      if (hasLowercasedNounToken(g, exp)) {
        return {
          ok: false,
          given: g,
          expected: exp,
          capitalization_error: true,
          used_umlaut_fallback: true,
          reason: `德语名词首字母必须大写（标准拼写：${exp}）`,
        }
      }
      if (foldGerman(g) !== foldGerman(exp)) {
        return {
          ok: false,
          given: g,
          expected: exp,
          capitalization_error: true,
          used_umlaut_fallback: true,
          reason: `大小写不规范，标准拼写为 ${exp}`,
        }
      }
    }
    return {
      ok: true,
      given: g,
      expected: exp,
      capitalization_error: false,
      used_umlaut_fallback: true,
      reason: `变音/ß 容错通过（标准拼写：${exp}）`,
    }
  }

  return {
    ok: false,
    given: g,
    expected: exp,
    capitalization_error: false,
    used_umlaut_fallback: false,
    reason: `${label}有误，参考：${exp}`,
  }
}

/** 与后端 dictation.check_german_dictation 同口径的前端确定性离线回退 */
function localCheckGermanDictation(
  card: DictationCard,
  givenArticle: string,
  givenWord: string,
  givenPlural: string,
  allowFallback: boolean,
  checkPlural: boolean,
  slowMode: boolean,
): DictationCheckResult {
  const expArt = cleanTerm(card.article).toLowerCase()
  const expWord = cleanTerm(card.chunk)
  const expPlural = cleanTerm(card.plural)
  const gArt = cleanTerm(givenArticle).toLowerCase()

  let article: FieldVerdict
  if (!expArt) {
    article = { required: false, skipped: true, ok: true, given: gArt, expected: '', reason: '非名词无需冠词' }
  } else if (!gArt) {
    article = { required: true, skipped: false, ok: false, given: '', expected: expArt, reason: `未选择冠词，正确为 ${expArt}` }
  } else if (gArt === expArt) {
    article = { required: true, skipped: false, ok: true, given: gArt, expected: expArt, reason: '冠词正确' }
  } else {
    article = { required: true, skipped: false, ok: false, given: gArt, expected: expArt, reason: `冠词错误：你填了 ${gArt}，应为 ${expArt}` }
  }

  let wordInput = cleanTerm(givenWord)
  if (expArt && !expWord.includes(' ') && wordInput) {
    const [lead, rest] = stripArticlePrefix(wordInput)
    if (lead && lead === gArt && rest) wordInput = rest
  }
  const wordCore = localCheckTerm(wordInput, expWord, Boolean(expArt), allowFallback, '拼写')
  const word: FieldVerdict = { required: true, skipped: false, ...wordCore }

  let plural: FieldVerdict
  const gPl = cleanTerm(givenPlural)
  if (!expPlural) {
    plural = { required: false, skipped: true, ok: true, given: gPl, expected: '', reason: '该词无常用复数' }
  } else if (!checkPlural) {
    plural = { required: false, skipped: true, ok: true, given: gPl, expected: expPlural, reason: '已跳过复数校验' }
  } else if (!gPl) {
    plural = { required: true, skipped: false, ok: false, given: '', expected: expPlural, reason: `未填写复数，正确为 ${expPlural}` }
  } else {
    const [eArt, eNoun] = stripArticlePrefix(expPlural)
    const [uArt, uNoun] = stripArticlePrefix(gPl)
    if (eArt && uArt && uArt !== eArt) {
      plural = {
        required: true,
        skipped: false,
        ok: false,
        given: gPl,
        expected: expPlural,
        reason: `复数定冠词统一为 ${eArt}（你填了 ${uArt}），正确为 ${expPlural}`,
      }
    } else {
      const targetNoun = eArt ? eNoun : expPlural
      const givenNoun = uArt ? uNoun : gPl
      const pCore = localCheckTerm(givenNoun, targetNoun, hasUpperLetter(targetNoun), allowFallback, '复数')
      let reason = pCore.reason
      if (pCore.ok && eArt && !uArt && !pCore.used_umlaut_fallback) {
        reason = `复数拼写正确（完整形式：${expPlural}）`
      } else if (pCore.ok && pCore.used_umlaut_fallback) {
        reason = `复数变音/ß 容错通过（标准拼写：${expPlural}）`
      }
      plural = { required: true, skipped: false, ...pCore, given: gPl, expected: expPlural, reason }
    }
  }

  const active = [article, word, plural].filter(f => !f.skipped)
  const ok = active.every(f => f.ok)
  const score = Math.round((active.filter(f => f.ok).length / Math.max(1, active.length)) * 10000) / 10000
  const usedFallback = active.some(f => Boolean(f.used_umlaut_fallback))
  const suggested_rating: 1 | 3 | 4 = !ok
    ? 1
    : usedFallback || slowMode || (Boolean(expPlural) && plural.skipped)
      ? 3
      : 4

  const tips: string[] = []
  for (const f of active) {
    if (!f.ok) tips.push(f.reason)
  }
  if (ok && usedFallback) tips.push('本次通过 ae/oe/ue/ss 变音容错判对，建议尝试用软键盘输入标准变音 ä/ö/ü/ß。')
  if (card.case_hint) tips.push(card.case_hint)
  if (card.context_note && !tips.includes(card.context_note)) tips.push(card.context_note)

  return {
    ok,
    score,
    fields: { article, word, plural },
    expected: {
      chunk_id: card.id,
      article: expArt,
      word: expWord,
      plural: expPlural,
      sentence: card.sentence || '',
      meaning: card.meaning || LEGACY_META[card.id]?.meaning || '',
      ipa: card.ipa || LEGACY_META[card.id]?.ipa || '',
      case_hint: card.case_hint || '',
      context_note: card.context_note || '',
      audio_file: card.audio_file || '',
    },
    tips,
    suggested_rating,
    offlineFallback: true,
  }
}

function resolveAudioUrl(path?: string): string {
  const p = (path || '').trim()
  if (!p) return ''
  if (p.startsWith('/studio/assets/') || p.startsWith('http://') || p.startsWith('https://')) return p
  if (p.startsWith('/assets/')) return `/studio${p}`
  return p
}

function cardMeaning(card: DictationCard): string {
  return card.meaning || LEGACY_META[card.id]?.meaning || card.context_note || '请听音默写德语语块'
}

function cardIpa(card: DictationCard): string {
  return card.ipa || LEGACY_META[card.id]?.ipa || ''
}

function highlightSentence(sentence: string, chunk: string): { before: string; hit: string; after: string } | null {
  if (!sentence || !chunk) return null
  const idx = sentence.toLocaleLowerCase('de-DE').indexOf(chunk.toLocaleLowerCase('de-DE'))
  if (idx < 0) return null
  return {
    before: sentence.slice(0, idx),
    hit: sentence.slice(idx, idx + chunk.length),
    after: sentence.slice(idx + chunk.length),
  }
}

function unwrapReviewPayload(raw: unknown): { due_count: number; chunks: DictationCard[] } {
  const obj = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const inner = (obj.data && typeof obj.data === 'object' ? obj.data : obj) as Record<string, unknown>
  const list = Array.isArray(inner.chunks) ? (inner.chunks as DictationCard[]) : []
  const dueCount = typeof inner.due_count === 'number' ? inner.due_count : list.length
  return { due_count: dueCount, chunks: list }
}

export function GermanDictation() {
  const [loading, setLoading] = useState(true)
  const [offlineMode, setOfflineMode] = useState(false)
  const [freeMode, setFreeMode] = useState(false)
  const [dueCount, setDueCount] = useState(0)

  const [dueCards, setDueCards] = useState<DictationCard[]>([])
  const [allCards, setAllCards] = useState<DictationCard[]>([])
  const [wrongIds, setWrongIds] = useState<string[]>([])

  const [mode, setMode] = useState<QueueMode>('due')
  const [queue, setQueue] = useState<DictationCard[]>([])
  const [cursor, setCursor] = useState(0)

  // Settings
  const [allowFallback, setAllowFallback] = useState(true)
  const [onlySingular, setOnlySingular] = useState(false)
  const [rate, setRate] = useState<1 | 0.75>(1)

  // Per-card interaction state
  const [givenArticle, setGivenArticle] = useState('')
  const [givenWord, setGivenWord] = useState('')
  const [givenPlural, setGivenPlural] = useState('')
  const [showHint, setShowHint] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState<DictationCheckResult | null>(null)
  const [fsrsReceipt, setFsrsReceipt] = useState<FsrsReceipt | null>(null)
  const [upgradingEasy, setUpgradingEasy] = useState(false)

  // Round metrics
  const [roundDone, setRoundDone] = useState(0)
  const [roundCorrect, setRoundCorrect] = useState(0)

  // Audio state
  const [playingKind, setPlayingKind] = useState<'none' | 'word' | 'sentence'>('none')
  const [audioWarn, setAudioWarn] = useState('')

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const playSeqRef = useRef(0)
  const wordInputRef = useRef<HTMLInputElement | null>(null)
  const pluralInputRef = useRef<HTMLInputElement | null>(null)
  const activeFieldRef = useRef<ActiveInput>('word')
  const submitGuardRef = useRef(0)

  const cardById = useMemo(() => {
    const map = new Map<string, DictationCard>()
    for (const c of allCards) map.set(c.id, c)
    for (const c of dueCards) map.set(c.id, c)
    return map
  }, [allCards, dueCards])

  const currentCard: DictationCard | null = queue[cursor] ?? null

  const stopAudio = useCallback(() => {
    playSeqRef.current += 1
    if (audioRef.current) {
      audioRef.current.onended = null
      audioRef.current.onerror = null
      audioRef.current.pause()
      audioRef.current = null
    }
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      try {
        window.speechSynthesis.cancel()
      } catch {
        /* ignore speechSynthesis cancel error */
      }
    }
    setPlayingKind('none')
  }, [])

  const speakGerman = useCallback(
    (text: string, kind: 'word' | 'sentence', playbackRate: number) => {
      if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
        setAudioWarn('当前浏览器不支持德语语音合成，请查看音标提示完成听写。')
        setPlayingKind('none')
        return
      }
      const token = playSeqRef.current
      try {
        window.speechSynthesis.cancel()
        const utter = new SpeechSynthesisUtterance(text)
        utter.lang = 'de-DE'
        utter.rate = playbackRate
        const voices = window.speechSynthesis.getVoices()
        const deVoice =
          voices.find(v => v.lang.toLowerCase() === 'de-de') ||
          voices.find(v => v.lang.toLowerCase().startsWith('de'))
        if (deVoice) utter.voice = deVoice
        utter.onend = () => {
          if (playSeqRef.current === token) setPlayingKind('none')
        }
        utter.onerror = () => {
          if (playSeqRef.current === token) {
            setPlayingKind('none')
            setAudioWarn('德语语音合成暂不可用，可点击「偷看提示」对照音标默写。')
          }
        }
        setPlayingKind(kind)
        window.speechSynthesis.speak(utter)
      } catch {
        setPlayingKind('none')
        setAudioWarn('无法启动德语朗读，请稍后重试。')
      }
    },
    [],
  )

  const playWord = useCallback(
    (card: DictationCard | null, customRate?: 1 | 0.75) => {
      if (!card) return
      stopAudio()
      setAudioWarn('')
      const useRate = customRate ?? rate
      const mp3 = resolveAudioUrl(card.audio_file)
      const spoken = card.article ? `${card.article} ${card.chunk}` : card.chunk
      if (mp3) {
        const token = playSeqRef.current
        const a = new Audio(mp3)
        audioRef.current = a
        a.playbackRate = useRate
        setPlayingKind('word')
        a.onended = () => {
          if (playSeqRef.current === token) setPlayingKind('none')
        }
        a.onerror = () => {
          if (playSeqRef.current === token) {
            speakGerman(spoken, 'word', useRate)
          }
        }
        a.play().catch(() => {
          if (playSeqRef.current === token) {
            speakGerman(spoken, 'word', useRate)
          }
        })
      } else {
        speakGerman(spoken, 'word', useRate)
      }
    },
    [rate, speakGerman, stopAudio],
  )

  const playSentence = useCallback(
    (card: DictationCard | null, customRate?: 1 | 0.75) => {
      if (!card || !card.sentence) return
      stopAudio()
      setAudioWarn('')
      speakGerman(card.sentence, 'sentence', customRate ?? rate)
    },
    [rate, speakGerman, stopAudio],
  )

  const resetInputsForCard = useCallback(() => {
    setGivenArticle('')
    setGivenWord('')
    setGivenPlural('')
    setShowHint(false)
    setResult(null)
    setFsrsReceipt(null)
    setUpgradingEasy(false)
    setAudioWarn('')
    activeFieldRef.current = 'word'
    window.setTimeout(() => {
      wordInputRef.current?.focus()
    }, 30)
  }, [])

  const loadDecks = useCallback(async () => {
    setLoading(true)
    stopAudio()
    try {
      const [revRes, allRes] = await Promise.allSettled([
        request<unknown>('/api/packs/german/chunks/review', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ count: 30 }),
        }),
        request<{ pack: string; count: number; chunks: DictationCard[] }>('/api/packs/german/chunks'),
      ])

      const allList =
        allRes.status === 'fulfilled' && Array.isArray(allRes.value?.chunks)
          ? allRes.value.chunks
          : []
      const revData = revRes.status === 'fulfilled' ? unwrapReviewPayload(revRes.value) : null

      if (allList.length === 0 && (!revData || revData.chunks.length === 0)) {
        // 后端不可达时降级到内置样本，保证组件可交互
        setOfflineMode(true)
        setFreeMode(true)
        setDueCount(0)
        setDueCards([])
        setAllCards(OFFLINE_SAMPLE_CARDS)
        setMode('all')
        setQueue(OFFLINE_SAMPLE_CARDS)
        setCursor(0)
        resetInputsForCard()
        return
      }

      setOfflineMode(false)
      const dueList = revData?.chunks ?? []
      const reportedDue = revData?.due_count ?? dueList.length
      const catalog = allList.length > 0 ? allList : dueList
      const nounCatalog = catalog.filter(c => Boolean(c.article))
      const fallbackDeck = nounCatalog.length > 0 ? nounCatalog : catalog

      setAllCards(catalog)
      setDueCards(dueList)
      setDueCount(reportedDue)

      if (dueList.length > 0) {
        setFreeMode(false)
        setMode('due')
        setQueue(dueList)
      } else {
        setFreeMode(true)
        setMode('all')
        setQueue(fallbackDeck)
      }
      setCursor(0)
      resetInputsForCard()
    } finally {
      setLoading(false)
    }
  }, [resetInputsForCard, stopAudio])

  useEffect(() => {
    void loadDecks()
    return () => {
      stopAudio()
    }
  }, [loadDecks, stopAudio])

  const switchMode = useCallback(
    (nextMode: QueueMode) => {
      stopAudio()
      setMode(nextMode)
      if (nextMode === 'wrong') {
        const list = wrongIds.map(id => cardById.get(id)).filter((c): c is DictationCard => Boolean(c))
        setQueue(list)
      } else if (nextMode === 'due') {
        setQueue(dueCards)
      } else {
        const nouns = allCards.filter(c => Boolean(c.article))
        setQueue(nouns.length > 0 ? nouns : allCards)
      }
      setCursor(0)
      resetInputsForCard()
    },
    [allCards, cardById, dueCards, resetInputsForCard, stopAudio, wrongIds],
  )

  const insertUmlaut = useCallback((ch: string) => {
    const target = activeFieldRef.current === 'plural' && pluralInputRef.current
      ? pluralInputRef.current
      : wordInputRef.current
    const isPlural = activeFieldRef.current === 'plural' && Boolean(pluralInputRef.current)
    const setter = isPlural ? setGivenPlural : setGivenWord

    if (!target) {
      setter(prev => prev + ch)
      return
    }
    const start = target.selectionStart ?? target.value.length
    const end = target.selectionEnd ?? target.value.length
    const nextVal = target.value.slice(0, start) + ch + target.value.slice(end)
    setter(nextVal)
    const nextPos = start + ch.length
    window.requestAnimationFrame(() => {
      target.focus()
      try {
        target.setSelectionRange(nextPos, nextPos)
      } catch {
        /* ignore selection errors */
      }
    })
  }, [])

  const submitFsrsGrade = useCallback(async (chunkId: string, rating: 1 | 3 | 4): Promise<FsrsReceipt> => {
    const ratingNames: Record<1 | 3 | 4, string> = { 1: 'Again', 3: 'Good', 4: 'Easy' }
    try {
      const key = uid(`de-dict-r${rating}`)
      const raw = await request<Record<string, unknown>>('/api/packs/german/chunks/grade', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
        body: JSON.stringify({ chunk_id: chunkId, rating, idempotency_key: key }),
      })
      const inner = (raw.data && typeof raw.data === 'object' ? raw.data : raw) as Record<string, unknown>
      return {
        rating,
        rating_name: String(inner.rating_name || ratingNames[rating]),
        interval_days: typeof inner.interval_days === 'number' ? inner.interval_days : undefined,
        due: typeof inner.due === 'string' ? inner.due : undefined,
      }
    } catch {
      return {
        rating,
        rating_name: ratingNames[rating],
        offline: true,
      }
    }
  }, [])

  const handleSubmit = useCallback(async () => {
    if (!currentCard || submitting || result) return
    setSubmitting(true)
    submitGuardRef.current = Date.now()
    const shouldCheckPlural = Boolean(currentCard.plural) && !onlySingular
    const payload = {
      chunk_id: currentCard.id,
      given_article: currentCard.article ? givenArticle : '',
      given_word: givenWord,
      given_plural: shouldCheckPlural ? givenPlural : '',
      allow_umlaut_fallback: allowFallback,
      check_plural: shouldCheckPlural,
      slow_mode: rate < 1,
    }

    let checkRes: DictationCheckResult
    try {
      checkRes = await request<DictationCheckResult>('/api/packs/german/chunks/dictation-check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
    } catch {
      checkRes = localCheckGermanDictation(
        currentCard,
        payload.given_article,
        payload.given_word,
        payload.given_plural,
        allowFallback,
        shouldCheckPlural,
        rate < 1,
      )
    }

    setResult(checkRes)
    setRoundDone(n => n + 1)

    if (checkRes.ok) {
      setRoundCorrect(n => n + 1)
      if (mode === 'wrong') {
        setWrongIds(prev => prev.filter(id => id !== currentCard.id))
      }
      const receipt = await submitFsrsGrade(currentCard.id, 3)
      setFsrsReceipt(receipt)
    } else {
      // 错词立刻加入「错词回练」列表，并塞回本轮队尾再练一次
      setWrongIds(prev => (prev.includes(currentCard.id) ? prev : [...prev, currentCard.id]))
      setQueue(prev => {
        const tail = prev[prev.length - 1]
        if (tail && tail.id === currentCard.id && prev.length - 1 > cursor) return prev
        return [...prev, currentCard]
      })
      const receipt = await submitFsrsGrade(currentCard.id, 1)
      setFsrsReceipt(receipt)
    }
    setSubmitting(false)
  }, [
    allowFallback,
    currentCard,
    cursor,
    givenArticle,
    givenPlural,
    givenWord,
    mode,
    onlySingular,
    rate,
    result,
    submitFsrsGrade,
    submitting,
  ])

  const handleMarkEasy = useCallback(async () => {
    if (!currentCard || !result?.ok || upgradingEasy || fsrsReceipt?.rating === 4) return
    setUpgradingEasy(true)
    const receipt = await submitFsrsGrade(currentCard.id, 4)
    setFsrsReceipt(receipt)
    setUpgradingEasy(false)
  }, [currentCard, fsrsReceipt?.rating, result?.ok, submitFsrsGrade, upgradingEasy])

  const handleNext = useCallback(() => {
    stopAudio()
    if (cursor + 1 < queue.length) {
      setCursor(c => c + 1)
      resetInputsForCard()
    } else {
      setCursor(queue.length)
      setResult(null)
    }
  }, [cursor, queue.length, resetInputsForCard, stopAudio])

  // 全局 Enter 快捷键：判分后按 Enter 自动进下一题
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key !== 'Enter') return
      if (!result) return
      if (Date.now() - submitGuardRef.current < 160) return
      e.preventDefault()
      handleNext()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [handleNext, result])

  const accuracyPct = roundDone > 0 ? Math.round((roundCorrect / roundDone) * 100) : 0
  const hasRealAudio = Boolean(currentCard && resolveAudioUrl(currentCard.audio_file))
  const progressPct = queue.length > 0 ? Math.min(100, Math.round(((Math.min(cursor + (result ? 1 : 0), queue.length)) / queue.length) * 100)) : 0

  return (
    <div className="de-dict" data-testid="german-dictation">
      <div className="de-dict-top">
        <div>
          <span className="de-dict-eyebrow">DEUTSCH · FSRS 听写回练</span>
          <h2>德语边听边默写</h2>
        </div>
        <div className="de-dict-stats">
          <span className="de-dict-pill">
            到期 {dueCount} 词
          </span>
          <span className={`de-dict-pill ${roundDone > 0 && accuracyPct >= 80 ? 'is-ok' : ''}`}>
            本轮 {roundCorrect}/{roundDone}{roundDone > 0 ? ` (${accuracyPct}%)` : ''}
          </span>
          {wrongIds.length > 0 && (
            <span className="de-dict-pill is-danger">
              待回练错词 {wrongIds.length}
            </span>
          )}
        </div>
      </div>

      <div className="de-dict-controls">
        <div className="de-dict-tabs" role="group" aria-label="听写词库模式">
          {!freeMode && dueCards.length > 0 && (
            <button
              type="button"
              className="de-dict-tab"
              aria-pressed={mode === 'due'}
              onClick={() => switchMode('due')}
            >
              FSRS 到期词
              <span className="de-dict-tab-badge">{dueCards.length}</span>
            </button>
          )}
          <button
            type="button"
            className="de-dict-tab"
            aria-pressed={mode === 'all'}
            onClick={() => switchMode('all')}
          >
            全部词块
            <span className="de-dict-tab-badge">
              {allCards.filter(c => Boolean(c.article)).length || allCards.length}
            </span>
          </button>
          <button
            type="button"
            className="de-dict-tab"
            aria-pressed={mode === 'wrong'}
            onClick={() => switchMode('wrong')}
          >
            仅错词回练
            <span className="de-dict-tab-badge">{wrongIds.length}</span>
          </button>
        </div>

        <label className="de-dict-toggle">
          <input
            type="checkbox"
            checked={allowFallback}
            onChange={e => setAllowFallback(e.target.checked)}
          />
          <span>允许 ae/oe/ue/ss 替代变音</span>
        </label>
      </div>

      {freeMode && (
        <div className="de-dict-banner" role="status">
          <span>当前无到期词，进入自由听写模式（仍同步记录 FSRS 复习状态）。</span>
          <button type="button" className="de-dict-btn" onClick={() => void loadDecks()}>
            刷新到期词
          </button>
        </div>
      )}

      {offlineMode && (
        <div className="de-dict-banner is-warn" role="status">
          <span>本地服务暂不可达，已启用内置词卡与前端确定性判分回退。</span>
        </div>
      )}

      {loading ? (
        <div className="de-dict-empty">
          <h3>正在加载德语 FSRS 词卡…</h3>
          <p>优先拉取今日到期词块，准备播音与默写面板。</p>
        </div>
      ) : !currentCard ? (
        <div className="de-dict-empty">
          <h3>{mode === 'wrong' && wrongIds.length === 0 ? '错词已全部清空' : '本轮听写已完成'}</h3>
          <p>
            {mode === 'wrong' && wrongIds.length === 0
              ? '目前没有待回练的错词，可以切回全部词块继续巩固，或刷新今日到期词。'
              : `本轮完成 ${roundDone} 题，答对 ${roundCorrect} 题${wrongIds.length > 0 ? `，还有 ${wrongIds.length} 个错词待回练。` : '，全部 FSRS 复习记录已保存。'}`}
          </p>
          <div className="de-dict-fsrs-actions">
            {wrongIds.length > 0 && (
              <button
                type="button"
                className="de-dict-btn is-primary"
                onClick={() => switchMode('wrong')}
              >
                进入错词回练（{wrongIds.length} 词）
              </button>
            )}
            <button type="button" className="de-dict-btn" onClick={() => switchMode('all')}>
              再来一轮自由听写
            </button>
            <button type="button" className="de-dict-btn" onClick={() => void loadDecks()}>
              重新拉取到期词
            </button>
          </div>
        </div>
      ) : (
        <section className="de-dict-card" aria-label="德语听写练习卡">
          <div className="de-dict-progress">
            <span>
              第 {cursor + 1} / {queue.length} 词 · <code>{currentCard.id}</code>
            </span>
            <span>{allowFallback ? '变音容错：开' : '严格变音：开'}</span>
          </div>
          <div className="de-dict-bar" aria-hidden="true">
            <div className="de-dict-bar-fill" style={{ width: `${progressPct}%` }} />
          </div>

          {/* 播音与隐藏拼写提示区 */}
          <div className="de-dict-prompt">
            <div className="de-dict-meaning-row">
              <div className="de-dict-meaning">{cardMeaning(currentCard)}</div>
              <span className="de-dict-pos">
                {currentCard.article
                  ? currentCard.plural
                    ? '德语名词 · 冠词 + 单数 + 复数'
                    : '不可数名词 · 冠词 + 单数'
                  : '德语高频语块'}
              </span>
            </div>

            {showHint && !result && (
              <div className="de-dict-hint-box">
                <span>音标提示：</span>
                <span className="de-dict-ipa">
                  {cardIpa(currentCard) ? `[${cardIpa(currentCard)}]` : '暂无音标，请多听原音'}
                </span>
                {currentCard.article && <span>· 记得名词首字母大写</span>}
              </div>
            )}

            <div className="de-dict-audio-bar">
              <button
                type="button"
                className="de-dict-btn is-primary"
                onClick={() => playWord(currentCard)}
              >
                {playingKind === 'word' ? '🔊 播音中…' : '▶ 播音'}
              </button>
              <button
                type="button"
                className="de-dict-btn"
                onClick={() => playWord(currentCard)}
              >
                ↻ 重播
              </button>
              <button
                type="button"
                className={`de-dict-btn ${rate === 0.75 ? 'is-active' : ''}`}
                onClick={() => {
                  const nextRate: 1 | 0.75 = rate === 1 ? 0.75 : 1
                  setRate(nextRate)
                  playWord(currentCard, nextRate)
                }}
              >
                {rate === 1 ? '1× 原速' : '0.75× 慢速'}
              </button>
              <button
                type="button"
                className={`de-dict-btn ${playingKind === 'sentence' ? 'is-active' : ''}`}
                onClick={() => playSentence(currentCard)}
                disabled={!currentCard.sentence}
              >
                💬 听例句
              </button>
              {!result && (
                <button
                  type="button"
                  className="de-dict-btn"
                  aria-pressed={showHint}
                  onClick={() => setShowHint(s => !s)}
                >
                  {showHint ? '隐藏提示' : '👀 偷看提示'}
                </button>
              )}
              <span className="de-dict-audio-src">
                {hasRealAudio ? '真人 MP3 录音' : '德语 TTS (de-DE)'}
              </span>
            </div>

            {audioWarn && (
              <p className="de-dict-check-reason" role="alert" style={{ marginTop: 8 }}>
                {audioWarn}
              </p>
            )}
          </div>

          {/* 德语专属默写输入区 */}
          <form
            className="de-dict-form"
            onSubmit={e => {
              e.preventDefault()
              if (result) {
                handleNext()
              } else {
                void handleSubmit()
              }
            }}
          >
            {Boolean(currentCard.article) && (
              <div className="de-dict-field">
                <div className="de-dict-label-row">
                  <span className="de-dict-label">1. 选择定冠词（阳性蓝 / 阴性红 / 中性绿）</span>
                </div>
                <div className="de-dict-articles" role="radiogroup" aria-label="德语定冠词">
                  {ARTICLES.map(a => (
                    <button
                      key={a.value}
                      type="button"
                      disabled={Boolean(result)}
                      aria-pressed={givenArticle === a.value}
                      className={`de-dict-art-btn is-${a.value}`}
                      onClick={() => {
                        setGivenArticle(a.value)
                        wordInputRef.current?.focus()
                      }}
                    >
                      <span>{a.label}</span>
                      <small>{a.gender}</small>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="de-dict-field">
              <div className="de-dict-label-row">
                <label className="de-dict-label" htmlFor="de-dict-word-input">
                  {currentCard.article ? '2. 默写德语名词（首字母必须大写）' : '1. 默写德语语块'}
                </label>
              </div>
              <input
                id="de-dict-word-input"
                ref={wordInputRef}
                type="text"
                lang="de"
                autoComplete="off"
                autoCorrect="off"
                autoCapitalize="off"
                spellCheck={false}
                disabled={Boolean(result)}
                value={givenWord}
                onFocus={() => {
                  activeFieldRef.current = 'word'
                }}
                onChange={e => setGivenWord(e.target.value)}
                placeholder={currentCard.article ? '输入德语单词，例如 Tier / Tür' : '输入听到的德语语块'}
                className={`de-dict-input ${
                  result ? (result.fields.word.ok ? 'is-ok' : 'is-err') : ''
                }`}
              />

              {/* 变音软键盘：阻止 mousedown 默认行为以防抢走输入框焦点 */}
              <div className="de-dict-umlauts" role="group" aria-label="德语变音字符键盘">
                {UMLAUT_KEYS.map(ch => (
                  <button
                    key={ch}
                    type="button"
                    className="de-dict-key"
                    disabled={Boolean(result)}
                    onMouseDown={e => e.preventDefault()}
                    onClick={() => insertUmlaut(ch)}
                    aria-label={`插入字符 ${ch}`}
                  >
                    {ch}
                  </button>
                ))}
              </div>
            </div>

            {Boolean(currentCard.plural) && (
              <div className="de-dict-field">
                <div className="de-dict-label-row">
                  <label className="de-dict-label" htmlFor="de-dict-plural-input">
                    3. 复数形式（可选带 die）
                  </label>
                  <label className="de-dict-inline-check">
                    <input
                      type="checkbox"
                      checked={onlySingular}
                      disabled={Boolean(result)}
                      onChange={e => setOnlySingular(e.target.checked)}
                    />
                    <span>只默冠词+单数</span>
                  </label>
                </div>
                {!onlySingular && (
                  <input
                    id="de-dict-plural-input"
                    ref={pluralInputRef}
                    type="text"
                    lang="de"
                    autoComplete="off"
                    autoCorrect="off"
                    autoCapitalize="off"
                    spellCheck={false}
                    disabled={Boolean(result)}
                    value={givenPlural}
                    onFocus={() => {
                      activeFieldRef.current = 'plural'
                    }}
                    onChange={e => setGivenPlural(e.target.value)}
                    placeholder="如 die Tiere 或 Tiere"
                    className={`de-dict-input ${
                      result && !result.fields.plural.skipped
                        ? result.fields.plural.ok
                          ? 'is-ok'
                          : 'is-err'
                        : ''
                    }`}
                  />
                )}
              </div>
            )}

            {!result && (
              <div className="de-dict-actions">
                <span className="de-dict-kbd-hint">按 Enter 提交判分 · 软键盘点击不丢焦点</span>
                <button
                  type="submit"
                  className="de-dict-btn is-primary"
                  disabled={submitting || (!givenWord.trim() && !givenArticle)}
                >
                  {submitting ? '判分中…' : '提交检查 (Enter)'}
                </button>
              </div>
            )}
          </form>

          {/* 确定性判分与 FSRS 闭环反馈 */}
          {result && (
            <div className={`de-dict-result ${result.ok ? 'is-ok' : 'is-err'}`} role="region" aria-live="polite">
              <div className="de-dict-result-head">
                <div className={`de-dict-verdict ${result.ok ? 'is-ok' : 'is-err'}`}>
                  {result.ok ? '✓ 全部正确' : '✕ 本题有误，已加入本轮错词回练'}
                </div>
                <span className={`de-dict-pill ${result.ok ? 'is-ok' : 'is-danger'}`}>
                  得分 {Math.round(result.score * 100)}% · 建议评分 {result.suggested_rating}
                </span>
              </div>

              <div className="de-dict-checks">
                {!result.fields.article.skipped && (
                  <div className={`de-dict-check-item ${result.fields.article.ok ? 'is-ok' : 'is-err'}`}>
                    <div className="de-dict-check-title">
                      <span>冠词</span>
                      <span>{result.fields.article.ok ? '✓' : '✕'}</span>
                    </div>
                    <div className="de-dict-check-val" lang="de">
                      {result.fields.article.given || '（未选）'} → {result.fields.article.expected}
                    </div>
                    <div className="de-dict-check-reason">{result.fields.article.reason}</div>
                  </div>
                )}

                <div
                  className={`de-dict-check-item ${
                    !result.fields.word.ok
                      ? 'is-err'
                      : result.fields.word.used_umlaut_fallback
                        ? 'is-warn'
                        : 'is-ok'
                  }`}
                >
                  <div className="de-dict-check-title">
                    <span>拼写与大小写</span>
                    <span>
                      {!result.fields.word.ok
                        ? '✕'
                        : result.fields.word.used_umlaut_fallback
                          ? '≈ 容错'
                          : '✓'}
                    </span>
                  </div>
                  <div className="de-dict-check-val" lang="de">
                    {result.fields.word.given || '（空）'} → {result.fields.word.expected}
                  </div>
                  <div className="de-dict-check-reason">{result.fields.word.reason}</div>
                </div>

                {!result.fields.plural.skipped && (
                  <div
                    className={`de-dict-check-item ${
                      !result.fields.plural.ok
                        ? 'is-err'
                        : result.fields.plural.used_umlaut_fallback
                          ? 'is-warn'
                          : 'is-ok'
                    }`}
                  >
                    <div className="de-dict-check-title">
                      <span>复数</span>
                      <span>
                        {!result.fields.plural.ok
                          ? '✕'
                          : result.fields.plural.used_umlaut_fallback
                            ? '≈ 容错'
                            : '✓'}
                      </span>
                    </div>
                    <div className="de-dict-check-val" lang="de">
                      {result.fields.plural.given || '（空）'} → {result.fields.plural.expected}
                    </div>
                    <div className="de-dict-check-reason">{result.fields.plural.reason}</div>
                  </div>
                )}
              </div>

              <div className="de-dict-reveal">
                <div className="de-dict-answer-line">
                  <span className="de-dict-answer-word" lang="de">
                    {result.expected.article && (
                      <span className={`art-${result.expected.article}`}>
                        {result.expected.article}{' '}
                      </span>
                    )}
                    {result.expected.word}
                    {result.expected.plural ? ` / ${result.expected.plural}` : ''}
                  </span>
                  {result.expected.ipa && (
                    <span className="de-dict-ipa">[{result.expected.ipa}]</span>
                  )}
                  <span className="de-dict-pos">{result.expected.meaning || cardMeaning(currentCard)}</span>
                </div>

                {result.expected.sentence && (
                  <p className="de-dict-sentence" lang="de">
                    {(() => {
                      const hl = highlightSentence(result.expected.sentence, result.expected.word)
                      if (!hl) return result.expected.sentence
                      return (
                        <>
                          {hl.before}
                          <mark>{hl.hit}</mark>
                          {hl.after}
                        </>
                      )
                    })()}
                  </p>
                )}

                {result.tips.length > 0 && (
                  <ul className="de-dict-tips">
                    {result.tips.map((tip, i) => (
                      <li key={i}>{tip}</li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="de-dict-fsrs-bar">
                <div className="de-dict-fsrs-note">
                  {fsrsReceipt ? (
                    fsrsReceipt.offline ? (
                      `离线模式 · 建议 FSRS ${fsrsReceipt.rating_name} (${fsrsReceipt.rating})`
                    ) : (
                      `FSRS 已记录 ${fsrsReceipt.rating_name} (${fsrsReceipt.rating})${
                        fsrsReceipt.interval_days ? ` · ${fsrsReceipt.interval_days} 天后复习` : ''
                      }${fsrsReceipt.due ? `（${fsrsReceipt.due}）` : ''}`
                    )
                  ) : (
                    '正在写入 FSRS 复习账本…'
                  )}
                </div>

                <div className="de-dict-fsrs-actions">
                  <button
                    type="button"
                    className="de-dict-btn"
                    onClick={() => playSentence(currentCard)}
                    disabled={!currentCard.sentence}
                  >
                    🔊 听例句
                  </button>
                  {result.ok && fsrsReceipt?.rating !== 4 && (
                    <button
                      type="button"
                      className="de-dict-btn"
                      disabled={upgradingEasy}
                      onClick={() => void handleMarkEasy()}
                    >
                      {upgradingEasy ? '提交中…' : '⚡ 太简单 (Easy 4)'}
                    </button>
                  )}
                  <button
                    type="button"
                    className="de-dict-btn is-primary"
                    onClick={handleNext}
                  >
                    {cursor + 1 < queue.length ? '下一题 → (Enter)' : '完成本轮 (Enter)'}
                  </button>
                </div>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
