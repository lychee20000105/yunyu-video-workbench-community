import {CustomerContext} from './WorkspaceMenu';
import {scope,stamp} from '../store/scope';
import { useContext,useEffect, useRef, useState } from 'react';
import { CheckCircle, MagnifyingGlass, VideoCamera, X } from '@phosphor-icons/react';
import { api, ApiError, clipMediaUrl, sourceTrackUrl, subscribeJob, extractJobMessage,extractJobProgressPercent } from '../api';
import type { ClipItem, TimelineSpec, JobSnapshot } from '../types';
import '../styles/talkingHeadWizard.css';

interface WizardProps {
  onClose: () => void;
  onEnterLibrary: () => void;
  onCreated: (spec: TimelineSpec) => void;
}

const PAGE_SIZE = 80;

function fileName(clip: ClipItem) {
  return clip.relative_path.split('/').pop() || clip.id;
}

function sourceIssue(clip: ClipItem, eventId: string, streamIndex: number) {
  if (clip.audio_streams && !clip.audio_streams.some(s => s.audio_stream_index === streamIndex && s.channels > 0)) {
    return '原片没有可用音轨，请选择带有现场原声的视频。';
  }
  if (clip.publish_consent === 'denied') return '这条素材已明确拒绝公开发布，请更换视频。';
  if (clip.contains_minor) {
    if (clip.publish_consent !== 'approved' || clip.minor_guardian_consent !== 'approved') {
      return '涉及未成年人，请先在素材库登记公开发布许可和监护人同意。';
    }
    if (!clip.event_id || clip.event_id !== eventId) return '涉及未成年人，请在素材库登记与工程一致的拍摄事件。';
  }
  return '';
}

function TrackPreview({clip,track}:{clip:ClipItem;track:number}) {
  const image=useRef<HTMLVideoElement>(null);
  const [error,setError]=useState('');
  const [generation,retry]=useState(0);
  // The stream-specific waveform is the only audible clock. The picture may
  // still be unavailable for a camera codec unsupported by Chromium.
  return <section key={generation}>
    <video ref={image} muted src={clipMediaUrl(clip.id,'raw')} playsInline preload="metadata"
      onError={()=>setError('画面暂不可解码，可继续试听音轨。')}/>
    <audio controls preload="metadata" data-testid="track-audition" src={sourceTrackUrl(clip.id,track)}
      onPlay={e=>{if(image.current){image.current.currentTime=e.currentTarget.currentTime;void image.current.play().catch(()=>{});}}}
      onPause={()=>image.current?.pause()} onSeeking={e=>{if(image.current)image.current.currentTime=e.currentTarget.currentTime;}}
      onTimeUpdate={e=>{if(image.current&&Math.abs(image.current.currentTime-e.currentTarget.currentTime)>.12)
        image.current.currentTime=e.currentTarget.currentTime;}}
      onError={()=>setError('无法读取该音轨，请核对整条原片授权、轨道或挂载。')}/>
    <p>试听音轨 {track+1}</p>
    {error&&<p role="alert">{error} <button className="btn btn-sm" onClick={()=>{setError('');retry(n=>n+1);}}>重试</button></p>}
  </section>;
}

function CreateProgress() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = performance.now();
    const ticker = window.setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000);
    return () => window.clearInterval(ticker);
  }, []);
  return (
    <div className="aroll-progress" role="status">
      <progress aria-label="本机处理中" />
      <span>本机抽取音轨 → 词级转写 · 已等待 {seconds} 秒</span>
    </div>
  );
}

