import { useEffect, useMemo, useRef, useState } from 'react';
import { Sparkle } from '@phosphor-icons/react';
import { api, ApiError, clipMediaUrl } from '../api';
import { coverInputs, removeRange } from '../store/talkingHead';
import type { NumberWarning, PlanResult, PlanSuggestion, ProjectPatch, SourceInterval, TimelineSpec } from '../types';
import './PlanReview.css';

interface Props {
  timeline: TimelineSpec;
  saving: boolean;
  onCommit: (patch: ProjectPatch) => Promise<TimelineSpec>;
  onToast: (message: string) => void;
  onReview: (suggestions: PlanSuggestion[], warnings: NumberWarning[]) => void;
  onSelect: (range: SourceInterval) => void;
}

interface Item {
  id: number;
  suggestion: PlanSuggestion;
  range: SourceInterval;
  summary: string;
}

interface Review {
  inputs: string;
  items: Item[];
  warnings: NumberWarning[];
  message: string;
}

function planInputs({ project_id, keep_spans, words }: TimelineSpec) {
  return JSON.stringify([project_id, keep_spans, words]);
}

const fallback = {
  limit: '规划内容超出限制，已切换到本地检查。',
  no_transcript: '没有可用转写，已保留原声。可确认单人录制后检查静音。',
  unavailable: '模型暂不可用，已在本地检查。请核对网络或默认模型端点。',
  invalid_response: '模型返回格式有误，已切换到本地检查。',
};

function makeReview(timeline: TimelineSpec, result: PlanResult): Review {
  if (timeline.project_id !== result.project_id || timeline.revision !== result.base_revision) {
    throw new Error('规划与当前工程版本不符，请重新生成建议。');
  }
  const words = timeline.mapped_words;
  const ids = new Map(words.map((w, i) => [w.word_id, i]));
  const items = result.suggestions.map((suggestion, id): Item => {
    if(!suggestion || !['silence','broll','retake'].includes(suggestion.kind))
      throw Error('收到未知包装建议，本轮建议已停用，请更新客户端');
    if (suggestion.kind === 'silence') {
      if(![suggestion.src_in,suggestion.src_out,suggestion.keep_sec].every(Number.isFinite) || suggestion.src_in>=suggestion.src_out)
        throw Error('静音建议缺少有效区间');
      const { src_in, src_out } = suggestion;
      return { id, suggestion, range: { src_in, src_out }, summary: `缩短静音 · 两侧共留 ${suggestion.keep_sec} 秒` };
    }
    const first = ids.get(suggestion.start_word_id), last = ids.get(suggestion.end_word_id);
    if (first == null || last == null || last < first) throw new Error('建议中的词已失效，请重新规划。');
    const range = { src_in: words[first].src_in, src_out: words[last].src_out };
    const text = words.slice(first, last + 1).map(w => w.display_text).join('');
    if(suggestion.kind==='broll' && (!suggestion.clip_id||!Number.isFinite(suggestion.duration)||!Number.isFinite(suggestion.broll_src_in)))
      throw Error('插镜信息不全，建议已停用');
    const label = suggestion.kind === 'retake' ? '重录待听' : `B-roll ${suggestion.duration.toFixed(1)} 秒`;
    return { id, suggestion, range, summary: `${label} · ${text}` };
  });
  return {
    inputs: planInputs(timeline), items, warnings: result.warnings,
    message: result.fallback_reason ? fallback[result.fallback_reason] :
      (result.mode === 'llm' ? 'AI 建议' : '本地检查'),
  };
}

function planPatch(timeline: TimelineSpec, items: Item[]): ProjectPatch {
  const patch: ProjectPatch = { base_revision: timeline.revision };
  let spans = timeline.keep_spans;
  for (const { range, suggestion } of items) {
    // Silence ranges already exclude both breathing margins.
    switch(suggestion.kind) {
      case 'silence': spans=removeRange(spans,range); break;
      case 'broll': break;
      case 'retake': throw Error('重录需要人工对听，不能加入自动操作');
      default: throw Error('未知建议，禁止自动操作');
    }
  }
  if (spans !== timeline.keep_spans) patch.keep_spans = spans;
  for (const { suggestion } of items) {
    if (suggestion.kind !== 'broll') continue;
    patch.covers ??= coverInputs(timeline.covers);
    const { kind: _kind, ...anchor } = suggestion;
    patch.covers.push({
      ...anchor, cover_id: crypto.randomUUID(), framing: 'smart_crop', camera_motion: 'none', audio_policy: 'mute',
    });
  }
  return patch;
}

