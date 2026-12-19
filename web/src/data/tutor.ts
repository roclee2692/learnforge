import type { ChunkCard, GenComponent, PublicQuestion } from '../protocol/types'
import { PACK_LABELS, resourcesFor } from '../data/resources'

export interface TutorContext {
  pack: string
  packName?: string
  questions: PublicQuestion[]
  chunks: ChunkCard[]
  dueChunks?: number
}

export interface TutorReply {
  text: string
  cards: GenComponent[]
  intent: string
}

function hash(text: string): number {
  let h = 5381
  for (let i = 0; i < text.length; i += 1) h = ((h << 5) + h + text.charCodeAt(i)) >>> 0
  return h
}

function cid(prefix: string, seed: string, n = 0): string {
  return `${prefix}-${(hash(seed) + n).toString(36)}`
}

function pick<T>(arr: T[], seed: string): T | undefined {
  if (!arr.length) return undefined
  return arr[hash(seed) % arr.length]
}

function optionsOf(q: PublicQuestion): { key: string; label: string }[] {
  if (!q.options) return []
  return Object.entries(q.options).map(([key, label]) => ({ key, label: String(label) }))
}

export function questionCards(q: PublicQuestion, pack: string, source: 'bank' | 'ai' | 'variant', label?: string): GenComponent[] {
  const base = {
    bankId: q.id,
    stem: q.stem,
    concept: (q.concept || []).join(' · '),
    score: q.score,
    hintCount: q.hint_levels || 0,
  }
  const meta = { pack, source, label: label || (source === 'bank' ? '题库题' : source === 'variant' ? '错因变式题' : 'AI 动态题') }
  if (q.type === 'choice') {
    return [{ id: cid('quiz', q.id), type: 'quiz', props: { ...base, kind: 'single', options: optionsOf(q) }, meta }]
  }
  if (q.type === 'judge') {
    return [{ id: cid('quiz', q.id), type: 'quiz', props: { ...base, kind: 'judge' }, meta }]
  }
  if (q.type === 'fill') {
    const n = Math.max(1, q.blanks || 1)
    return [{
      id: cid('quiz', q.id), type: 'quiz',
      props: { ...base, kind: n > 1 ? 'multiFill' : 'fill', blanks: Array.from({ length: n }, (_, i) => ({ id: `b${i + 1}`, label: `第 ${i + 1} 空`, placeholder: '输入答案' })) },
      meta,
    }]
  }
  if (q.type === 'calc') {
    const keys = q.answer_keys || []
    return [{
      id: cid('quiz', q.id), type: 'quiz',
      props: { ...base, kind: 'multiFill', blanks: keys.map((k, i) => ({ id: `k${i + 1}`, label: k, placeholder: `填写 ${k}` })) },
      meta,
    }]
  }
  if (q.type === 'sql') {
    return [{
      id: cid('quiz', q.id), type: 'quiz',
      props: {
        ...base, kind: 'sql',
        schema: '-- 你的课程数据集（只读）\n-- Student(Sno, Sname, Ssex, Sage, Sdept)\n-- Course(Cno, Cname, Cpno, Ccredit)\n-- SC(Sno, Cno, Grade)',
        starter: 'SELECT ',
      },
      meta,
    }]
  }
  if (q.type === 'sandbox') {
    return [{ id: cid('quiz', q.id), type: 'quiz', props: { ...base, kind: 'code', language: 'python', starter: '# 在此作答；提交后由沙箱运行测试用例\n' }, meta }]
  }
  return [{ id: cid('quiz', q.id), type: 'quiz', props: { ...base, kind: 'short', steps: ['先说结论', '再写依据', '最后检查边界'] }, meta }]
}

export function pickQuestion(ctx: TutorContext, seed: string, pred: (q: PublicQuestion) => boolean): PublicQuestion | undefined {
  const list = ctx.questions.filter(pred)
  if (!list.length) return undefined
  return list[hash(seed) % list.length]
}

function diagnosisCard(pack: string): GenComponent {
  return { id: cid('diag', pack), type: 'diagnostics', props: { pack, window: 5 }, meta: { pack, source: 'curated' } }
}

