import { useContext, useEffect, useRef, useState } from 'react';
import { X } from '@phosphor-icons/react';
import { api,ApiError,requestJson } from '../api';
import { scope,stamp } from '../store/scope';
import type { ClipItem, MediaRoot } from '../types';
import { CustomerContext } from './WorkspaceMenu';

interface Batch {
  snapshot_id:string; files:number; clips:number; usable_seconds:number; affected_projects:number;
  groups:{id:string;files:number;clips:number;usable_seconds:number}[];
  excluded:{file_id:string;path:string;reasons:string[]}[];
  reasons:Record<string,number>;
}
const labels:Record<string,string>={denied:'拒绝',damaged:'损坏',contains_minor:'含未成年人',manual_hidden:'人工隐藏',whole_file_required:'请选择整文件',
  hidden:'隐藏',offline:'离线',sensitive:'敏感',evidence:'证据不足',missing_evidence:'资料待补',evidence_missing:'证据不足',redaction_required:'需核对脱敏成品',event_conflict:'事件冲突',changed:'内容变化',disabled:'目录停用',sticker:'贴纸待核对'};
const actions:Record<string,string>={event:'登记事件',approved:'登记已获准',denied:'拒绝发布',minor:'标记含未成年人',
  hide:'人工隐藏',restore:'恢复人工隐藏',reusable:'普通空镜允许跨场复用'};
