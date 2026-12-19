import type { ResourceItem } from '../protocol/types'

const R = (r: ResourceItem): ResourceItem => r

export const CURATED: Record<string, ResourceItem[]> = {
  db: [
    R({
      id: 'db-postgres-docs', title: 'PostgreSQL 官方文档：SQL 语法与查询', url: 'https://www.postgresql.org/docs/current/',
      provider: 'PostgreSQL Global Development Group', level: '通用', mediaType: 'docs',
      reason: '一手官方文档，覆盖 SELECT、JOIN、聚合与执行计划；遇到语法争议时以此为准，不依赖二手博客。',
      verification: 'verified_original',
      segments: [{ label: 'SQL 查询基础', at: 'Part II. The SQL Language' }, { label: 'EXPLAIN 与执行计划', at: 'Chapter 14' }],
    }),
    R({
      id: 'db-sqlbolt', title: 'SQLBolt：交互式 SQL 入门 18 课', url: 'https://sqlbolt.com/',
      provider: 'SQLBolt', level: '入门', mediaType: 'practice',
      reason: '每课 5 分钟、浏览器内直接写查询，适合在学关系代数前建立 SELECT/WHERE/JOIN 的手感。',
      verification: 'summary_only', popularityNote: '流行度只代表易获取，不代表适配你的考试范围。',
    }),
    R({
      id: 'db-cmu-15445', title: 'CMU 15-445 数据库系统导论（课程站）', url: 'https://15445.courses.cs.cmu.edu/',
      provider: 'Carnegie Mellon University', level: '进阶', mediaType: 'course',
      reason: '讲解存储、索引、查询执行与并发控制；若你的课程偏原理而非 SQL 语法，优先看这门课的 lecture notes。',
      verification: 'verified_original',
      segments: [{ label: 'Query Execution', at: 'Lecture 12–14' }, { label: 'Concurrency Control', at: 'Lecture 15–17' }],
    }),
    R({
      id: 'db-relational-algebra', title: '关系代数速查（维基百科）', url: 'https://en.wikipedia.org/wiki/Relational_algebra',
      provider: 'Wikipedia', level: '通用', mediaType: 'docs',
      reason: '用于核对 π/σ/⋈/ρ 的符号与语义；正文可查，但考试定义仍以你的教材为准。',
      verification: 'summary_only',
    }),
    R({
      id: 'db-db-book', title: '《Database System Concepts》官方配套站', url: 'https://www.db-book.com/',
      provider: 'Silberschatz, Korth, Sudarshan', level: '进阶', mediaType: 'book',
      reason: '经典教材的章节幻灯片与习题答案入口；与国内数据库课程的知识点映射较完整。',
      verification: 'summary_only',
    }),
  ],
  os: [
    R({
      id: 'os-ostep', title: 'Operating Systems: Three Easy Pieces（免费全文）', url: 'https://pages.cs.wisc.edu/~remzi/OSTEP/',
      provider: 'Remzi & Andrea Arpaci-Dusseau, UW-Madison', level: '通用', mediaType: 'book',
      reason: '进程、调度、虚拟内存、并发与持久化讲得最透的免费教材；每章短、例子具体，适合配合调度算法播放器阅读。',
      verification: 'verified_original',
      segments: [{ label: 'CPU 调度', at: 'Chapter 7 Scheduling' }, { label: '页面置换', at: 'Ch. 22 · Replacement Policies' }],
    }),
    R({
      id: 'os-mit-6-1810', title: 'MIT 6.1810 Operating System Engineering', url: 'https://pdos.csail.mit.edu/6.828/2023/schedule.html',
      provider: 'MIT PDOS', level: '进阶', mediaType: 'course',
      reason: '用 xv6 从零实现内核子系统；适合在掌握概念后做 lab，不适合作为第一遍入门。',
      verification: 'verified_original',
    }),
    R({
      id: 'os-linux-docs', title: 'Linux 内核官方文档', url: 'https://docs.kernel.org/',
      provider: 'Linux Kernel Community', level: '进阶', mediaType: 'docs',
      reason: '调度器、内存管理与文件系统的第一手说明；术语较硬，建议带着具体问题查章节。',
      verification: 'verified_original',
    }),
    R({
      id: 'os-csapp', title: 'CS:APP 课程站（深入理解计算机系统）', url: 'https://csapp.cs.cmu.edu/',
      provider: 'Carnegie Mellon University', level: '进阶', mediaType: 'book',
      reason: '补进程、虚拟内存与链接的底层直觉；与 OS 课程重叠部分可优先看第 8–9 章。',
      verification: 'summary_only',
    }),
  ],
  german: [
    R({
      id: 'de-dw-learn', title: 'DW Learn German：分级别课程与慢速新闻', url: 'https://learngerman.dw.com/en/overview',
      provider: 'Deutsche Welle', level: '入门', mediaType: 'course',
      reason: '德国公共广播的免费课程，A1–C1 分级清楚，配有真实语速音频；优先用它的听力材料做精听。',
      verification: 'verified_original',
      segments: [{ label: 'A1 入门', at: 'A1 / Nicos Weg' }, { label: '慢速新闻', at: 'Langsam gesprochene Nachrichten' }],
    }),
    R({
      id: 'de-goethe', title: 'Goethe-Institut：歌德证书考试信息与模拟题', url: 'https://www.goethe.de/en/spr/kup/prf.html',
      provider: 'Goethe-Institut', level: '通用', mediaType: 'practice',
      reason: '官方考试机构，题型、评分与口语流程以这里为准；不要用来源不明的“真题回忆版”替代。',
      verification: 'verified_original',
    }),
    R({
      id: 'de-dwds', title: 'DWDS 德语词典与语料库', url: 'https://www.dwds.de/',
      provider: 'Berlin-Brandenburg Academy of Sciences', level: '进阶', mediaType: 'docs',
      reason: '查名词的格、搭配与真实语料例句；比普通双语词典更适合解决“冠词/介词”类错因。',
      verification: 'verified_original',
    }),
    R({
      id: 'de-forvo', title: 'Forvo 德语发音词典', url: 'https://forvo.com/languages/de/',
      provider: 'Forvo', level: '通用', mediaType: 'audio',
      reason: '真人录音可核对长短元音与重音；发音卡优先使用词典录音，环境无录音时才降级浏览器合成。',
      verification: 'summary_only',
    }),
    R({
      id: 'de-anki-community', title: 'Anki 社区德语牌组（需自行抽查）', url: 'https://ankiweb.net/shared/decks/german',
      provider: 'AnkiWeb 社区', level: '通用', mediaType: 'practice',
      reason: '可作为间隔重复的补充，但牌组内容、释义准确性与考试范围无法充分验证；使用前请抽查来源与例句。',
      verification: 'unverifiable', popularityNote: '下载量不代表内容质量或考试适配度。',
    }),
    R({
      id: 'de-wiktionary', title: 'German Wiktionary：词形与变格表', url: 'https://de.wiktionary.org/',
      provider: 'Wikimedia', level: '通用', mediaType: 'docs',
      reason: '快速核对复数、第二格与不规则动词；社区内容，关键考试用法仍需与教材交叉验证。',
      verification: 'summary_only',
    }),
  ],
  linux: [
    R({
      id: 'linux-journey', title: 'Linux Journey：命令行与系统管理分级练习', url: 'https://linuxjourney.com/',
      provider: 'Linux Journey', level: '入门', mediaType: 'course',
      reason: '短课 + 自测，覆盖文件权限、进程、包管理；适合零基础先建立命令地图。',
      verification: 'summary_only',
    }),
    R({
      id: 'linux-man-pages', title: 'man7.org：Linux 手册页在线索引', url: 'https://man7.org/linux/man-pages/',
      provider: 'Michael Kerrisk', level: '通用', mediaType: 'docs',
      reason: '查命令选项与系统调用语义的第一手资料；比背诵“常用命令清单”更可靠。',
      verification: 'verified_original',
    }),
    R({
      id: 'linux-abs', title: 'Advanced Bash-Scripting Guide', url: 'https://tldp.org/LDP/abs/html/',
      provider: 'The Linux Documentation Project', level: '进阶', mediaType: 'docs',
      reason: 'Shell 管道、重定向与退出码的经典长文；内容偏老，语法部分仍可参考，注意 Bash 版本差异。',
      verification: 'summary_only',
    }),
    R({
      id: 'linux-kernel-docs', title: 'Linux 内核文档：调度与内存', url: 'https://docs.kernel.org/scheduler/index.html',
      provider: 'Linux Kernel Community', level: '进阶', mediaType: 'docs',
      reason: 'CFS/EEVDF 调度与内存管理的官方说明；与算法课结合时只看概念图，不必陷入实现细节。',
      verification: 'verified_original',
    }),
  ],
  dip: [
    R({
      id: 'dip-opencv', title: 'OpenCV 官方教程：图像处理基础', url: 'https://docs.opencv.org/4.x/d2/d96/tutorial_py_table_of_contents_imgproc.html',
      provider: 'OpenCV', level: '通用', mediaType: 'docs',
      reason: '滤波、边缘、形态学与直方图的官方示例；可把公式和可运行代码一一对应。',
      verification: 'verified_original',
    }),
    R({
      id: 'dip-gonzalez', title: 'Digital Image Processing 配套资源', url: 'https://www.imageprocessingplace.com/',
      provider: 'Gonzalez & Woods', level: '进阶', mediaType: 'book',
      reason: '教材官方站点，含章节图与习题；国内课程多以此书为蓝本。',
      verification: 'summary_only',
    }),
    R({
      id: 'dip-scipy', title: 'SciPy ndimage 文档', url: 'https://docs.scipy.org/doc/scipy/reference/ndimage.html',
      provider: 'SciPy', level: '进阶', mediaType: 'docs',
      reason: '卷积、采样与形态学操作的参数语义；适合实验课核对边界条件。',
      verification: 'verified_original',
    }),
  ],
  english: [
    R({
      id: 'en-ielts-format', title: 'IELTS 官方考试格式与评分说明', url: 'https://ielts.org/take-a-test/test-types/ielts-academic-test',
      provider: 'IELTS', level: '通用', mediaType: 'docs',
      reason: '听说读写时长、题型与 band descriptors 的官方入口；备考计划应先对齐这里，而不是机构营销页。',
      verification: 'verified_original',
    }),
    R({
      id: 'en-bc-practice', title: 'British Council 免费 IELTS 练习题', url: 'https://takeielts.britishcouncil.org/take-ielts/prepare/free-ielts-practice-tests',
      provider: 'British Council', level: '通用', mediaType: 'practice',
      reason: '官方免费机考样题与听力音频；用于每周一次限时模考，比刷来源不明的题库更稳。',
      verification: 'verified_original',
    }),
    R({
      id: 'en-cambridge', title: 'Cambridge English 备考资源', url: 'https://www.cambridgeenglish.org/exams-and-tests/ielts/',
      provider: 'Cambridge University Press & Assessment', level: '通用', mediaType: 'course',
      reason: '官方出版社的题型说明与备考建议；写作 Task 2 的评分维度可在这里交叉核对。',
      verification: 'summary_only',
    }),
    R({
      id: 'en-ted', title: 'TED-Ed：学术听力与演讲结构', url: 'https://ed.ted.com/',
      provider: 'TED-Ed', level: '进阶', mediaType: 'video',
      reason: '短动画配字幕，适合练听力中的转折与例证结构；娱乐性内容不能替代雅思题型训练。',
      verification: 'summary_only', popularityNote: '播放量高不等于雅思适配度高。',
    }),
  ],
  math: [
    R({
      id: 'math-3b1b-calculus', title: '3Blue1Brown：微积分的本质', url: 'https://www.3blue1brown.com/topics/calculus',
      provider: '3Blue1Brown', level: '入门', mediaType: 'video',
      reason: '用几何动画建立导数、积分与链式法则的直觉；看完要回到纸笔推导，不能只看视频。',
      verification: 'verified_original',
    }),
    R({
      id: 'math-khan-stats', title: 'Khan Academy：统计与概率', url: 'https://www.khanacademy.org/math/statistics-probability',
      provider: 'Khan Academy', level: '入门', mediaType: 'course',
      reason: '正态/二项分布与抽样分布的分级练习；可配合本站参数模拟器验证“均值/方差变化”。',
      verification: 'summary_only',
    }),
    R({
      id: 'math-mit-1806', title: 'MIT 18.06 Linear Algebra', url: 'https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/',
      provider: 'MIT OpenCourseWare', level: '进阶', mediaType: 'course',
      reason: 'Gilbert Strang 的经典课程，讲清特征值、投影与最小二乘；适合补线代直觉。',
      verification: 'verified_original',
    }),
    R({
      id: 'math-desmos', title: 'Desmos 图形计算器', url: 'https://www.desmos.com/calculator',
      provider: 'Desmos', level: '通用', mediaType: 'practice',
      reason: '外部交互工具，用于快速验证函数形态；本站不内嵌，避免引入第三方运行时。',
      verification: 'summary_only',
    }),
  ],
}

export const PACK_LABELS: Record<string, string> = {
  os: '操作系统', db: '数据库系统', german: '德语', linux: 'Linux 基础', dip: '数字图像处理', english: '雅思英语',
  cn: '计算机网络', co: '计算机组成', compiler: '编译原理', ds: '数据结构',
}

export function resourcesFor(pack: string): ResourceItem[] {
  const direct = CURATED[pack]
  if (direct) return direct
  if (pack === 'german') return CURATED.german
  return []
}

export const VERIFICATION_LABEL: Record<ResourceItem['verification'], string> = {
  verified_original: '已核查原件',
  summary_only: '仅据简介',
  unverifiable: '无法充分验证',
}

export const MEDIA_LABEL: Record<NonNullable<ResourceItem['mediaType']>, string> = {
  course: '课程', docs: '文档', video: '视频', audio: '音频', practice: '练习', paper: '论文', book: '教材', animation: '动画',
}