export function PlanReview({ timeline, saving, onCommit, onToast, onReview, onSelect }: Props) {
  const [single, setSingle] = useState(false);
  const [review, setReview] = useState<Review | null>(null);
  const [checked, setChecked] = useState<number[]>([]);
  const [busy, setBusy] = useState<'planning' | 'applying' | null>(null);
  const [notice, setNotice] = useState('');
  const request = useRef<AbortController | null>(null);
  const inputs = useMemo(() => planInputs(timeline), [timeline.project_id, timeline.keep_spans, timeline.words]);
  const stale = review && review.inputs !== inputs;
  const disabled = saving || !!busy;

  const publish = (next: Review | null) => {
    setReview(next);
    setChecked(prev => prev.filter(id => next?.items.some(item => item.id === id)));
    onReview(next?.items.map(item => item.suggestion) ?? [], next?.warnings ?? []);
  };

  useEffect(() => () => request.current?.abort(), [inputs]);
  useEffect(() => {
    // Accepting a suggestion can change the spans while preserving the remaining suggestions.
    if (!stale || busy === 'applying') return;
    publish(null);
    setNotice('工程已修改，请重新生成建议。');
  }, [stale, busy]);

  const generate = async () => {
    if (disabled || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy('planning');
    setNotice('');
    try {
      const result = await api.planTalkingHead(timeline.project_id,
        { base_revision: timeline.revision, single_speaker: single }, controller.signal);
      if (controller.signal.aborted) return;
      const next = makeReview(timeline, result);
      setChecked([]);
      publish(next);
    } catch (err) {
      if (controller.signal.aborted) return;
      const message = err instanceof ApiError && err.status === 409 ? '工程版本已更新，请刷新工程后重新规划。' :
        err instanceof ApiError ? err.message :
        err instanceof Error && err.name === 'TimeoutError' ? '规划超过 30 秒，已停止等待。可以继续本地粗剪。' :
        err instanceof TypeError ? '无法连接规划服务，请检查网络。可以继续本地粗剪。' : String(err);
      setNotice(message);
      onToast(message);
    } finally {
      request.current = null;
      setBusy(null);
    }
  };

  const apply = async (items: Item[]) => {
    if (!review || stale || disabled || !items.length) return;
    setBusy('applying');
    try {
      const spec = await onCommit(planPatch(timeline, items));
      if(spec.revision!==timeline.revision+1) throw Error('版本异常');
      publish(null);
      onToast(`已采纳 ${items.length} 条建议，可撤销`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return <section className="th-plan" aria-label="口播包装建议">
    <div className="th-line">
      <button type="button" className="btn btn-sm btn-soft-amber" data-testid="th-plan" disabled={disabled}
        onClick={() => void generate()}><Sparkle size={15} weight="fill" />
        {busy === 'planning' ? '正在规划…' : 'AI 一键生成包装建议'}
      </button>
      <label title="勾选后使用本机音频检测长静音">
        <input type="checkbox" data-testid="th-single-speaker" disabled={disabled} checked={single}
          onChange={e => setSingle(e.currentTarget.checked)} />
        确认单人录制，检查静音
      </label>
      {review && !stale && !!review.items.length &&
        <button type="button" className="btn btn-sm btn-primary" data-testid="th-plan-apply"
          disabled={disabled || !checked.length} onClick={() => void apply(review.items.filter(item => checked.includes(item.id)))}>
          一键应用选中建议（{checked.length}）
        </button>}
    </div>
    {notice && <div role="status">{notice}</div>}
    {review && !stale && <>
      <div role="status">{review.message} · {review.items.length ? `${review.items.length} 条待审核，点击内容定位原声` : '暂无待采纳建议'}
        {!!review.warnings.length && <strong> · 数字冲突 {review.warnings.length} 处，请在下方复核</strong>}
      </div>
      <div className="th-plan-list">
        {review.items.map(item => {
          const { id, suggestion, range, summary } = item;
          return <div key={id} className="th-plan-item" data-testid={'th-suggestion-' + suggestion.kind}>
            <input type="checkbox" aria-label={'选择' + summary} checked={checked.includes(id)} disabled={disabled||suggestion.kind==='retake'}
              onChange={e => setChecked(e.currentTarget.checked ? [...checked, id] : checked.filter(n => n !== id))} />
            {suggestion.kind === 'broll' && <img src={clipMediaUrl(suggestion.clip_id)} alt="候选镜头" loading="lazy" />}
            <button className="th-plan-locate" title={summary} onClick={() => onSelect(range)}>
              <span className="font-mono">{range.src_in.toFixed(2)}–{range.src_out.toFixed(2)}s</span> {summary}
            </button>
            <button className="btn btn-sm" disabled={disabled||suggestion.kind==='retake'} onClick={() => void apply([item])}>采纳</button>
            <button className="btn btn-sm btn-ghost" disabled={disabled}
              onClick={() => publish({ ...review, items: review.items.filter(other => other !== item) })}>忽略</button>
          </div>;
        })}
      </div>
    </>}
  </section>;
}
