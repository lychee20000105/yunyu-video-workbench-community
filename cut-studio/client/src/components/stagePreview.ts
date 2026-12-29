import type { ClipItem, CompiledVisualSegment, SubtitleStyleCode, TimelineSpec, VisualCut, WidgetAnimation } from '../types';

const FPS = 30;
const WINDOW = 6;
type Shot = Omit<CompiledVisualSegment, 'duration' | 'track'> & {
  track: 'aroll' | 'broll' | 'beat';
  cut?: VisualCut;
};

export function previewShots(spec: TimelineSpec, hiddenPackaging: boolean): Shot[] {
  if (spec.aroll_source || spec.aroll_sources?.length) {
    // Flatten only for display. A cover that spans two cuts stays one continuous shot.
    const base = spec.render_segments.filter(s => s.track === 'aroll');
    if (hiddenPackaging) return base;
    const upper = spec.render_segments.filter(s => s.track === 'broll');
    const visible: Shot[] = [...upper];
    let i = 0;
    for (const shot of base) {
      const slice = (start: number, end: number) => {
        if (start < end) visible.push({
          ...shot, out_start_f: start, out_end_f: end,
          src_in: shot.src_in + (start - shot.out_start_f) / FPS,
        });
      };
      let cursor = shot.out_start_f;
      while (i < upper.length && upper[i].out_start_f < shot.out_end_f) {
        const cover = upper[i];
        slice(cursor, cover.out_start_f);
        cursor = Math.max(cursor, cover.out_end_f);
        if (cursor > shot.out_end_f) break;
        i++;
      }
      slice(cursor, shot.out_end_f);
    }
    return visible.sort((a, b) => a.out_start_f - b.out_start_f);
  }

  // Legacy recordings without an A-roll source still use beat-relative cuts.
  return spec.beats.flatMap(beat => {
    const cuts = beat.cuts.length ? beat.cuts : beat.aroll_clip ? [beat.aroll_clip] : [];
    const net = cuts.reduce((n, cut) => n + cut.duration, 0);
    let elapsed = 0;
    return cuts.map((cut): Shot => {
      const start = beat.start_sec + beat.duration * elapsed / net;
      elapsed += cut.duration;
      return {
        track: 'beat', clip_id: cut.clip_id, cut, span_id: null, cover_id: null,
        out_start_f: Math.round(start * FPS),
        out_end_f: Math.round((beat.start_sec + beat.duration * elapsed / net) * FPS),
        src_in: cut.source_in, framing: cut.framing, camera_motion: cut.camera_motion,
      };
    });
  });
}

export function atFrame<T extends { out_start_f: number; out_end_f: number }>(items: T[], frame: number): T | undefined {
  let lo = 0, hi = items.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (items[mid].out_end_f <= frame) lo = mid + 1;
    else hi = mid;
  }
  const item = items[lo];
  return item && item.out_start_f <= frame ? item : undefined;
}

export interface VideoPoint {
  key: string;
  clipId: string;
  windowIndex: number;
  offset: number;
}

function videoPoint(shot: Shot | undefined, frame: number, clips: Record<string, ClipItem>): VideoPoint | null {
  if (!shot) return null;
  const clip = clips[shot.clip_id];
  if (shot.track === 'beat' && clip?.media_type !== 'video') return null;
  const seconds = shot.src_in + (frame - shot.out_start_f) / FPS;
  // Legacy cuts may be longer than the source. Hold the final frame like tpad.
  const src = shot.track === 'beat' && clip.duration > 0
    ? Math.min(seconds, Math.max(0, clip.duration - 1 / FPS)) : seconds;
  const windowIndex = Math.floor((src + 1e-9) / WINDOW);
  return {
    key: [shot.source_id,shot.clip_id, shot.out_start_f, shot.src_in, windowIndex].join(':'),
    clipId: shot.clip_id, windowIndex, offset: Math.max(0, src - WINDOW * windowIndex),
  };
}

export function previewAt(shots: Shot[], frame: number, clips: Record<string, ClipItem>) {
  const shot = atFrame(shots, frame);
  const current = videoPoint(shot, frame, clips);
  let next: VideoPoint | null = null;
  if (shot) {
    let boundary = shot.out_end_f;
    if (current) {
      const seconds = WINDOW * (current.windowIndex + 1) - shot.src_in;
      const windowEnd = shot.out_start_f + Math.ceil(seconds * FPS - 1e-8);
      if (frame < windowEnd) boundary = Math.min(boundary, windowEnd);
    }
    if (boundary - frame <= 2 * FPS) {
      const point = videoPoint(atFrame(shots, boundary), boundary, clips);
      if (point?.key !== current?.key) next = point;
    }
  }
  return { shot, current, next };
}

