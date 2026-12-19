// 德语入门音标与拼读速查卡数据（标准德语 Hochdeutsch）
// 每条优先复用 deCredits.json 中已有的 21 条离线真人 MP3（audioId），无对应录音时回退浏览器 de-DE 系统语音并显式标注。

export interface PhoneticExample {
  word: string
  ipa: string
  zh: string
  audioId?: number
}

export interface PhoneticItem {
  id: string
  grapheme: string
  ipa: string
  tip: string
  examples: [PhoneticExample, PhoneticExample]
}

export interface PhoneticGroup {
  id: 'vowels' | 'diphthongs' | 'consonants' | 'devoicing' | 'endings_stress'
  index: string
  title: string
  summary: string
  rules?: { label: string; text: string }[]
  items: PhoneticItem[]
}

export interface PrefixExample {
  prefix: string
  ipa: string
  word: string
  wordIpa: string
  zh: string
}

export const INSEPARABLE_PREFIXES: PrefixExample[] = [
  { prefix: 'be-', ipa: 'bə', word: 'bezahlen', wordIpa: 'bəˈtsaːlən', zh: '付款' },
  { prefix: 'ge-', ipa: 'gə', word: 'gefallen', wordIpa: 'gəˈfalən', zh: '使喜欢' },
  { prefix: 'er-', ipa: 'ɛɐ̯', word: 'erklären', wordIpa: 'ɛɐ̯ˈklɛːʁən', zh: '解释' },
  { prefix: 'ver-', ipa: 'fɛɐ̯', word: 'verstehen', wordIpa: 'fɛɐ̯ˈʃteːən', zh: '理解' },
  { prefix: 'zer-', ipa: 'tsɛɐ̯', word: 'zerstören', wordIpa: 'tsɛɐ̯ˈʃtøːʁən', zh: '破坏' },
]

