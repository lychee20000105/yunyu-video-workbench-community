import {useContext,useEffect,useRef,useState} from 'react';
import {requestJson,request,apiUrl} from '../api';
import {route} from '../store/plan';
import {CustomerContext} from './WorkspaceMenu';
import type { TimelineSpec } from '../types';
import {editError} from '../store/consent';

interface Flight {
  can_publish:boolean; can_handoff:boolean;
  offline_ids:string[]; warnings:string[]; blocked:string[]; conversions:string[];
}
export function Delivery({spec,mode,onClose,deliver}:{
  spec:TimelineSpec;mode:'mp4'|'concat';onClose:()=>void;deliver:()=>void;
}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [info,setInfo]=useState<Flight>();
  const [error,setError]=useState('');
  const [retry,setRetry]=useState(0);
  const customer=useContext(CustomerContext);
  useEffect(()=>{
    const modal=dialog.current;modal?.showModal();
    return()=>modal?.close();
  },[]);
  useEffect(()=>{
    const controller=new AbortController();
    setInfo(undefined);setError('');
    void requestJson<Flight>(route(spec)+'preflight?revision='+spec.revision,undefined,undefined,controller.signal)
      .then(next=>{
        if(!controller.signal.aborted)setInfo(next);
      }).catch(e=>{if(!controller.signal.aborted)setError(editError(e));});
    return()=>controller.abort();
  },[spec.project_id,spec.revision,retry]);
  const [handoff,setHandoff]=useState(false);
  const download=async()=>{
    setHandoff(true);setError('');
    try {
      const res=await request(apiUrl(route(spec)+'export.fcpxml?revision='+spec.revision));
      const blob=await res.blob();
      if (!dialog.current?.open) return;
      const anchor=document.createElement('a');
      anchor.href=URL.createObjectURL(blob);
      anchor.download=spec.project_id+'.fcpxml';
      anchor.click();
      setTimeout(()=>URL.revokeObjectURL(anchor.href),5000);
    } catch(e) {setError(editError(e));}
    finally {setHandoff(false);}
  };
  const ok=mode==='mp4'?info?.can_publish:info?.can_handoff;
  return <dialog className="studio-dialog" ref={dialog} data-testid="delivery" onKeyDown={e=>e.stopPropagation()} onCancel={onClose}>
    <div className="modal-header"><h2>交付复核 · {customer?.name}</h2></div>
    <div style={{padding:24,overflowWrap:'anywhere'}}>
      <strong>{spec.title} · 事件 {spec.event_id||'未登记'} · 版本 {spec.revision}</strong>
      {!info&&!error&&<p role="status">正在核对素材与授权…</p>}
      {error&&<p role="alert">{error}</p>}
      {info&&<>
        <p>离线原片 {info.offline_ids.join('、')||'无'} · 授权阻断 {info.blocked.join('、')||'无'}</p>
        <p>色彩与帧率转换 {info.conversions.join('、')||'无'}</p>
        <p>需留意 {info.warnings.join('、')||'无'}</p>
        <p>MP4 为 1080 × 1920、30 fps，字幕与字卡烧录。</p>
        <p>FCPXML 1.10 与 Concat 交接含底片 0、插镜 +1、对白 −1、字卡 +2 起、配乐 −2。
          字卡为静态 PNG，附可回编 JSON 和字幕旁车。宿主原生文字与动效需另行核实。</p>
        {info.can_handoff&&<button className="btn btn-sm" disabled={handoff} data-testid="fcpxml" onClick={()=>void download()}>{handoff?'正在生成…':'下载 FCPXML 1.10'}</button>}
      </>}
      <div className="studio-row" style={{justifyContent:'flex-end'}}>
        <button className="btn" onClick={onClose}>返回修正</button>
        <button className="btn" onClick={()=>setRetry(n=>n+1)}>重新检查</button>
        <button className="btn btn-primary" data-testid="delivery-confirm" disabled={!ok} onClick={deliver}>
          {mode==='mp4'?'确认导出 MP4':'确认送入 Concat'}
        </button>
      </div>
    </div>
  </dialog>;
}
