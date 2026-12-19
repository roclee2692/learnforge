import type { ComponentType, GenComponent, SourceType } from './types'

export interface ValidationIssue {
  code: string
  path: string
  message: string
}

export interface ValidationResult {
  ok: boolean
  version: string | null
  components: GenComponent[]
  rejected: { id: string; code: string; message: string }[]
  issues: ValidationIssue[]
}

const MAX_COMPONENTS = 12
const MAX_BYTES = 256 * 1024
const MAX_DEPTH = 8
const MAX_ARRAY = 500
const ID_RE = /^[a-zA-Z0-9._:-]{1,64}$/
const URL_RE = /^https:\/\/[^\s<>'"]+$/i

export const COMPONENT_TYPES: ComponentType[] = [
  'text', 'callout', 'resourceList', 'dataTable', 'chart', 'functionSimulator',
  'algorithmPlayer', 'schemaDiagram', 'sqlCompare', 'quiz', 'pronunciation',
  'chunkReview', 'errorContrast', 'observation', 'diagnostics', 'studyPlan',
  'flowchart',
]

const SOURCE_TYPES: SourceType[] = ['bank', 'ai', 'variant', 'curated']
const QUIZ_KINDS = ['single', 'multi', 'judge', 'fill', 'multiFill', 'match', 'order', 'short', 'sql', 'code', 'steps']

const FORBIDDEN_KEYS = new Set([
  'answer', 'answers', 'explain', 'rubric', 'reference', 'solution', 'holdout',
  'dataset_answer', 'grading_key', 'answer_key', 'correct_answer', 'explanation',
  'rubric_text', 'holdout_content', 'hidden_answer',
  'api_key', 'apikey', 'authorization', 'password', 'secret', 'bearer_token',
])

const FORBIDDEN_PATTERNS: RegExp[] = [
  /<\s*\/?\s*script/i,
  /<\s*\/?\s*iframe/i,
  /<\s*\/?\s*object/i,
  /<\s*\/?\s*embed/i,
  /<\s*\/?\s*svg/i,
  /<\s*\/?\s*math/i,
  /<\s*img\b/i,
  /<\s*link\b/i,
  /<\s*style\b/i,
  /<\s*!doctype/i,
  /<!--/,
  /javascript\s*:/i,
  /vbscript\s*:/i,
  /data\s*:\s*text\/html/i,
  /data\s*:\s*image\/svg/i,
  /file\s*:/i,
  /\bsrcdoc\s*=/i,
  /\bformaction\s*=/i,
  /\bxlink:href\s*=/i,
  /\bon[a-z]{3,20}\s*=/i,
  /[\u0000-\u0008\u000B\u000C\u000E-\u001F]/,
]

class Reject extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

function depthOf(value: unknown, level = 0): number {
  if (level > MAX_DEPTH + 2) return level
  if (Array.isArray(value)) return Math.max(level, ...value.map((v) => depthOf(v, level + 1)))
  if (value && typeof value === 'object') return Math.max(level, ...Object.values(value as Record<string, unknown>).map((v) => depthOf(v, level + 1)))
  return level
}

function scan(value: unknown, path = '$'): void {
  if (Array.isArray(value)) {
    if (value.length > MAX_ARRAY) throw new Reject('payload_too_large', `${path} 数组过长`)
    value.forEach((v, i) => scan(v, `${path}[${i}]`))
    return
  }
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      if (FORBIDDEN_KEYS.has(k.trim().toLowerCase())) {
        throw new Reject('forbidden_field', `${path} 含禁止字段（答案/解析/评分细则/盲测内容不得下发）`)
      }
      scan(v, `${path}.${k}`)
    }
    return
  }
  if (typeof value === 'string') {
    if (value.length > 8000) throw new Reject('payload_too_large', `${path} 文本过长`)
    for (const pattern of FORBIDDEN_PATTERNS) {
      if (pattern.test(value)) throw new Reject('unsafe_content', `${path} 含可执行或危险的 HTML/脚本/协议片段`)
    }
    return
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Reject('invalid_type', `${path} 必须是有限数字`)
    return
  }
  if (typeof value === 'boolean' || value === null) return
  throw new Reject('invalid_type', `${path} 含不允许的值类型`)
}

function isObject(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v)
}

