import { useEffect, useRef, useState } from 'react'
import { useStudio } from '../state/studio'
import { units, words, poses, glide, films, diphthongs } from './deSounds'
import { PHONETIC_GROUPS, INSEPARABLE_PREFIXES, type PhoneticExample } from './germanPhonetics'
import { GermanDictation } from './GermanDictation'
import credits from './deCredits.json'
import './german.css'

type GermanTab = 'room' | 'sheet' | 'dictation'
type RecState = 'idle' | 'recording' | 'ready' | 'unavailable'

const sounds: Record<number, string[]> = credits
const target = { target: '_blank', rel: 'noreferrer noopener' }
const MAX_RECORD_SECONDS = 20

function Mouth({ ipa }: { ipa: string }) {
  const [t, move] = useState(0)
  const pair = glide[ipa]
  const basePose = poses[ipa] ?? poses.a
  const [width, height, x, y] = pair
    ? poses[pair[0]].map((a, i) => a + (poses[pair[1]][i] - a) * t)
    : basePose
  const hole = 'M' + (-width) + ' 0 Q0 ' + (-2 * height) + ' ' + width + ' 0 Q0 ' + (2 * height) + ' ' + (-width) + ' 0'
  return (
    <div className="de-sketch">
      <figure>
        <svg aria-hidden="true" viewBox="0 0 200 135">
          <g transform="translate(100 66)">
            <path fill="#b95956" d={`M${-width - 10} 0 Q-18 ${-height - 29} 0 ${-height - 14} Q18 ${-height - 29} ${width + 10} 0 Q0 ${height * 2 + 43} ${-width - 10} 0`} />
            <path fill="#ea9680" d={`M${-width - 10} 0 Q0 ${height * 0.7} ${width + 10} 0 Q0 ${height * 2 + 43} ${-width - 10} 0`} />
            <path fill="#50293a" d={hole} />
            <path stroke="#ffe1c7" strokeWidth="2.6" strokeLinecap="round" fill="none" d={`M-11 ${height + 9}q11 3 22 0`} />
          </g>
        </svg>
        <figcaption>{width < 45 ? '圆唇' : '自然展开'} · {height < 14 ? '小开口' : height > 25 ? '大开口' : '中等开口'}</figcaption>
      </figure>
      <figure>
        <svg aria-hidden="true" viewBox="0 0 200 135">
          <path fill="#e7b395" opacity=".24" d="M18 53Q40 7 103 11Q185 8 182 120L130 120Q132 104 72 103Q23 105 28 77L40 59Z" />
          <path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" d="M24 48L43 46Q64 17 102 21Q141 21 155 38L155 47M168 50L168 119M26 74Q70 112 113 103" />
          <path fill="#fff9ee" stroke="#98735b" d="M41 45l10-8-2 19h-8zM41 72h8l2 13-10-6z" />
          <path fill="#da7970" d={`M50 78C${x - 19} 78 ${x - 25} ${y} ${x} ${y} Q159 ${y} 153 119L124 119Q123 100 84 98Q52 92 50 78`} />
          <circle cx={x} cy={y} r="4" fill="#ffce65" stroke="#53382d" strokeWidth="1.5" />
          <path d="M17 60h20m-14-4-6 4 6 4" fill="none" stroke="currentColor" strokeWidth="2" />
        </svg>
        <figcaption>左为唇侧 · 黄点示舌面位置</figcaption>
      </figure>
      {pair && (
        <label>
          起音 [{pair[0]}]
          <input type="range" aria-label="滑动发音" min="0" max="1" step=".01" value={t} onChange={e => move(+e.target.value)} />
          [{pair[1]}] 收尾
        </label>
      )}
    </div>
  )
}

function Credit({ id }: { id: number }) {
  const [name, author, license] = sounds[id]
  return (
    <div>
      <a {...target} href={'https://commons.wikimedia.org/wiki/File:De-' + encodeURIComponent(name) + '.ogg'}>{name} ↗</a>
      {' · '}
      {author}
      {' · '}
      {license === 'PD' ? '公有领域' : <a {...target} href={license}>CC BY-SA {license.split('/')[5]}</a>}
    </div>
  )
}