export function shotStyle(shot: Shot, frame: number, clip?: ClipItem) {
  const isBase = shot.track === 'aroll';
  const frames = Math.max(1, shot.out_end_f - shot.out_start_f - 1);
  const elapsed = frame - shot.out_start_f;
  const phase = elapsed / frames;
  const zoom = {
    none: 1,
    punch_in: isBase ? 1.10 : 1 + 0.22 * Math.min(1, elapsed / Math.min(7, frames)),
    gentle_push: 1 + 0.075 * phase,
    kenburns_in: 1 + 0.17 * phase,
    kenburns_out: 1.17 - 0.17 * phase,
  }[shot.camera_motion];
  const ratio = clip?.height ? (clip.width / clip.height) * (16 / 9) : 1;
  const width = Math.max(1, ratio) * (isBase ? zoom : 1);
  const subject = clip?.subject_x ?? 0.5;
  const x = width > 1 ? Math.max(0, Math.min(1, (width * subject - 0.5) / (width - 1))) : 0.5;
  const origin = isBase ? x : shot.camera_motion.startsWith('kenburns') ? 0.48 + 0.12 * phase : 0.5;
  return {
    objectFit: shot.framing === 'blur_pad' ? 'contain' as const : 'cover' as const,
    objectPosition: shot.framing === 'blur_pad' ? 'center' : `${x * 100}% ${isBase ? 28 : 50}%`,
    transform: `scale(${zoom})`,
    transformOrigin: `${origin * 100}% ${isBase ? 28 : 50}%`,
  };
}

// Match the frame-based entrance and exit in renderer._widget_frames, even on seek.
export function widgetPose(animation: WidgetAnimation, frame: number, length: number) {
  const leave = Math.min(6, Math.floor(length / 3));
  const enter = Math.max(1, Math.min(10, length - leave - 1));
  const w = Math.min(1, frame / enter) - 1;
  const spring = 2.70158 * w ** 3 + 1.70158 * w ** 2;
  const fade = animation === 'slide_up' || animation === 'type_pill';
  let zoom = { pop_card: 1 + 0.35 * spring, fan_stack: 1 + 0.28 * spring,
    type_pill: 1 + 0.14 * w ** 3, slide_up: 1 }[animation];
  const rise = Math.round((-w) ** 3 * { pop_card: 0, fan_stack: 24, type_pill: 12, slide_up: 64 }[animation]);
  let opacity = fade ? Math.min(1, (frame + 1) / Math.min(5, enter + 1)) : 1;
  if (frame >= length - leave) {
    const t = (frame - length + leave + 1) / (leave + 1);
    const eased = t * t * (3 - 2 * t);
    zoom *= 1 - 0.055 * eased;
    opacity *= 1 - eased;
  }
  return { zoom, rise, opacity };
}

interface Phrase { emphasized?:boolean; scale?:number; text: string; start: number; end: number }
interface Page {
  out_start_f: number;
  out_end_f: number;
  tier: SubtitleStyleCode;
  phrases: Phrase[];
}

const spoken = /[\p{L}\p{N}_]/u;
function letters(text: string) {
  return [...text].filter(c => spoken.test(c)).length;
}

// Mirror the ASS grouping rules so highlights survive deleted words, pauses and punctuation.
function phrases(tokens: Phrase[]) {
  const groups: Phrase[] = [];
  for (const token of tokens) {
    if (!token.text) continue;
    const prev = groups.at(-1);
    const size = prev ? letters(prev.text) : 0;
    if (!prev || (size >= 2 && spoken.test(token.text) &&
        (size >= 4 || /[，。！、？,!?]$/.test(prev.text) || token.start - prev.end >= 0.25 * FPS))) {
      groups.push({ ...token });
    } else {
      prev.text += token.text;
      prev.end = Math.max(prev.end, token.end);
    }
  }
  const prev = groups.at(-2), final = groups.at(-1);
  if (prev && final && letters(final.text) < 2) {
    prev.text += final.text;
    prev.end = final.end;
    groups.pop();
  }
  return groups;
}

export function captionPages(spec: TimelineSpec): Page[] {
  if (spec.aroll_sources?.length || (spec.aroll_source && spec.caption_pages)) {
    const words = new Map(spec.mapped_words.map(w=>[w.word_id,w]));
    return (spec.caption_pages ?? []).map(page=>{
      const tokens=page.word_ids.flatMap(id=>{
        const w=words.get(id);
        return w?[{text:w.display_text, start:w.out_start_f,end:w.out_end_f,emphasized:!!w.emphasis,scale:page.scale}]:[];
      });
      return {out_start_f:page.out_start_f,out_end_f:page.out_end_f,tier:'01',
        phrases:spec.aroll_sources?.length?tokens:phrases(tokens)};
    });
  }
  if (!spec.aroll_source) return spec.beats.map(b => {
    const start = b.start_sec * FPS;
    const end = start + b.audio_duration * FPS;
    const groups = phrases((b.words ?? []).filter(w => w.src_in < b.audio_duration)
      .map(w => ({ text: w.display_text, start: start + w.src_in * FPS, end: start + w.src_out * FPS })));
    return { out_start_f: start, out_end_f: end, tier: b.subtitle_style,
      phrases: groups.length ? groups : [{ text: b.text, start: end, end }] };
  });
  const pages: Page[] = [];
  let page: Phrase[] = [], length = 0;
  const flush = () => {
    if (!page.length) return;
    pages.push({ out_start_f: page[0].start, out_end_f: page[page.length - 1].end, tier: '01', phrases: phrases(page) });
    page = [];
    length = 0;
  };
  for (const word of spec.mapped_words) {
    const text = word.display_text;
    if (!text) continue;
    const size = [...text].length;
    const prev = page.at(-1);
    if (prev && spoken.test(text) && (length + size > 16 || word.out_start_f - prev.end > 0.55 * FPS ||
        /[。！？!?]$/.test(prev.text))) flush();
    page.push({ text, start: word.out_start_f, end: word.out_end_f });
    length += size;
  }
  flush();
  return pages;
}