function requireField(props: Record<string, unknown>, key: string, path: string, kind: 'string' | 'array' | 'object' | 'number' = 'string', max = 8000): unknown {
  if (!(key in props)) throw new Reject('missing_prop', `${path}.${key} 必填`)
  const v = props[key]
  if (kind === 'string' && (typeof v !== 'string' || v.length > max)) throw new Reject('invalid_type', `${path}.${key} 必须是字符串`)
  if (kind === 'array' && !Array.isArray(v)) throw new Reject('invalid_type', `${path}.${key} 必须是数组`)
  if (kind === 'object' && !isObject(v)) throw new Reject('invalid_type', `${path}.${key} 必须是对象`)
  if (kind === 'number' && (typeof v !== 'number' || !Number.isFinite(v))) throw new Reject('invalid_type', `${path}.${key} 必须是数字`)
  return v
}

function optionalString(props: Record<string, unknown>, key: string, path: string, max = 8000): void {
  if (key in props && (typeof props[key] !== 'string' || (props[key] as string).length > max)) {
    throw new Reject('invalid_type', `${path}.${key} 必须是字符串`)
  }
}

function safeUrl(v: unknown, path: string): void {
  if (typeof v !== 'string' || v.length > 2048) throw new Reject('invalid_type', `${path} 必须是 URL 字符串`)
  if (v.startsWith('//') || v.startsWith('data:') || v.startsWith('javascript:') || v.startsWith('file:')) {
    throw new Reject('unsafe_url', `${path} 只允许 https:// 或站内绝对路径`)
  }
  if (!(URL_RE.test(v) || (v.startsWith('/') && !v.startsWith('//')))) {
    throw new Reject('unsafe_url', `${path} 只允许 https:// 或站内绝对路径`)
  }
}

interface Rule {
  allowed: string[]
  required: string[]
  check?: (props: Record<string, unknown>, path: string) => void
}

function checkResourceList(props: Record<string, unknown>, path: string): void {
  const items = requireField(props, 'items', path, 'array')
  if (!Array.isArray(items) || items.length < 1 || items.length > 12) throw new Reject('invalid_length', `${path}.items 长度 1..12`)
  const seen = new Set<string>()
  items.forEach((item, i) => {
    const p = `${path}.items[${i}]`
    if (!isObject(item)) throw new Reject('invalid_type', `${p} 必须是对象`)
    const allowed = ['id', 'title', 'url', 'provider', 'level', 'reason', 'verification', 'segments', 'mediaType', 'note', 'popularityNote']
    const extra = Object.keys(item).filter((k) => !allowed.includes(k))
    if (extra.length) throw new Reject('unknown_prop', `${p} 含未声明字段`)
    const id = requireField(item, 'id', p, 'string', 64) as string
    if (!ID_RE.test(id) || seen.has(id)) throw new Reject('invalid_id', `${p}.id 非法或重复`)
    seen.add(id)
    requireField(item, 'title', p, 'string', 500)
    safeUrl(item.url, `${p}.url`)
    requireField(item, 'provider', p, 'string', 500)
    requireField(item, 'reason', p)
    if (!['入门', '进阶', '冲刺', '通用'].includes(String(item.level))) throw new Reject('invalid_enum', `${p}.level 非法`)
    if (!['verified_original', 'summary_only', 'unverifiable'].includes(String(item.verification))) throw new Reject('invalid_enum', `${p}.verification 非法`)
    if (item.segments !== undefined) {
      if (!Array.isArray(item.segments) || item.segments.length > 8) throw new Reject('invalid_length', `${p}.segments 非法`)
      item.segments.forEach((seg, j) => {
        if (!isObject(seg)) throw new Reject('invalid_type', `${p}.segments[${j}] 必须是对象`)
        requireField(seg, 'label', `${p}.segments[${j}]`, 'string', 500)
        requireField(seg, 'at', `${p}.segments[${j}]`, 'string', 32)
      })
    }
  })
}

