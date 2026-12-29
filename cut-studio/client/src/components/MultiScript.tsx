import {textCard} from '../store/card';
import {useContext,useEffect,useMemo,useRef,useState} from 'react';
import {api,sourceTrackUrl} from '../api';
import {editError} from '../store/consent';
import {projectTime,seconds,splitSelection} from '../store/multi';
import {coverInputs,deletedRanges,groupCovers,overlaps,removeRange,restoreRange} from '../store/talkingHead';
import type {ClipItem,NumberWarning,ProjectPatch,SourceInstance,SourceInterval,TimelineSpec,UserLock} from '../types';
import type {WriteAction} from '../store/plan';
import {BrollDrawer} from './BrollDrawer';
import {SafePlan} from './SafePlan';
import {NumberReview} from './NumberReview';
import {CustomerContext} from './WorkspaceMenu';

export interface EditorProps {
  timeline: TimelineSpec;
  activeWord?: string;
  saving: boolean;
  onPause: (playing:false)=>void;
  hiddenPackaging: boolean;
  onHide: (hidden: boolean) => void;
  onSeek: (seconds:number,until?:number)=>void;
  onCommit: (patch:ProjectPatch)=>Promise<TimelineSpec>;
  onToast: (message:string)=>void;
  write:WriteAction;
}
const label=(t:number)=>t.toFixed(2)+'s';
const firstRange=(s:SourceInstance):SourceInterval=>({source_id:s.source_id,src_in:0,src_out:Math.min(s.duration,2)});
const status={ready:'已转写',no_speech:'无语音，原声保留',unavailable:'转写不可用，可手剪'};
const protection: Record<string,string> = {
  number_conflict:'数字冲突',negation:'否定词',date:'日期',amount:'金额',days:'天数',ordinal:'序数'
};

function SourceControls({source,disabled,change}:{source:SourceInstance;disabled:boolean;change:(clip:string,index:number)=>void}) {
  const [clips,setClips]=useState<ClipItem[]>([]);
  const [choice,setChoice]=useState(source.clip_id);
  const [track,setTrack]=useState(source.audio_stream_index);
  const [error,setError]=useState('');
  const [open,setOpen]=useState(false);
  const [query,setQuery]=useState('');
  const clip=clips.find(c=>c.id===choice);
  useEffect(()=>{
    if(!open)return;
    let gone=false;
    const timer=setTimeout(()=>void Promise.all([
      api.clipsById([source.clip_id]),api.listClips({q:query,view:'files',limit:50})
    ]).then(([current,list])=>{
      if(gone)return;
      const rows=[...current,...list.filter(c=>c.file_id!==source.file_id&&c.media_type==='video')];
      setClips(rows);setError('');
    }).catch(e=>{if(!gone)setError(String(e));}),180);
    return ()=>{gone=true;clearTimeout(timer);};
  },[query,open,source.clip_id,source.file_id]);
  return <details onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>换原片或音轨{source.retryable?' · 重试识别':''}</summary>
    {open&&<div className="studio-row">
      <input className="input" placeholder="搜索口播原片" value={query} onChange={e=>setQuery(e.target.value)}/>
      <select className="select" aria-label="替换原片" value={choice} onChange={e=>{setChoice(e.target.value);setTrack(0);}}>
        {clips.map(c=><option key={c.id} value={c.id}>{c.relative_path}</option>)}
      </select>
      <select className="select" aria-label="替换音轨" value={track} onChange={e=>setTrack(Number(e.target.value))}>
        {clip?.audio_streams?.map(s=><option key={s.audio_stream_index} disabled={!s.channels} value={s.audio_stream_index}>
          音轨 {s.audio_stream_index+1} · {s.channels} 声道
        </option>)}
      </select>
      <button className="btn btn-sm" disabled={disabled||!clip?.audio_streams?.some(s=>s.audio_stream_index===track&&s.channels)}
        onClick={()=>{if(confirm('重新探测原片并转写，相关重点和数字确认将失效。继续？'))change(choice,track);}}>重新探测</button>
      {error&&<span role="alert">{error}</span>}
    </div>}
  </details>;
}

