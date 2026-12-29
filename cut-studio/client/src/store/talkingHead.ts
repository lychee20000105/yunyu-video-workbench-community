import {seconds,validateSpans} from './multi';
import type { BrollCover, KeepSpan, SourceInterval, TimelineSpec } from '../types';

export function coverInputs(covers: TimelineSpec['covers']): BrollCover[] {
  return covers.map(({ orphaned: _derived, ...input }) => input);
}

export function groupCovers({ covers, render_segments }: TimelineSpec) {
  const candidates = new Set(covers.filter(c => !c.orphaned).map(c => c.cover_id));
  const visible = render_segments.filter(s => s.track === 'broll' && s.cover_id && candidates.has(s.cover_id) &&
    s.out_start_f >= 0 && s.out_end_f > s.out_start_f);
  const ids = new Set(visible.map(s => s.cover_id));
  return {
    visible,
    active: covers.filter(c => ids.has(c.cover_id)),
    orphaned: covers.filter(c => !ids.has(c.cover_id)),
  };
}

export function outputAt(spans: KeepSpan[], source: number) {
  if (spans.some(s=>s.source_id)) throw Error('多源定位需要指定原片实例');
  let out = 0;
  for (const span of spans) {
    if (source <= span.src_in) break;
    out += Math.min(span.src_out, source) - span.src_in;
  }
  return out;
}

function validSpans(spans: KeepSpan[]) {
  if (!spans.length) throw new Error('请至少保留一段原声');
  if (spans.some(s=>s.source_id)) return validateSpans(spans);
  if (spans.some(s => s.src_out - s.src_in < 1 / 30 - 1e-8)) throw new Error('切口会留下不足一帧的片段，请调整范围');
  return spans;
}

// Work entirely in source seconds. Keep the original ID on the left or sole
// surviving piece, so unrelated locks and frame-independent anchors survive.
export function removeRange(spans: KeepSpan[], range: SourceInterval): KeepSpan[] {
  if (spans.some(s=>s.source_id) && !range.source_id) throw Error('选区未指定原片实例');
  const start = range.source_id ? seconds(range.src_in) : range.src_in;
  const end = range.source_id ? seconds(range.src_out) : range.src_out;
  if (!(end > start)) throw new Error('请先选择一段原声');
  return validSpans(spans.flatMap(span => {
    if (range.source_id && span.source_id !== range.source_id) return [span];
    if (span.src_out <= start || span.src_in >= end) return [span];
    const parts: KeepSpan[] = [];
    if (span.src_in < start) parts.push({ ...span, src_out: start });
    if (span.src_out > end) parts.push({ ...span, span_id: parts.length ? crypto.randomUUID() : span.span_id, src_in: end });
    return parts;
  }));
}

export function restoreRange(spans: KeepSpan[], range: SourceInterval, sourceOrder?:string[]): KeepSpan[] {
  if (spans.some(s=>s.source_id) && !range.source_id) throw Error('选区未指定原片实例');
  const id=range.source_id;
  if (id) {
    const order=sourceOrder ?? [...new Set(spans.flatMap(s=>s.source_id?[s.source_id]:[]))];
    if (!order.includes(id) || new Set(order).size!==order.length || spans.some(s=>!s.source_id||!order.includes(s.source_id)))
      throw Error('恢复时必须提供完整原片顺序');
    const same=spans.filter(s=>s.source_id===id);
    const start=seconds(range.src_in), end=seconds(range.src_out);
    if (!(end>start)) throw Error('恢复范围无效');
    const middle=same.filter(s=>s.src_out>=start && s.src_in<=end);
    const merged:KeepSpan={source_id:id,span_id:middle[0]?.span_id??crypto.randomUUID(),fade_ms:middle[0]?.fade_ms??10,
      src_in:Math.min(start,middle[0]?.src_in??Infinity),src_out:Math.max(end,middle.at(-1)?.src_out??0)};
    return validateSpans(order.flatMap(source=>source===id ?
      [...same.filter(s=>s.src_out<start),merged,...same.filter(s=>s.src_in>end)] :
      spans.filter(s=>s.source_id===source)));
  }
  const middle = spans.filter(s => s.src_out >= range.src_in && s.src_in <= range.src_out);
  const merged: KeepSpan = {
    span_id: middle[0]?.span_id ?? crypto.randomUUID(), fade_ms: middle[0]?.fade_ms ?? 10,
    src_in: Math.min(range.src_in, middle[0]?.src_in ?? Infinity),
    src_out: Math.max(range.src_out, middle.at(-1)?.src_out ?? 0),
  };
  return validSpans([...spans.filter(s => s.src_out < range.src_in), merged, ...spans.filter(s => s.src_in > range.src_out)]);
}

export function deletedRanges(spans: KeepSpan[], duration: number) {
  const gaps: SourceInterval[] = [];
  let cursor = 0;
  for (const s of spans) {
    if (cursor < s.src_in) gaps.push({ src_in: cursor, src_out: s.src_in });
    cursor = s.src_out;
  }
  if (cursor < duration) gaps.push({ src_in: cursor, src_out: duration });
  return gaps;
}

export function overlaps(left: SourceInterval, right: SourceInterval) {
  return (left.source_id??null)===(right.source_id??null) && left.src_in < right.src_out && right.src_in < left.src_out;
}