function pickRecorderMime(): string | undefined {
  if (typeof MediaRecorder === 'undefined' || typeof MediaRecorder.isTypeSupported !== 'function') {
    return undefined
  }
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']
  return candidates.find(type => {
    try {
      return MediaRecorder.isTypeSupported(type)
    } catch {
      return false
    }
  })
}

function LocalRecorder({
  onBeforeRecord,
  stopPlaybackSignal,
}: {
  onBeforeRecord: () => void
  stopPlaybackSignal: number
}) {
  const [recState, setRecState] = useState<RecState>('idle')
  const [recUrl, setRecUrl] = useState('')
  const [recPlaying, setRecPlaying] = useState(false)
  const [recSeconds, setRecSeconds] = useState(0)
  const [recNote, setRecNote] = useState('')

  const mountedRef = useRef(true)
  const recorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<BlobPart[]>([])
  const recAudioRef = useRef<HTMLAudioElement | null>(null)
  const recUrlRef = useRef('')
  const timerRef = useRef<number | null>(null)
  const elapsedRef = useRef(0)
  const discardOnStopRef = useRef(false)

  function clearTimer() {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current)
      timerRef.current = null
    }
  }

  function releaseStream() {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => {
        try {
          track.stop()
        } catch {
          // 忽略已停止轨道的异常
        }
      })
      streamRef.current = null
    }
  }

  function stopPlayback() {
    if (recAudioRef.current) {
      recAudioRef.current.onended = null
      recAudioRef.current.onerror = null
      recAudioRef.current.pause()
      recAudioRef.current = null
    }
    if (mountedRef.current) {
      setRecPlaying(false)
    }
  }

  function revokeCurrentUrl() {
    if (recUrlRef.current) {
      try {
        URL.revokeObjectURL(recUrlRef.current)
      } catch {
        // 忽略环境差异
      }
      recUrlRef.current = ''
    }
  }

  useEffect(() => {
    stopPlayback()
  }, [stopPlaybackSignal])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      discardOnStopRef.current = true
      clearTimer()
      stopPlayback()
      if (recorderRef.current && recorderRef.current.state !== 'inactive') {
        try {
          recorderRef.current.stop()
        } catch {
          // 忽略卸载阶段的停止异常
        }
      }
      recorderRef.current = null
      releaseStream()
      revokeCurrentUrl()
    }
  }, [])

  function stopRecording() {
    clearTimer()
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      try {
        recorderRef.current.stop()
      } catch {
        releaseStream()
        if (mountedRef.current) {
          setRecState(recUrlRef.current ? 'ready' : 'idle')
          setRecNote('已停止录音。')
        }
      }
    } else {
      releaseStream()
      if (mountedRef.current) {
        setRecState(recUrlRef.current ? 'ready' : 'idle')
      }
    }
  }

  async function startRecording() {
    onBeforeRecord()
    stopPlayback()
    discardOnStopRef.current = false
    setRecNote('')

    const canRecord =
      typeof window !== 'undefined' &&
      typeof MediaRecorder !== 'undefined' &&
      Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia) &&
      typeof URL !== 'undefined' &&
      typeof URL.createObjectURL === 'function'

    if (!canRecord) {
      setRecState('unavailable')
      setRecNote('当前浏览器或无头环境不支持麦克风录音，仍可先听示范并跟读。')
      return
    }

    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (err) {
      const name = err instanceof Error ? err.name : ''
      if (!mountedRef.current) return
      setRecState('unavailable')
      if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
        setRecNote('未获得麦克风权限，请在浏览器地址栏允许后重试；不影响正常听示范。')
      } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        setRecNote('未检测到可用麦克风设备，仍可正常听示范跟读。')
      } else {
        setRecNote('当前环境无法开启录音，仍可正常听示范跟读。')
      }
      return
    }

    if (!mountedRef.current) {
      stream.getTracks().forEach(t => t.stop())
      return
    }

    streamRef.current = stream
    chunksRef.current = []

    let recorder: MediaRecorder
    try {
      const mimeType = pickRecorderMime()
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
    } catch {
      releaseStream()
      setRecState('unavailable')
      setRecNote('当前浏览器无法初始化录音器，仍可正常听示范跟读。')
      return
    }

    recorderRef.current = recorder
    recorder.ondataavailable = e => {
      if (e.data && e.data.size > 0) {
        chunksRef.current.push(e.data)
      }
    }
    recorder.onerror = () => {
      clearTimer()
      releaseStream()
      recorderRef.current = null
      if (mountedRef.current) {
        setRecState(recUrlRef.current ? 'ready' : 'unavailable')
        setRecNote('录音过程中遇到设备问题，已自动结束。')
      }
    }
    recorder.onstop = () => {
      clearTimer()
      releaseStream()
      const finalMime = recorder.mimeType || 'audio/webm'
      recorderRef.current = null
      if (discardOnStopRef.current || !mountedRef.current) {
        chunksRef.current = []
        return
      }
      if (!chunksRef.current.length) {
        setRecState(recUrlRef.current ? 'ready' : 'idle')
        setRecNote('没有录到有效声音，可以靠近麦克风再试一次。')
        return
      }
      try {
        const blob = new Blob(chunksRef.current, { type: finalMime })
        chunksRef.current = []
        revokeCurrentUrl()
        const url = URL.createObjectURL(blob)
        recUrlRef.current = url
        setRecUrl(url)
        setRecState('ready')
        setRecNote('已录好，点「回放我的发音」与上方示范对比。')
      } catch {
        chunksRef.current = []
        setRecState('unavailable')
        setRecNote('当前环境无法生成本地回放音频。')
      }
    }

    try {
      recorder.start()
      elapsedRef.current = 0
      setRecSeconds(0)
      setRecState('recording')
      setRecNote('正在本地录音… 说完后点「停止」。')
      timerRef.current = window.setInterval(() => {
        const next = elapsedRef.current + 1
        elapsedRef.current = next
        setRecSeconds(next)
        if (next >= MAX_RECORD_SECONDS) {
          stopRecording()
        }
      }, 1000)
    } catch {
      releaseStream()
      recorderRef.current = null
      setRecState('unavailable')
      setRecNote('当前环境无法启动录音，仍可正常听示范跟读。')
    }
  }

  function replayRecording() {
    if (!recUrlRef.current) return
    if (recPlaying) {
      stopPlayback()
      return
    }
    onBeforeRecord()
    const a = new Audio(recUrlRef.current)
    recAudioRef.current = a
    a.onended = () => {
      recAudioRef.current = null
      if (mountedRef.current) setRecPlaying(false)
    }
    a.onerror = () => {
      recAudioRef.current = null
      if (mountedRef.current) {
        setRecPlaying(false)
        setRecNote('回放失败，可重新录制一句。')
      }
    }
    setRecPlaying(true)
    a.play().catch(() => {
      recAudioRef.current = null
      if (mountedRef.current) {
        setRecPlaying(false)
        setRecNote('浏览器阻止了回放，请再点一次「回放我的发音」。')
      }
    })
  }

  function clearRecording() {
    stopPlayback()
    discardOnStopRef.current = true
    clearTimer()
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      try {
        recorderRef.current.stop()
      } catch {
        // 忽略停止异常
      }
    }
    recorderRef.current = null
    releaseStream()
    chunksRef.current = []
    revokeCurrentUrl()
    elapsedRef.current = 0
    setRecUrl('')
    setRecSeconds(0)
    setRecState('idle')
    setRecNote('')
  }

  const timerText = `00:${String(recSeconds).padStart(2, '0')}`

  return (
    <div className="de-rec" aria-label="本地录音对比自查">
      <div className="de-rec-head">
        <span className="de-rec-title">本地录音对比自查</span>
        <small>仅存于浏览器内存 · 零上传 · 仅本地回放自查，不做自动打分</small>
      </div>
      <div className="de-rec-actions">
        <button
          type="button"
          className={recState === 'recording' ? 'de-rec-live' : undefined}
          disabled={recState === 'recording'}
          onClick={startRecording}
        >
          {recState === 'recording' ? `录音中 ${timerText}` : '录一句'}
        </button>
        <button
          type="button"
          aria-label="停止录音"
          disabled={recState !== 'recording'}
          onClick={stopRecording}
        >
          停止
        </button>
        <button
          type="button"
          disabled={!recUrl || recState === 'recording'}
          onClick={replayRecording}
        >
          {recPlaying ? '停止回放' : '回放我的发音'}
        </button>
        <button
          type="button"
          disabled={recState === 'idle' && !recUrl && !recNote}
          onClick={clearRecording}
        >
          清空
        </button>
      </div>
      {recNote && (
        <small className="de-rec-note" aria-live="polite">
          {recNote}
        </small>
      )}
    </div>
  )
}