function BeforeCut({source,range,close}:{source:SourceInstance;range:SourceInterval;close:()=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [error,setError]=useState('');
  const start=Math.max(0,range.src_in-1),end=Math.min(source.duration,range.src_out+1);
  useEffect(()=>{
    const modal=dialog.current;
    modal?.showModal();
    return ()=>modal?.close();
  },[]);
  return <dialog ref={dialog} onCancel={close} className="studio-dialog" style={{padding:20,width:390}}
    onKeyDown={e=>e.stopPropagation()} aria-label="收短前原声">
    <strong>收短前 · 音轨 {source.audio_stream_index+1}</strong>
    <p style={{overflowWrap:'anywhere'}}>{source.filename} · {label(start)} – {label(end)}</p>
    <audio data-testid="before-cut-audio" src={sourceTrackUrl(source.clip_id,source.audio_stream_index)} controls
      onLoadedMetadata={e=>{const audio=e.currentTarget;audio.currentTime=start;void audio.play().catch(()=>{});}}
      onPlay={e=>{const audio=e.currentTarget;if(audio.currentTime<start||audio.currentTime>=end)audio.currentTime=start;}}
      onTimeUpdate={e=>{if(e.currentTarget.currentTime>=end)e.currentTarget.pause();}}
      onError={()=>setError('无法回听原片，请核对素材与音轨。')}/>
    {error&&<p role="alert">{error}</p>}
    <button className="btn btn-sm" onClick={close}>结束试听</button>
  </dialog>;
}

export function MultiScript({timeline:spec,saving,write,onSeek:seek,hiddenPackaging,onHide,onCommit,onToast,activeWord,onPause}:EditorProps) {
  const [before,setBefore]=useState<{source:SourceInstance;range:SourceInterval}>();
  const sources=spec.aroll_sources??[];
  const customer=useContext(CustomerContext);
  const [ranges,setRanges]=useState<SourceInterval[]>(()=>[firstRange(sources[0])]);
  const [drawer,setDrawer]=useState(false);
  const [correct,setCorrect]=useState<string>();
  const [warnings,setWarnings]=useState<NumberWarning[]>([]);
  const evidence=useMemo(()=>JSON.stringify(spec.mapped_words.map(w=>[w.source_id,w.word_id,w.display_text,w.asr_text])),[spec.mapped_words]);
  const [warningEvidence,setWarningEvidence]=useState('');
  const staleWarnings=warnings.length>0&&warningEvidence!==evidence;
  const [pending,setPending]=useState(false);
  const disabled=saving||pending;
  const anchor=useRef<SourceInterval|null>(null);
  const [range]=ranges;
  const selectedSource=sources.find(s=>s.source_id===range.source_id);
  const mapped=useMemo(()=>new Map(spec.mapped_words.map(w=>[w.word_id,w])),[spec.mapped_words]);
  const selected=spec.words.filter(w=>ranges.some(r=>overlaps(r,w)));
  const valid=!!selectedSource&&ranges.every(r=>r.src_in>=0&&r.src_out>r.src_in&&r.src_out<=(sources.find(s=>s.source_id===r.source_id)?.duration??0));
  const removed=!spec.keep_spans.some(s=>ranges.some(r=>overlaps(r,s)));
  const {orphaned,active}=groupCovers(spec);
  const order=sources.map(s=>s.source_id);
  const cards=spec.widgets??[];
  const execute=async(fn:()=>Promise<TimelineSpec>)=>{
    if(disabled)return;
    setPending(true);
    try{const next=await fn();setCorrect(undefined);return next;}catch(e){onToast(editError(e));}
    finally{setPending(false);}
  };
  const commit=(patch:ProjectPatch)=>execute(()=>onCommit(patch));
  const locate=(r:SourceInterval,end?:number)=>{
    if(!r.source_id||!Number.isFinite(r.src_in))return;
    const t=projectTime(spec,r.source_id,r.src_in);
    seek(t,end);
  };
  const select=(r:SourceInterval,extend=false)=>{
    setCorrect(undefined);
    if(extend&&anchor.current)setRanges(splitSelection(sources,anchor.current,r));
    else{anchor.current=r;setRanges([r]);}
    locate(r);
  };
  const trim=(parts:SourceInterval[],restore:boolean)=>{
    if(parts.length>1&&!confirm((restore?'恢复':'删除')+'以下原声？\n'+parts.map(r=>(
      sources.find(s=>s.source_id===r.source_id)?.filename+' '+label(r.src_in)+' – '+label(r.src_out))).join('\n')))return;
    void execute(()=>onCommit({keep_spans:parts.reduce((prev,r)=>restore?restoreRange(prev,r,order):removeRange(prev,r),spec.keep_spans)}));
  };
  const locked=(kind:UserLock['target_kind'],id:string)=>spec.user_locks.some(l=>l.target_kind===kind&&l.target_id===id);
  const toggle=(kind:UserLock['target_kind'],ids:string[])=>{
    const user_locks=ids.every(id=>locked(kind,id))?
      spec.user_locks.filter(l=>l.target_kind!==kind||!ids.includes(l.target_id)):
      [...spec.user_locks,...ids.filter(id=>!locked(kind,id)).map(id=>({lock_id:crypto.randomUUID(),target_kind:kind,target_id:id}))];
    void commit({user_locks});
  };
  const move=(i:number,j:number)=>{
    if(j<0||j>=order.length)return;
    order.splice(j,0,...order.splice(i,1));
    const started=performance.now();
    void commit({source_order:order}).then(next=>{
      if(next){
        performance.measure('yunyu.reorder',{start:started,end:performance.now()});
        anchor.current=null;setRanges([range]);
      }
    });
  };
  const lockKind=selected.length?'word':'keep_span';
  const ids=selected.length?selected.map(w=>w.word_id):spec.keep_spans.filter(s=>ranges.some(r=>overlaps(s,r))).map(s=>s.span_id);
  const extra=(kind:'chapter_headline'|'time_location_badge')=>{
    const text=selected.map(w=>w.display_text).join('');
    if(text) void commit({widgets:[...cards,textCard(kind,text,selected[0])]});
  };
  const emphasize=()=>{
    const start=selected[0],end=selected[selected.length-1];
    if(!start||!end)return;
    const ranges=spec.emphasis_ranges??[];
    const highlighted=selected.some(w=>w.emphasis);
    const emphasis_ranges=ranges.filter(r=>{
      const a=spec.words.findIndex(w=>w.word_id===r.start_word_id);
      const b=spec.words.findIndex(w=>w.word_id===r.end_word_id);
      return !spec.words.slice(a,b+1).some(w=>ids.includes(w.word_id));
    });
    if(!highlighted)emphasis_ranges.push({start_word_id:start.word_id,end_word_id:end.word_id});
    void commit({emphasis_ranges});
  };
  const canAdorn=!disabled&&valid&&ranges.length===1&&selected.length>0&&selected.every(w=>mapped.has(w.word_id));
  return <section className="th-editor" data-testid="talking-head-editor">
    <div className="th-head th-line">
      <h2>连续口播</h2><span className="studio-ellipsis" title={customer?.name}>{customer?.name} · {spec.event_id||'未绑定事件'}</span>
      <span>{sources.length} 条 · {label(spec.duration)}</span>
      <label className="th-toggle"><input type="checkbox" checked={hiddenPackaging} onChange={e=>onHide(e.target.checked)}/>隐藏全部包装</label>
      <label><input type="checkbox" disabled={disabled} checked={spec.mix_preset==='broadcast'}
        onChange={e=>void commit({mix_preset:e.target.checked?'broadcast':'original'})}/>终混 −16 LUFS</label>
    </div>
    <div className="th-scroll">
      <SafePlan key={spec.revision} spec={spec} saving={disabled} write={write} onWarnings={next=>{setWarnings(next);setWarningEvidence(evidence);}} seek={seek}/>
      {staleWarnings&&<p role="status">数字上下文已变化。重新生成建议以核对证据，再确认加入成片。</p>}
      <NumberReview timeline={spec} warnings={staleWarnings?[]:warnings} onSave={commit} seek={seek} disabled={disabled}/>
      {orphaned.length>0&&<div className="th-orphans">失效覆盖 {orphaned.length} 条
        <button className="btn btn-sm" disabled={disabled} onClick={()=>void commit({covers:coverInputs(active)})}>清理失效覆盖</button></div>}
      {cards.map(card=>{
        const win=spec.widget_windows?.find(w=>w.widget_id===card.widget_id);
        const isLocked=locked('widget',card.widget_id);
        return <div className="th-line card-edit" key={card.widget_id}>
          <button className="btn btn-sm" disabled={!win} onClick={()=>win&&seek(win.out_start_f/30)}>字卡 · {win?label(win.out_start_f/30):'失效'}</button>
          <input className="input" aria-label="字卡文案" defaultValue={card.primary_text} key={card.primary_text}
            disabled={disabled||isLocked||card.kind==='key_stat_callout'} onBlur={e=>{
              const text=e.target.value.trim();
              if(text&&text!==card.primary_text)void commit({widgets:cards.map(c=>c===card?{...c,primary_text:text}:c)});
              e.currentTarget.value=card.primary_text;
            }}/>
          <button className="btn btn-sm" disabled={disabled} onClick={()=>toggle('widget',[card.widget_id])}>{isLocked?'解锁':'锁定'}</button>
          <button className="btn btn-sm" disabled={disabled||isLocked} onClick={()=>void commit({widgets:cards.filter(c=>c!==card)})}>删除</button>
        </div>;
      })}
      <p>点词定位，按住 Shift 跨片连选。所有入出点均对应当前原片。</p>
      {sources.map((s,i)=>{
        const words=spec.words.filter(w=>w.source_id===s.source_id);
        const gaps=deletedRanges(spec.keep_spans.filter(span=>span.source_id===s.source_id),s.duration);
        const cuts=spec.cut_boundaries.filter(c=>c.right_source_id===s.source_id);
        return <section key={s.source_id} className="source-section" data-testid={'source-'+i} style={{borderLeftColor:['#b88346','#5f9177','#7684b3','#ba7786'][i%4]}}>
          {cuts.map(c=><div className="th-line" key={c.cut_boundary_id}>
            <button className="th-gap" onClick={()=>seek(Math.max(0,c.out_f/30-1),Math.min(spec.duration,c.out_f/30+1))}>
              {c.left_source_id===c.right_source_id?'剪口':'跨片接缝'} {label(c.out_f/30)} · 连听 ±1 秒</button>
            <button className="th-time" disabled={disabled} onClick={()=>toggle('cut_boundary',[c.cut_boundary_id])}>
              {locked('cut_boundary',c.cut_boundary_id)?'解锁剪口':'锁定剪口'}</button>
          </div>)}
          <div className="th-line">
            <button className="th-time studio-ellipsis" style={{flex:1,textAlign:'left'}} onClick={()=>select(firstRange(s))} title={s.filename}>
              {i+1} · {s.filename||s.clip_id} · {label(s.duration)}</button>
            <button className="btn btn-sm" disabled={disabled||!i} onClick={()=>move(i,i-1)}>上移</button>
            <button className="btn btn-sm" disabled={disabled||i===order.length-1} onClick={()=>move(i,i+1)}>下移</button>
          </div>
          <p>音轨 {s.audio_stream_index+1} · {status[s.transcription_status]} {s.failure_reason}</p>
          <SourceControls key={s.content_hash+s.audio_stream_index} source={s} disabled={disabled} change={(clip,index)=>
            void execute(()=>write(rev=>api.changeSource(spec.project_id,rev,s.source_id,clip,index))).then(next=>{
              const replacement=next?.aroll_sources?.find(source=>source.source_id===s.source_id)??next?.aroll_sources?.[i];
              if(replacement){anchor.current=null;setRanges([firstRange(replacement)]);setWarnings([]);}
            })}/>
          <div className="th-words">
            {words.map(w=><button key={w.word_id} className="th-word" data-testid={'th-word-'+w.word_id}
              data-deleted={!mapped.has(w.word_id)} data-protected={!!w.protected_flags.length} aria-current={w.word_id===activeWord}
              aria-pressed={selected.includes(w)} title={w.asr_text+' · '+label(w.src_in)+' · '+w.protected_flags.join('、')}
              onClick={e=>select(w,e.shiftKey)} onDoubleClick={()=>{
                const at=mapped.get(w.word_id);if(at)seek(at.out_start_f/30,at.out_end_f/30);
              }}><span>{locked('word',w.word_id)?'🔒':''}{w.display_text}</span>
              {w.protected_flags.length>0&&<small>{w.protected_flags.map(flag=>protection[flag]??'受保护').join('、')}</small>}
              {w.emphasis&&<small className="emphasis-tag">重点</small>}</button>)}
          </div>
          {gaps.map(g=>{
            const gap={...g,source_id:s.source_id};
            const t=projectTime(spec,s.source_id,g.src_in);
            return <div className="th-line" key={g.src_in}>
              <button className="th-gap" onClick={()=>select(gap)}><s>{label(g.src_in)}–{label(g.src_out)}</s></button>
              <button className="btn btn-sm" disabled={disabled} onClick={()=>trim([gap],true)}>恢复原声</button>
              <button className="btn btn-sm" onClick={()=>{onPause(false);setBefore({source:s,range:gap});}}>收短前试听</button>
              <button className="btn btn-sm" onClick={()=>seek(Math.max(0,t-1),Math.min(spec.duration,t+1))}>收短后试听</button>
            </div>;
          })}
        </section>;
      })}
    </div>
    <div className="th-tools">
      <div className="th-line">
        {ranges.length>1?<strong>跨 {ranges.length} 条原片 · {selected.length} 个词</strong>:<>
          <strong>原片 {order.indexOf(range.source_id??'')+1}</strong>
          {(['src_in','src_out'] as const).map(key=><label key={key}>{key==='src_in'?'入点':'出点'}
            <input className="input" data-testid={'rough-'+key} type="number" step=".01" min="0" max={selectedSource?.duration}
              value={Number.isFinite(range[key])?range[key]:''} onChange={e=>select({...range,[key]:seconds(e.target.valueAsNumber)})}/></label>)}
        </>}
        <label><input type="checkbox" checked={!!ids.length&&ids.every(id=>locked(lockKind,id))}
          disabled={!ids.length||disabled} onChange={()=>toggle(lockKind,ids)}/>保护原声</label>
      </div>
      {correct!==undefined&&selected.length===1&&<div className="th-line">
        <input className="input" aria-label="显示文字" value={correct} onChange={e=>setCorrect(e.target.value)}/>
        <button className="btn btn-sm" disabled={disabled} onClick={()=>void commit({words:[{word_id:selected[0].word_id,display_text:correct}]})}>保存显示文字</button>
        <button className="btn btn-sm" onClick={()=>setCorrect(undefined)}>取消</button>
      </div>}
      <div className="th-line">
        <button className="btn btn-sm" disabled={disabled||selected.length!==1} onClick={()=>setCorrect(selected[0].display_text)}>仅改错字</button>
        <button className="btn btn-danger btn-sm" data-testid="th-trim" disabled={!valid||disabled} onClick={()=>trim(ranges,removed)}>{removed?'恢复':'删这段原声'}</button>
        <button className="btn btn-sm" disabled={!canAdorn} onClick={emphasize}>切换重点</button>
        <button className="btn btn-sm" disabled={!canAdorn} onClick={()=>extra('chapter_headline')}>标题</button>
        <button className="btn btn-sm" disabled={!canAdorn} onClick={()=>extra('time_location_badge')}>场景角标</button>
        <button className="btn btn-sm btn-primary" disabled={!valid||disabled||ranges.length>1} data-testid="th-broll" onClick={()=>setDrawer(true)}>插镜</button>
      </div>
    </div>
    {before&&<BeforeCut {...before} close={()=>setBefore(undefined)}/>}
    {drawer&&<BrollDrawer timeline={spec} selection={range} saving={disabled} onCommit={onCommit} onClose={()=>setDrawer(false)} onToast={onToast}/>}
  </section>;
}
