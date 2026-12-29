import { Component, memo, useCallback, useMemo, useRef, useState, type ReactNode } from 'react';
import { Headphones, LockSimple, Scissors } from '@phosphor-icons/react';
import type { NumberWarning, PlanSuggestion, ProjectPatch, SourceInterval, TimelineSpec, UserLock, WordToken } from '../types';
import { coverInputs, deletedRanges, groupCovers, outputAt, overlaps, removeRange, restoreRange } from '../store/talkingHead';
import { MultiScript, type EditorProps } from './MultiScript';
import { PlanReview } from './PlanReview';
import { BrollDrawer } from './BrollDrawer';
import { NumberReview } from './NumberReview';
import '../styles/talkingHead.css';

export class TranscriptBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }

  render() {
    if (!this.state.failed) return this.props.children;
    return <section className="th-empty" role="alert">
      文字稿暂时无法显示，已保存的工程仍可打开。
      <button className="btn btn-sm" onClick={() => this.setState({ failed: false })}>重新打开文字稿</button>
    </section>;
  }
}

interface Props {
  timeline: TimelineSpec;
  activeWord?: string;
  saving: boolean;
  hiddenPackaging: boolean;
  onHide: (hidden: boolean) => void;
  onSeek: (seconds: number, until?: number) => void;
  onCommit: (patch: ProjectPatch) => Promise<TimelineSpec>;
  onToast: (message: string) => void;
}

const protection: Record<string, string> = {
  number_conflict: '数字冲突', negation: '否定词', date: '日期', amount: '金额', days: '天数', ordinal: '序数',
};
const time = (s: number) => s.toFixed(2) + 's';
const label = (s: SourceInterval) => time(s.src_in) + ' – ' + time(s.src_out);
const interval = ({ src_in }: SourceInterval, { src_out }: SourceInterval) => ({ src_in, src_out });

function sentences(words: WordToken[]) {
  const groups: WordToken[][] = [];
  let row: WordToken[] = [];
  for (const word of words) {
    const prev = row.at(-1);
    if (prev && (/[。？！!?]$/.test(prev.asr_text) || word.src_in - prev.src_out >= 0.65 || row.length >= 25)) {
      groups.push(row);
      row = [];
    }
    row.push(word);
  }
  if (row.length) groups.push(row);
  return groups;
}

function RangeFields({ range, onChange, duration }: {
  range: SourceInterval; onChange: (value: SourceInterval) => void; duration: number;
}) {
  return <div className="th-line">
    {(['src_in', 'src_out'] as const).map((key, index) => (
      <label key={key}>原片{index ? '出' : '入'}点
        <input className="input" type="number" step="0.01" min="0" max={duration}
          value={Number.isFinite(range[key]) ? Number(range[key].toFixed(3)) : ''} data-testid={'rough-' + key}
          onChange={e => onChange({ ...range, [key]: e.currentTarget.valueAsNumber })} />
      </label>
    ))}
  </div>;
}