function speakGerman(
  text: string,
  rate: number,
  onEnd: () => void,
  onUnavailable: (msg: string) => void
): boolean {
  if (
    typeof window === 'undefined' ||
    !('speechSynthesis' in window) ||
    typeof SpeechSynthesisUtterance === 'undefined'
  ) {
    onUnavailable('当前环境不支持浏览器 de-DE 系统语音，仍可点击标有「真人」的词听离线录音。')
    return false
  }
  try {
    const synth = window.speechSynthesis
    synth.cancel()
    const utter = new SpeechSynthesisUtterance(text)
    utter.lang = 'de-DE'
    utter.rate = rate === 1 ? 0.92 : 0.72
    const voices = synth.getVoices()
    const matched =
      voices.find(v => v.lang.toLowerCase() === 'de-de') ||
      voices.find(v => v.lang.toLowerCase().startsWith('de'))
    if (matched) utter.voice = matched
    utter.onend = onEnd
    utter.onerror = event => {
      if (event.error === 'canceled' || event.error === 'interrupted') return
      onUnavailable('浏览器系统语音暂不可用，仍可收听标有「真人」的离线录音。')
      onEnd()
    }
    synth.speak(utter)
    return true
  } catch {
    onUnavailable('浏览器系统语音暂不可用，仍可收听标有「真人」的离线录音。')
    return false
  }
}

