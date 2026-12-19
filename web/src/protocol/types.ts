export type View = 'cards' | 'german' | 'lenses' | 'life' | 'world' | 'explore' | 'goals' | 'chat' | 'resources' | 'insights' | 'tools'

export type CardsKind = 'single' | 'multi' | 'fill' | 'open'

export interface CardsItem {
  kind: CardsKind
  q: string
  options?: string[]
  key?: string[]
  why?: string
}

export interface CardsFeedbackSegment {
  original: string
  replacement: string
  reason: string
}

export interface CardsFeedback {
  segments: CardsFeedbackSegment[]
  summary: string
}

export interface CardsSheet {
  rev: number
  items: CardsItem[]
  answers: string[][]
  submitted: boolean
  score?: number
  gold?: string
  feedback?: CardsFeedback
}

export type CardsAction = 'read' | 'save' | 'submit' | 'reset' | 'review'

export type ComponentType =
  | 'text'
  | 'callout'
  | 'resourceList'
  | 'dataTable'
  | 'chart'
  | 'functionSimulator'
  | 'algorithmPlayer'
  | 'schemaDiagram'
  | 'sqlCompare'
  | 'quiz'
  | 'pronunciation'
  | 'chunkReview'
  | 'errorContrast'
  | 'observation'
  | 'diagnostics'
  | 'studyPlan'
  | 'flowchart'

export type SourceType = 'bank' | 'ai' | 'variant' | 'curated'

export interface ComponentMeta {
  pack?: string
  source?: SourceType
  label?: string
}

export interface GenComponent {
  id: string
  type: ComponentType
  props: Record<string, unknown>
  meta?: ComponentMeta
}

export interface GenEnvelope {
  version: '1.0'
  components: GenComponent[]
}

export type LabSpec={title:string,question:string,assumptions:string,xLabel:string,aLabel:string,yLabel:string,formula:string,xMin:number,xMax:number,aMin:number,aMax:number}
export type Guide='normal'|'socratic'|'debate'|'lab'
export type ChatMode = 'deepseek' | 'sim' | 'api' | 'import'

export interface ChatMessage {
  lab?:LabSpec
  strategy?:string
  guide?:Guide
  id: string
  role: 'user' | 'assistant' | 'system'
  text: string
  cards?: GenComponent[]
  at: string
  status?: 'streaming' | 'done' | 'error' | 'interrupted' | 'pending'
  mode?: ChatMode
  error?: string
  meta?: { model?: string; simulated?: boolean; external?: boolean }
}

export interface Session {
  id: string
  title: string
  pack: string
  messages: ChatMessage[]
  createdAt: string
  updatedAt: string
}

export type ActionType =
  | 'quiz.submit'
  | 'quiz.hint'
  | 'quiz.dispute'
  | 'chunk.rate'
  | 'resource.ack'
  | 'resource.open'
  | 'simulator.observe'
  | 'algorithm.step'
  | 'observation.answer'
  | 'sql.run'
  | 'code.run'
  | 'plan.ack'
  | 'diagnostics.refresh'
  | 'contrast.ack'
  | 'pronunciation.selfRate'

export interface ActionEnvelope {
  actionId: string
  sessionId: string
  componentId: string
  type: ActionType
  payload: Record<string, unknown>
  at: string
}

export interface ActionResult {
  actionId: string
  ok: boolean
  message: string
  data?: Record<string, unknown>
}

export interface PackInfo {
  pack: string
  name: string
  concepts: number
  questions: number
  attempts: number
  open_errors: number
  due_chunks: number
}

export interface Overview {
  packs: PackInfo[]
  attempts: number
  open_errors: number
  holdout_runs: number
  schema_version: number | string
  latest_event: number
  version: string
  llm: { configured: boolean; env: string; model: string }
}

export interface PublicQuestion {
  id: string
  type: string
  score: number
  stem: string
  options?: Record<string, string>
  concept?: string[]
  answer_keys?: string[]
  blanks?: number
  hint_levels?: number
}

export interface QuestionPage {
  pack: string
  total: number
  page: number
  page_size: number
  pages: number
  questions: PublicQuestion[]
  causes: Record<string, string>
}

export interface ChunkCard {
  id: string
  pack: string
  lang: string
  chunk: string
  sentence?: string
  meaning?: string
  article?: string
  plural?: string
  case_hint?: string
  paraphrases?: string[]
  collocations?: string[]
  audio_ref?: { url?: string; start?: number; end?: number }
  due?: string
  review_state?: Record<string, unknown>
  concepts?: string[]
}

export interface ResourceItem {
  id: string
  title: string
  url: string
  provider: string
  level: '入门' | '进阶' | '冲刺' | '通用'
  reason: string
  verification: 'verified_original' | 'summary_only' | 'unverifiable'
  segments?: { label: string; at: string }[]
  mediaType?: 'course' | 'docs' | 'video' | 'audio' | 'practice' | 'paper' | 'book' | 'animation'
  note?: string
  popularityNote?: string
}

export interface DiagnosticsPayload {
  trajectory: {
    days: { date: string; attempts: number; accuracy: number; rolling_floor: number; rolling_median: number; rolling_iqr: number }[]
    rolling_floor: number
    rolling_median: number
    observed_accuracy: number
    adjusted_accuracy: number
    topic_mix_bias: { direction: string; explanation: string; observed_delta: number; adjusted_delta: number }
    error_convergence: { status: string; explanation: string; hard_gap_slope: number; execution_slope: number }
    calibration_alert: { status: string; predicted_score: number | null; actual_score: number | null; diff: number | null; explanation: string }
  }
  rubric: {
    dimensions: Record<string, { mean: number; floor: number; slope: number; samples: number }>
    weakest_dimension: string | null
    recommendation: string
    attempts_with_rubric: number
  }
  skills_ab: {
    skills: Record<string, { name?: string; ab?: { conclusion: string; effect: number | null; ci95: [number, number] | null; p_value?: number } }>
    comparisons: unknown[]
    attempts: number
  }
}