function resourceCards(pack: string, seed: string): GenComponent[] {
  const list = resourcesFor(pack)
  if (!list.length) return [{ id: cid('empty', pack), type: 'text', props: { text: '当前学科还没有收录合适的资源，可先从题库开始。' } }]
  const chosen = [...list].sort((a, b) => hash(seed + a.id) - hash(seed + b.id)).slice(0, 4)
  return [{
    id: cid('res', pack), type: 'resourceList',
    props: {
      title: `${PACK_LABELS[pack] || pack} · 学习资源`,
      items: chosen,
    },
    meta: { pack, source: 'curated', label: '资源策展' },
  }]
}

function fixedGermanCards(): { pronunciation: GenComponent; contrast: GenComponent } {
  return {
    pronunciation: {
      id: 'pron-de-1', type: 'pronunciation',
      props: {
        word: 'die Entscheidung', ipa: '[dɪ ˈɛntʃaɪdʊŋ]', meaning: '决定；裁决（名词，阴性）',
        example: 'Die Entscheidung fällt mir schwer, weil beide Optionen gut sind.',
        speechText: 'Die Entscheidung', lang: 'de-DE', source: 'tts',
        note: '当前环境没有可用的词典录音，已降级为浏览器合成语音；请以真人词典录音校准重音。',
      },
      meta: { pack: 'german', source: 'curated', label: '语言卡' },
    },
    contrast: {
      id: 'contrast-de-1', type: 'errorContrast',
      props: {
        title: '冠词与格：常见错误对照',
        wrong: 'Ich helfe der Mann.',
        right: 'Ich helfe dem Mann.',
        notes: ['helfen 接第三格（Dativ）：der Mann → dem Mann。', '不要只背“der/die/das”，要按动词支配的格记忆。', '对比：Ich sehe den Mann.（sehen 接第四格）'],
      },
      meta: { pack: 'german', source: 'curated', label: '错因对照' },
    },
  }
}

function pronunciationCard(chunk: ChunkCard | undefined, pack: string): GenComponent {
  if (!chunk) return fixedGermanCards().pronunciation
  const audio = chunk.audio_ref?.url
  return {
    id: cid('pron', chunk.id), type: 'pronunciation',
    props: {
      word: chunk.chunk,
      meaning: chunk.meaning || [chunk.article, chunk.plural ? `复数 ${chunk.plural}` : ''].filter(Boolean).join(' · ') || '语境语块',
      example: chunk.sentence || '',
      ...(audio ? { audioUrl: audio } : {}),
      speechText: chunk.chunk,
      lang: chunk.lang === 'de' ? 'de-DE' : 'en-US',
      source: audio ? 'dictionary' : 'tts',
      note: audio ? '播放的是词典录音。' : '没有可用的词典录音，已降级为浏览器合成语音。',
    },
    meta: { pack: chunk.pack || pack, source: 'curated', label: '语言卡' },
  }
}

function chunkCard(chunk: ChunkCard, packArg: string): GenComponent {
  return {
    id: cid('chunk', chunk.id), type: 'chunkReview',
    props: {
      pack: chunk.pack || packArg,
      chunk,
      prompt: '先遮住释义，尝试主动回忆这个语块的含义与用法，再展开核对。',
    },
    meta: { pack: chunk.pack || packArg, source: 'curated', label: 'FSRS 语块' },
  }
}

