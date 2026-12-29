import type { BrollCover, MappedWord, ProjectPatch, SourceInterval, TimelineSpec } from '../types';
import { outputAt, overlaps } from './talkingHead';

export function protectedOverlap(words: MappedWord[], startFrame: number, endFrame: number) {
  return words.find(w=>w.protected_flags.length>0 && w.out_start_f<endFrame && w.out_end_f>startFrame);
}

function roundEven(exact: number) {
  const base = Math.floor(exact);
  return exact - base === 0.5 ? base + base % 2 : Math.round(exact);
}

export function outputFrame(seconds: number) {
  return roundEven(Number(seconds.toFixed(9)) * 30);
}

// Preflight only. Rendering always uses the server's frame-quantized segments.
// In particular, moving a cut can move or reactivate a cover over a locked face.
export function checkCoverPlacement(spec: TimelineSpec, patch: ProjectPatch) {
  // New axes are validated against the recompiled frame table atomically by the service.
  if (spec.aroll_sources?.length) {
    for (const cover of patch.covers ?? []) {
      if (cover.anchor_kind==='semantic_words' && !cover.start_word_id &&
        !spec.aroll_sources.some(s=>s.source_id===cover.source_id)) throw Error('覆盖缺少有效原片实例');
    }
    return;
  }
  if (!patch.covers && !patch.keep_spans && !patch.user_locks) return;
  const spans = patch.keep_spans ?? spec.keep_spans;
  const covers = patch.covers ?? spec.covers;
  if (!covers.length) return;
  const words = new Map(spec.words.map(w => [w.word_id, w]));
  const frame = outputFrame;
  const total = frame(outputAt(spans, Infinity));
  const project = (s: SourceInterval) => ({
    start: frame(outputAt(spans, s.src_in)), end: frame(outputAt(spans, s.src_out)),
  });
  const face = [];
  for (const lock of patch.user_locks ?? spec.user_locks) {
    const range = lock.target_kind === 'word' ? words.get(lock.target_id)
      : lock.target_kind === 'keep_span' ? spans.find(s => s.span_id === lock.target_id) : null;
    if (range && spans.some(s => overlaps(s, range))) {
      const { start, end } = project(range);
      face.push({ start, end: Math.max(start + 1, end) });
    }
  }
  // A previously orphaned cover can reappear when the same cut is made
  // again. Match backend sample positions for preflight only, never for PATCH.
  const cuts = new Map<string, number>();
  for (let i = 1; i < spans.length; i++) {
    const left = spans[i - 1].src_out, right = spans[i].src_in;
    if (left >= right) continue;
    const existing = spec.cut_boundaries.find(c => c.left_src_out === left && c.right_src_in === right);
    const position=frame(outputAt(spans, left))/30;
    if (existing) cuts.set(existing.cut_boundary_id,position);
    // Match only returned legacy aliases. Never mint a seam identity in the client.
    for (const cover of covers) {
      const alias=cover.cut_boundary_id?.match(/^cut_(\d+)_(\d+)$/);
      if (alias && Number(alias[1])===roundEven(left*48000) && Number(alias[2])===roundEven(right*48000)) cuts.set(alias[0],position);
    }
  }
  const placement = (cover: BrollCover) => {
    if (cover.anchor_kind === 'cut_boundary') {
      const cut = cuts.get(cover.cut_boundary_id ?? '');
      if (cut == null) return;
      const start = cut - (cover.offset_before_cut ?? 0.3);
      return { start: frame(start), end: frame(start + (cover.duration ?? 0)) };
    }
    const src_in = cover.start_word_id ? words.get(cover.start_word_id)?.src_in : cover.src_in;
    const src_out = cover.end_word_id ? words.get(cover.end_word_id)?.src_out : cover.src_out;
    if (src_in == null || src_out == null || !spans.some(s => overlaps(s, { src_in, src_out }))) return;
    const start = outputAt(spans, src_in);
    return { start: frame(start), end: frame(cover.duration ? start + cover.duration : outputAt(spans, src_out)) };
  };
  const occupied: { start: number; end: number }[] = [];
  for (const cover of covers) {
    const range = placement(cover);
    if (!range || range.start < 0 || range.end > total || range.start >= range.end) {
      if (!spec.covers.some(c => c.cover_id === cover.cover_id)) throw new Error('覆盖超出保留画面，请缩短时长或调整锚点');
      continue;
    }
    if (face.some(f => range.start < f.end && f.start < range.end)) {
      throw new Error('此处已锁定真人露脸或已有覆盖，请先解锁或移除相交镜头');
    }
    occupied.push(range);
  }
  occupied.sort((a, b) => a.start - b.start);
  if (occupied.some((r, i) => i && r.start < occupied[i-1].end)) throw new Error('覆盖镜头不能重叠，请微调起止范围');
}
