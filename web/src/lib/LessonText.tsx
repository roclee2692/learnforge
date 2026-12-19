import { parseLesson, lessonText, type Run, type Block } from './lesson';
import { Markdown } from './Markdown';
import './lesson.css';

export interface LessonTextProps {
  text: string;
  streaming: boolean;
}

const LESSON_PREFIXES = ['{"kind":"lesson"', '{"blocks":'];

function looksLikeLessonJsonPrefix(raw: string): boolean {
  const compact = raw.replace(/\s+/g, '');
  if (!compact) return true;
  return LESSON_PREFIXES.some(prefix => prefix.startsWith(compact) || compact.startsWith(prefix));
}

function isPendingLessonStream(text: string): boolean {
  const trimmed = text.trimStart();
  if (!trimmed) return false;

  if (trimmed.startsWith('{')) {
    return looksLikeLessonJsonPrefix(trimmed);
  }

  if (trimmed.startsWith('`')) {
    if (trimmed === '`' || trimmed === '``') {
      return true;
    }
    if (!trimmed.startsWith('```')) {
      return false;
    }
    const newlineIdx = trimmed.indexOf('\n');
    if (newlineIdx === -1) {
      const header = trimmed.slice(3).trim().toLowerCase();
      return header === '' || 'json'.startsWith(header);
    }
    const header = trimmed.slice(3, newlineIdx).trim().toLowerCase();
    if (header !== '' && header !== 'json') {
      return false;
    }
    const body = trimmed.slice(newlineIdx + 1).trimStart();
    return looksLikeLessonJsonPrefix(body);
  }

  return false;
}

function renderRun(run: Run, key: number) {
  const tone = run.tone ?? 'plain';
  const size = run.size ?? 'md';
  const style = run.style ?? 'normal';
  const className = `lf-run t-${tone} s-${size} f-${style}`;

  switch (run.style) {
    case 'bold':
      return (
        <strong key={key} className={className}>
          {run.text}
        </strong>
      );
    case 'mark':
      return (
        <mark key={key} className={className}>
          {run.text}
        </mark>
      );
    case 'del':
      return (
        <del key={key} className={className}>
          {run.text}
        </del>
      );
    case 'ins':
      return (
        <ins key={key} className={className}>
          {run.text}
        </ins>
      );
    default:
      return (
        <span key={key} className={className}>
          {run.text}
        </span>
      );
  }
}

function renderBlock(block: Block, key: number) {
  const className = `lf-block lf-${block.type}`;
  const children = block.runs.map((run, idx) => renderRun(run, idx));

  switch (block.type) {
    case 'title':
      return (
        <h3 key={key} className={className}>
          {children}
        </h3>
      );
    case 'note':
      return (
        <aside key={key} className={className} role="note">
          {children}
        </aside>
      );
    case 'quote':
      return (
        <blockquote key={key} className={className}>
          {children}
        </blockquote>
      );
    case 'example':
      return (
        <div key={key} className={className}>
          {children}
        </div>
      );
    case 'p':
    default:
      return (
        <p key={key} className={className}>
          {children}
        </p>
      );
  }
}

export function readableText(text: string): string {
  const lesson = parseLesson(text);
  if (lesson) return lessonText(lesson);
  const candidate = text.trimStart().replace(/^```(?:json)?[ \t]*\r?\n/i, '');
  if (!candidate.startsWith('{') || !/"kind"\s*:\s*"lesson"/.test(candidate.slice(0, 64_000))) return text;
  // Recover only literal text, never markup, styles, or executable content.
  const runs = [...text.slice(0, 64_000).matchAll(/"text"\s*:\s*("(?:[^"\\]|\\.)*")/g)];
  const plain = runs.map(match => {
    try { return JSON.parse(match[1]) as string; } catch { return ''; }
  }).join('\n').slice(0, 16_000);
  return plain || '精排内容格式不完整，请让模型重新生成。';
}

export function LessonText({ text, streaming }: LessonTextProps) {
  const lesson = parseLesson(text);

  if (lesson) {
    return (
      <div className="lf-lesson">
        {lesson.blocks.map((block, idx) => renderBlock(block, idx))}
      </div>
    );
  }

  if (streaming && isPendingLessonStream(text)) {
    return (
      <div className="lf-lesson" aria-busy="true" aria-live="polite" role="status">
        <p className="lf-block lf-p">
          <span className="lf-run t-plain s-sm f-normal">正在排版…</span>
        </p>
      </div>
    );
  }

  return <Markdown text={readableText(text)} />;
}
