import {useEffect,useMemo,useRef,useState} from 'react'
import {Aperture,BookOpen,Check,CloudSlash,CaretDown,Plus,MoonStars,Sun,Stack,Folders,TreeStructure,WarningCircle,ArrowsClockwise} from '@phosphor-icons/react'
import CanvasView,{type LocalExtras} from './host-view/CanvasView'
import {type CanvasViewProps} from './host-view/types'
import {type Plan,type Point,uid} from './host-view/board'
import {type Saved,type Stored} from './local'
import {ProjectVault} from './hubStore'
import {type Ledger,type Kind,type Thing,visible,exposeMedia,resolve,keyOf,ensure,makeAsset,mediaID,violations} from './hubModel'
import {type Tools,type Command,type App,message} from './hubControls'
import {HubOverlay} from './hubDialogs'
import {Manager} from './hubManager'
import './hub.css'

interface Input{
 canvas:CanvasViewProps & {offline:LocalExtras}
 current:()=>Saved|null;doc:Saved;docs:Saved[];l:Ledger;db:ProjectVault;media:Stored[];session:number
 flush:()=>Promise<void>;refresh:()=>Promise<void>;change:(id:string)=>void;about:()=>void
}
export function Studio(s:Input){
  const d=s.doc,db=s.db,l=s.l,o=s.canvas.offline
  const [page,view]=useState<'assets'|'canvas'>(()=>location.hash==='#canvas'?'canvas':'assets')
  const [dialog,open]=useState<Command|null>(null)
  const [tray,flip]=useState(false),[menu,drop]=useState(false)
  const [working,work]=useState(false),[change,flag]=useState(false)
  const [target,set]=useState({k:'',ticket:0})
  const [request,queue]=useState<Tools['request']>(null)
  const [toast,note]=useState('')
  const active=useRef(false),ticket=useRef(0),time=useRef(0)
  const gate=useRef<HTMLDivElement>(null)
  const channel=useRef<BroadcastChannel|null>(null)
  const clientName=l.clients.find(t=>t.id===d.client)?.name||'当前客户'
  const display=useMemo(()=>exposeMedia(l,d),[l,d.id,d.client])
  const [,recheck]=useState(0)
  useEffect(()=>{
    let t=0
    const refresh=()=>{
      clearTimeout(t)
      recheck(n=>n+1)
      t=window.setTimeout(refresh,86400000-((Date.now()+28800000)%86400000)+25)
    }
    window.addEventListener('focus',refresh)
    document.addEventListener('visibilitychange',refresh)
    refresh()
    return()=>{clearTimeout(t);window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',refresh)}
  },[])
  const busy=s.canvas.busy||working||s.canvas.conflict||change
  const all=useMemo(()=>l.things.filter(a=>visible(a,d)),[l,d.id,d.client])
  const boards=s.docs.filter(q=>q.client===d.client)
  const activeID=useRef(d.id);activeID.current=d.id
  useEffect(()=>()=>display.release(),[display])
  useEffect(()=>{open(null);drop(false);flip(false);set({k:'',ticket:0});queue(null)},[d.id])
  useEffect(()=>{
    if(location.hash==='#cat')open({type:'cat'})
    const offer=()=>{if(location.hash==='#cat'&&!document.querySelector('dialog[open]'))open({type:'cat'})}
    window.addEventListener('hashchange',offer)
    return()=>window.removeEventListener('hashchange',offer)
  },[])
  useEffect(()=>{
    if(!('BroadcastChannel'in window))return
    const c=new BroadcastChannel('yy-assets-3-versions')
    channel.current=c
    db.onCommit=tick=>c.postMessage({tick})
    c.onmessage=e=>{if(e.data?.tick>db.head.tick)flag(true)}
    return()=>{db.onCommit=undefined;c.close();channel.current=null}
  },[db])
  useEffect(()=>{setTitle()},[page,o.brand])
  function setTitle(){document.title=o.brand+' · '+(page==='assets'?'资产中心':'灵感画布')+' ｜ 本机研究版'}
  useEffect(()=>{
    const hide=(e:Event)=>{if(!gate.current?.contains(e.target as Node))drop(false)}
    const key=(e:KeyboardEvent)=>{if(e.key==='Escape')drop(false)}
    document.addEventListener('pointerdown',hide);document.addEventListener('keydown',key)
    return()=>{document.removeEventListener('pointerdown',hide);document.removeEventListener('keydown',key);clearTimeout(time.current)}
  },[])
  function notice(t:string){note(t);clearTimeout(time.current);time.current=window.setTimeout(()=>note(''),4700)}
  function go(p:'assets'|'canvas',k?:string){
    if(k)set({k,ticket:++ticket.current})
    else if(p==='assets')set({k:'',ticket:++ticket.current})
    drop(false);view(p)
    if(p==='assets'){flip(false);void s.flush().catch(e=>notice(message(e)))}
  }
  async function mutate(fn:(l:Ledger,docs:Saved[])=>string|void,tick=l.tick){
    ensure(!active.current&&!busy,'还有一项操作未完成，请稍候')
    active.current=true;work(true)
    try{
      await s.flush()
      ensure(activeID.current===d.id,'项目已经改变')
      const result=await db.modify(tick,(next,docs)=>{
        ensure(docs.some(q=>q.id===d.id&&q.client===d.client),'这个项目已被移除')
        return fn(next,docs)
      })

      await s.refresh();return result
    }catch(e){if(message(e).includes('其他窗口'))flag(true);throw e}
    finally{active.current=false;work(false)}
  }
  function move(id:string){
    if(s.canvas.busy||working)return
    drop(false)
    if(id!==d.id)s.change(id)
  }
  function insert(k:string,point?:Point,others:string[]=[]){
    if(busy||request)return
    const deny=violations(db.head,d,[k,...others])
    if(deny.length){notice(deny[0]);return}
    queue({key:k,point,others,ticket:++ticket.current,doc:d.id});go('canvas')
  }
  function fav(id:string){
    void mutate(next=>{
      const a=next.things.find(x=>x.id===id);ensure(a&&visible(a,d),'当前项目看不到这份资产');a.favorite=!a.favorite
    }).catch(e=>notice(message(e)))
  }
  function capture(p:Plan,kind?:Kind){
    if(!p.text.trim()&&!p.clip_id){notice('先写下一句话或选一份素材');return}
    const pRef=p.refs?.find(k=>mediaID(k)===p.clip_id)
    const original=pRef?resolve(l,pRef)?.v.files[0]:undefined
    const media=original||p.clip_id||undefined
    const found=media&&display.direct.get(media)
    const label=(found?found.label:s.media.find(f=>f.id===media)?.label)||p.text.trim().split('\n')[0]||p.label
    const use:Kind=kind||(p.clip_id?'media':'prompt')
    open({type:'edit',kind:use,capture:{kind:use,projectOnly:!!media?.startsWith('local_'),title:label.slice(0,45),clip:media,text:p.text.slice(0,1000),parents:p.refs||[],origin:'画布收存 · '+p.label}})
  }
  async function gen(p:Plan,output:string,prompt:string,extras:boolean){
    const keys=p.refs||[]
    return await mutate(next=>{
      const refused=violations(next,d,keys)
      ensure(!refused.length,refused[0])
      const a:Thing=makeAsset(d,'generation','project')
      const stamp=new Date().toLocaleTimeString('zh-CN',{hour12:false})
      a.editions.push({title:'试写 · '+p.label+' · '+stamp,text:output,files:[],parents:keys,grant:['local'],evidence:'本机预写示例，仅限研究',
        until:'',at:Date.now(),memo:'本地预演后自动记录',tags:['试写','未外发'],extra:{
          model:'本机预置回复 · 未调用 API',request:prompt.slice(0,1200),params:'单条开场'+(extras?' + 选题':'')+'，不含图像；预演未消耗 Token',job:uid('trial'),cost:'¥0.00 · 无供应商订单'
        }})
      next.things.unshift(a);return keyOf(a)
    }) as string
  }
  const app:App={db,l,d,current:s.current,flush:s.flush,docs:s.docs,media:s.media,display,clientName,busy,all,
    open,close:()=>open(null),notice,go,insert,select:k=>set({k,ticket:++ticket.current}),mutate,change:move,refresh:s.refresh,
    jumpAfterSave:(k,show)=>{if(show)go('assets',k);else notice('已保存')},fav,precheck:(keys,p)=>violations(l,d,keys,p)}
  const hub:Tools={app,request,ack:(t,e)=>{queue(old=>old?.ticket===t?null:old);if(e)notice(e)},
    capture,gen,active:page==='canvas',blocked:!!dialog||!!menu,back:()=>go('assets'),tray,toggleTray:()=>flip(x=>!x),restore:k=>go('assets',k)}
  const assets=useMemo(()=>[...s.canvas.assets,...display.refs],[s.canvas.assets,display])
  const handleSync=async()=>{
    try{await s.flush();const data=await db.sync();await s.refresh();if(data.find(t=>t.id===d.id)?.revision!==d.revision)s.canvas.reload();flag(false);notice('已重新核对本机记录')}
    catch(e){notice(message(e))}
  }
  return <>
    <header className="hh hh-top">
      <div className="hh-top-left">
        <span className="hh-mark"><Aperture size={22} weight="regular"/></span><strong>{o.brand}</strong><i/>
        <nav><button onClick={()=>go('assets')} aria-pressed={page==='assets'} data-view="assets"><Stack/>资产中心</button><button onClick={()=>go('canvas')} aria-pressed={page==='canvas'} data-view="canvas"><TreeStructure/>灵感画布</button></nav>
      </div>
      <div className="hh-top-right">
        <span className="hh-mode"><CloudSlash/>{db.durable?'本机研究版':'临时会话'}</span>
        <div ref={gate} className="hh-swap">
          <button aria-label="切换客户" className="hh-client" aria-expanded={menu} onClick={()=>drop(!menu)}><i>{clientName[0]}</i><span>{clientName}</span><CaretDown/></button>
          {menu&&<div className="hh-customers">
            <small>客户工作区　/　本机模拟</small>
            {l.clients.map(c=><button disabled={busy} aria-pressed={c.id===d.client} key={c.id} onClick={()=>{const item=s.docs.find(t=>t.client===c.id);if(item)move(item.id);else drop(false)}}><Folders/>{c.name} {d.client===c.id&&<Check/>}</button>)}
            {!l.clients.some(c=>c.example==='porcelain-1')&&<button disabled={busy} onClick={()=>{drop(false);open({type:'cat'})}}><BookOpen/>体验瓷猫示例</button>}
            <button disabled={busy} onClick={()=>{drop(false);open({type:'addClient'})}}><Plus/>新建客户</button>
          </div>}
        </div>
        <button className="hh-icon hh-sun" aria-label={o.dark?'切换日间':'切换暗房'} title={o.dark?'切换日间':'切换暗房'} onClick={()=>o.setIdentity(o.brand,o.ink,!o.dark)}>{o.dark?<Sun/>:<MoonStars/>}</button>
        <button className="hh-icon hh-info" aria-label="关于与授权" title="关于与授权" onClick={s.about}><BookOpen/></button>
      </div>
    </header>
    {(!db.durable||change||page==='assets'&&s.canvas.message)&&<div className="hh hh-warning" role="alert">
      <WarningCircle/>{!db.durable?'本次仅暂存，请关闭页面前导出客户备份。':change?'另一窗口更新了资产，请同步后再使用。':s.canvas.message}
      {change&&<button className="hh-link" onClick={()=>void handleSync()}><ArrowsClockwise/>同步本机版本</button>}
      {s.canvas.conflict&&<button onClick={()=>go('canvas')}>到画布处理</button>}
    </div>}
    {page==='assets'&&<Manager key={d.id} app={app} target={target} switchProject={()=>open({type:'project'})}/>}
    <div hidden={page!=='canvas'} className="hh-canvas-stage">
      <CanvasView {...s.canvas} key={d.id+'-'+s.session} boards={boards} assets={assets} hub={hub}/>
    </div>
    {dialog&&<HubOverlay app={app} cmd={dialog} empty={()=>s.canvas.onCreateBoard?.()}/>}
    {!!toast&&<button className="hh-toast" role="status" onClick={()=>note('')}>{toast}</button>}
  </>
}

