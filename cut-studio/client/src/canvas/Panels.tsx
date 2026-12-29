import { createContext, useContext, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ArrowDown, ArrowRight, ArrowUp, ArrowUUpLeft, Camera, CaretRight, Check, CheckCircle, ClockCounterClockwise, DownloadSimple, FilmStrip, Flask, GitBranch, ImageSquare, ListNumbers, LockSimple, NotePencil, PencilSimple, Play, Plus, ShieldCheck, Swap, Trash, X } from '@phosphor-icons/react'
import type { BoardFields, CanvasViewProps } from './types'
import { Picture } from './Stage'
import type { Media } from './Stage'
import { gallery, isOpening, isPin, takeOf, saveText } from './board'
import type { Plan } from './board'
export const ModalFeedback=createContext('')
export function Dialog({title,sub,close,children,wide=false,blocked=false}:{title:string;sub?:string;close:()=>void;children:ReactNode;wide?:boolean;blocked?:boolean}){
  const ref=useRef<HTMLDialogElement>(null)
  const feedback=useContext(ModalFeedback)
  useEffect(()=>{
    const dlg=ref.current
    if(!dlg)return
    if(!dlg.open)dlg.showModal()
    return ()=>{dlg.close()}
  },[])
  return <dialog ref={ref} aria-label={title} className={'yy-modal'+(wide?' yy-wide':'')} onCancel={e=>{e.preventDefault();if(!blocked)close()}} onClick={e=>{if(e.target===e.currentTarget&&!blocked)close()}}>
    <div className="yy-dialog-flow">
      <div className="yy-modal-header"><div><h2>{title}</h2>{sub&&<p>{sub}</p>}</div>
        <button className="yy-icon" aria-label="关闭" disabled={blocked} onClick={close}><X size={18}/></button>
      </div>
      {feedback&&<div className="yy-caution" role="status">{feedback}</div>}
      {children}
    </div>
  </dialog>
}
export function Handoff({p,offline}:{p:CanvasViewProps;offline:boolean}){
  const v=p.preview
  if(!v)return null
  return <Dialog wide title={offline?'导出口播文稿':'送入混剪速写板'} sub={offline?'离线示例仅做分行与字数估算。没有调用云屿的口播检查。':'仅交接标题和核对后的口播。分镜、关联线和原始素材留在画布。'}
    close={p.onClosePreview} blocked={p.busy}>
    <div data-testid="handoff-preview">
      <div className="yy-facts"><span><ClockCounterClockwise/>约 {v.estimatedSec} 秒</span><span>{v.script.length} 字符</span>
        {v.hookTooLong&&<span>开场偏长</span>}{v.bannedCount>0&&<span>{v.bannedCount} 处用词提醒</span>}<span>修订 {v.revision}</span></div>
      <h3>{v.title}</h3>
      <div className="yy-compare">
        <article><h4>画布原稿</h4><p>{v.rawScript}</p></article>
        <article><h4>{offline?'导出文字':'核对后口播'}</h4><p data-testid="spoken-text">{v.script}</p></article>
      </div>
      {v.oldDraft&&<div className="yy-caution">速写板里有旧稿。确认后先存入当前客户的文案草稿，备份失败将中止交接。</div>}
      {p.message&&<p className="yy-warn" role="alert">{p.message}</p>}
      <div className="yy-end"><button disabled={p.busy} onClick={p.onClosePreview}>回去编辑</button>
        <button disabled={p.busy||p.conflict} className="yy-primary" data-testid="handoff-go" onClick={p.onHandoff}>
          {offline?<><DownloadSimple/>下载文稿</>:<>{v.oldDraft?'备份旧稿并交接':'确认送入混剪速写板'} <ArrowRight/></>}
        </button></div>
    </div>
  </Dialog>
}
export function Topic({value,save,close}:{value:BoardFields;save:(next:BoardFields)=>void;close:()=>void}){
  const [title,t]=useState(value.title),[brief,i]=useState(value.brief),[body,s]=useState(value.body)
  return <Dialog title="选题与正文" sub="每条开场只替换第一段。正文由所有开场共用。" close={close}>
    <label className="yy-field">画布标题<input autoFocus aria-label="画布标题" maxLength={100} value={title} onChange={e=>t(e.target.value)}/></label>
    <label className="yy-field">创作意图<textarea aria-label="创作意图" maxLength={3000} rows={3} value={brief} onChange={e=>i(e.target.value)} placeholder="你想把哪一刻留给观众？"/></label>
    <label className="yy-field">共用正文<textarea aria-label="共用正文" maxLength={6500} rows={5} value={body} onChange={e=>s(e.target.value)} placeholder="开场之后的口播。空镜可留空。"/></label>
    <div className="yy-end"><button onClick={close}>取消</button><button className="yy-primary" disabled={!title.trim()} onClick={()=>save({...value,title:title.trim(),body,brief})}><Check/>保存修改</button></div>
  </Dialog>
}
export function Writing({item,apply,close}:{item:Plan;apply:(v:string)=>void;close:()=>void}){
  const [text,set]=useState(item.text)
  const max=isOpening(item.id)?500:1000
  return <Dialog title={item.label+' · 编辑'} sub="保存后更新这张卡，已排入的分镜保留原稿。" close={close}>
    <label className="yy-field">文字<textarea autoFocus aria-label="卡片文案" rows={7} value={text} maxLength={max} onChange={e=>set(e.target.value)} placeholder="也可以只排画面，保留一段无对白的空镜。"/></label>
    <div className="yy-line"><small>{text.length} / {max}</small><div className="yy-actions"><button onClick={close}>取消</button><button className="yy-primary" onClick={()=>apply(text)}><Check/>保存文案</button></div></div>
  </Dialog>
}
type InspectProps={
  current?:Plan;asset?:Media;value:BoardFields;busy:boolean;offline:boolean
  inspect:()=>void;reframe:()=>void;adopt:()=>void;branch:()=>void;pin:()=>void;discard:()=>void
  topic:()=>void;play:()=>void;preview:()=>void;simulate:()=>void;openAssets:()=>void
}
export function Inspector(s:InspectProps){
  const p=s.current
  const [ratio,setRatio]=useState<'portrait'|'wide'|'square'>('portrait')
  const active=p&&p.kind!=='brief'&&p.kind!=='note'
  const locked=p?.frozen
  const chosen=takeOf(s.value)
  return <aside className="yy-inspector" aria-label="镜头预览">
    <div className="yy-inspect-scroll">
      <div className="yy-line yy-insp-heading"><h3>{active?'构图预览':p?.kind==='note'?'创作便签':'选题和正文'}</h3>
        {active&&<div className="yy-ratios">{(['portrait','square','wide'] as const).map((r,i)=><button key={r} aria-pressed={ratio===r} onClick={()=>setRatio(r)}>{['9:16','1:1','16:9'][i]}</button>)}</div>}
      </div>
      {p&&active?<>
        <div className={'yy-shot-box yy-'+ratio}>
          <button aria-label="打开大图或视频" className="yy-monitor" onClick={s.play}>
            <Picture asset={s.asset} fill alt={p.clip_id&&!s.asset?'素材离线':s.asset?.label}/>
            <span className="yy-monitor-layer"/>
            {p.text&&<span className="yy-subtitle">{p.text}</span>}
            {s.asset?.original&&s.asset?.media_type==='video'&&<span className="yy-video-play"><Play size={22} weight="fill"/></span>}
          </button>
        </div>
        <div className="yy-line yy-caption-label"><b>{isOpening(p.id)?p.id+' · ':''}{p.label}</b>
          {locked?<span className="yy-label"><LockSimple weight="bold"/>已锁定</span>:<button className="yy-plain" onClick={s.inspect}><PencilSimple/>编辑</button>}</div>
        <p className="yy-quote">{p.text||'留白 · 无对白'}</p>
        <div className="yy-action-grid">
          <button onClick={s.branch} disabled={s.busy} title="复制这张卡的画面和文案，作为独立分支"><GitBranch/>新建分支</button>
          <button onClick={s.pin} disabled={s.busy||(!p.clip_id&&!p.text.trim())}><Plus/>加入分镜</button>
          <button onClick={s.reframe} disabled={s.busy}>{locked?<><Swap/>换图另建</>:<><Camera/>换镜头</>}</button>
          <button onClick={s.simulate} disabled={s.busy}><Flask/>试写预演</button>
        </div>
        {!locked&&<button className="yy-adopt" disabled={s.busy||!p.text.trim()} onClick={s.adopt}><CheckCircle size={18}/>采用为开场</button>}
        {!isOpening(p.id)&&<button className="yy-remove" disabled={s.busy} onClick={s.discard}><Trash/>移除这张卡</button>}
      </>:p?.kind==='note'?<>
        <div className="yy-postit">{p?.text||'写下一句提示'}</div>
        <div className="yy-action-grid"><button onClick={s.inspect}><NotePencil/>编辑便签</button><button onClick={s.branch}><GitBranch/>转为分支</button></div>
        <button className="yy-remove" onClick={s.discard}><Trash/>移除这张卡</button>
      </>:<>
        <div className="yy-field">{s.value.brief||'在画布上放一张参考图，或先写下想法。'}</div>
        <div className="yy-script">{s.value.body||'暂无共用正文'}</div>
        <button className="yy-fill-button" onClick={s.topic}><NotePencil/>编辑选题和正文</button>
        <button className="yy-fill-button" onClick={s.openAssets}><ImageSquare/>添加素材</button>
        <button className="yy-fill-button" onClick={s.simulate}><Flask/>试写预演</button>
      </>}
    </div>
    <footer className="yy-route">
      <button className="yy-line yy-plain" onClick={s.topic} title="编辑共用正文">
        <span>{chosen.text?'已选开场 '+chosen.id:'尚未选定开场'} · 正文 {s.value.body.trim().length} 字</span><CaretRight/></button>
      <button data-testid="canvas-preview" onClick={s.preview} className="yy-primary" disabled={s.busy||!chosen.text.trim()}>{s.offline?'预览口播稿':'核对口播'}<ArrowRight size={17}/></button>
    </footer>
  </aside>
}
const pad=(n:number)=>String(n+1).padStart(2,'0')
type StripProps={value:BoardFields;assets:Media[];open:(i:number)=>void;move:(a:number,b:number)=>void;full:()=>void;add:()=>void;busy:boolean}
export function Strip(s:StripProps){
  const seq=gallery(s.value)
  const [start,set]=useState(-1)
  return <div className="yy-strip" aria-label="镜头顺序">
    <button className="yy-strip-title" onClick={s.full}><b><FilmStrip size={17}/>分镜 {String(seq.length).padStart(2,'0')}</b><small>查看清单 <CaretRight/></small></button>
    <div className="yy-strip-rail">
      {seq.map((item,i)=><button key={item.id} draggable={!s.busy} className={'yy-still'+(i===start?' yy-dragging':'')} aria-label={'分镜 '+(i+1)} title={item.text||'空镜'} disabled={s.busy}
        onClick={()=>s.open(i)} onDragStart={e=>{e.dataTransfer.setData('text/plain','shot:'+i);e.dataTransfer.effectAllowed='move';set(i)}}
        onDragOver={e=>{if(start>=0)e.preventDefault()}} onDrop={e=>{e.preventDefault();if(start>=0)s.move(start,i);set(-1)}} onDragEnd={()=>set(-1)}>
        <Picture asset={s.assets.find(a=>a.id===item.clip_id)} fill alt={item.clip_id?'素材画面':'仅文字'}/>
        <b>{pad(i)}</b>
      </button>)}
      <button className="yy-add-slot" aria-label="追加当前镜头" disabled={s.busy} onClick={s.add}><Plus/>{seq.length===0&&<span>加入当前镜头</span>}</button>
      <small>{seq.length>1?'拖动排序 · 保留加入时的版本':'分镜保存独立快照'}</small>
    </div>
  </div>
}
export function Sheet(s:StripProps&{branch:(p:Plan)=>void;discard:(i:number)=>void}){
  const seq=gallery(s.value)
  function exportList(){
    const body=seq.map((shot,i)=>({order:i+1,shot_id:shot.id,clip_id:shot.clip_id??null,caption:shot.text,snapshot:isPin(shot.id)}))
    saveText(s.value.title+'-镜头清单.json',JSON.stringify({format:'yunyu-shot-list',version:1,title:s.value.title,shots:body},null,2),'application/json')
  }
  return <div className="yy-table-view" aria-label="分镜清单">
    <div className="yy-line yy-list-title"><div><h2>分镜清单 <span>{seq.length}</span></h2><p>拖动画布不改变顺序。这里的调整只改变镜头清单。</p></div>
      <div className="yy-actions"><button onClick={s.full}><ArrowUUpLeft/>回画布</button><button className="yy-primary" onClick={exportList} disabled={!seq.length}><DownloadSimple/>导出清单</button></div></div>
    {seq.length===0&&<div className="yy-empty"><ListNumbers size={32}/><h3>从画布选好镜头后，点“加入分镜”</h3><button onClick={s.full}>回画布</button></div>}
    {seq.map((shot,i)=>{
      const asset=s.assets.find(v=>v.id===shot.clip_id)
      return <div className="yy-row-shot" key={shot.id}>
        <b>{pad(i)}</b><button className="yy-list-pic" onClick={()=>s.open(i)}><Picture asset={asset} fill alt={asset?.label||'仅文字'}/></button>
        <div><small>{asset?.label||(shot.clip_id?'素材离线':'无画面')} · {isPin(shot.id)?'快照':'引用'}</small><h4>{shot.text||'空镜 · 无对白'}</h4></div>
        <div className="yy-actions"><button aria-label={'上移镜头 '+(i+1)} disabled={s.busy||i===0} className="yy-icon" onClick={()=>s.move(i,i-1)}><ArrowUp/></button>
          <button aria-label={'下移镜头 '+(i+1)} disabled={s.busy||i===seq.length-1} className="yy-icon" onClick={()=>s.move(i,i+1)}><ArrowDown/></button>
          <button onClick={()=>s.branch(shot)} aria-label={'从镜头 '+(i+1)+' 再创作'}><GitBranch/>再创作</button>
          <button className="yy-icon" aria-label={'移除镜头 '+(i+1)} onClick={()=>s.discard(i)}><Trash/></button></div>
      </div>
    })}
    {seq.length>0&&<p className="yy-hint"><ShieldCheck size={16}/>文件包含镜头顺序、文案和素材编号，供工作室内部复用。不会导出原片或生成剪辑工程。</p>}
  </div>
}