function checkDataTable(props: Record<string, unknown>, path: string): void {
  const cols = requireField(props, 'columns', path, 'array')
  const rows = requireField(props, 'rows', path, 'array')
  if (!Array.isArray(cols) || cols.length < 1 || cols.length > 12) throw new Reject('invalid_length', `${path}.columns 长度非法`)
  const keys = new Set<string>()
  cols.forEach((col, i) => {
    if (!isObject(col)) throw new Reject('invalid_type', `${path}.columns[${i}]`)
    requireField(col, 'key', `${path}.columns[${i}]`, 'string', 64)
    requireField(col, 'label', `${path}.columns[${i}]`, 'string', 500)
    if (!ID_RE.test(String(col.key)) || keys.has(String(col.key))) throw new Reject('invalid_id', `${path}.columns[${i}].key 非法`)
    keys.add(String(col.key))
  })
  if (!Array.isArray(rows) || rows.length > MAX_ARRAY) throw new Reject('invalid_length', `${path}.rows 过长`)
  rows.forEach((row, i) => {
    if (!isObject(row)) throw new Reject('invalid_type', `${path}.rows[${i}]`)
    if (Object.keys(row).some((k) => !keys.has(k))) throw new Reject('unknown_prop', `${path}.rows[${i}] 含未声明列`)
  })
}

function checkChart(props: Record<string, unknown>, path: string): void {
  if (!['line', 'bar', 'scatter'].includes(String(props.kind))) throw new Reject('invalid_enum', `${path}.kind 非法`)
  const series = requireField(props, 'series', path, 'array')
  if (!Array.isArray(series) || series.length < 1 || series.length > 8) throw new Reject('invalid_length', `${path}.series 非法`)
  series.forEach((s, i) => {
    if (!isObject(s)) throw new Reject('invalid_type', `${path}.series[${i}]`)
    requireField(s, 'name', `${path}.series[${i}]`, 'string', 500)
    const points = requireField(s, 'points', `${path}.series[${i}]`, 'array')
    if (!Array.isArray(points) || points.length < 1 || points.length > 200 || points.some((v) => typeof v !== 'number' || !Number.isFinite(v))) {
      throw new Reject('invalid_value', `${path}.series[${i}].points 非法`)
    }
  })
}

function checkSimulator(props: Record<string, unknown>, path: string): void {
  if (!['function', 'normal', 'binomial'].includes(String(props.mode))) throw new Reject('invalid_enum', `${path}.mode 非法`)
  const params = requireField(props, 'params', path, 'array')
  if (!Array.isArray(params) || params.length < 1 || params.length > 6) throw new Reject('invalid_length', `${path}.params 非法`)
  params.forEach((p, i) => {
    if (!isObject(p)) throw new Reject('invalid_type', `${path}.params[${i}]`)
    for (const k of ['label'] as const) requireField(p, k, `${path}.params[${i}]`, 'string', 500)
    for (const k of ['min', 'max', 'step', 'value'] as const) requireField(p, k, `${path}.params[${i}]`, 'number')
    if (Number(p.step) <= 0 || Number(p.max) < Number(p.min) || Number(p.value) < Number(p.min) || Number(p.value) > Number(p.max)) {
      throw new Reject('invalid_value', `${path}.params[${i}] 范围非法`)
    }
  })
}

function checkAlgorithm(props: Record<string, unknown>, path: string): void {
  requireField(props, 'title', path, 'string', 500)
  const steps = requireField(props, 'steps', path, 'array')
  if (!Array.isArray(steps) || steps.length < 1 || steps.length > 80) throw new Reject('invalid_length', `${path}.steps 非法`)
  steps.forEach((s, i) => {
    if (!isObject(s)) throw new Reject('invalid_type', `${path}.steps[${i}]`)
    requireField(s, 'title', `${path}.steps[${i}]`, 'string', 500)
    const state = requireField(s, 'state', `${path}.steps[${i}]`, 'array')
    if (!Array.isArray(state) || state.length > 40 || state.some((v) => typeof v !== 'string')) throw new Reject('invalid_value', `${path}.steps[${i}].state 非法`)
  })
}

