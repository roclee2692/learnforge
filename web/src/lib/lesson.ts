export type BlockType = 'title' | 'p' | 'note' | 'example' | 'quote';
export type RunTone = 'plain' | 'key' | 'good' | 'bad' | 'warn' | 'info';
export type RunSize = 'sm' | 'md' | 'lg' | 'xl';
export type RunStyle = 'bold' | 'mark' | 'del' | 'ins';

export interface Run {
  text: string;
  tone?: RunTone;
  size?: RunSize;
  style?: RunStyle;
}

export interface Block {
  type: BlockType;
  runs: Run[];
}

export interface Lesson {
  kind: 'lesson';
  blocks: Block[];
}

const MAX_RAW_LENGTH = 64_000;
const MAX_BLOCKS = 64;
const MAX_RUNS_PER_BLOCK = 64;
const MAX_TOTAL_RUNS = 512;
const MAX_RUN_TEXT_LENGTH = 4_000;
const MAX_TOTAL_TEXT_LENGTH = 16_000;

const ROOT_KEYS: ReadonlySet<string> = new Set(['kind', 'blocks']);
const BLOCK_KEYS: ReadonlySet<string> = new Set(['type', 'runs']);
const RUN_KEYS: ReadonlySet<string> = new Set(['text', 'tone', 'size', 'style']);

const BLOCK_TYPES: ReadonlySet<string> = new Set<BlockType>([
  'title',
  'p',
  'note',
  'example',
  'quote',
]);

const RUN_TONES: ReadonlySet<string> = new Set<RunTone>([
  'plain',
  'key',
  'good',
  'bad',
  'warn',
  'info',
]);

const RUN_SIZES: ReadonlySet<string> = new Set<RunSize>(['sm', 'md', 'lg', 'xl']);

const RUN_STYLES: ReadonlySet<string> = new Set<RunStyle>([
  'bold',
  'mark',
  'del',
  'ins',
]);

const FENCE_RE = /^```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n[ \t]*```$/i;

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function hasOnlyAllowedKeys(
  obj: Record<string, unknown>,
  allowed: ReadonlySet<string>,
): boolean {
  const keys = Object.keys(obj);
  for (let i = 0; i < keys.length; i += 1) {
    if (!allowed.has(keys[i])) {
      return false;
    }
  }
  return true;
}

function unwrapJsonFence(raw: string): string | null {
  const trimmed = raw.trim();
  if (trimmed.length === 0 || trimmed.length > MAX_RAW_LENGTH) {
    return null;
  }

  let candidate = trimmed;
  if (trimmed.startsWith('```')) {
    const match = FENCE_RE.exec(trimmed);
    if (!match) {
      return null;
    }
    candidate = match[1].trim();
  }

  if (!candidate.startsWith('{') || !candidate.endsWith('}')) {
    return null;
  }

  return candidate;
}

function parseRun(value: unknown): Run | null {
  if (!isPlainObject(value) || !hasOnlyAllowedKeys(value, RUN_KEYS)) {
    return null;
  }

  const rawText = value.text;
  if (
    typeof rawText !== 'string' ||
    rawText.length === 0 ||
    rawText.length > MAX_RUN_TEXT_LENGTH
  ) {
    return null;
  }

  const text = rawText.replace(/\r\n?/g, '\n');
  const run: Run = { text };

  if (value.tone !== undefined) {
    if (typeof value.tone !== 'string' || !RUN_TONES.has(value.tone)) {
      return null;
    }
    run.tone = value.tone as RunTone;
  }

  if (value.size !== undefined) {
    if (typeof value.size !== 'string' || !RUN_SIZES.has(value.size)) {
      return null;
    }
    run.size = value.size as RunSize;
  }

  if (value.style !== undefined) {
    if (typeof value.style !== 'string' || !RUN_STYLES.has(value.style)) {
      return null;
    }
    run.style = value.style as RunStyle;
  }

  return run;
}

