import type { KeepSpan, SourceInstance, SourceInterval, TimelineSpec } from '../types';

export function liveSource(spec?: TimelineSpec | null): boolean {
  return !!spec && spec.base_mode !== 'voice_beats' && !!(spec.aroll_source || spec.aroll_sources?.length);
}
export function multi(spec: TimelineSpec): spec is TimelineSpec & { aroll_sources: SourceInstance[] } {
  return spec.timeline_version === 2 && !!spec.aroll_sources?.length;
}
export function checkedTimeline(spec: TimelineSpec) {
  if (!spec || typeof spec.project_id !== 'string' || !Number.isSafeInteger(spec.revision)) throw Error('工程响应缺少版本');
  if (spec.timeline_version !== undefined && ![1,2].includes(spec.timeline_version))
    throw Error('此工程需要更新的工作台，请升级客户端');
  if (spec.timeline_version === 2 || spec.aroll_sources?.length) {
    if (!multi(spec) || !spec.dialogue_key || !spec.dialogue_url || !Array.isArray(spec.caption_pages) ||
      !Array.isArray(spec.widget_windows) || !Array.isArray(spec.widgets) || !Array.isArray(spec.mapped_words) ||
      !Array.isArray(spec.render_segments) || !Array.isArray(spec.cut_boundaries)) throw Error('多源工程缺少编译结果，请同步 2.1 引擎');
    const ids = new Set(spec.aroll_sources.map(s => s.source_id));
    if (ids.size !== spec.aroll_sources.length || spec.aroll_sources.some(s=>!s.source_id || !s.clip_id || !Number.isFinite(s.duration)) ||
      [...spec.keep_spans,...spec.words,...spec.render_segments.filter(s=>s.track==='aroll')].some(s=>!s.source_id||!ids.has(s.source_id)))
      throw Error('多源工程存在无效的原片实例');
  }
  return spec;
}
export const samples = (t: number) => Math.round(t*48000);
export const seconds = (t: number) => samples(t)/48000;
export const outputBoundary = (s:number) => Math.floor((s+800)/1600);

export function projectTime(spec:TimelineSpec, source:string, time:number) {
  const t = samples(time);
  const parts = spec.render_segments.filter(r=>r.track==='aroll' && r.source_id===source);
  for (const segment of parts) {
    const start=samples(segment.src_in);
    const span=spec.keep_spans.find(s=>s.span_id===segment.span_id);
    if (t <= start) return segment.out_start_f/30;
    if (t < samples(span?.src_out ?? segment.src_in + segment.duration))
      return Math.min(segment.out_end_f/30, segment.out_start_f/30 + (t-start)/48000);
  }
  if (parts.length) return parts[parts.length-1].out_end_f/30;
  const ids=spec.aroll_sources?.map(s=>s.source_id) ?? [];
  const next=spec.render_segments.find(s=>s.track==='aroll' && s.source_id && ids.indexOf(s.source_id)>ids.indexOf(source));
  return next ? next.out_start_f/30 : spec.duration;
}
export function remapTime(previous:TimelineSpec|null, spec:TimelineSpec|null, seconds:number) {
  if (!spec || previous?.project_id!==spec.project_id) return 0;
  const frame = Math.floor(seconds*30);
  const old=previous.render_segments.find(s=>s.track==='aroll' && s.out_start_f<=frame && frame<s.out_end_f);
  if (!old?.source_id || !multi(spec)) return Math.min(seconds, spec.duration);
  return projectTime(spec, old.source_id, old.src_in + seconds-old.out_start_f/30);
}
export function splitSelection(sources: SourceInstance[], a:SourceInterval, b:SourceInterval):SourceInterval[] {
  let i=sources.findIndex(s=>s.source_id===a.source_id), j=sources.findIndex(s=>s.source_id===b.source_id);
  if(i<0||j<0) throw Error('选区来源已变更');
  if(i>j || i===j && a.src_in>b.src_in) { [a,b]=[b,a]; [i,j]=[j,i]; }
  return sources.slice(i,j+1).map((s,k)=>({source_id:s.source_id,src_in:k?0:a.src_in,src_out:i+k===j?b.src_out:s.duration}));
}
export function validateSpans(spans:KeepSpan[]) {
  if (!spans.length) throw Error('请至少保留一段原声');
  let total=0;
  for (const span of spans) {
    const next=total+samples(span.src_out)-samples(span.src_in);
    if (outputBoundary(next)<=outputBoundary(total)) throw Error('选区会留下零帧片段，请调整边界');
    total=next;
  }
  return spans;
}
