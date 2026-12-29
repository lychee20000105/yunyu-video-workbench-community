import { useEffect, useRef, useState } from 'react';
import { UserCircle, X } from '@phosphor-icons/react';
import {scope, stamp} from '../store/scope';
import {projectTime,samples,outputBoundary} from '../store/multi';
import { api, requestJson,ApiError, clipMediaUrl } from '../api';
import { outputFrame, protectedOverlap } from '../store/coverGuard';
import { coverInputs, groupCovers, outputAt } from '../store/talkingHead';
import type { BrollCover, ClipItem, ProjectPatch, SourceInterval, TimelineSpec } from '../types';
import '../styles/brollDrawer.css';

interface Props {
  timeline: TimelineSpec;
  selection: SourceInterval;
  saving: boolean;
  onCommit: (patch: ProjectPatch) => Promise<TimelineSpec>;
  onClose: () => void;
  onToast: (message: string) => void;
}

const seconds = (v: number) => v.toFixed(2) + 's';
const fileName = (clip: ClipItem) => clip.relative_path.split('/').pop() || clip.id;

function eligible(clip: ClipItem, source: ClipItem, event: string) {
  return clip.media_type === 'video' && clip.media_role === 'broll_video' && clip.usable && clip.online &&
    (!('enabled' in clip) || clip.enabled) && !('detached' in clip && clip.detached) &&
    !('hidden' in clip && clip.hidden) &&
    clip.file_id !== source.file_id && clip.out_sec - clip.in_sec >= 1.5 &&
    clip.event_id === event && clip.publish_consent === 'approved' &&
    (!clip.file_event_id || clip.file_event_id === event) &&
    (!clip.contains_minor || clip.minor_guardian_consent === 'approved');
}

type Item={clip:ClipItem;reasons:string[]};
type Candidates={items:Item[];next_cursor:string|null;current_reason?:string};
async function candidates(timeline:TimelineSpec, anchor:SourceInterval, cursor:string|null, current:string|undefined, signal:AbortSignal) {
  if (!scope.id) {
    // Pre-2.1 server only. Keep legacy single-source browsing bounded to one page.
    if(!timeline.aroll_source)throw Error('多源工程需要 2.1 引擎');
    const [source]=await api.clipsById([timeline.aroll_source.clip_id]);
    const offset=Number(cursor??0);
    const rows=await api.listClips({media_role:'broll_video',usable:true,offset,limit:50});
    const matches=rows.filter(c=>eligible(c,source,timeline.event_id??''));
    const page:Candidates={items:matches.slice(0,5).map(clip=>({clip,reasons:['同场已登记']})),
      next_cursor:matches.length>5?String(offset+rows.indexOf(matches[5])):rows.length===50?String(offset+50):null};
    return page;
  }
  const query=new URLSearchParams({revision:String(timeline.revision),src_in:String(anchor.src_in),
    duration:String(Math.min(4,Math.max(1.5,anchor.src_out-anchor.src_in))),limit:'5'});
  if(anchor.source_id)query.set('source_id',anchor.source_id);
  if(cursor)query.set('cursor',cursor);
  if(current)query.set('current_clip_id',current);
  const page=await requestJson<Candidates>('/api/projects/'+encodeURIComponent(timeline.project_id)+'/broll-candidates?'+query,
    undefined,undefined,signal);
  if(!Array.isArray(page.items)||page.items.some(i=>!i.clip?.id||!Array.isArray(i.reasons)))throw Error('候选响应缺少依据');
  return page;
}
function timeAt(timeline:TimelineSpec, source:string|null|undefined, t:number){
  return source ? projectTime(timeline,source,t) : outputAt(timeline.keep_spans,t);
}