function algorithmCard(seed: string, kind: 'os' | 'page' | 'sort'): GenComponent {
  if (kind === 'page') {
    return {
      id: cid('algo', seed), type: 'algorithmPlayer',
      props: {
        title: '页面置换：LRU 逐步演示',
        subtitle: '3 个物理页框，访问序列 7 0 1 2 0 3 0 4',
        initial: ['—', '—', '—'],
        steps: [
          { title: '访问 7', state: ['7', '—', '—'], note: '缺页，装入空闲页框。' },
          { title: '访问 0', state: ['7', '0', '—'], note: '缺页，装入空闲页框。' },
          { title: '访问 1', state: ['7', '0', '1'], note: '缺页，页框已满但无需替换。' },
          { title: '访问 2', state: ['2', '0', '1'], note: '缺页，替换最久未使用的 7。' },
          { title: '访问 0', state: ['2', '0', '1'], note: '命中；0 变为最近使用。' },
          { title: '访问 3', state: ['2', '3', '1'], note: '缺页，替换最久未使用的 0。' },
          { title: '访问 0', state: ['2', '3', '0'], note: '缺页，替换最久未使用的 1。' },
          { title: '访问 4', state: ['4', '3', '0'], note: '缺页，替换最久未使用的 2。总计 6 次缺页。' },
        ],
      },
      meta: { source: 'curated', label: '算法演示' },
    }
  }
  if (kind === 'sort') {
    return {
      id: cid('algo', seed), type: 'algorithmPlayer',
      props: {
        title: '快速排序：分区过程',
        subtitle: '数组 [5, 3, 8, 4, 2]，以首元素 5 为枢轴',
        initial: ['5', '3', '8', '4', '2'],
        steps: [
          { title: '选择枢轴', state: ['5*', '3', '8', '4', '2'], note: '枢轴 p=5；左右指针开始扫描。' },
          { title: '右指针找小数', state: ['5*', '3', '2', '4', '8'], note: '2 < 5，交换到左侧。' },
          { title: '左指针找大数', state: ['5*', '3', '2', '4', '8'], note: '8 > 5，与右指针位置交换。' },
          { title: '枢轴归位', state: ['2', '3', '4', '5*', '8'], note: '5 落到最终位置；左侧都小于 5，右侧都大于 5。' },
        ],
      },
      meta: { source: 'curated', label: '算法演示' },
    }
  }
  return {
    id: cid('algo', seed), type: 'algorithmPlayer',
    props: {
      title: 'CPU 调度：SJF（非抢占）逐步演示',
      subtitle: '进程 P1(0,7) P2(2,4) P3(4,1) P4(5,4)，括号为到达时间与运行时间',
      initial: ['就绪队列：P1', '运行：—', '完成：—'],
      steps: [
        { title: 't=0', state: ['就绪：P1', '运行：P1', '完成：—'], note: '只有 P1 到达，先运行 P1。' },
        { title: 't=2', state: ['就绪：P2', '运行：P1', '完成：—'], note: 'P2 到达，但 SJF 非抢占，不打断 P1。' },
        { title: 't=4', state: ['就绪：P2,P3', '运行：P1', '完成：—'], note: 'P3 到达，运行时间 1，等待 P1 结束。' },
        { title: 't=5', state: ['就绪：P2,P3,P4', '运行：P1', '完成：—'], note: 'P4 到达。' },
        { title: 't=7', state: ['就绪：P2,P3,P4', '运行：P3', '完成：P1'], note: 'P1 完成；就绪中 P3 最短，先运行 P3。' },
        { title: 't=8', state: ['就绪：P2,P4', '运行：P2', '完成：P1,P3'], note: 'P3 完成；P2(4) 比 P4(4) 先到，先运行 P2。' },
        { title: 't=12', state: ['就绪：P4', '运行：P4', '完成：P1,P3,P2'], note: 'P2 完成。' },
        { title: 't=16', state: ['就绪：—', '运行：—', '完成：P1,P3,P2,P4'], note: '全部完成；平均等待时间 (0+5+3+7)/4 = 3.75。' },
      ],
    },
    meta: { source: 'curated', label: '算法演示' },
  }
}