export function TalkingHeadWizard({ onClose, onEnterLibrary, onCreated }: WizardProps) {
  const customer=useContext(CustomerContext);
  type Row={uid:string;clip:ClipItem;index:number;single:boolean};
  const taskKey='create-talking-head:'+customer?.id;
  const remembered=customer?sessionStorage.getItem(taskKey):null;
  const [multi,setMulti]=useState(!!remembered);
  const [sources,setSources]=useState<Row[]>([]);
  const [preview,setPreview]=useState('');
  const [allowOther,setAllowOther]=useState(false);
  const [trim,setTrim]=useState(false);
  const [job,setJob]=useState<JobSnapshot<{project_id:string}>|null>(null);
  const [jobId,setJobId]=useState(remembered??'');
  const pending=useRef(false);
  const drag=useRef('');
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [videos, setVideos] = useState<ClipItem[]>([]);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<ClipItem | null>(null);
  const [title, setTitle] = useState('');
  const [eventId, setEventId] = useState('');
  const [streamIndex, setStreamIndex] = useState(0);
  const [reference, setReference] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [createError, setCreateError] = useState('');

  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    return () => el?.close();
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError('');
    if (offset === 0) setVideos([]);
    const load = async () => {
      // A library page can contain only images, or many windows of the same file.
      // Project creation always takes the entire file, so list each source once.
      const files = new Map((offset ? videos : []).map(clip => [clip.file_id, clip]));
      const initialSize = files.size;
      let cursor = offset;
      let more: boolean;
      do {
        const rows = await api.listClips({ view:scope.id?'files':undefined, q: query.trim(), limit: PAGE_SIZE, offset: cursor });
        if (cancelled) return;
        for (const clip of rows) {
          if (clip.media_type === 'video' && !files.has(clip.file_id)) files.set(clip.file_id, clip);
        }
        cursor += rows.length;
        more = rows.length === PAGE_SIZE;
      } while (more && files.size === initialSize);
      setVideos([...files.values()]);
      setNextOffset(more ? cursor : null);
    };
    const timer = window.setTimeout(() => {
      void load().catch(error => {
        if (!cancelled) setLoadError(error instanceof Error ? error.message : '加载素材失败');
      }).finally(() => { if (!cancelled) setLoading(false); });
    }, query && !offset ? 250 : 0);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [query, offset, retry]);

  const move=(from:number,to:number)=>{
    if(from<0||to<0||to>=sources.length)return;
    const next=[...sources];next.splice(to,0,...next.splice(from,1));setSources(next);
  };
  const update=(uid:string,patch:Partial<Row>)=>setSources(list=>list.map(r=>r.uid===uid?{...r,...patch}:r));
  function add(clip:ClipItem,index?:number) {
    if (sources.some(s=>s.clip.file_id===clip.file_id) && !confirm('重复使用这条原片？它将拥有独立的剪辑区间。'))return;
    if(!sources.length){
      if(!title)setTitle(fileName(clip).replace(/\.[^.]+$/, '').slice(0,256));
      if(!eventId)setEventId(clip.event_id||'');
    }
    setSources(list=>[...list,{uid:crypto.randomUUID(),clip,index:index??clip.audio_streams?.find(s=>s.channels>0)?.audio_stream_index??0,single:false}]);
    setCreateError('');
  }
  function select(clip: ClipItem) {
    if(multi)return add(clip);
    if (selected?.id === clip.id) return;
    setSelected(clip);
    setStreamIndex(clip.audio_streams?.find(s => s.channels > 0)?.audio_stream_index ?? 0);
    setEventId(clip.event_id || '');
    setTitle(fileName(clip).replace(/\.[^.]+$/, '').slice(0, 256));
    setCreateError('');
  }

  const event = eventId.trim() || (multi?null:selected?.event_id) || null;
  const issue = multi ? sources.map(r=>sourceIssue(r.clip,event??'',r.index)).find(Boolean) :
    selected ? sourceIssue(selected, event ?? '', streamIndex) : '';
  const ready = (!!jobId||((multi?sources.length>0:!!selected) && title.trim() && !issue)) && !submitting;

  async function create() {
    if (!ready || pending.current) return;
    pending.current=true;
    setPreview('');
    setSubmitting(true);
    setCreateError('');
    const start=performance.now();
    try {
      if(multi){
        const id=jobId||(await api.createMulti({
          async:true, title:title.trim(),event_id:event,reference_script:reference.trim()||null,
          allow_duplicate_sources:sources.length!==new Set(sources.map(s=>s.clip.file_id)).size,
          allow_workspace_broll:!!event&&allowOther,auto_trim_silences:trim,
          aroll_sources:sources.map(r=>({clip_id:r.clip.id,audio_stream_index:r.index,single_speaker:r.single})),
        })).job_id;
        if(!id) throw Error('没有收到建片任务编号');
        sessionStorage.setItem(taskKey,id);
        setJobId(id);
        const result=await subscribeJob<{project_id:string}>(id,snapshot=>{
          setJob(snapshot);
          if (snapshot.status==='cancelled'||snapshot.status==='failed'){setJobId('');sessionStorage.removeItem(taskKey);}
        });
        if(!result.result?.project_id) throw Error('任务未返回有效工程');
        const spec=await api.getProject(result.result.project_id);
        if(!spec.aroll_sources?.length||(sources.length&&spec.aroll_sources.length!==sources.length))throw Error('原片实例数量不符');
        sessionStorage.removeItem(taskKey);
        onCreated(spec);stamp('create',start);return;
      }
      if(!selected)return;
      const spec = await api.createTalkingHeadProject({
        aroll_clip_id: selected.id,
        title: title.trim(),
        audio_stream_index: streamIndex,
        event_id: event,
        reference_script: reference.trim() || null,
      });
      onCreated(spec);
    } catch (error) {
      const message = error instanceof Error ? error.message : '创建失败，请重试';
      setCreateError(error instanceof ApiError && error.code === 'CONSENT_VIOLATION'
        ? `${message}。请先在素材库核对整条原片的授权。` : message);
      setSubmitting(false);
    } finally { pending.current=false; }
  }

  return (
    <dialog ref={dialog} className="aroll-dialog" data-testid="talking-head-wizard" aria-labelledby="aroll-heading"
      onKeyDown={e => e.stopPropagation()} onCancel={e => { e.preventDefault(); if (!submitting) onClose(); }}>
      <header className="modal-header">
        <div>
          <h2 id="aroll-heading" className="font-serif">实拍口播包装（模式 B）</h2>
          {customer&&<div className="studio-row">
            <span className="studio-ellipsis" style={{maxWidth:230}}>{customer.name}</span>
            <button type="button" data-testid="multi-mode" aria-pressed={multi} className="btn btn-sm btn-soft-amber" disabled={submitting||!!jobId}
              onClick={()=>{if(!multi&&selected&&!sources.length)add(selected,streamIndex);setMulti(!multi);setCreateError('');}}>
              {multi?'切换到单源':'多选原片 · 连续口播'}</button>
          </div>}
          <p>使用整条原片和现场原声。本机转写，确认单人录制后可在粗剪台标注长静音。</p>
        </div>
        <button type="button" className="btn btn-ghost btn-icon" aria-label="关闭" disabled={submitting} onClick={onClose}>
          <X size={16} />
        </button>
      </header>
      <div className="aroll-body">
        <div className="aroll-library">
          <label className="aroll-search">
            <MagnifyingGlass size={15} />
            <input className="input" type="search" placeholder="搜索本地文件名、目录或标签" aria-label="搜索口播视频"
              data-testid="aroll-search" maxLength={400} value={query} disabled={submitting}
              onChange={e => { setOffset(0); setQuery(e.target.value); }} />
          </label>
          <div className="aroll-list" aria-busy={loading}>
            {videos.map(clip => (
              <button type="button" key={clip.file_id} data-testid={`aroll-clip-${clip.id}`}
                disabled={submitting||!!jobId} aria-pressed={multi?sources.some(r=>r.clip.file_id===clip.file_id):selected?.id === clip.id} onClick={() => select(clip)}
                title={clip.relative_path} className="aroll-source">
                <img loading="lazy" alt="" src={clipMediaUrl(clip.id)} />
                <span>
                  <strong>{fileName(clip)}</strong>
                  <small>{clip.event && `${clip.event} · `}{clip.duration.toFixed(1)} 秒 · {clip.audio_streams == null
                    ? '音轨待检测' : clip.audio_streams.length ? `${clip.audio_streams.length} 条音轨` : '无音轨'}</small>
                </span>
                {(multi?sources.some(r=>r.clip.file_id===clip.file_id):selected?.id === clip.id) && <CheckCircle size={18} weight="fill" />}
              </button>
            ))}
            {loading ? <p role="status">正在读取本地素材…</p> : loadError ? (
              <p role="alert">{loadError} <button className="btn btn-sm" onClick={() => setRetry(r => r + 1)}>重试</button></p>
            ) : !videos.length ? (
              <p>{query ? '没有找到视频，试试其他关键词。' : '素材库中没有视频，请先挂载视频目录并扫描。'}</p>
            ) : nextOffset != null && (
              <button className="btn btn-sm" disabled={submitting} onClick={() => setOffset(nextOffset)}>加载更多视频</button>
            )}
          </div>
        </div>
        <fieldset className="aroll-fields" disabled={submitting || !!jobId || (!multi&&!selected)} onChange={() => setCreateError('')}>
          {multi ? <>
            <strong>{sources.length} 条原声 · 合计 {sources.reduce((sum,row)=>sum+row.clip.duration,0).toFixed(1)} 秒</strong>
            {jobId&&!sources.length&&<p>本客户有待确认的建片任务，请先续查进度。</p>}
            {!jobId&&!sources.length&&<p>从左侧逐条加入。拖动排序，或用上下按钮调整顺序。</p>}
            {sources.map((row,i)=>{
              const {uid,clip,index}=row;
              const issue=sourceIssue(clip,event??'',index);
              return <div className="source-row" key={uid} draggable={!submitting} data-testid="source-row"
                onDragStart={()=>{drag.current=uid;}} onDragOver={e=>e.preventDefault()} onDrop={e=>{
                  e.preventDefault();move(sources.findIndex(s=>s.uid===drag.current),i);drag.current='';
                }}>
                <div className="studio-row"><strong className="studio-ellipsis" title={clip.relative_path}>{i+1} · {fileName(clip)}</strong>
                  <button className="btn btn-sm" aria-label={'上移原片 '+(i+1)} disabled={!i} onClick={()=>move(i,i-1)}>↑</button>
                  <button className="btn btn-sm" aria-label={'下移原片 '+(i+1)} disabled={i===sources.length-1} onClick={()=>move(i,i+1)}>↓</button>
                  <button className="btn btn-sm" onClick={()=>setSources(sources.filter(s=>s.uid!==uid))}>移除</button></div>
                <p className="studio-ellipsis">{clip.relative_path} · {clip.duration.toFixed(1)} 秒 {clip.is_hdr?'HDR':''} {clip.is_vfr?'VFR':''}</p>
                <div className="studio-row">
                  <select className="select" aria-label={'原片 '+(i+1)+' 音轨'} value={index} onChange={e=>update(uid,{index:Number(e.target.value)})}>
                    {clip.audio_streams?.map(s=><option key={s.audio_stream_index} value={s.audio_stream_index} disabled={!s.channels}>音轨 {s.audio_stream_index+1} · {s.channels} 声道</option>)}
                  </select>
                  <label><input type="checkbox" checked={row.single} onChange={e=>update(uid,{single:e.target.checked})}/>单人录制</label>
                  <button className="btn btn-sm" onClick={()=>setPreview(preview===uid?'':uid)}>{preview===uid?'收起':'试播'}</button>
                </div>
                {preview===uid&&!issue&&<TrackPreview key={uid+index} clip={clip} track={index}/>}
                {issue&&<p role="alert">{issue}</p>}
              </div>;
            })}
            <label className="multi-choice"><input type="checkbox" checked={allowOther&&!!event} disabled={!event} onChange={e=>setAllowOther(e.target.checked)}/>允许本客户已登记可复用的普通空镜</label>
            <label className="multi-choice"><input type="checkbox" checked={trim} onChange={e=>setTrim(e.target.checked)}/>预选安全静音收短建议（需预览确认）</label>
          </>:<div className="aroll-selection"  title={selected?.relative_path}>
            <VideoCamera size={16} /><strong>{selected ? fileName(selected) : '从左侧选择一条视频'}</strong>
          </div>}
          <label>工程名称
            <input className="input" data-testid="aroll-title" maxLength={256} value={title}
              onChange={e => setTitle(e.target.value)} placeholder="默认使用原片名称" />
          </label>
          {!multi&&<label>原声音轨
            <select className="select" data-testid="aroll-audio-track" value={streamIndex}
              disabled={!selected?.audio_streams?.length} onChange={e => setStreamIndex(Number(e.target.value))}>
              {selected?.audio_streams?.length ? selected.audio_streams.map(stream => (
                <option key={stream.audio_stream_index} value={stream.audio_stream_index} disabled={!stream.channels}>
                  音轨 {stream.audio_stream_index + 1} · {stream.codec} · {stream.channels} 声道 · {stream.sample_rate / 1000} kHz
                </option>
              )) : <option value={0}>{!selected ? '等待选择原片' : selected.audio_streams ? '无音轨' : '创建时检测第一条音轨'}</option>}
            </select>
          </label>}
          <label>拍摄事件 ID
            <input className="input" data-testid="aroll-event-id" maxLength={128} value={eventId}
              onChange={e => setEventId(e.target.value)} placeholder={selected?.event_id || '与同场镜头登记的事件 ID 需一致'} />
          </label>
          <label>参考脚本（选填）
            <textarea className="textarea" data-testid="aroll-reference" rows={4} maxLength={40000} value={reference}
              onChange={e => setReference(e.target.value)} placeholder="帮助本机识别专有名词，字幕以原声转写为准。" />
          </label>
        </fieldset>
      </div>
      <footer>
        <button type="button" className="btn btn-ghost" disabled={submitting} onClick={onEnterLibrary}>前往素材库</button>
        {submitting && jobId ? <div className="studio-row" role="status">
          <span>{extractJobMessage(job)} {Number((extractJobProgressPercent(job)??0).toFixed(1))}%</span>
          {sources.length>0&&<span>已完成识别 {Math.min(sources.length,Math.max(0,Math.floor(((extractJobProgressPercent(job)??0)-15)/80*sources.length)))} / {sources.length} 条</span>}
          {job?.status==='paused'?<button className="btn btn-sm" onClick={()=>void api.resumeJob(jobId).catch(e=>setCreateError(String(e)))}>继续</button>:
            <button className="btn btn-sm" onClick={()=>void api.pauseJob(jobId).catch(e=>setCreateError(String(e)))}>暂停</button>}
          <button className="btn btn-sm" onClick={()=>void api.cancelJob(jobId).catch(e=>setCreateError(String(e)))}>取消分析</button>
          {createError&&<p role="alert">{createError}</p>}
        </div> : submitting ? <CreateProgress /> : issue || createError ? <p role="alert">{issue || createError}</p>
          : <p>{selected?.audio_streams && selected.audio_streams.length > 1
            ? '请按设备录制顺序选择领夹麦音轨。' : '原片保留在原位，粗剪可随时恢复。'}</p>}
        <button type="button" className="btn btn-primary" data-testid="btn-create-talking-head" disabled={!ready}
          onClick={() => void create()}>{submitting ? '正在创建…' : jobId?'续查建片任务':createError?'重试创建':'创建口播工程'}</button>
      </footer>
    </dialog>
  );
}