function checkSchemaDiagram(props: Record<string, unknown>, path: string): void {
  const tables = requireField(props, 'tables', path, 'array')
  if (!Array.isArray(tables) || tables.length < 1 || tables.length > 12) throw new Reject('invalid_length', `${path}.tables 非法`)
  const names = new Set<string>()
  tables.forEach((t, i) => {
    if (!isObject(t)) throw new Reject('invalid_type', `${path}.tables[${i}]`)
    const name = requireField(t, 'name', `${path}.tables[${i}]`, 'string', 64) as string
    if (!ID_RE.test(name)) throw new Reject('invalid_id', `${path}.tables[${i}].name 非法`)
    names.add(name)
    const cols = requireField(t, 'columns', `${path}.tables[${i}]`, 'array')
    if (!Array.isArray(cols) || cols.length < 1) throw new Reject('invalid_length', `${path}.tables[${i}].columns 非法`)
    cols.forEach((c, j) => {
      if (!isObject(c)) throw new Reject('invalid_type', `${path}.tables[${i}].columns[${j}]`)
      requireField(c, 'name', `${path}.tables[${i}].columns[${j}]`, 'string', 64)
      requireField(c, 'type', `${path}.tables[${i}].columns[${j}]`, 'string', 500)
    })
  })
  if (props.relations !== undefined) {
    if (!Array.isArray(props.relations)) throw new Reject('invalid_type', `${path}.relations`)
    props.relations.forEach((r, i) => {
      if (!isObject(r)) throw new Reject('invalid_type', `${path}.relations[${i}]`)
      if (!names.has(String(r.from)) || !names.has(String(r.to))) throw new Reject('invalid_reference', `${path}.relations[${i}] 引用了不存在的关系表`)
    })
  }
}

function checkQuiz(props: Record<string, unknown>, path: string): void {
  if (!QUIZ_KINDS.includes(String(props.kind))) throw new Reject('invalid_enum', `${path}.kind 非法`)
  requireField(props, 'stem', path)
  if (props.options !== undefined) {
    if (!Array.isArray(props.options) || props.options.length > 12) throw new Reject('invalid_length', `${path}.options 非法`)
    props.options.forEach((o, i) => {
      if (!isObject(o)) throw new Reject('invalid_type', `${path}.options[${i}]`)
      requireField(o, 'key', `${path}.options[${i}]`, 'string', 2)
      requireField(o, 'label', `${path}.options[${i}]`, 'string', 8000)
    })
  }
  if (props.blanks !== undefined) {
    if (!Array.isArray(props.blanks) || props.blanks.length > 12) throw new Reject('invalid_length', `${path}.blanks 非法`)
    props.blanks.forEach((b, i) => {
      if (!isObject(b) || !ID_RE.test(String(b.id))) throw new Reject('invalid_id', `${path}.blanks[${i}].id 非法`)
    })
  }
  if (props.pairs !== undefined && !Array.isArray(props.pairs)) throw new Reject('invalid_type', `${path}.pairs`)
  if (props.items !== undefined && !Array.isArray(props.items)) throw new Reject('invalid_type', `${path}.items`)
  if (props.steps !== undefined && !Array.isArray(props.steps)) throw new Reject('invalid_type', `${path}.steps`)
  if (props.bankId !== undefined && !ID_RE.test(String(props.bankId))) throw new Reject('invalid_id', `${path}.bankId 非法`)
}


function checkFlowchart(props: Record<string, unknown>, path: string): void {
  const nodes = requireField(props, 'nodes', path, 'array')
  if (!Array.isArray(nodes) || nodes.length < 1 || nodes.length > 20) throw new Reject('invalid_length', `${path}.nodes 非法`)
  const ids = new Set<string>()
  nodes.forEach((n, i) => {
    if (!isObject(n)) throw new Reject('invalid_type', `${path}.nodes[${i}]`)
    const id = requireField(n, 'id', `${path}.nodes[${i}]`, 'string', 64) as string
    if (!ID_RE.test(id)) throw new Reject('invalid_id', `${path}.nodes[${i}].id 非法`)
    ids.add(id)
    requireField(n, 'label', `${path}.nodes[${i}]`, 'string', 500)
    if (n.kind !== undefined && !['start', 'step', 'decision', 'end', 'note'].includes(String(n.kind))) throw new Reject('invalid_enum', `${path}.nodes[${i}].kind 非法`)
  })
  if (props.edges !== undefined) {
    if (!Array.isArray(props.edges) || props.edges.length > 40) throw new Reject('invalid_length', `${path}.edges 非法`)
    props.edges.forEach((e, i) => {
      if (!isObject(e)) throw new Reject('invalid_type', `${path}.edges[${i}]`)
      if (!ids.has(String(e.from)) || !ids.has(String(e.to))) throw new Reject('invalid_reference', `${path}.edges[${i}] 引用了不存在节点`)
    })
  }
  if (props.focus !== undefined && !ids.has(String(props.focus))) throw new Reject('invalid_reference', `${path}.focus 引用了不存在节点`)
}