function sourceEnd(timeline: TimelineSpec, output: number,source?:string|null) {
  if (source) {
    const frame=Math.floor(output*30);
    const segment=timeline.render_segments.find(s=>s.track==='aroll'&&s.source_id===source&&frame>=s.out_start_f&&frame<s.out_end_f);
    return segment?segment.src_in+output-segment.out_start_f/30:timeline.aroll_sources?.find(s=>s.source_id===source)?.duration??0;
  }
  for (const span of timeline.keep_spans) {
    const length = span.src_out - span.src_in;
    if (length >= output - 1e-8) return Math.min(span.src_out, span.src_in + output);
    output -= length;
  }
  return timeline.keep_spans.at(-1)?.src_out ?? 0;
}

function initialRange(timeline: TimelineSpec, selection: SourceInterval, cover?: BrollCover) {
  if (!cover || cover.anchor_kind === 'cut_boundary') return selection;
  const token = (id?: string | null) => timeline.words.find(w => w.word_id === id);
  const src_in = cover.src_in ?? token(cover.start_word_id)?.src_in ?? selection.src_in;
  const source_id=cover.source_id ?? token(cover.start_word_id)?.source_id ?? selection.source_id;
  const src_out = cover.duration != null
    ? sourceEnd(timeline, timeAt(timeline,source_id,src_in) + cover.duration,source_id)
    : cover.src_out ?? token(cover.end_word_id)?.src_out ?? selection.src_out;
  return { source_id,src_in, src_out };
}

function SecondsField({ label, id, value, onChange }: {
  label: string; id: string; value: number; onChange: (value: number) => void;
}) {
  return <label>{label}
    <input type="number" min={0} step="0.01" className="input" data-testid={id}
      value={Number.isFinite(value) ? value : ''}
      onChange={e => onChange(e.currentTarget.valueAsNumber)} />
  </label>;
}