function sqlCards(ctx: TutorContext, seed: string): GenComponent[] {
  const q = pickQuestion(ctx, seed, (x) => x.type === 'sql') || pickQuestion(ctx, seed, (x) => x.type === 'choice')
  const cards: GenComponent[] = [
    {
      id: cid('schema', seed), type: 'schemaDiagram',
      props: {
        title: '选课数据库：关系模式',
        tables: [
          { name: 'Student', x: 20, y: 20, columns: [{ name: 'Sno', type: 'CHAR(9)', pk: true }, { name: 'Sname', type: 'VARCHAR' }, { name: 'Sdept', type: 'VARCHAR' }] },
          { name: 'Course', x: 320, y: 20, columns: [{ name: 'Cno', type: 'CHAR(4)', pk: true }, { name: 'Cname', type: 'VARCHAR' }, { name: 'Ccredit', type: 'SMALLINT' }] },
          { name: 'SC', x: 170, y: 210, columns: [{ name: 'Sno', type: 'CHAR(9)', pk: true, fk: true }, { name: 'Cno', type: 'CHAR(4)', pk: true, fk: true }, { name: 'Grade', type: 'SMALLINT' }] },
        ],
        relations: [{ from: 'Student', to: 'SC', label: '1:N' }, { from: 'Course', to: 'SC', label: '1:N' }],
        focus: 'SC',
      },
      meta: { pack: ctx.pack, source: 'curated', label: '关系模式' },
    },
    {
      id: cid('table', seed), type: 'dataTable',
      props: {
        caption: 'SC 表样例：注意 Grade 为 NULL 与恰好 90 分的边界',
        columns: [{ key: 'sno', label: 'Sno' }, { key: 'cno', label: 'Cno' }, { key: 'grade', label: 'Grade', type: 'number' }],
        rows: [
          { sno: '2024001', cno: 'C1', grade: 92 },
          { sno: '2024002', cno: 'C1', grade: 90 },
          { sno: '2024001', cno: 'C2', grade: 78 },
          { sno: '2024003', cno: 'C3', grade: null },
        ],
        highlightRow: 2,
        sortable: true,
        filterable: true,
      },
      meta: { pack: ctx.pack, source: 'curated', label: '数据表' },
    },
    {
      id: cid('obs', seed), type: 'observation',
      props: {
        title: '先观察再写 SQL',
        prompt: '如果题目要求“平均成绩高于 80 的学生”，NULL 成绩应该被计入分母吗？先写下你的判断和理由。',
        placeholder: '例如：不应计入，因为 SQL 的 AVG 会忽略 NULL……',
        minChars: 12,
      },
      meta: { pack: ctx.pack, source: 'curated', label: '观察题' },
    },
  ]
  if (q) cards.push(...questionCards(q, ctx.pack, 'bank'))
  cards.push({
    id: cid('cmp', seed), type: 'sqlCompare',
    props: {
      title: '查询与中间结果对照',
      query: 'SELECT Sdept, AVG(Grade) AS avg_grade\nFROM Student JOIN SC USING (Sno)\nGROUP BY Sdept\nHAVING AVG(Grade) > 80;',
      columns: [{ key: 'dept', label: 'Sdept' }, { key: 'avg', label: 'avg_grade', type: 'number' }],
      before: [{ dept: 'CS', avg: 85 }, { dept: 'IS', avg: 76 }, { dept: 'MA', avg: 91 }],
      after: [{ dept: 'CS', avg: 85 }, { dept: 'MA', avg: 91 }],
      note: 'HAVING 过滤的是分组后的聚合值；WHERE 不能直接引用 AVG。',
    },
    meta: { pack: ctx.pack, source: 'curated', label: 'SQL 对照' },
  })
  return cards
}

function germanCards(ctx: TutorContext, seed: string): GenComponent[] {
  const chunk = pick(ctx.chunks, seed) || ctx.chunks[0]
  const fixed = fixedGermanCards()
  const cards: GenComponent[] = [pronunciationCard(chunk, ctx.pack)]
  if (chunk) cards.push(chunkCard(chunk, ctx.pack))
  cards.push(fixed.contrast)
  const q = pickQuestion(ctx, seed, (x) => (x.concept || []).some((c) => c.startsWith('german'))) || ctx.questions[0]
  if (q) cards.push(...questionCards(q, ctx.pack, 'bank'))
  return cards
}