export const TalkingHeadScriptEditor = memo(function TalkingHeadScriptEditor(props:EditorProps) {
  return props.timeline.aroll_sources?.length ? <MultiScript {...props}/> : <LegacyEditor {...props}/>;
});
const LegacyEditor = memo(function LegacyEditor({
  timeline, activeWord, saving, hiddenPackaging, onHide, onSeek, onCommit, onToast,
}: Props) {
  const [drawer, setDrawer] = useState(false);
  const [{ suggestions, warnings }, setReview] = useState<{ suggestions: PlanSuggestion[]; warnings: NumberWarning[] }>({
    suggestions: [], warnings: [],
  });
  const onReview = useCallback((suggestions: PlanSuggestion[], warnings: NumberWarning[]) => {
    setReview({ suggestions, warnings });
  }, []);
  const { active, orphaned } = useMemo(() => groupCovers(timeline), [timeline]);

  const { words, keep_spans: spans, user_locks: locks } = timeline;
  const duration = timeline.aroll_source?.duration ?? 0;
  const rows = useMemo(() => sentences(words), [words]);
  const gaps = useMemo(() => deletedRanges(spans, duration), [spans, duration]);
  const [selection, setSelection] = useState<SourceInterval>(() =>
    words.length ? interval(words[0], words[0]) : { src_in: 0, src_out: Math.min(1, duration) });
  const anchor = useRef(words[0]);
  const [correction, setCorrection] = useState<{ id: string; text: string } | null>(null);
  const valid = selection.src_in >= 0 && selection.src_out > selection.src_in && selection.src_out <= duration;
  const selected = useMemo(() => words.filter(w => overlaps(w, selection)), [words, selection]);
  const removed = valid && !spans.some(s => overlaps(s, selection));
  const wordLocks = useMemo(() => new Set(locks.filter(l => l.target_kind === 'word').map(l => l.target_id)), [locks]);
  const mapped = useMemo(() => new Set(timeline.mapped_words.map(w => w.word_id)), [timeline.mapped_words]);
  const targets = new Set(selected.length ? selected.map(w => w.word_id) :
    spans.filter(s => overlaps(s, selection)).map(s => s.span_id));
  const targetKind = selected.length ? 'word' : 'keep_span';
  const locked = locks.filter(l => l.target_kind === targetKind && targets.has(l.target_id));
  const fullyLocked = targets.size > 0 && locked.length === targets.size;
  const selectedStart = valid ? outputAt(spans, selection.src_in) : 0;
  const nearestCut = timeline.cut_boundaries.reduce<number | undefined>((nearest, cut) => {
    const seconds = cut.out_f / 30;
    return nearest == null || Math.abs(seconds - selectedStart) < Math.abs(nearest - selectedStart) ? seconds : nearest;
  }, undefined);

  const select = useCallback((range: SourceInterval) => {
    setCorrection(null);
    setSelection(range);
    if (range.src_in >= 0 && range.src_in <= duration) onSeek(outputAt(spans, range.src_in));
  }, [duration, onSeek, spans]);
  const audition = (cut: number) => onSeek(Math.max(0, cut - 1.2), Math.min(timeline.duration, cut + 1.2));
  const apply = async (build: () => ProjectPatch, after?: (spec: TimelineSpec) => void) => {
    if (saving) return;
    try {
      const spec = await onCommit(build());
      after?.(spec);
    } catch (error) { onToast(error instanceof Error ? error.message : String(error)); }
  };
  const trim = (range: SourceInterval, restore: boolean) => void apply(
    () => ({ keep_spans: (restore ? restoreRange : removeRange)(spans, range) }),
    spec => {
      setCorrection(null);
      setSelection(range);
      onSeek(outputAt(spec.keep_spans, range.src_in));
    },
  );
  const toggleLock = () => {
    const others = locks.filter(l => l.target_kind !== targetKind || !targets.has(l.target_id));
    const added: UserLock[] = fullyLocked ? [] : [...targets].map(target_id =>
      locked.find(lock => lock.target_id === target_id) ?? { lock_id: crypto.randomUUID(), target_kind: targetKind, target_id });
    void apply(() => ({ user_locks: [...others, ...added] }));
  };

  const retakes = new Set<string>();
  const silences: SourceInterval[] = [];
  for (const suggestion of suggestions) {
    if (suggestion.kind === 'silence') silences.push(suggestion);
    if (suggestion.kind !== 'retake') continue;
    const start = words.findIndex(w => w.word_id === suggestion.start_word_id);
    const end = words.findIndex(w => w.word_id === suggestion.end_word_id);
    if (start >= 0) for (let i = start; i <= end; i++) retakes.add(words[i].word_id);
  }

  return <section className="th-editor" data-testid="talking-head-editor" aria-label="文字稿粗剪台">
    <div className="th-line th-head">
      <h2 className="font-serif">文字稿粗剪台</h2>
      <span className="badge badge-ok">原声 · 音轨 {(timeline.aroll_source?.audio_stream_index ?? 0) + 1}</span>
      <span className="font-mono">{time(duration)} → {time(timeline.duration)}</span>
      <label className="th-toggle" title="仅影响本次试听，导出仍保留包装">
        <input type="checkbox" checked={hiddenPackaging} onChange={e => onHide(e.target.checked)} />
        隐藏全部包装{hiddenPackaging && ' · 仅预览'}
      </label>
    </div>
    <div className="th-scroll">
      <PlanReview timeline={timeline} saving={saving} onCommit={onCommit} onToast={onToast}
        onReview={onReview} onSelect={select} />
      {orphaned.length > 0 && <div className="th-line th-orphans" role="alert">
        {orphaned.length} 条覆盖已失效，当前未展示
        <button className="btn btn-sm" disabled={saving} onClick={() => void apply(() => ({
          covers: coverInputs(active),
        }))}>一键清理（{orphaned.length}）</button>
      </div>}
      <NumberReview timeline={timeline} warnings={warnings} />
      {silences.map(s => <button className="th-suggestion" key={s.src_in} onClick={() => select(s)}>
        静音建议 · {label(s)} · 保留两侧呼吸
      </button>)}
      {rows.length > 0 ? <>
        <div className="th-note">点词定位，按住 Shift 连选。点左侧时间选整句。灰色删除线可恢复，琥珀色词需复核。</div>
        {rows.map((row, i) => {
          const start = row[0], end = row[row.length - 1];
          const prev = rows[i - 1]?.at(-1);
          const pause = prev && start.src_in - prev.src_out >= 0.65 ?
            { src_in: prev.src_out + 0.15, src_out: start.src_in - 0.15 } : null;
          return <div className="th-sentence" key={start.word_id} data-active={row.some(w => w.word_id === activeWord)}>
            <button className="th-time font-mono" onClick={() => { anchor.current = start; select(interval(start, end)); }}
              title="选中整句" data-testid={'th-sentence-' + i}>{time(start.src_in)}</button>
            <div className="th-words">
              {pause && spans.some(s => overlaps(s, pause)) && <button className="th-gap"
                title="词间停顿，试听后再删。两侧各留 0.15 秒" onClick={() => select(pause)}>
                停顿 {time(start.src_in - (prev?.src_out ?? 0))}
              </button>}
              {row.map(w => {
                const deleted = !mapped.has(w.word_id);
                const flags = w.protected_flags.map(f => protection[f] ?? f);
                return <button key={w.word_id} className="th-word" data-testid={'th-word-' + w.word_id}
                  data-deleted={deleted} data-protected={flags.length > 0} aria-pressed={overlaps(w, selection)}
                  aria-current={w.word_id === activeWord} title={label(w) + ' · 原转写 ' + w.asr_text}
                  onClick={e => {
                    if (!e.shiftKey) anchor.current = w;
                    const from = anchor.current;
                    select(from.src_in <= w.src_in ? interval(from, w) : interval(w, from));
                  }}>
                  {wordLocks.has(w.word_id) && <LockSimple size={12} weight="fill" />}
                  <span>{w.display_text || '〔空〕'}</span>
                  {flags.length > 0 && <small>{flags.join(' · ')}</small>}
                  {!deleted && retakes.has(w.word_id) && <small className="th-gap">重录建议</small>}
                </button>;
              })}
            </div>
          </div>;
        })}
      </> : <div className="th-empty">
        <strong>{timeline.transcription_status === 'no_speech' ? '未识别到说话声' : '本机词级转写暂不可用'}</strong>
        <p>原声音轨已保留。可以在下方输入原片起止秒数粗剪，或在时间轴上试听。</p>
        {timeline.reference_script && <details><summary>参考脚本 · 未对齐原声</summary>{timeline.reference_script}</details>}
      </div>}
      {gaps.length > 0 && <div className="th-removed">
        <strong>已删原声 · {gaps.length} 段</strong>
        {gaps.map(gap => <div className="th-line" key={gap.src_in}>
          <button className="th-gap font-mono" onClick={() => select(gap)}><s>{label(gap)}</s></button>
          <button className="btn btn-sm" disabled={saving} onClick={() => trim(gap, true)}>一键恢复</button>
          <button className="btn btn-ghost btn-sm" onClick={() => audition(outputAt(spans, gap.src_in))}>试听此处</button>
        </div>)}
      </div>}
    </div>
    <div className="th-tools">
      <div className="th-line">
        <RangeFields range={selection} duration={duration} onChange={select} />
        <label className="th-toggle" title={selected.length ? '锁定选中词和对应真人画面' : '无词时锁定所在整段原声'}>
          <input type="checkbox" checked={fullyLocked} onChange={toggleLock}
            disabled={!valid || saving || !targets.size || (removed && !fullyLocked)} />
          锁定真人露脸{!selected.length && '（整段）'}
        </label>
      </div>
      {correction && <form className="th-line" onSubmit={e => {
        e.preventDefault();
        void apply(() => ({ words: [{ word_id: correction.id, display_text: correction.text }] }), () => setCorrection(null));
      }}>
        <input className="input" aria-label="显示文字" autoFocus maxLength={1000} value={correction.text}
          onChange={e => setCorrection({ ...correction, text: e.target.value })} />
        <button className="btn btn-sm btn-primary" disabled={saving}>保存显示文字</button>
        <button type="button" className="btn btn-sm" onClick={() => setCorrection(null)}>取消</button>
        <span>不改变原声和时间</span>
      </form>}
      <div className="th-line">
        <button className="btn btn-sm" disabled={!valid || selected.length !== 1 || saving} title="先选择单个词"
          onClick={() => setCorrection({ id: selected[0].word_id, text: selected[0].display_text })}>仅改错字</button>
        <button className={'btn btn-sm ' + (removed ? 'btn-primary' : 'btn-danger')} data-testid="th-trim"
          disabled={!valid || saving} onClick={() => trim(selection, removed)}>
          <Scissors size={15} />{removed ? '一键恢复' : '删这段原声'}
        </button>
        <button className="btn btn-sm" onClick={() => audition(nearestCut ?? selectedStart)}
          disabled={!valid || saving} title="试听拼接效果 · 最近剪口前后各 1.2 秒">
          <Headphones size={15} />切口前后连听
        </button>
        <button className="btn btn-sm btn-primary" data-testid="th-broll" disabled={!valid || saving}
          onClick={() => setDrawer(true)}>插入同场实拍 B-roll</button>
      </div>
    </div>
    {drawer && <BrollDrawer timeline={timeline} selection={selection} saving={saving}
      onClose={() => setDrawer(false)} onToast={onToast} onCommit={onCommit} />}
  </section>;
});