const path='/api/clips/batch-tags';
const size=40;
export type BatchTarget={rootId?:string|null; dir?:string; clip?:ClipItem};
export function BatchAdmission({roots,target,onClose,onRefresh}:{
  roots:MediaRoot[]; target:BatchTarget; onClose:()=>void; onRefresh:()=>Promise<void>;
}) {
  const customer=useContext(CustomerContext);
  const dialog=useRef<HTMLDialogElement>(null);
  const [root,setRoot]=useState(target.clip?.root_id||target.rootId||roots[0]?.id||'');
  const [folder,setFolder]=useState(target.dir??'');
  const [recursive,setRecursive]=useState(false);
  const [files,setFiles]=useState(!target.clip);
  const [all,setAll]=useState(false);
  const [selection,setSelection]=useState(new Set(target.clip?[target.clip.id]:[]));
  const [page,setPage]=useState(0);
  const [rows,setRows]=useState<ClipItem[]>([]);
  const [loading,setLoading]=useState(false);
  const [reload,setReload]=useState(0);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const [action,setAction]=useState('event');
  const [event,setEvent]=useState(target.clip?.event_id??'');
  const [proof,setProof]=useState('');
  const [review,setReview]=useState<Batch>();
  const [receipt,setReceipt]=useState(()=>sessionStorage.getItem('batch:'+scope.id)??'');
  const key=useRef('');
  const undo=useRef('');
  const previewAbort=useRef<AbortController|null>(null);
  const dir=folder.trim().replace(/^\/+|\/+$/g,'');
  const getId=(c:ClipItem)=>files?c.file_id:c.id;
  const clear=()=>{setReview(undefined);setSelection(new Set());setAll(false);setPage(0);setError('');setNotice('');};
  const needsProof=action==='approved'||action==='reusable';
  const changes={...(event.trim()?{event_id:event.trim()}:{}),
    ...(needsProof?{evidence:proof.trim()}:{}),...(
    action==='approved'||action==='denied'?{publish_consent:action}:
    action==='minor'?{contains_minor:true}:
    action==='reusable'?{reusable:true}:action==='hide'||action==='restore'?{manual_hidden:action==='hide'}:{})};
  const ready=root && (all||selection.size) && (action!=='event'||event.trim()) && (!needsProof||proof.trim());
  const scopeLabel=all?'整目录 · '+(dir||'根目录')+(recursive?'（含子目录）':'（仅本级）'):selection.size+(files?' 个文件':' 个窗口');
  useEffect(()=>{
    const d=dialog.current;d?.showModal();
    return ()=>{previewAbort.current?.abort();d?.close();};
  },[]);
  useEffect(()=>{
    if (!root) return;
    let closed=false;
    setLoading(true);setRows([]);
    const timer=setTimeout(()=>{
      void api.listClips({root_id:root,rel_dir:dir,recursive,view:files?'files':undefined,include_hidden:true,
        offset:page*size,limit:size}).then(list=>{if(!closed)setRows(list);})
        .catch(err=>{if(!closed)setError(String(err));}).finally(()=>{if(!closed)setLoading(false);});
    },120);
    return ()=>{closed=true;clearTimeout(timer);};
  },[root,dir,recursive,page,files,reload]);
  const run=async(fn:()=>Promise<void>)=>{
    if(busy)return;
    setBusy(true);setError('');setNotice('');
    try { await fn(); }
    catch(err) {
      if(err instanceof ApiError&&err.status===409){
        setReview(undefined);setReload(n=>n+1);setError(err.message+'。范围或授权已变更，请重新核对。');
      }else if(!previewAbort.current?.signal.aborted) setError(String(err));
    }finally{setBusy(false);previewAbort.current=null;}
  };
  const preview=async()=>{
    const controller=new AbortController();previewAbort.current=controller;
    const target=all?{root_id:root,rel_dir:dir,recursive}:files?{file_ids:[...selection]}:{clip_ids:[...selection]};
    const result=await requestJson<Batch>(path,'POST',{phase:'preview',...target,changes},controller.signal);
    if(!result.snapshot_id||!Array.isArray(result.groups)||!Array.isArray(result.excluded)||!Number.isFinite(result.usable_seconds))
      throw Error('批次快照格式异常，请更新服务端');
    setReview(result);key.current=crypto.randomUUID();
  };
  const eligible=review?.groups.find(g=>g.id==='eligible');
  const refresh=async()=>{
    setReload(n=>n+1);setPage(0);setSelection(new Set());setAll(false);setReview(undefined);
    await onRefresh();
  };
  const commit=async()=>{
    if(!review||!eligible?.files)return;
    const start=performance.now();
    const result=await requestJson<{batch_id:string;updated:number}>(path,'POST',{phase:'commit',snapshot_id:review.snapshot_id,
      confirmed_groups:[eligible.id],idempotency_key:key.current});
    if(!result.batch_id) throw Error('未收到批次回执，可重试相同提交');
    setReceipt(result.batch_id);undo.current='';sessionStorage.setItem('batch:'+scope.id,result.batch_id);
    setNotice('已登记 '+result.updated+' 个窗口 · '+result.batch_id);
    stamp('batch.commit',start);await refresh();
  };
  const revert=async()=>{
    undo.current ||= crypto.randomUUID();
    const result=await requestJson<{restored:number;skipped:string[]}>(path,'POST',{phase:'undo',batch_id:receipt,idempotency_key:undo.current});
    setNotice('已恢复 '+result.restored+' 项。后续变更或不可恢复 '+result.skipped.length+' 项 '+result.skipped.join('、'));
    sessionStorage.removeItem('batch:'+scope.id);setReceipt('');await refresh();
  };
  return <dialog ref={dialog} className="studio-dialog admission" data-testid="batch-admission" onKeyDown={e=>e.stopPropagation()}
    onCancel={e=>{e.preventDefault();if(!busy)onClose();}}>
    <div className="modal-header"><h2 className="studio-ellipsis">批量准入 · {customer?.name}</h2>
      <button className="btn btn-icon" disabled={busy} onClick={onClose} aria-label="关闭准入"><X/></button></div>
    <fieldset className="admission-body" disabled={busy}>
      {!review ? <>
        <div className="studio-row">
          <label>挂载目录<select className="select" value={root} onChange={e=>{clear();setRoot(e.target.value);}}>
            {roots.map(r=><option key={r.id} value={r.id}>{r.label}</option>)}</select></label>
          <label>相对子目录<input className="input" value={folder} placeholder="如 素材/视频2" onChange={e=>{clear();setFolder(e.target.value);}}/></label>
          <label><input type="checkbox" checked={recursive} onChange={e=>{clear();setRecursive(e.target.checked);}}/>含子目录</label>
          <button className="btn" aria-pressed={files} onClick={()=>{clear();setFiles(!files);}}>{files?'按文件':'按窗口'} ⇄</button>
        </div>
        <div className="studio-row">
          <button className="btn btn-sm" disabled={!rows.length} onClick={()=>{setAll(false);setSelection(new Set([...selection,...rows.map(getId)]));}}>选中当前页</button>
          <button className="btn btn-sm" disabled={!root} aria-pressed={all} onClick={()=>{setSelection(new Set());setAll(true);}}>筛选出的全部文件</button>
          <button className="btn btn-sm" onClick={clear}>清空选择</button><strong>{scopeLabel}</strong>
        </div>
        <div className="admission-list" aria-busy={loading}>
          {loading?'读取中…':!root?'请先挂载素材目录':!rows.length?'本级无素材，可勾选含子目录':rows.map(c=>
            <label key={getId(c)} title={c.relative_path}>
              <input type="checkbox" checked={all||selection.has(getId(c))} disabled={all} onChange={e=>{
                const next=new Set(selection);if(e.target.checked)next.add(getId(c));else next.delete(getId(c));setSelection(next);
              }}/>
              <span className="studio-ellipsis">{c.relative_path}</span>
              <small>{files?c.duration.toFixed(1)+' 秒':c.in_sec.toFixed(2)+'–'+c.out_sec.toFixed(2)+'s'}</small>
              <small>{c.event_id||'待绑定事件'} · {c.manual_hidden?'人工隐藏':!c.online?'离线':!c.usable?'不可用':c.publish_consent==='denied'?'拒绝':c.contains_minor?'含未成年人':c.publish_consent==='approved'?'已登记':'待核实'}</small>
            </label>)}
        </div>
        <div className="studio-row">
          <button className="btn btn-sm" disabled={!page||loading} onClick={()=>setPage(page-1)}>上一页</button>第 {page+1} 页
          <button className="btn btn-sm" disabled={rows.length<size||loading} onClick={()=>setPage(page+1)}>下一页</button>
          {receipt&&<button className="btn btn-sm" title={receipt} onClick={()=>void run(revert)}>有条件撤销上个批次</button>}
        </div>
        <div className="studio-row">
          <label>变更<select className="select" value={action} onChange={e=>setAction(e.target.value)}>
            {Object.entries(actions).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
          <label>拍摄事件 ID<input className="input" value={event} onChange={e=>setEvent(e.target.value)} placeholder="留空保持原事件"/></label>
          {needsProof&&<label>批准依据<input className="input" required value={proof} onChange={e=>setProof(e.target.value)}/></label>}
        </div>
        <small>隐藏仅影响素材可见性。监护同意与脱敏成品需逐项核验。范围可能相交，以核对结果为准。</small>
        <button className="btn btn-primary" disabled={!ready||loading} onClick={()=>void run(preview)}>核对分组与排除项</button>
      </>:<>
        <strong>{scopeLabel} · {actions[action]} · 事件 {event||'保持原值'}</strong>
        <p>{review.files} 个文件 · {review.clips} 个窗口 · 可用 {review.usable_seconds.toFixed(1)} 秒 · 影响 {review.affected_projects} 个工程</p>
        <p>可提交普通组 {eligible?.files??0} 个文件 · {eligible?.clips??0} 个窗口 · {eligible?.usable_seconds?.toFixed(1)??0} 秒</p>
        <div className="studio-row">{Object.entries(review.reasons).map(([reason,count])=>
          <span className="badge badge-warn" key={reason}>{labels[reason]??reason} {count}</span>)}</div>
        <div className="admission-list">{review.excluded.map((item,i)=><p key={i}>{item.path||item.file_id} · {item.reasons.map(r=>labels[r]??r).join('、')}</p>)}</div>
        <div className="studio-row">
          <button className="btn" onClick={()=>setReview(undefined)}>返回调整</button>
          <button className="btn btn-primary" disabled={!eligible?.files} onClick={()=>void run(commit)}>确认提交普通组（{eligible?.files??0}）</button>
        </div>
      </>}
    </fieldset>
    {busy&&<p role="status">正在处理… {previewAbort.current&&<button className="btn btn-sm" onClick={()=>previewAbort.current?.abort()}>取消核对</button>}</p>}
    {error&&<p role="alert">{error} <button className="btn" onClick={()=>setReload(n=>n+1)}>刷新列表</button></p>}
    {notice&&<p role="status">{notice}</p>}
  </dialog>;
}