function PhoneticsSheet({
  rate,
  onToggleRate,
  onStopRoomAudio,
}: {
  rate: number
  onToggleRate: () => void
  onStopRoomAudio: () => void
}) {
  const [activeKey, setActiveKey] = useState('')
  const [sheetNote, setSheetNote] = useState('')
  const [glideIdx, setGlideIdx] = useState(1) // 默认停在 ei/ai [aɪ̯]，直观展示新启用的双元音滑动
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const seqRef = useRef(0)

  function stopSheetAudio() {
    seqRef.current++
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
        // 忽略环境差异
      }
    }
    setActiveKey('')
  }

  useEffect(() => {
    return () => {
      seqRef.current++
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
          // 忽略环境差异
        }
      }
    }
  }, [])

  function playExample(key: string, word: string, audioId?: number) {
    onStopRoomAudio()
    stopSheetAudio()
    setSheetNote('')
    const token = seqRef.current
    setActiveKey(key)

    if (audioId !== undefined) {
      const a = new Audio('/studio/assets/de-' + audioId + '.mp3')
      audioRef.current = a
      a.playbackRate = rate
      a.onended = () => {
        if (token === seqRef.current) {
          audioRef.current = null
          setActiveKey('')
        }
      }
      a.onerror = () => {
        if (token === seqRef.current) {
          audioRef.current = null
          setActiveKey('')
          setSheetNote(`离线录音「${word}」暂时无法播放，请切回「发音室」查看原声出处。`)
        }
      }
      a.play().catch(() => {
        if (token === seqRef.current) {
          audioRef.current = null
          setActiveKey('')
          setSheetNote(`无法播放「${word}」，请再点一次或切回「发音室」查看原声出处。`)
        }
      })
      return
    }

    const ok = speakGerman(
      word,
      rate,
      () => {
        if (token === seqRef.current) setActiveKey('')
      },
      msg => {
        if (token === seqRef.current) {
          setActiveKey('')
          setSheetNote(msg)
        }
      }
    )
    if (ok && token === seqRef.current) {
      setSheetNote(`正在用浏览器 de-DE 系统语音示例朗读「${word}」（非真人录音）。`)
    }
  }

  function handleExampleClick(ex: PhoneticExample, key: string) {
    playExample(key, ex.word, ex.audioId)
  }

  const activeGlide = diphthongs[glideIdx] ?? diphthongs[0]

  return (
    <div className="de-sheet">
      <div className="de-print-only">
        <h2>LearnForge · 德语入门音标与拼读速查卡</h2>
        <p>标准德语 Hochdeutsch · 长短元音 / 三大双元音 / 高频辅音 / 清浊与词尾清化 / 词尾与重音铁律</p>
      </div>

      <div className="de-sheet-bar de-print-hide">
        <div className="de-audio-legend">
          <span className="de-badge de-badge-real">真人</span>
          <small>离线真人 MP3（复用 21 条原声）</small>
          <span className="de-badge de-badge-tts">系统</span>
          <small>浏览器 de-DE 系统语音示例（非真人录音）</small>
        </div>
        <div className="de-sheet-actions">
          <button type="button" onClick={onToggleRate}>
            {rate === 1 ? '原速 1×' : '慢速 0.75×'}
          </button>
          <button type="button" className="de-voice" onClick={() => window.print()}>
            打印 / 导出白底速查卡
          </button>
        </div>
      </div>

      {sheetNote && (
        <p className="de-sheet-note de-print-hide" aria-live="polite">
          {sheetNote}
        </p>
      )}

      <nav className="de-jump de-print-hide" aria-label="跳转音标分组">
        {PHONETIC_GROUPS.map(g => (
          <button
            key={g.id}
            type="button"
            onClick={() => {
              const el = document.getElementById('de-g-' + g.id)
              if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
            }}
          >
            {g.index} {g.title}
          </button>
        ))}
      </nav>

      {PHONETIC_GROUPS.map(group => (
        <section key={group.id} id={'de-g-' + group.id} className="de-pgroup">
          <div className="de-pgroup-head">
            <span className="de-pidx">{group.index}</span>
            <div>
              <h2>{group.title}</h2>
              <p>{group.summary}</p>
            </div>
          </div>

          {group.rules && (
            <div className="de-rules">
              {group.rules.map(rule => (
                <div key={rule.label} className="de-rule-note">
                  <strong>{rule.label}</strong>
                  <span>{rule.text}</span>
                </div>
              ))}
            </div>
          )}

          {group.id === 'diphthongs' && (
            <div className="de-glide-box de-print-hide">
              <div className="de-glide-head">
                <div className="de-glide-tabs" role="group" aria-label="选择双元音滑动演示">
                  {diphthongs.map((d, i) => (
                    <button
                      key={d.ipa}
                      type="button"
                      aria-pressed={glideIdx === i}
                      onClick={() => setGlideIdx(i)}
                    >
                      <span>{d.spelling}</span> <b>[{d.ipa}]</b>
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={() => playExample('glide-' + activeGlide.ipa, activeGlide.word, activeGlide.audioId)}
                >
                  {activeKey === 'glide-' + activeGlide.ipa ? 'Ⅱ' : '▶'} 试听 {activeGlide.word}（{activeGlide.gloss}）
                  {' '}
                  <span className={activeGlide.source === 'mp3' ? 'de-badge de-badge-real' : 'de-badge de-badge-tts'}>
                    {activeGlide.source === 'mp3' ? '真人' : '系统语音示例'}
                  </span>
                </button>
              </div>
              <Mouth key={activeGlide.ipa} ipa={activeGlide.ipa} />
              <p className="de-glide-tip">
                {activeGlide.tip}
                {activeGlide.source === 'tts' && <small> · 此条使用 de-DE 系统语音示例，非真人录音。</small>}
              </p>
            </div>
          )}

          {group.id === 'endings_stress' && (
            <div className="de-prefixes" aria-label="常见不可分前缀速记">
              <span className="de-prefix-label">不可分前缀（永不重读）：</span>
              {INSEPARABLE_PREFIXES.map(p => {
                const key = 'prefix-' + p.prefix
                return (
                  <button
                    key={p.prefix}
                    type="button"
                    className="de-prefix-chip"
                    onClick={() => playExample(key, p.word)}
                    title={`系统语音示例：${p.word} [${p.wordIpa}] ${p.zh}`}
                  >
                    <strong lang="de">{p.prefix}</strong>
                    <span className="de-ex-word" lang="de">{activeKey === key ? 'Ⅱ ' : ''}{p.word}</span>
                    <span className="de-ex-ipa">[{p.wordIpa}]</span>
                    <span className="de-ex-zh">{p.zh}</span>
                    <span className="de-badge de-badge-tts de-print-hide">系统</span>
                  </button>
                )
              })}
            </div>
          )}

          <div className="de-pgrid">
            {group.items.map(item => (
              <article key={item.id} className="de-pcard">
                <div className="de-pcard-top">
                  <strong lang="de">{item.grapheme}</strong>
                  <span className="de-ipa">{item.ipa}</span>
                </div>
                <p className="de-ptip">{item.tip}</p>
                <div className="de-examples">
                  {item.examples.map(ex => {
                    const key = `${item.id}-${ex.word}`
                    const isReal = ex.audioId !== undefined
                    return (
                      <button
                        key={ex.word}
                        type="button"
                        className="de-ex"
                        data-active={activeKey === key ? 'yes' : 'no'}
                        onClick={() => handleExampleClick(ex, key)}
                        title={isReal ? '点击播放离线真人 MP3' : '点击播放 de-DE 系统语音示例（非真人录音）'}
                      >
                        <span className="de-ex-main">
                          <span className="de-ex-play de-print-hide">{activeKey === key ? 'Ⅱ' : '▶'}</span>
                          <b lang="de">{ex.word}</b>
                          <span className="de-ex-ipa">[{ex.ipa}]</span>
                        </span>
                        <span className="de-ex-meta">
                          <span className="de-ex-zh">{ex.zh}</span>
                          <span className={isReal ? 'de-badge de-badge-real de-print-hide' : 'de-badge de-badge-tts de-print-hide'}>
                            {isReal ? '真人' : '系统'}
                          </span>
                        </span>
                      </button>
                    )
                  })}
                </div>
              </article>
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}

export function German() {
  const { setView, cycleTheme } = useStudio()
  const [tab, setTab] = useState<GermanTab>('room')
  const [unit, choose] = useState(0)
  const [side, select] = useState(0)
  const [rate, speed] = useState(1)
  const [playing, mark] = useState(-1)
  const [ready, flag] = useState(false)
  const [err, warn] = useState('')
  const [blind, hide] = useState(-1)
  const [answer, guess] = useState(-1)
  const [stopRecSignal, bumpStopRec] = useState(0)

  const audio = useRef<HTMLAudioElement | null>(null)
  const seq = useRef(0)

  const [title, ids, video, tip] = units[unit]
  const id = ids[side]
  const [ipa, full, meaning, spelling, how] = words[id]
  const word = sounds[id][0]
  const [vid, channel, label, watch] = films[video]
  const src = (n: number) => '/studio/assets/de-' + n + '.mp3'

  function stop() {
    seq.current++
    if (audio.current) {
      audio.current.onended = null
      audio.current.pause()
      audio.current = null
    }
    mark(-1)
  }

  function stopAll() {
    stop()
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      try {
        window.speechSynthesis.cancel()
      } catch {
        // 忽略环境差异
      }
    }
  }

  function switchTab(next: GermanTab) {
    if (next === tab) return
    stopAll()
    bumpStopRec(n => n + 1)
    setTab(next)
  }

  function jump(i: number) {
    stop()
    choose(i)
    select(0)
    hide(-1)
    guess(-1)
    warn('')
  }

  function play(list: number[], focus = true) {
    stop()
    bumpStopRec(n => n + 1)
    warn('')
    const token = seq.current
    function next(k: number) {
      if (token !== seq.current) return
      if (k >= list.length) {
        mark(-1)
        return
      }
      const j = list[k]
      if (focus) select(j)
      mark(j)
      const a = new Audio(src(ids[j]))
      audio.current = a
      a.playbackRate = rate
      a.onended = () => {
        if (token === seq.current) {
          mark(-1)
          window.setTimeout(() => next(k + 1), 540)
        }
      }
      a.play().catch(() => {
        if (token === seq.current) {
          warn('无法播放，请在下方录音出处打开原声。')
          mark(-1)
        }
      })
    }
    next(0)
  }

  useEffect(() => {
    const probe = new Audio(src(0))
    probe.oncanplay = () => flag(true)
    return () => {
      probe.oncanplay = null
      stopAll()
    }
  }, [])

  const split = word.indexOf(spelling)

  return (
    <div className="de">
      <header>
        <button onClick={() => setView('explore')}>← 探索台</button>
        <b>LearnForge　/　Deutsch</b>
        <button onClick={cycleTheme}>切换主题</button>
      </header>
      <main>
        <div className="de-heading">
          <div>
            <small>DEUTSCH　·　A1　/　01</small>
            <h1>德语发音室</h1>
          </div>
          <span>{units.length} 组对照　·　{Object.keys(sounds).length} 条真人词音</span>
        </div>

        <div className="de-tabs" role="tablist" aria-label="德语学习模块">
          <button
            type="button"
            role="tab"
            className="de-tab"
            aria-selected={tab === 'room'}
            onClick={() => switchTab('room')}
          >
            发音室
          </button>
          <button
            type="button"
            role="tab"
            className="de-tab"
            aria-selected={tab === 'sheet'}
            onClick={() => switchTab('sheet')}
          >
            音标拼读总卡
          </button>
          <button
            type="button"
            role="tab"
            className="de-tab"
            aria-selected={tab === 'dictation'}
            onClick={() => switchTab('dictation')}
          >
            听写默写
          </button>
        </div>

        {tab === 'room' && (
          <div className="de-grid">
            <nav aria-label="选发音组">
              {units.map(([name, idx], i) => (
                <button key={name} className="de-unit" aria-pressed={unit === i} onClick={() => jump(i)}>
                  <span>{name}</span>
                  <b>{idx.map(n => words[n][0]).join('　')}</b>
                </button>
              ))}
            </nav>
            <section>
              <div className="de-title">
                <h2>{title}</h2>
                <span>第 {unit + 1} / {units.length} 组</span>
              </div>
              <p>{tip}</p>
              <div className="de-pair">
                {ids.map((n, j) => (
                  <button
                    key={n}
                    disabled={blind >= 0 && answer < 0}
                    aria-pressed={side === j && blind < 0}
                    onClick={() => {
                      hide(-1)
                      play([j])
                    }}
                  >
                    <b>{playing === j && blind < 0 ? 'Ⅱ' : '▶'}　{sounds[n][0]}</b>　[{words[n][0]}]
                  </button>
                ))}
              </div>
              <div className="de-tools">
                <button
                  className="de-voice"
                  data-ready={ready ? 'yes' : 'no'}
                  onClick={() => {
                    hide(-1)
                    play(ids.map((_, i) => i))
                  }}
                >
                  ▶ 连听对比
                </button>
                <button
                  onClick={() => {
                    stop()
                    speed(rate === 1 ? 0.75 : 1)
                  }}
                >
                  {rate === 1 ? '原速 1×' : '慢速 0.75×'}
                </button>
                <button
                  onClick={() => {
                    const pick = Math.floor(Math.random() * ids.length)
                    hide(pick)
                    guess(-1)
                    play([pick], false)
                  }}
                >
                  随机辨音
                </button>
                <button
                  onClick={() => {
                    stop()
                    hide(-1)
                  }}
                >
                  停止
                </button>
              </div>
              <LocalRecorder onBeforeRecord={stopAll} stopPlaybackSignal={stopRecSignal} />
              {err && <p role="alert">{err}</p>}
              {blind >= 0 ? (
                <div className="de-blind">
                  <h2>你听到哪个词？</h2>
                  {ids.map((n, i) => (
                    <button
                      key={n}
                      disabled={answer >= 0}
                      onClick={() => {
                        guess(i)
                        select(blind)
                      }}
                    >
                      {sounds[n][0]}
                    </button>
                  ))}
                  <button onClick={() => play([blind], false)}>再听一遍</button>
                  {answer >= 0 && (
                    <p>
                      {answer === blind ? '听对了。' : '这次听到的是 '}
                      {sounds[ids[blind]][0]} [{words[ids[blind]][0]}]　
                      <button onClick={() => hide(-1)}>看口型</button>
                    </p>
                  )}
                </div>
              ) : (
                <div className="de-lab">
                  <div className="de-letter">
                    <strong>[{ipa}]</strong>
                    <div>
                      <b lang="de">
                        {word.slice(0, split)}
                        <em>{spelling}</em>
                        {word.slice(split + spelling.length)}
                      </b>
                      　{meaning}
                      <div>[{full}]</div>
                    </div>
                    <button onClick={() => play([side, side, side])}>跟读 3 次</button>
                  </div>
                  <Mouth key={id} ipa={ipa} />
                  <p>{how}</p>
                  <small>口型与舌位为示意图，显示目标音。IPA 为常见读法，真人录音可能有变体。</small>
                </div>
              )}
              <div className="de-watch">
                <a {...target} href={'https://www.youtube.com/watch?v=' + vid}>▶　{label} ↗</a>
                <small>{channel} · 在线视频</small>
                <p>{watch}</p>
              </div>
              <div className="de-title">
                <button disabled={!unit} onClick={() => jump(unit - 1)}>← 上一组</button>
                <button onClick={() => jump((unit + 1) % units.length)}>
                  {unit === units.length - 1 ? '回到第一组' : '下一组 →'}
                </button>
              </div>
              <details>
                <summary>音标怎么看？</summary>
                方括号里是发音。ː 表示长音，ˈ 放在重读音节前。ə 是轻读的中央元音，n̩ 表示 n 自己构成一个音节，ɐ̯ 中的下弧表示这个音不单独成节。点德语词就能听完整读音。
              </details>
              <details>
                <summary>视频与资料库 · {films.length} 部视频</summary>
                {films.map(([v, ch, l, t]) => (
                  <p key={v}>
                    <a {...target} href={'https://www.youtube.com/watch?v=' + v}>{l} ↗</a>　{ch} · {t}
                  </p>
                ))}
                <a {...target} href="https://www.goethe.de/prj/dlp/de/unterrichtsmaterial/aussprachetutorials">歌德学院 · 发音视频系列 ↗</a>　
                <a {...target} href="https://deutsch.info/grammar/phonetics?hl=de">deutsch.info · 拼读规则 ↗</a>
              </details>
              <details>
                <summary>录音出处与许可 · Wikimedia Commons</summary>
                <p>真人录音由 OGG 转为 MP3，各录音沿用所列许可，点击词语查看原文件。</p>
                {Object.keys(sounds).map(n => <Credit key={n} id={+n} />)}
              </details>
            </section>
          </div>
        )}

        {tab === 'sheet' && (
          <PhoneticsSheet
            rate={rate}
            onToggleRate={() => speed(r => (r === 1 ? 0.75 : 1))}
            onStopRoomAudio={stop}
          />
        )}

        {tab === 'dictation' && (
          <div className="de-dictation-wrap">
            <GermanDictation />
          </div>
        )}
      </main>
    </div>
  )
}