const RULES: Record<ComponentType, Rule> = {
  text: { allowed: ['text'], required: ['text'] },
  callout: { allowed: ['tone', 'title', 'text'], required: ['tone', 'text'] },
  resourceList: { allowed: ['title', 'items'], required: ['items'], check: checkResourceList },
  dataTable: { allowed: ['caption', 'columns', 'rows', 'highlightRow', 'sortable', 'filterable'], required: ['columns', 'rows'], check: checkDataTable },
  chart: { allowed: ['kind', 'title', 'series', 'xLabels', 'xLabel', 'yLabel', 'annotations'], required: ['kind', 'series'], check: checkChart },
  functionSimulator: { allowed: ['mode', 'title', 'params', 'expression', 'question'], required: ['mode', 'params'], check: checkSimulator },
  algorithmPlayer: { allowed: ['title', 'subtitle', 'steps', 'initial'], required: ['title', 'steps'], check: checkAlgorithm },
  schemaDiagram: { allowed: ['title', 'tables', 'relations', 'focus'], required: ['tables'], check: checkSchemaDiagram },
  sqlCompare: { allowed: ['title', 'schema', 'query', 'columns', 'before', 'after', 'note'], required: ['query', 'columns', 'before', 'after'] },
  quiz: { allowed: ['kind', 'bankId', 'stem', 'concept', 'score', 'options', 'blanks', 'pairs', 'items', 'keys', 'schema', 'starter', 'language', 'steps', 'hintCount'], required: ['kind', 'stem'], check: checkQuiz },
  pronunciation: { allowed: ['word', 'ipa', 'meaning', 'example', 'audioUrl', 'speechText', 'lang', 'source', 'note'], required: ['word', 'meaning', 'source'] },
  chunkReview: { allowed: ['pack', 'chunk', 'prompt'], required: ['pack', 'chunk'] },
  errorContrast: { allowed: ['title', 'wrong', 'right', 'notes'], required: ['wrong', 'right'] },
  observation: { allowed: ['title', 'prompt', 'placeholder', 'minChars'], required: ['prompt'] },
  diagnostics: { allowed: ['pack', 'window'], required: ['pack'] },
  studyPlan: { allowed: ['title', 'items'], required: ['items'] },
  flowchart: { allowed: ['title', 'nodes', 'edges', 'focus'], required: ['nodes'], check: checkFlowchart },
}

function validateComponent(input: unknown, index: number): GenComponent {
  const path = `$.components[${index}]`
  if (!isObject(input)) throw new Reject('invalid_type', `${path} 必须是对象`)
  const extra = Object.keys(input).filter((k) => !['id', 'type', 'props', 'meta'].includes(k))
  if (extra.length) throw new Reject('unknown_prop', `${path} 含未声明字段`)
  const id = input.id
  if (typeof id !== 'string' || !ID_RE.test(id)) throw new Reject('invalid_id', `${path}.id 必须是 1..64 位安全标识`)
  const type = input.type as ComponentType
  if (!COMPONENT_TYPES.includes(type)) throw new Reject('unknown_component', `${path}.type 未注册`)
  const rule = RULES[type]
  if (!isObject(input.props)) throw new Reject('invalid_type', `${path}.props 必须是对象`)
  const props = input.props
  const extraProps = Object.keys(props).filter((k) => !rule.allowed.includes(k))
  if (extraProps.length) throw new Reject('unknown_prop', `${path}.props 含未声明字段`)
  for (const key of rule.required) {
    if (!(key in props)) throw new Reject('missing_prop', `${path}.props.${key} 必填`)
  }
  scan(props, `${path}.props`)
  if (rule.check) rule.check(props, `${path}.props`)
  let meta: GenComponent['meta']
  if (input.meta !== undefined) {
    if (!isObject(input.meta)) throw new Reject('invalid_type', `${path}.meta`)
    const metaExtra = Object.keys(input.meta).filter((k) => !['pack', 'source', 'label'].includes(k))
    if (metaExtra.length) throw new Reject('unknown_prop', `${path}.meta 含未声明字段`)
    if (input.meta.source !== undefined && !SOURCE_TYPES.includes(input.meta.source as SourceType)) {
      throw new Reject('invalid_enum', `${path}.meta.source 非法`)
    }
    optionalString(input.meta, 'pack', `${path}.meta`, 64)
    optionalString(input.meta, 'label', `${path}.meta`, 500)
    meta = input.meta as GenComponent['meta']
  }
  if (JSON.stringify({ id, type, props, meta }).length > 64 * 1024) throw new Reject('payload_too_large', `${path} 超过 64 KiB`)
  return { id, type, props: props as Record<string, unknown>, ...(meta ? { meta } : {}) }
}

