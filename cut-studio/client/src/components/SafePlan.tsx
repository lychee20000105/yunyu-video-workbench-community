import {useContext,useEffect,useRef,useState} from 'react';
import {ApiError,clipMediaUrl,requestJson} from '../api';
import {CustomerContext} from './WorkspaceMenu';
import {applyPlan,decodePlan,previewPlan,route,type Plan,type Preview,type WriteAction} from '../store/plan';
import {stamp} from '../store/scope';
import type { NumberWarning, TimelineSpec } from '../types';
import {projectTime} from '../store/multi';
import {editError} from '../store/consent';

export function SafePlan({spec,saving,write,onWarnings,seek}:{
  spec:TimelineSpec;saving:boolean;write:WriteAction;onWarnings:(warnings:NumberWarning[])=>void;seek:(s:number,end?:number)=>void;
}) {
  const [plan,setPlan]=useState<Plan>();
  const [selected,setSelected]=useState<string[]>([]);
  const [preview,setPreview]=useState<Preview>();
  const [remote,setRemote]=useState(false);
  const [notice,setNotice]=useState('');
  const [busy,setBusy]=useState(false);
  const request=useRef<AbortController|null>(null);
  const key=useRef('');
  const customer=useContext(CustomerContext);
  const clear=()=>{setPlan(undefined);setPreview(undefined);setSelected([]);};
  useEffect(()=>()=>request.current?.abort(),[]);
  useEffect(()=>{
    if(!plan)return;
    const id=setTimeout(()=>{clear();setNotice('计划已过期，请重新生成。');},Math.max(0,plan.expires_at*1000-Date.now()));
    return ()=>clearTimeout(id);
  },[plan]);
  const run=async(action:'plan'|'preview'|'apply')=>{
    if(saving||busy||request.current)return;
    const controller=new AbortController();
    request.current=controller;
    const signal=controller.signal;
    setBusy(true);setNotice('');
    const start=performance.now();
    try {
      if(action==='plan'){
        clear();
        const result=decodePlan(await requestJson<unknown>(route(spec)+'plan-talking-head','POST',
          {base_revision:spec.revision,allow_remote:remote&&customer?.allow_remote===true},AbortSignal.any([signal,AbortSignal.timeout(30000)])),spec);
        if(signal.aborted)return;
        setPlan(result);onWarnings(result.warnings);
        setSelected(result.suggestions.filter(s=>s.safe&&(s.kind!=='silence'||(spec.auto_trim_silences&&s.preselected))).map(s=>s.id));
      } else if(plan){
        const selection={plan_id:plan.plan_id,base_revision:plan.base_revision,selected_ids:selected};
        if(action==='preview'){
          const result=await previewPlan(spec,selection,signal);
          if(signal.aborted)return;
          key.current=crypto.randomUUID();
          setPreview(result);
        }else if(preview){
          const idempotency_key=key.current;
          await write(async revision=>{
            if(revision!==selection.base_revision)throw new ApiError(409,'预览已过期');
            const result=await applyPlan(spec,selection,preview.preview_digest,idempotency_key);
            return {...result.timeline,history_group_id:result.history_group_id};
          });
          clear();
        }
      }
      stamp(action,start);
    }catch(e){
      if(e instanceof ApiError && [409,422,503].includes(e.status))clear();
      setNotice(signal.aborted?'已取消，可继续手剪':editError(e));
    }finally{request.current=null;setBusy(false);}
  };
  const disabled=busy||saving;
  const select=(values:string[])=>{setSelected(values);setPreview(undefined);};
  return <section className="th-plan">
    <div className="th-line">
      <button className="btn btn-soft-amber btn-sm" data-testid="th-plan" disabled={disabled} onClick={()=>void run('plan')}>生成包装建议</button>
      <label><input type="checkbox" checked={remote} disabled={disabled||!customer?.allow_remote}
        onChange={e=>{setRemote(e.target.checked);clear();}}/>允许本次远程增强</label>
      {busy&&!saving&&<button className="btn btn-sm" onClick={()=>request.current?.abort()}>取消</button>}
    </div>
    {busy&&<progress/>}
    {notice&&<p role="alert">{notice}</p>}
    {plan&&<>
      <p role="status">{plan.suggestions.length} 条建议 · 数字待核 {plan.warnings.length} 处 {plan.fallback&&' · 降级 '+plan.fallback}</p>
      <div className="th-plan-list">{plan.suggestions.map((s,i)=><div className="th-plan-item" key={s.id||i} data-testid={'th-suggestion-'+s.kind}>
        <input type="checkbox" disabled={!s.safe||disabled} checked={selected.includes(s.id)} aria-label={s.label}
          onChange={e=>select(e.target.checked?[...selected,s.id]:selected.filter(id=>id!==s.id))}/>
        {s.kind==='broll'&&<img src={clipMediaUrl(s.clip_id)} alt="插镜"/>}
        <div style={{flex:1}}><b>{s.label}</b> · {s.safe?'可安全应用':'仅供复核'} · {s.reason}</div>
        {s.kind==='silence'&&<button className="btn btn-sm" onClick={()=>seek(Math.max(0,projectTime(spec,s.source_id,s.src_in)-1),projectTime(spec,s.source_id,s.src_out)+1)}>听原声</button>}
        {(s.kind==='retake'||s.kind==='emphasis_words')&&[s.start_word_id,s.end_word_id].map((id,n)=>{
          const word=spec.mapped_words.find(w=>w.word_id===id);
          return word&&<button className="btn btn-sm" key={n} onClick={()=>seek(Math.max(0,word.out_start_f/30-.6),word.out_end_f/30+1)}>{word.display_text} ▷</button>;
        })}
      </div>)}</div>
      <div className="th-line">
        <button className="btn btn-sm" disabled={disabled} onClick={()=>select(plan.suggestions.filter(s=>s.safe).map(s=>s.id))}>选择全部安全项</button>
        <button className="btn btn-sm" data-testid="th-preview-plan" disabled={disabled||!selected.length} onClick={()=>void run('preview')}>预览差异（{selected.length}）</button>
      </div>
      {preview&&<div className="th-removed">
        <b>预览后 {preview.timeline.duration.toFixed(2)} 秒</b> · 收短 {preview.diff.removed_seconds.toFixed(2)} 秒 · 插镜 {preview.diff.covers}
        {' '}（覆盖 {(preview.diff.coverage*100).toFixed(1)}%）· 重点 {preview.diff.emphasis} · 字卡 {preview.diff.widgets}
        {preview.skipped.map((reason,i)=><p key={i}>跳过 {JSON.stringify(reason)}</p>)}
        <details><summary>核对预览帧表</summary>
          {preview.timeline.render_segments.map((s,i)=><div key={i}>{s.track==='aroll'?'原片':'插镜'} {s.clip_id} · 第 {s.out_start_f}–{s.out_end_f-1} 帧</div>)}
          {preview.timeline.widgets?.map(w=><div key={w.widget_id}>字卡 · {w.primary_text}</div>)}
        </details>
        <button className="btn btn-primary" disabled={disabled} data-testid="th-plan-apply" onClick={()=>void run('apply')}>确认应用安全包装</button>
      </div>}
    </>}
  </section>;
}