function CoverEditor({ timeline, selection, onApply, existing, busy }: {
  timeline: TimelineSpec; selection: SourceInterval; existing?: BrollCover;
  onApply: (cover: BrollCover | null) => void; busy: boolean;
}) {
  const { cut_boundaries: cuts } = timeline;
  const [cursor,setCursor]=useState<string|null>(null);
  const [next,setNext]=useState<string|null>(null);
  const [reasons,setReasons]=useState<Record<string,string>>({});
  const [invalid,setInvalid]=useState('');
  const event = timeline.event_id || '';
  const [clips, setClips] = useState<ClipItem[]>([]);
  const [expanded, setExpanded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [retry, setRetry] = useState(0);
  const [clipId, setClipId] = useState(existing?.clip_id ?? '');
  const [sourceIn, setSourceIn] = useState(existing?.broll_src_in ?? 0);
  const [initial] = useState(() => initialRange(timeline, selection, existing));
  const [range, setRange] = useState(initial);
  const [crossCut, setCrossCut] = useState(existing?.anchor_kind === 'cut_boundary');
  const [boundary, setBoundary] = useState(() => {
    const at = timeAt(timeline,selection.source_id,selection.src_in) * 30;
    const nearest = [...cuts].sort((a, b) => Math.abs(a.out_f - at) - Math.abs(b.out_f - at))[0];
    return existing?.cut_boundary_id ?? nearest?.cut_boundary_id ?? '';
  });
  const [advance, setAdvance] = useState(existing?.offset_before_cut ?? 0.3);
  const [crossDuration, setCrossDuration] = useState(crossCut ? existing?.duration ?? 1.5 : 1.5);

  useEffect(() => {
    if (!event) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setLoadError('');
    const start=performance.now();
    // Defer one microtask so StrictMode's discarded mount does not start a second query.
    void Promise.resolve().then(()=>{
      signal.throwIfAborted();
      return candidates(timeline,initial,cursor,existing?.clip_id,signal);
    }).then(result=>{
      if(signal.aborted)return;
      const items=result.items.map(i=>i.clip);
      setNext(result.next_cursor);setInvalid(result.current_reason??'');
      setReasons(prev=>({...prev,...Object.fromEntries(result.items.map(i=>[i.clip.id,i.reasons.join(' · ')]))}));
      setClips(previous=>cursor?[...previous,...items]:items);
      if(!cursor) stamp('candidates',start);
    })
      .catch(error => { if (!signal.aborted) setLoadError(String(error)); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [timeline.project_id,timeline.revision,event,existing?.clip_id,retry,cursor,initial]);

  const clip = clips.find(c => c.id === clipId);
  const preview = clips.slice(0, 5);
  if (clip && !preview.includes(clip)) preview[4] = clip;
  const cut = cuts.find(c => c.cut_boundary_id === boundary);
  const cutTime = cut?.out_sample != null ? cut.out_sample / 48000 : (cut?.out_f ?? 0) / 30;
  const start = crossCut ? cutTime - advance : timeAt(timeline,range.source_id,range.src_in);
  const end = crossCut ? start + crossDuration : timeAt(timeline,range.source_id,range.src_out);
  const frame=timeline.aroll_sources?.length?(t:number)=>outputBoundary(samples(t)):outputFrame;
  const frames = frame(end) - frame(start);
  const max = timeline.aroll_sources?.find(s=>s.source_id===range.source_id)?.duration??timeline.aroll_source?.duration??0;
  const problem = !clipId ? ''
    : !clip ? (loading ? '' : invalid || '这个镜头已离线或缺少同场授权，请更换或移除。')
    : crossCut && (!cut || !(advance > 0 && advance <= 4 && crossDuration > advance)
      || frame(start) >= cut.out_f || frame(end) <= cut.out_f
      || start < 0 || end > timeline.duration + 1e-8) ? '请选择有效剪口，覆盖须跨过剪点且在成片内。提前量最多 4 秒。'
    : !crossCut && !(range.src_in >= 0 && range.src_out <= max && range.src_out > range.src_in)
      ? '请在原片范围内设置起止时间。'
    : !(frames > 0) ? '这段原声已删除或不足一帧，请调整起止位置。'
    : timeline.aroll_sources?.length && protectedOverlap(timeline.mapped_words, frame(start), frame(end))
      ? '插镜与受保护的原话相交，请调整位置或时长。'
    : !(sourceIn >= clip.in_sec && sourceIn + frames / 30 <= clip.out_sec + 1e-6)
      ? `镜头可用范围 ${seconds(clip.in_sec)} – ${seconds(clip.out_sec)}，请缩短覆盖或调整镜头入点。` : '';

  function choose(item: ClipItem) {
    setClipId(item.id);
    setSourceIn(item.in_sec);
    const available = Math.floor((item.out_sec - item.in_sec) * 30) / 30;
    if (!crossCut && end - start > available) {
      setRange({ ...range, src_out: sourceEnd(timeline, start + available,range.source_id) });
    }
  }

  function apply() {
    if (!clip || problem) return;
    const unchanged = range.src_in === initial.src_in && range.src_out === initial.src_out;
    const retainAnchor = unchanged && existing?.anchor_kind === 'semantic_words';
    // A source interval may include removed audio. Restoring it must not pull
    // additional B-roll from beyond the range that the user picked.
    const fixedDuration = range.src_out - range.src_in > end - start + 1e-8 ? end - start : undefined;
    onApply({
      source_id:crossCut?undefined:range.source_id,
      cover_id: existing?.cover_id ?? crypto.randomUUID(),
      clip_id: clip.id, broll_src_in: sourceIn, audio_policy: 'mute',
      framing: existing?.framing ?? 'smart_crop', camera_motion: existing?.camera_motion ?? 'none',
      ...(crossCut
        ? { anchor_kind: 'cut_boundary', cut_boundary_id: boundary, offset_before_cut: advance, duration: crossDuration }
        : retainAnchor ? {
            anchor_kind: existing.anchor_kind, start_word_id: existing.start_word_id, end_word_id: existing.end_word_id,
            src_in: existing.src_in, src_out: existing.src_out, duration: existing.duration ?? fixedDuration,
          } : { anchor_kind: 'semantic_words', src_in: range.src_in, src_out: range.src_out, duration: fixedDuration }),
    });
  }

  return <>
    <div className="br-options">
      <button type="button" aria-pressed={!clipId} disabled={busy} data-testid="broll-keep"
        onClick={() => setClipId('')}>
        <UserCircle size={30} weight="duotone" />保留真人（不插镜）
      </button>
      {(expanded ? clips : preview).map(item => <button key={item.id} type="button" aria-pressed={item.id === clipId} disabled={busy}
        title={item.relative_path} data-testid={'broll-candidate-' + item.id} onClick={() => choose(item)}>
        <img alt="" loading="lazy" src={clipMediaUrl(item.id)} />
        <strong>{fileName(item)}</strong>
        <small title={reasons[item.id]}>{reasons[item.id]}</small>
        <small>{seconds(item.in_sec)} – {seconds(item.out_sec)}</small>
      </button>)}
    </div>
    {next&&<button className="btn btn-sm" disabled={loading||busy} onClick={()=>{setExpanded(true);setCursor(next);}}>下一页</button>}
    {clips.length > 5 && <button type="button" className="btn btn-sm" data-testid="broll-expand"
      aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? '收起同场镜头' : `展开全部同场镜头（共 ${clips.length} 条）`}
    </button>}
    {loading ? <p role="status">正在核对同场镜头及授权…</p> : loadError ? <p role="alert">
      {loadError} <button className="btn btn-sm" onClick={() => setRetry(r => r + 1)}>重试</button>
    </p> : !clips.length && <p>暂无符合条件的同场视频。请在素材库登记相同事件 ID 和公开发布许可，检查原片在线、镜头可用且至少有 1.5 秒。</p>}
    <label className="br-mode">
      <input type="checkbox" checked={crossCut} disabled={busy || !cuts.length}
        data-testid="broll-cross-cut" onChange={e => setCrossCut(e.target.checked)} />
      跨剪点遮丑模式{!cuts.length && '（当前没有剪口）'}
    </label>
    {crossCut && <select className="select" aria-label="选择剪口" value={boundary} data-testid="broll-boundary"
      disabled={busy} onChange={e => setBoundary(e.target.value)}>
      {cuts.map(c => <option key={c.cut_boundary_id} value={c.cut_boundary_id}>
        成片 {seconds(c.out_f / 30)} · 原片 {seconds(c.left_src_out)} → {seconds(c.right_src_in)}
      </option>)}
    </select>}
    <fieldset className="br-fields" disabled={busy}>
      {crossCut ? <>
        <SecondsField label="剪点前进入（秒）" id="broll-advance" value={advance} onChange={setAdvance} />
        <SecondsField label="覆盖时长（秒）" id="broll-duration" value={crossDuration} onChange={setCrossDuration} />
      </> : <>
        <SecondsField label="原片起点（秒）" id="broll-start" value={range.src_in}
          onChange={src_in => setRange({ ...range, src_in })} />
        <SecondsField label="原片终点（秒）" id="broll-end" value={range.src_out}
          onChange={src_out => setRange({ ...range, src_out })} />
      </>}
      {clip && <SecondsField label="镜头入点（秒）" id="broll-source-in" value={sourceIn} onChange={setSourceIn} />}
    </fieldset>
    {problem ? <p role="alert">{problem}</p> : clip && <p>覆盖成片 {seconds(start)} 至 {seconds(end)} · 仅替换画面，保留原声。</p>}
    <div className="br-actions">
      {existing && <button className="btn btn-danger" disabled={busy} data-testid="broll-remove"
        onClick={() => onApply(null)}>移除镜头</button>}
      <button className="btn btn-primary" disabled={busy || (!!clipId && (!clip || !!problem))}
        data-testid="broll-apply" onClick={() => clipId ? apply() : onApply(null)}>
        {clipId ? existing ? '更新覆盖' : '插入 B-roll' : existing ? '移除覆盖，保留真人' : '保留真人'}
      </button>
    </div>
  </>;
}

export function BrollDrawer({ timeline, selection, saving, onCommit, onClose, onToast }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [editing, setEditing] = useState('');
  const [eventId, setEventId] = useState('');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const busy = saving || pending;
  const { active, orphaned, visible } = groupCovers(timeline);
  const existing = active.find(cover => cover.cover_id === editing);

  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    return () => el?.close();
  }, []);

  async function commit(patch: ProjectPatch, cleaning = false) {
    if (busy) return;
    setPending(true);
    setError('');
    try {
      const saved = await onCommit(patch);
      if (cleaning) {
        onToast(`已清理 ${timeline.covers.length - saved.covers.length} 条失效覆盖`);
      } else if (patch.covers) {
        onToast(saved.covers.length < timeline.covers.length ? '已移除镜头，保留真人' : '已保存同场镜头覆盖');
        onClose();
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(err instanceof ApiError && err.code === 'CONSENT_VIOLATION'
        ? `${message}。请在素材库核对同场授权。` : message);
    } finally { setPending(false); }
  }

  function onApply(cover: BrollCover | null) {
    if (!cover && !existing) return onClose();
    const current = coverInputs(timeline.covers);
    const covers = !cover ? current.filter(c => c.cover_id !== editing)
      : existing ? current.map(c => c.cover_id === editing ? cover : c) : [...current, cover];
    void commit({ covers });
  }

  return <dialog ref={dialog} className="br-drawer" data-testid="broll-drawer" aria-labelledby="br-heading"
    onKeyDown={e => e.stopPropagation()} onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}>
    <header>
      <h2 className="font-serif" id="br-heading">插入同场实拍 B-roll</h2>
      <button className="btn btn-ghost btn-icon" disabled={busy} aria-label="关闭抽屉" onClick={onClose}><X size={16} /></button>
    </header>
    {orphaned.length > 0 && <section className="br-orphans th-orphans" aria-label="失效覆盖" data-testid="broll-orphans">
      <div>
        <strong>失效覆盖（{orphaned.length}）· 当前未展示</strong>
        <button className="btn btn-sm" disabled={busy} data-testid="broll-clear-orphans"
          onClick={() => void commit({ covers: coverInputs(active) }, true)}>一键清理</button>
      </div>
      {orphaned.map(c => <div key={c.cover_id}>
        <span title={c.cover_id}>{c.anchor_kind === 'cut_boundary' ? '跨剪点' : '语义覆盖'} · {c.clip_id} · 入点 {seconds(c.broll_src_in)}</span>
        <button className="btn btn-sm" disabled={busy} data-testid={'broll-remove-orphan-' + c.cover_id}
          onClick={() => void commit({ covers: coverInputs(timeline.covers.filter(item => item !== c)) }, true)}>移除</button>
      </div>)}
    </section>}
    {!timeline.event_id ? <>
      <p>先为工程绑定拍摄事件，再挑选已授权的同场镜头。</p>
      <input className="input" aria-label="拍摄事件 ID" placeholder="填写素材库中的拍摄事件 ID"
        maxLength={128} disabled={busy} value={eventId} onChange={e => setEventId(e.target.value)} />
      <button className="btn btn-primary" disabled={!eventId.trim() || busy}
        onClick={() => void commit({ event_id: eventId.trim() })}>绑定拍摄事件</button>
    </> : <>
      <p>拍摄事件 {timeline.event_id} · {timeline.allow_workspace_broll?'同场优先，允许已核实的普通空镜':'仅列出已授权且在线的同场镜头'}</p>
      {visible.length > 0 && <select className="select" aria-label="编辑覆盖" data-testid="broll-edit" value={editing}
        disabled={busy} onChange={e => { setEditing(e.target.value); setError(''); }}>
        <option value="">为选区新增覆盖</option>
        {visible.map((s, i) => <option value={s.cover_id || ''} key={s.cover_id}>
          调整镜头 {i + 1} · 成片 {seconds(s.out_start_f / 30)} – {seconds(s.out_end_f / 30)}
        </option>)}
      </select>}
      <CoverEditor key={editing} timeline={timeline} selection={selection} existing={existing} busy={busy} onApply={onApply} />
    </>}
    {error && <p role="alert">{error}</p>}
  </dialog>;
}