function mathCards(seed: string): GenComponent[] {
  return [
    {
      id: cid('sim', seed), type: 'functionSimulator',
      props: {
        mode: 'function', title: '二次函数：拖动 a / b / c 观察顶点与开口',
        expression: 'quadratic',
        params: [
          { key: 'a', label: 'a（开口与伸缩）', min: -3, max: 3, step: 0.1, value: 1 },
          { key: 'b', label: 'b（一次项系数）', min: -6, max: 6, step: 0.1, value: 0 },
          { key: 'c', label: 'c（截距）', min: -6, max: 6, step: 0.1, value: -2 },
          { key: 'x0', label: '切点 x₀', min: -5, max: 5, step: 0.1, value: 1 },
        ],
        question: '把 a 从 1 拖到 -1，图象发生了什么变化？顶点位置变了吗？',
      },
      meta: { source: 'curated', label: '参数模拟器' },
    },
    {
      id: cid('sim2', seed), type: 'functionSimulator',
      props: {
        mode: 'normal', title: '正态分布：拖动 μ / σ 观察均值与离散程度',
        params: [
          { key: 'mu', label: '均值 μ', min: -4, max: 4, step: 0.1, value: 0 },
          { key: 'sigma', label: '标准差 σ', min: 0.3, max: 3, step: 0.1, value: 1 },
        ],
        question: '只增大 σ 时，曲线的峰值和尾部如何变化？为什么总面积为 1？',
      },
      meta: { source: 'curated', label: '参数模拟器' },
    },
    {
      id: cid('binomial', seed), type: 'functionSimulator',
      props: { mode: 'binomial', title: '二项分布 · 成功次数的概率',
        params: [{ key: 'n', label: '试验次数 n', min: 1, max: 40, step: 1, value: 10 },
          { key: 'p', label: '成功概率 p', min: 0, max: 1, step: 0.01, value: 0.5 }],
        question: '固定试验次数，改变成功概率，哪根柱子最高？' },
      meta: { source: 'curated', label: '概率实验' },
    },
    {
      id: cid('obs', seed), type: 'observation',
      props: {
        title: '把观察写下来',
        prompt: '用“当……时，……随之……”的句式描述你拖动参数后看到的规律，并举一个反例检验。',
        placeholder: '描述峰值和分布宽度的变化……',
      },
      meta: { source: 'curated', label: '观察题' },
    },
  ]
}

function resourceReply(ctx: TutorContext, seed: string): GenComponent[] {
  return [
    ...resourceCards(ctx.pack, seed),
    {
      id: cid('plan', seed), type: 'studyPlan',
      props: {
        title: '学习效果优先：先用资源，再回来做题',
        items: [
          { id: 'p1', title: '用 40 分钟看完官方文档的一个小节', why: '先建立一手概念，避免被二手总结带偏。', minutes: 40, action: 'resource' },
          { id: 'p2', title: '回到工作台做 2 道对应题', why: '用确定性判分检验是否真的理解，而不是“看懂了”。', minutes: 15, action: 'quiz' },
          { id: 'p3', title: '记录一个仍不确定的问题', why: '把问题带回会话，下一轮做针对性讲解。', minutes: 5, action: 'quiz' },
        ],
      },
      meta: { pack: ctx.pack, source: 'curated', label: '学习建议' },
    },
  ]
}