export function parseLesson(raw: string): Lesson | null {
  if (typeof raw !== 'string') {
    return null;
  }

  const jsonSource = unwrapJsonFence(raw);
  if (jsonSource === null) {
    return null;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(jsonSource);
  } catch {
    return null;
  }

  if (!isPlainObject(parsed) || !hasOnlyAllowedKeys(parsed, ROOT_KEYS)) {
    return null;
  }

  if (parsed.kind !== 'lesson') {
    return null;
  }

  const rawBlocks = parsed.blocks;
  if (
    !Array.isArray(rawBlocks) ||
    rawBlocks.length === 0 ||
    rawBlocks.length > MAX_BLOCKS
  ) {
    return null;
  }

  const blocks: Block[] = [];
  let totalRuns = 0;
  let totalTextLength = 0;

  for (let i = 0; i < rawBlocks.length; i += 1) {
    const rawBlock = rawBlocks[i];
    if (!isPlainObject(rawBlock) || !hasOnlyAllowedKeys(rawBlock, BLOCK_KEYS)) {
      return null;
    }

    const rawType = rawBlock.type;
    if (typeof rawType !== 'string' || !BLOCK_TYPES.has(rawType)) {
      return null;
    }

    const rawRuns = rawBlock.runs;
    if (
      !Array.isArray(rawRuns) ||
      rawRuns.length === 0 ||
      rawRuns.length > MAX_RUNS_PER_BLOCK
    ) {
      return null;
    }

    totalRuns += rawRuns.length;
    if (totalRuns > MAX_TOTAL_RUNS) {
      return null;
    }

    const runs: Run[] = [];
    let blockText = '';

    for (let j = 0; j < rawRuns.length; j += 1) {
      const run = parseRun(rawRuns[j]);
      if (run === null) {
        return null;
      }
      totalTextLength += run.text.length;
      if (totalTextLength > MAX_TOTAL_TEXT_LENGTH) {
        return null;
      }
      blockText += run.text;
      runs.push(run);
    }

    if (blockText.trim().length === 0) {
      return null;
    }

    blocks.push({
      type: rawType as BlockType,
      runs,
    });
  }

  return {
    kind: 'lesson',
    blocks,
  };
}

export function lessonText(lesson: Lesson): string {
  return lesson.blocks
    .map((block) => block.runs.map((run) => run.text).join(''))
    .join('\n');
}

export const LESSON_DEMO: Lesson = {
  kind: 'lesson',
  blocks: [
    { type: 'title', runs: [
      { text: 'Tier', tone: 'key', size: 'xl', style: 'bold' },
      { text: ' / ', size: 'lg' },
      { text: 'Tür', tone: 'warn', size: 'xl', style: 'bold' },
      { text: '  · 离线精排示例', tone: 'info', size: 'sm' },
    ] },
    { type: 'p', runs: [
      { text: 'das Tier ', tone: 'key', size: 'lg', style: 'bold' },
      { text: '[tiːɐ̯] · 动物', size: 'sm' },
      { text: '，展唇发 ' },
      { text: 'iː', tone: 'key', style: 'mark' },
      { text: '；die Tür ', tone: 'warn', size: 'lg', style: 'bold' },
      { text: '[tyːɐ̯] · 门', size: 'sm' },
      { text: '，保持舌位、双唇收圆发 ' },
      { text: 'yː', tone: 'warn', style: 'mark' },
      { text: '。' },
    ] },
    { type: 'example', runs: [
      { text: '把 Tür 读成 ', size: 'sm' },
      { text: '[tiːɐ̯]', tone: 'bad', style: 'del' },
      { text: ' → ' },
      { text: '[tyːɐ̯]', tone: 'good', size: 'lg', style: 'ins' },
      { text: '  只改唇形，别换舌位。', size: 'sm' },
    ] },
    { type: 'note', runs: [
      { text: '词尾 r ', tone: 'info', style: 'bold' },
      { text: '这里示范常见的元音化读法 [ɐ̯]；实际发音存在地域差异。', size: 'sm' },
    ] },
    { type: 'quote', runs: [
      { text: '先发 iː，再收圆双唇。', tone: 'key', style: 'bold' },
      { text: '\n这是排版示例，不调用模型，也不计学习成绩。', size: 'sm' },
    ] },
  ],
};