export function validateEnvelope(input: unknown): ValidationResult {
  const empty = (code: string, message: string, path = '$'): ValidationResult => ({
    ok: false, version: null, components: [], rejected: [],
    issues: [{ code, path, message }],
  })
  if (!isObject(input)) return empty('invalid_envelope', '协议载荷必须是 JSON 对象')
  if (input.version !== '1.0') return empty('unsupported_version', '仅支持协议版本 1.0', '$.version')
  if (depthOf(input) > MAX_DEPTH) return empty('payload_too_deep', '嵌套过深')
  if (JSON.stringify(input).length > MAX_BYTES) return empty('payload_too_large', '载荷超过 256 KiB')
  if (!Array.isArray(input.components) || input.components.length < 1 || input.components.length > MAX_COMPONENTS) {
    return empty('invalid_components', 'components 必须是 1..12 个组件的数组', '$.components')
  }
  const clean: GenComponent[] = []
  const rejected: ValidationResult['rejected'] = []
  const issues: ValidationIssue[] = []
  const seen = new Set<string>()
  input.components.forEach((comp, i) => {
    try {
      const c = validateComponent(comp, i)
      if (seen.has(c.id)) throw new Reject('duplicate_id', `$.components[${i}].id 重复`)
      seen.add(c.id)
      clean.push(c)
    } catch (e) {
      const err = e instanceof Reject ? e : new Reject('invalid_payload', '组件校验失败')
      const id = isObject(comp) && typeof comp.id === 'string' ? comp.id.slice(0, 64) : ''
      rejected.push({ id, code: err.code, message: err.message })
      issues.push({ code: err.code, path: `$.components[${i}]`, message: err.message })
    }
  })
  return { ok: rejected.length === 0, version: '1.0', components: clean, rejected, issues }
}

/** Build an envelope from raw model text; returns the first balanced JSON object or null. */
export function extractJsonBlock(text: string): unknown | null {
  const fence = text.match(/```(?:json)?\s*([\s\S]*?)```/i)
  const candidates: string[] = []
  if (fence) candidates.push(fence[1].trim())
  const start = text.indexOf('{')
  if (start >= 0) {
    let depth = 0
    let inString = false
    let escape = false
    for (let i = start; i < text.length; i += 1) {
      const ch = text[i]
      if (inString) {
        if (escape) escape = false
        else if (ch === '\\') escape = true
        else if (ch === '"') inString = false
        continue
      }
      if (ch === '"') inString = true
      else if (ch === '{') depth += 1
      else if (ch === '}') {
        depth -= 1
        if (depth === 0) { candidates.push(text.slice(start, i + 1)); break }
      }
    }
  }
  for (const c of candidates) {
    try { return JSON.parse(c) } catch { /* try next */ }
  }
  return null
}

export function parseImport(text: string): { kind: 'envelope'; result: ValidationResult } | { kind: 'grading'; grading: Record<string, unknown> } | { kind: 'text' } {
  const raw = extractJsonBlock(text)
  if (!raw) return { kind: 'text' }
  if (isObject(raw) && isObject(raw.grading)) return { kind: 'grading', grading: raw.grading }
  if (isObject(raw) && raw.version === '1.0') return { kind: 'envelope', result: validateEnvelope(raw) }
  if (Array.isArray(raw)) return { kind: 'envelope', result: validateEnvelope({ version: '1.0', components: raw }) }
  if (isObject(raw) && Array.isArray(raw.components)) return { kind: 'envelope', result: validateEnvelope({ version: '1.0', components: raw.components }) }
  return { kind: 'text' }
}

/** External cards may propose exercises and links, but cannot certify their own provenance. */
export function externalCards(cards: GenComponent[]): GenComponent[] {
  return cards.map(card => {
    const props = { ...card.props }
    // Keep only a candidate binding. gradeQuiz must resolve it against the
    // server's answer-free public question before any submission is allowed.
    if (card.type === 'resourceList' && Array.isArray(props.items)) {
      props.items = props.items.map(item => ({ ...item, verification: 'unverifiable' }))
    }
    return { ...card, props, meta: { source: 'ai', label: '外部生成 · 待核查' } }
  })
}