export const PHONETIC_GROUPS: PhoneticGroup[] = [
  {
    id: 'vowels',
    index: '01',
    title: '长短元音与变元音',
    summary: '德语长短音不仅差在拍子，短元音通常也更松、开口略大；看到 ä / ö / ü 时先定舌位，再调唇形。',
    rules: [
      { label: '常见长音标志', text: '① 元音后带不发音的 h（Uhr、fühlen）；② 元音双写 aa/ee/oo 或组合 ie（Staat、Beet、Miete）；③ 重读音节后只跟单个辅音（Ofen、Hut）。' },
      { label: '常见短音标志', text: '元音后紧跟双写辅音或两个及以上辅音时通常读短音（Mitte、Bett、offen、füllen）。' },
    ],
    items: [
      {
        id: 'v-i',
        grapheme: 'i / ie / ih',
        ipa: '[iː] / [ɪ]',
        tip: '长音嘴角轻展、舌面前高稳稳拉长；短音下巴放松、略松略短。',
        examples: [
          { word: 'Miete', ipa: 'ˈmiːtə', zh: '租金', audioId: 0 },
          { word: 'Mitte', ipa: 'ˈmɪtə', zh: '中间', audioId: 1 },
        ],
      },
      {
        id: 'v-e',
        grapheme: 'e / ee / eh',
        ipa: '[eː] / [ɛ]',
        tip: '长音从长 i 略放低舌面、别滑向 i；短音比长音多张一点嘴。',
        examples: [
          { word: 'Beet', ipa: 'beːt', zh: '花坛', audioId: 2 },
          { word: 'Bett', ipa: 'bɛt', zh: '床', audioId: 3 },
        ],
      },
      {
        id: 'v-a',
        grapheme: 'a / aa / ah',
        ipa: '[aː] / [a]',
        tip: '自然张口、舌头放低；长短音嘴形相近，重点拉长或收短元音拍数。',
        examples: [
          { word: 'Staat', ipa: 'ʃtaːt', zh: '国家', audioId: 4 },
          { word: 'Stadt', ipa: 'ʃtat', zh: '城市', audioId: 5 },
        ],
      },
      {
        id: 'v-o',
        grapheme: 'o / oo / oh',
        ipa: '[oː] / [ɔ]',
        tip: '双唇收圆、舌后抬高；短音开口更大、唇更松，迅速接上后辅音。',
        examples: [
          { word: 'Ofen', ipa: 'ˈoːfn̩', zh: '烤炉', audioId: 6 },
          { word: 'offen', ipa: 'ˈɔfn̩', zh: '敞开的', audioId: 7 },
        ],
      },
      {
        id: 'v-u',
        grapheme: 'u / uh',
        ipa: '[uː] / [ʊ]',
        tip: '长音双唇收圆前伸、稳住别松；短音嘴唇更放松、舌位略低略靠前。',
        examples: [
          { word: 'Hut', ipa: 'huːt', zh: '帽子', audioId: 21 },
          { word: 'Mutter', ipa: 'ˈmʊtɐ', zh: '母亲' },
        ],
      },
      {
        id: 'v-ue',
        grapheme: 'ü / üh / y',
        ipa: '[yː] / [ʏ]',
        tip: '舌头留在发 i 的前位，只把嘴唇收圆（借“淤”起音）；短音放松缩短。',
        examples: [
          { word: 'fühlen', ipa: 'ˈfyːlən', zh: '感觉', audioId: 8 },
          { word: 'füllen', ipa: 'ˈfʏlən', zh: '填满', audioId: 9 },
        ],
      },
      {
        id: 'v-oe',
        grapheme: 'ö / öh',
        ipa: '[øː] / [œ]',
        tip: '先摆发长 e 的前舌位，再慢慢收圆双唇；短音比长音开口略大一点。',
        examples: [
          { word: 'schön', ipa: 'ʃøːn', zh: '美丽的', audioId: 10 },
          { word: 'können', ipa: 'ˈkœnən', zh: '能够', audioId: 11 },
        ],
      },
      {
        id: 'v-ae',
        grapheme: 'ä / äh',
        ipa: '[ɛː] / [ɛ]',
        tip: '长 ä 像把 Bett 的短 e 开口稳住拉长；短 ä 和短 e 读音相同。',
        examples: [
          { word: 'Käse', ipa: 'ˈkɛːzə', zh: '奶酪' },
          { word: 'Männer', ipa: 'ˈmɛnɐ', zh: '男人们' },
        ],
      },
    ],
  },
  {
    id: 'diphthongs',
    index: '02',
    title: '三大双元音滑动',
    summary: '双元音不是两个独立元音，而是在同一个音节里从起点一口气滑向终点，前长后短、前重后轻。',
    rules: [
      { label: '发音标注说明', text: 'au 例词 Haus 使用离线真人 MP3；ei/ai 与 eu/äu 的示例使用浏览器 de-DE 系统语音示例（非真人录音），下方可用滑杆观察舌位与唇形滑动轨迹。' },
    ],
    items: [
      {
        id: 'd-ei',
        grapheme: 'ei / ai / ey',
        ipa: '[aɪ̯]',
        tip: '张口从低 a 起音，顺势向前上方滑到短松的 [ɪ]，别拆成“啊—衣”。',
        examples: [
          { word: 'mein', ipa: 'maɪ̯n', zh: '我的' },
          { word: 'Mai', ipa: 'maɪ̯', zh: '五月' },
        ],
      },
      {
        id: 'd-au',
        grapheme: 'au',
        ipa: '[aʊ̯]',
        tip: '自然张口从 a 起音，一口气向后上方滑并收圆双唇到 [ʊ]。',
        examples: [
          { word: 'Haus', ipa: 'haʊ̯s', zh: '房子', audioId: 16 },
          { word: 'auch', ipa: 'aʊ̯x', zh: '也' },
        ],
      },
      {
        id: 'd-eu',
        grapheme: 'eu / äu',
        ipa: '[ɔʏ̯]',
        tip: '圆唇从短 o [ɔ] 起音，向前滑到轻圆唇的 [ʏ]，两音合为一拍。',
        examples: [
          { word: 'neu', ipa: 'nɔʏ̯', zh: '新的' },
          { word: 'Häuser', ipa: 'ˈhɔʏ̯zɐ', zh: '房子（复数）' },
        ],
      },
    ],
  },
  {
    id: 'consonants',
    index: '03',
    title: '高频易错辅音与组合',
    summary: '很多德语辅音字母和英语完全不同（如 w/v/j/z），把这 14 组高频规则先固定下来，拼读就能顺八成。',
    items: [
      {
        id: 'c-ch-front',
        grapheme: 'ch（前位）',
        ipa: '[ç]',
        tip: '在 i/e/ä/ö/ü、ei/eu、l/n/r 及 -chen 后，舌面近硬腭轻擦气，别噘嘴成 sh。',
        examples: [
          { word: 'ich', ipa: 'ɪç', zh: '我', audioId: 12 },
          { word: 'Milch', ipa: 'mɪlç', zh: '牛奶' },
        ],
      },
      {
        id: 'c-ch-back',
        grapheme: 'ch（后位）',
        ipa: '[x]',
        tip: '在 a/o/u/au 后摩擦点退到软腭后部，气流连续不断，别憋死喉咙。',
        examples: [
          { word: 'Bach', ipa: 'bax', zh: '小溪', audioId: 13 },
          { word: 'Buch', ipa: 'buːx', zh: '书' },
        ],
      },
      {
        id: 'c-r-onset',
        grapheme: 'r（音节首）',
        ipa: '[ʁ]',
        tip: '词首或元音前常见小舌擦音，舌后轻近小舌送气发声，不必硬练大舌颤音。',
        examples: [
          { word: 'rot', ipa: 'ʁoːt', zh: '红色的', audioId: 14 },
          { word: 'Reise', ipa: 'ˈʁaɪ̯zə', zh: '旅行' },
        ],
      },
      {
        id: 'c-r-coda',
        grapheme: 'r（元音后/词尾）',
        ipa: '[ɐ̯]',
        tip: '长元音后或词尾常弱化成轻短的央元音，顺着前一个元音自然滑开。',
        examples: [
          { word: 'Uhr', ipa: 'uːɐ̯', zh: '钟表', audioId: 15 },
          { word: 'Tier', ipa: 'tiːɐ̯', zh: '动物', audioId: 20 },
        ],
      },
      {
        id: 'c-sch',
        grapheme: 'sch',
        ipa: '[ʃ]',
        tip: '双唇明显前伸收圆、舌面抬高送气（偏“嘘”的口型），别发成平舌 s。',
        examples: [
          { word: 'schön', ipa: 'ʃøːn', zh: '美丽的', audioId: 10 },
          { word: 'Schule', ipa: 'ˈʃuːlə', zh: '学校' },
        ],
      },
      {
        id: 'c-spst',
        grapheme: 'sp / st',
        ipa: '[ʃp] / [ʃt]',
        tip: '在词首或词干开头时 s 读成 [ʃ]；落在词中非词干首或词尾仍读 [sp]/[st]。',
        examples: [
          { word: 'Staat', ipa: 'ʃtaːt', zh: '国家', audioId: 4 },
          { word: 'Sport', ipa: 'ʃpɔʁt', zh: '运动' },
        ],
      },
      {
        id: 'c-z',
        grapheme: 'z / tz',
        ipa: '[ts]',
        tip: '舌尖先抵上齿龈再快速弹开擦气（似清脆的“次”），永远不读英语浊音 z。',
        examples: [
          { word: 'Zeit', ipa: 'tsaɪ̯t', zh: '时间' },
          { word: 'Katze', ipa: 'ˈkatsə', zh: '猫' },
        ],
      },
      {
        id: 'c-v',
        grapheme: 'v',
        ipa: '[f]',
        tip: '德语原生词里 v 读清音 [f]（上齿轻咬下唇吹气）；少数外来词读 [v]。',
        examples: [
          { word: 'Vater', ipa: 'ˈfaːtɐ', zh: '父亲' },
          { word: 'viel', ipa: 'fiːl', zh: '很多' },
        ],
      },
      {
        id: 'c-w',
        grapheme: 'w',
        ipa: '[v]',
        tip: '不是英语圆唇 w！上齿轻碰下唇、声带振动，像带声音的 f。',
        examples: [
          { word: 'Wasser', ipa: 'ˈvasɐ', zh: '水' },
          { word: 'wo', ipa: 'voː', zh: '在哪里' },
        ],
      },
      {
        id: 'c-j',
        grapheme: 'j',
        ipa: '[j]',
        tip: '不读英语的 [dʒ]！舌面前部抬高轻滑过，类似轻短的“衣/椰”起音。',
        examples: [
          { word: 'ja', ipa: 'jaː', zh: '是的' },
          { word: 'Jahr', ipa: 'jaːɐ̯', zh: '年' },
        ],
      },
      {
        id: 'c-s',
        grapheme: 's',
        ipa: '[z] / [s]',
        tip: '元音前（词首或元音间）读浊音 [z]；音节尾或双写 ss 读清音 [s]。',
        examples: [
          { word: 'Sonne', ipa: 'ˈzɔnə', zh: '太阳' },
          { word: 'Haus', ipa: 'haʊ̯s', zh: '房子', audioId: 16 },
        ],
      },
      {
        id: 'c-sz',
        grapheme: 'ß',
        ipa: '[s]',
        tip: '永远读清音 [s]（声带不振），且通常提示前面的元音要拉长或为双元音。',
        examples: [
          { word: 'Straße', ipa: 'ˈʃtʁaːsə', zh: '街道' },
          { word: 'groß', ipa: 'gʁoːs', zh: '大的' },
        ],
      },
      {
        id: 'c-qu',
        grapheme: 'qu',
        ipa: '[kv]',
        tip: '固定读 [kv]（k 接咬唇浊音 v），别习惯性读成英语的 [kw]。',
        examples: [
          { word: 'Quelle', ipa: 'ˈkvɛlə', zh: '来源 / 泉' },
          { word: 'bequem', ipa: 'bəˈkveːm', zh: '舒适的' },
        ],
      },
      {
        id: 'c-ng',
        grapheme: 'ng',
        ipa: '[ŋ]',
        tip: '舌根贴软腭发后鼻音（似汉语 -ng），后面不要额外爆破出 g 音。',
        examples: [
          { word: 'singen', ipa: 'ˈzɪŋən', zh: '唱歌' },
          { word: 'lang', ipa: 'laŋ', zh: '长的' },
        ],
      },
    ],
  },
  {
    id: 'devoicing',
    index: '04',
    title: '清浊辅音对立与词尾清化',
    summary: '德语词首清塞音（p/t/k）通常带明显送气，浊塞音（b/d/g）更轻柔；一旦 b/d/g 落在音节末尾或词尾，就会一律清化成对应的 p/t/k。',
    rules: [
      { label: '为什么拼写不改？', text: '词尾清化只发生在发音里：例如 Tag 读 [taːk]、Bad 读 [baːt]，但变成复数 Tage [ˈtaːgə]、Bäder [ˈbɛːdɐ] 多出元音后，就会重新读回浊音 [g] 与 [d]。' },
    ],
    items: [
      {
        id: 'dv-pb',
        grapheme: 'p / b',
        ipa: '[pʰ] / [b]',
        tip: '词首 p 送气干脆，b 双唇轻闭松开、不额外喷气。',
        examples: [
          { word: 'Pass', ipa: 'pas', zh: '护照' },
          { word: 'Bett', ipa: 'bɛt', zh: '床', audioId: 3 },
        ],
      },
      {
        id: 'dv-td',
        grapheme: 't / d',
        ipa: '[tʰ] / [d]',
        tip: '词首 t 有明显气流弹开；d 舌尖轻点齿龈、声音柔和。',
        examples: [
          { word: 'Tier', ipa: 'tiːɐ̯', zh: '动物', audioId: 20 },
          { word: 'dir', ipa: 'diːɐ̯', zh: '给你' },
        ],
      },
      {
        id: 'dv-kg',
        grapheme: 'k / g',
        ipa: '[kʰ] / [g]',
        tip: '词首 k 舌根爆破并送气；g 轻振声带、不喷气。',
        examples: [
          { word: 'können', ipa: 'ˈkœnən', zh: '能够', audioId: 11 },
          { word: 'gut', ipa: 'guːt', zh: '好的' },
        ],
      },
      {
        id: 'dv-b-end',
        grapheme: '词尾 -b',
        ipa: '[p]',
        tip: '词尾或音节末尾的 b 声带停振，清化读成短促的 [p]。',
        examples: [
          { word: 'lieb', ipa: 'liːp', zh: '可爱的' },
          { word: 'ab', ipa: 'ap', zh: '从……起' },
        ],
      },
      {
        id: 'dv-d-end',
        grapheme: '词尾 -d',
        ipa: '[t]',
        tip: '词尾的 d 一律清化读成 [t]，与词尾 t 听感相同。',
        examples: [
          { word: 'Bad', ipa: 'baːt', zh: '浴室' },
          { word: 'Hund', ipa: 'hʊnt', zh: '狗' },
        ],
      },
      {
        id: 'dv-g-end',
        grapheme: '词尾 -g',
        ipa: '[k]',
        tip: '词尾 g 通常清化读成 [k]；注意词尾 -ig 是高频例外，常读 [ɪç]。',
        examples: [
          { word: 'Tag', ipa: 'taːk', zh: '白天 / 日子' },
          { word: 'Weg', ipa: 'veːk', zh: '道路' },
        ],
      },
    ],
  },
  {
    id: 'endings_stress',
    index: '05',
    title: '常见词尾与词重音铁律',
    summary: '把德语的非重读词尾压轻、把词干重音立稳，听起来就立刻摆脱“一字一顿念拼音”的感觉。',
    rules: [
      { label: '重音两条铁律', text: '① 德语原生词默认重读第一个音节（音标里 ˈ 标在重读音节前）；② 遇到不可分前缀 be- / ge- / er- / ver- / zer- 时前缀永远轻读，重音落在后面的词干上。' },
    ],
    items: [
      {
        id: 'e-er',
        grapheme: '词尾 -er',
        ipa: '[ɐ]',
        tip: '非重读 -er 绝对不卷舌！放松嘴唇轻读成近似“啊”的央元音。',
        examples: [
          { word: 'Mutter', ipa: 'ˈmʊtɐ', zh: '母亲' },
          { word: 'Lehrer', ipa: 'ˈleːʁɐ', zh: '老师' },
        ],
      },
      {
        id: 'e-en',
        grapheme: '词尾 -en',
        ipa: '[ən] / [n̩]',
        tip: 'e 极轻，日常自然语速里常直接吞掉 e，过渡到鼻音 n 单独成节。',
        examples: [
          { word: 'fühlen', ipa: 'ˈfyːlən', zh: '感觉', audioId: 8 },
          { word: 'Ofen', ipa: 'ˈoːfn̩', zh: '烤炉', audioId: 6 },
        ],
      },
      {
        id: 'e-e',
        grapheme: '词尾 -e',
        ipa: '[ə]',
        tip: '词尾 e 不是清晰的长 e，也不是“饿”，而是轻短松弛的中央弱音。',
        examples: [
          { word: 'Hüte', ipa: 'ˈhyːtə', zh: '帽子（复数）', audioId: 22 },
          { word: 'Miete', ipa: 'ˈmiːtə', zh: '租金', audioId: 0 },
        ],
      },
      {
        id: 'e-ig',
        grapheme: '词尾 -ig',
        ipa: '[ɪç]',
        tip: '标准德语里词尾 -ig 常读轻擦音 [ɪç]；后面接 -e（如 richtige）时读回 [g]。',
        examples: [
          { word: 'richtig', ipa: 'ˈʁɪçtɪç', zh: '正确的' },
          { word: 'zwanzig', ipa: 'ˈtsvantsɪç', zh: '二十' },
        ],
      },
      {
        id: 's-first',
        grapheme: '原生词重音',
        ipa: '[ˈσ ...]',
        tip: '原生词大多数首音节重读，读的时候把第一拍稳稳抬高、后面轻轻带过。',
        examples: [
          { word: 'Apfel', ipa: 'ˈapfl̩', zh: '苹果' },
          { word: 'kommen', ipa: 'ˈkɔmən', zh: '来' },
        ],
      },
      {
        id: 's-prefix',
        grapheme: '不可分前缀',
        ipa: '轻读前缀 + ˈ词干',
        tip: 'be-/ge-/er-/ver-/zer- 不重读，先轻带过前缀，再重重踩在后面的动词词干上。',
        examples: [
          { word: 'verstehen', ipa: 'fɛɐ̯ˈʃteːən', zh: '理解' },
          { word: 'bezahlen', ipa: 'bəˈtsaːlən', zh: '付款' },
        ],
      },
    ],
  },
]