export function simulateReply(prompt: string, ctx: TutorContext): TutorReply {
  const p = prompt.trim()
  if(p.includes('【一起推敲】'))return {intent:'dialogue',text:'本地练习 · 这是一条预设追问，尚未核实引文。\n\n如果原说法和你的想法会给出不同的预测，你会选哪个最简单的例子来区分它们？',cards:[]}
  const low = p.toLowerCase()
  const seed = `${ctx.pack}:${p}`
  const packName = ctx.packName || PACK_LABELS[ctx.pack] || ctx.pack
  if (!p) {
    return {
      intent: 'empty',
      text: '我在。你可以直接说一个学习目标，例如「用关系代数解释自然连接」「给我 3 道 SQL 题」「德语冠词总错，帮我练」；也可以点下面的起步卡。',
      cards: [{
        id: cid('plan', seed), type: 'studyPlan',
        props: {
          title: '今天从哪里开始？',
          items: [
            { id: 's1', title: '讲清一个概念', why: '用一句话定义 → 机制 → 例子 → 一个检查问题。', minutes: 10, action: 'quiz' },
            { id: 's2', title: '先让我自己试一道题', why: '先暴露真实卡点，再决定讲解深度。', minutes: 8, action: 'quiz' },
            { id: 's3', title: '推荐学习资源', why: '有优质原始资源时优先推荐，不重复生成低质教材。', minutes: 5, action: 'resource' },
          ],
        },
        meta: { pack: ctx.pack, source: 'curated', label: '起步' },
      }],
    }
  }
  if (/^(你好|hi|hello|嗨|在吗)/i.test(low)) {
    return {
      intent: 'greeting',
      text: `你好，我是你的学习教练。当前学科是「${packName}」。你可以直接描述目标，不需要先选题库。比如：「先让我自己试一道 SQL 题」或「德语发音总不准，给我一张发音卡」。`,
      cards: [],
    }
  }
  if (/(先让我自己试|自己试|别先讲|先做题|试试看)/.test(p)) {
    const q = pickQuestion(ctx, seed, (x) => ['choice', 'fill', 'sql', 'calc'].includes(x.type)) || ctx.questions[0]
    if (!q) return { intent: 'selftry', text: '这个学科暂时没有可下发的题。可以在「工具」里换一个学科包，或让我先讲一个概念。', cards: [] }
    return {
      intent: 'selftry',
      text: `好，先不讲。这道题来自题库，提交后由确定性引擎判分；答错我再针对你的具体错误讲。`,
      cards: questionCards(q, ctx.pack, 'bank'),
    }
  }
  if (/(雅思|ielts|英语|写作|口语|听力|band)/.test(low)) {
    const q = pickQuestion(ctx, seed, (x) => ['short', 'choice', 'fill'].includes(x.type))
    const cards = resourceCards('english', seed)
    if (q && ctx.pack === 'english') cards.push(...questionCards(q, ctx.pack, 'bank'))
    return {
      intent: 'ielts',
      text: '雅思备考先对齐官方评分维度：Task Response / Coherence / Lexical Resource / Grammatical Range。下面这些资源是官方或官方出版社入口；练习时优先限时，再用逐条依据复盘，而不是只看分数。',
      cards,
    }
  }
  if (/(德语|german|deutsch|发音|单词|语块|冠词|格变化|听写)/.test(low)) {
    const cards = germanCards(ctx, seed)
    return {
      intent: 'german',
      text: '语言学习先抓「可理解的输入 + 主动回忆」。下面先给一张发音卡（注意标注是词典录音还是浏览器合成），再给一张 FSRS 语块卡和一个冠词错因对照。语块评分会直接写入你的复习排期。',
      cards,
    }
  }
  if (/(推荐|资源|教材|文档|课程|资料)/.test(low)) {
    const subject = /操作系统|调度|进程/.test(low) ? 'os' : /sql|数据库/.test(low) ? 'db' : ctx.pack
    return { intent: 'resource', text: '按学习目标选一份资料，先看标注的章节，再回来练习。', cards: resourceCards(subject, seed) }
  }
  if (/(sql|数据库|关系代数|select|join|查询|范式|事务)/.test(low)) {
    return {
      intent: 'sql',
      text: '我们按「先看数据结构 → 预测结果 → 自己写 → 对照中间结果」来。关系代数里 π 是投影（选列），σ 是选择（选行），⋈ 是连接；SQL 的 SELECT/FROM/WHERE 是另一套语法，不要混着背。',
      cards: sqlCards(ctx, seed),
    }
  }
  if (/(调度|页面置换|操作系统|进程|死锁|lru|sjf|fcfs|算法步骤)/.test(low)) {
    const kind = /页面|lru|置换/.test(low) ? 'page' : /排序|快排|sort/.test(low) ? 'sort' : 'os'
    const q = pickQuestion(ctx, seed, (x) => ['choice', 'calc', 'fill'].includes(x.type))
    const cards: GenComponent[] = [algorithmCard(seed, kind), {
      id: cid('obs', seed), type: 'observation',
      props: { title: '边看边推理', prompt: '在第三次替换发生时，哪个页面被换出？如果换成 FIFO，结果会不同吗？', placeholder: '写下你的判断与理由……' },
      meta: { source: 'curated', label: '观察题' },
    }]
    if (q) cards.push(...questionCards(q, ctx.pack, 'bank'))
    return {
      intent: 'os',
      text: '算法可视化不要只看动画：每一步先暂停，预测下一个状态，再点“单步前进”核对。这样你练的是状态转移，而不是记结论。',
      cards,
    }
  }
  if (/(数学|函数|概率|正态|二项|导数|切线|分布|统计)/.test(low)) {
    return {
      intent: 'math',
      text: '拖动参数前先做两个预测：曲线会往哪边移动？峰值/斜率会变大还是变小？然后再拖，最后用一句话总结规律。试试保存两组参数，对比它们的变化。',
      cards: mathCards(seed),
    }
  }
  if (/(错题|复盘|诊断|薄弱|体检|为什么错|错因)/.test(low)) {
    return {
      intent: 'diagnostics',
      text: '复盘先看「错因结构」而不是只看分数：是概念缺口、混淆、读题、计算还是流程？下面打开当前学科的真实体检；如果样本不足，会明确标注“数据还不够”，不会用 0% 误导你。',
      cards: [diagnosisCard(ctx.pack), {
        id: cid('plan', seed), type: 'studyPlan',
        props: {
          title: '本轮复盘的三步',
          items: [
            { id: 'r1', title: '挑一道错题，不看答案重做', why: '先验证是否真的会，而不是“看解析觉得会”。', minutes: 10, action: 'quiz' },
            { id: 'r2', title: '标一个错因（只选一个主因）', why: '错因收敛比刷题量更能预测下一次表现。', minutes: 3, action: 'diagnostics' },
            { id: 'r3', title: '做一道同知识点的变式题', why: '检验迁移，而不是记住原题。', minutes: 8, action: 'quiz' },
          ],
        },
        meta: { pack: ctx.pack, source: 'curated', label: '复盘' },
      }],
    }
  }
  if (/(资源|推荐|课程|教材|视频|文档|资料)/.test(low)) {
    return {
      intent: 'resource',
      text: '先说明：播放量和热度不代表适配度。下面每张卡都标注核查状态；「已核查原件」表示我看过官方页面或原文，「仅据简介」表示只核对了课程说明，使用时请自己再确认版本与考试范围。',
      cards: resourceReply(ctx, seed),
    }
  }
  if (/(出题|练习|来几道|刷题|测验|quiz)/.test(low)) {
    const qs = ctx.questions.slice(0, 3)
    if (!qs.length) return { intent: 'quiz', text: '这个学科暂时没有可用题目。可以在「工具」里切换学科，或让我先讲一个概念。', cards: [] }
    return {
      intent: 'quiz',
      text: `给你 ${qs.length} 道题。它们来自题库，提交后由确定性引擎判分，前端不会提前拿到答案。`,
      cards: qs.flatMap((q) => questionCards(q, ctx.pack, 'bank')),
    }
  }
  // 默认：概念讲解 + 一道检查题 + 资源
  const q = pickQuestion(ctx, seed, (x) => ['choice', 'fill', 'judge', 'short'].includes(x.type)) || ctx.questions[0]
  const cards: GenComponent[] = []
  if (q) cards.push(...questionCards(q, ctx.pack, 'bank'))
  cards.push(...resourceCards(ctx.pack, seed).slice(0, 1))
  return {
    intent: 'explain',
    text: `收到。先把「${p.slice(0, 40)}${p.length > 40 ? '…' : ''}」拆成三件事：它解决什么问题、核心机制是什么、在什么边界会失效。下面先给一道检查题，答完我会根据你的具体错误调整讲解；如果你更想先看优质原始资料，可以说「推荐资源」。`,
    cards,
  }
}

export function variantAfterWrong(concept: string, excludeId: string, ctx: TutorContext): { text: string; cards: GenComponent[] } {
  const needle = concept.split('·')[0].trim()
  const candidates = ctx.questions.filter((q) => q.id !== excludeId && (q.concept || []).some((c) => c.includes(needle)))
  const q = needle ? candidates[0] : undefined
  if (!q) {
    return { text: '这道题暴露了一个具体卡点。先用自己的话复述一遍题干条件，再告诉我你卡在哪一步，我会按那一步讲。', cards: [] }
  }
  return {
    text: `刚才的错因更像是「${needle || '概念边界'}」没有分清。先别重复原题，换一道同知识点的变式题：条件变了，但考的还是同一个判断。`,
    cards: questionCards(q, ctx.pack, 'variant', '错因变式题'),
  }
}
