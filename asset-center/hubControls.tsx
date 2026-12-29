import {useEffect, useRef, useState, type ReactNode} from 'react'
import {X,Images,UserFocus,Mountains,Palette,Stamp,TextT,Stack,Sparkle,WarningCircle,CheckCircle,ClockCounterClockwise,Star,ArrowSquareOut,MusicNotes,MagnifyingGlass,Plus,Archive,ShieldCheck,Books} from '@phosphor-icons/react'
import {Picture} from './host-view/Stage'
import type {Plan,Point} from './host-view/board'
import type {Saved,Stored} from './local'
import type {ProjectVault} from './hubStore'
import {type Ledger,type Kind,type Thing,type Source,type Target,type Displays,type Edition,type Purpose,labels,limits,kinds,resolve,keyOf,visible,violations,last,fkind,showVer} from './hubModel'
export const icons={media:Images,character:UserFocus,scene:Mountains,style:Palette,brand:Stamp,prompt:TextT,template:Stack,generation:Sparkle}
export type OpenEdit={type:'edit';kind:Kind;asset?:string;capture?:Source;batch?:File[];boardDrop?:{point?:Point}}
export type Command=OpenEdit|{type:'cat'}|{type:'compare';key:string}|{type:'recipe';key:string}|{type:"move";key:string}|{type:'backup'|'addClient'|'project'|'recovery'|'tips'}|{type:'state';id:string;target:'active'|'revoked'|'archive'|'purge'}|{type:'preview';key:string;idx:number}
export interface App {
  db:ProjectVault;l:Ledger;d:Saved;docs:Saved[];media:Stored[];display:Displays;clientName:string;busy:boolean
  all:Thing[]
  open:(x:Command)=>void;close:()=>void;notice:(s:string)=>void
  flush:()=>Promise<void>;current:()=>Saved|null
  go:(page:'assets'|'canvas',select?:string)=>void;insert:(k:string,point?:Point,others?:string[])=>void
  select:(id:string)=>void;mutate:(f:(l:Ledger,docs:Saved[])=>string|void,expected?:number)=>Promise<string|void>
  change:(id:string)=>void;refresh:()=>Promise<void>;jumpAfterSave:(key:string,move:boolean)=>void
  fav:(id:string)=>void;precheck:(keys:string[],p:Purpose)=>string[]
}
export interface Tools{
  app:App;request:(Target&{ticket:number;doc:string})|null;ack:(t:number,error?:string)=>void
  capture:(p:Plan,k?:Kind)=>void;gen:(p:Plan,output:string,prompt:string,extras:boolean)=>Promise<string>
  active:boolean;blocked:boolean;back:()=>void;tray:boolean;toggleTray:()=>void
  restore:(key:string)=>void
}
export const message=(e:unknown)=>e instanceof Error?e.message:'这次操作未保存，请重新打开确认。'
export const accent=(scope:Thing['scope'])=>scope==='studio'?'公共':scope==='client'?'客户':'项目'
export function Overlay({close,title,hint,children,dirty=false,wide=false,working=false,submit}:{close:()=>void;title:string;hint?:string;children:ReactNode;dirty?:boolean;wide?:boolean;working?:boolean;submit?:()=>void}){
  const ref=useRef<HTMLDialogElement>(null)
  const [ask,check]=useState(false)
  useEffect(()=>{const w=ref.current!;w.showModal();return()=>w.close()},[])
  function leave(){if(!working){if(dirty)check(x=>!x);else close()}}
  return <dialog ref={ref} className={'hh hh-pop'+(wide?' hh-wide':'')} aria-label={title} onCancel={e=>{e.preventDefault();leave()}} onKeyDown={e=>{
    e.stopPropagation()
    if(!ask&&!working&&!e.nativeEvent.isComposing&&(e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){e.preventDefault();submit?.()}
  }}>
    <div className="hh-pop-top"><div><h2>{title}</h2>{hint&&<p>{hint}</p>}</div><button aria-label="关闭弹窗" onClick={leave} disabled={working} className="hh-icon"><X/></button></div>
    {ask&&<section className="hh-alert" role="alert"><h3>改动还没有保存</h3><p>继续编辑可以保留已填的内容。</p><div className="hh-end"><button onClick={close} className="hh-ghost">放弃改动</button><button onClick={()=>check(false)} className="hh-solid">继续编辑</button></div></section>}
    <div hidden={ask} className="hh-pop-body">{children}</div>
  </dialog>
}
export function Badge({kind}:{kind:Kind}){const Icon=icons[kind];return <span className="hh-badge"><Icon/>{labels[kind]}</span>}
export function Swatches({raw}:{raw:string|undefined}){
  const list=(raw||'').match(/#[0-9a-f]{6}\b/gi)?.slice(0,7)||[]
  if(!list.length)return null
  return <div className="hh-colors">{list.map((c,i)=><i key={i} style={{backgroundColor:c}} title={c}/>)}</div>
}
export function Cover({app,a,v,big=false}:{app:App;a:Thing;v:Edition;big?:boolean}){
  const file=v.files[0],raw=app.display.direct.get(file),kind=a.kind
  if(raw){
    if(raw.media_type==='audio')return <div className="hh-music"><div className="hh-waves">{Array.from({length:48},(_,i)=><i key={i} style={{height:(12+62*Math.abs(Math.sin(i*.32)*Math.sin(i*.92)))+'%'}}/>)}</div><span><MusicNotes/> {raw.duration?.toFixed(1)} s</span></div>
    return <Picture asset={raw} fill/>
  }
  const Icon=icons[kind]
  const words=(v.text||v.title).split(/\n/).filter(s=>s.trim()).slice(0,5)
  return <div className={'hh-paper hh-k-'+kind+(big?' hh-zoomed':'')}>
    {kind==='style'||kind==='brand'?<><Swatches raw={v.extra.palette}/><b>{v.title}</b><small>{v.extra.tone||v.extra.font||'视觉参考'}</small></>:
    kind==='template'?<><div className="hh-scenes">{words.slice(0,4).map((_,i)=><b key={i}><span>0{i+1}</span></b>)}</div><small>{v.text.trim().split('\n').filter(t=>t.trim()).length} 个镜头　/　{v.extra.format||'分镜模板'}</small></>:
    <><Icon/><p>{words.join(' ')}</p></>}
  </div>
}
export function StarButton({app,a}:{app:App;a:Thing}){
  return <button aria-label={(a.favorite?'取消收藏 ':'收藏 ')+last(a).title} title={a.favorite?'取消收藏':'收藏'} aria-pressed={a.favorite}
    className="hh-icon hh-star" disabled={app.busy} onClick={()=>app.fav(a.id)}><Star weight={a.favorite?'fill':'regular'}/></button>
}
export function Reason({children,good=false}:{children:ReactNode;good?:boolean}){
  return <div role="status" className={'hh-status'+(good?' is-ok':'')}>{good?<CheckCircle/>:<WarningCircle/>}<div>{children}</div></div>
}
export function match(a:Thing,q:string,v=last(a)){
  return q.toLocaleLowerCase().trim().split(/\s+/).every(s=>[v.title,v.text,...v.tags,...Object.values(v.extra),labels[a.kind]].join(' ').toLocaleLowerCase().includes(s))
}
export function Drawer({hub,addLocal}:{hub:Tools;addLocal:(k:string,point?:Point)=>void}){
  const [kind,filter]=useState<Kind|'all'>('all'),[q,search]=useState('')
  const app=hub.app
  const items=app.all.filter(a=>a.state==='active'&&(kind==='all'||kind===a.kind)&&match(a,q))
  return <aside className="hh hh-drawer" aria-label="画布资产抽屉">
    <div className="hh-row"><h3><Books/> 资产</h3><button className="hh-icon" onClick={hub.toggleTray} aria-label="收起资产抽屉"><X/></button></div>
    <label className="hh-search"><MagnifyingGlass/><input aria-label="检索可放入资产" value={q} placeholder="搜名称、标签、内容" onChange={e=>search(e.target.value)}/></label>
    <div className="hh-row"><select aria-label="抽屉分类" value={kind} onChange={e=>filter(e.target.value as Kind|'all')}><option value="all">全部类型</option>{kinds.map(k=><option key={k} value={k}>{labels[k]}</option>)}</select>
    <button className="hh-link" onClick={()=>app.go('assets')}>管理 <ArrowSquareOut/></button></div>
    <p>点一下放入，或拖到画布指定位置。</p>
    <div className="hh-items">{items.map(a=>{
      const v=last(a),k=keyOf(a),bad=violations(app.l,app.d,[k])
      return <button className="hh-pick" key={a.id} data-drag={a.id} title={bad[0]||v.title} disabled={app.busy||!!bad.length}
        aria-label={'放入 '+v.title} draggable={!bad.length&&!app.busy} onDragStart={e=>{e.dataTransfer.setData('application/x-yy-ref',k);e.dataTransfer.effectAllowed='copy'}}
        onClick={()=>addLocal(k)}><div><Cover app={app} a={a} v={v}/></div>
        <span><b>{v.title}</b><small>{bad.length?'待核验':labels[a.kind]+' · '+accent(a.scope)+' · '+showVer(k)}</small></span><Plus/></button>
    })}{!items.length&&<p>没有匹配的资产。可以换一个关键词。</p>}</div>
  </aside>
}
export function CanvasLink({hub,p}:{hub:Tools;p:Plan}){
  const app=hub.app,keys=p.refs||[]
  return <div className="hh hh-source">
    {keys.map(k=>{
      const r=resolve(app.l,k)
      if(!r||!visible(r.a,app.d))return <Reason key={k}>资产不可用</Reason>
      const bad=violations(app.l,app.d,[k], 'local',true)
      return <div key={k} className="hh-lock">
        <button className="hh-link" onClick={()=>app.go('assets',k)} title={r.v.title}><ClockCounterClockwise/><span>{r.v.title}</span><b>{showVer(k)}</b><ArrowSquareOut/></button>
        {bad.length?<Reason>{bad[0]}</Reason>:r.a.state==='archive'?<small>来源已归档，仅保留现有引用</small>:r.n!==r.a.editions.length&&
        <button className="hh-link" onClick={()=>app.go('assets',keyOf(r.a))}>有新版 v{r.a.editions.length}，点击查看</button>}
      </div>
    })}
    <button className="hh-ghost" disabled={app.busy||!p.text.trim()&&!p.clip_id} onClick={()=>hub.capture(p)}><Books/>存入资产中心</button>
  </div>
}
export function Preview({app,cmd}:{app:App;cmd:Extract<Command,{type:'preview'}>}){
  const r=resolve(app.l,cmd.key)
  const [pos,at]=useState(cmd.idx)
  if(!r||!visible(r.a,app.d))return null
  const file=r.v.files[pos],m=app.display.direct.get(file),f=app.l.files[file]
  return <Overlay title={r.v.title} hint={labels[r.a.kind]+'　/　'+limits[r.a.scope]+'　/　v'+r.n} close={app.close} wide>
    <div className="hh-scroll">
      {m&&<div className="hh-preview">
        {m.media_type==='video'?<video controls playsInline src={m.original}/>:m.media_type==='audio'?<audio controls src={m.original}/>:m.original?<img src={m.original} alt={m.label}/>:<Picture asset={m} fill/>}
      </div>}
      {f&&<p>{f.label}　·　{fkind(app.l,file)}</p>}
      {r.v.files.length>1&&<div className="hh-wrap">{r.v.files.map((s,i)=><button key={s} className="hh-ghost" aria-pressed={pos===i} onClick={()=>at(i)}>{i+1} · {app.display.direct.get(s)?.label}</button>)}</div>}
      <p className="hh-text">{r.v.text}</p>
      {Object.entries(r.v.extra).filter(([,val])=>!!val).map(([key,val])=><p key={key} className="hh-text">{val}</p>)}
      {r.a.state==='archive'&&<p><Archive/> 归档中</p>}
      <p className="hh-safety"><ShieldCheck/> 仅在本机查看。此操作不构成外发授权。</p>
    </div>
  </Overlay>
}

