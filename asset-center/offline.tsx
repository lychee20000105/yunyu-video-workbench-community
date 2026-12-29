import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Check, X } from '@phosphor-icons/react'
import {Studio} from './hubStudio'
import {ProjectVault,Stale} from './hubStore'
import {type Ledger,violations} from './hubModel'
import { dataOf, saveText, takeOf, template } from './host-view/board'
import type { BoardFields, CanvasViewProps, Preview } from './host-view/types'
import {Conflict, newDoc, ingest, expose, unpack, bundle } from './local'
import type { Saved, Stored, Entry } from './local'
import './offline.css'

const remember='yunyu.board.3.asset.selected',style='yunyu.board.3.asset.style'
function read(key:string){try{return localStorage.getItem(key)}catch{return null}}
function store(key:string,val:string){try{localStorage.setItem(key,val)}catch{/* session only */}}
function initialTheme(){
  try{
    const data=JSON.parse(read(style)||'{}')
    if(typeof data?.brand==='string'&&data.brand.length<=12&&['amber','pine','azure','brick'].includes(data.ink)&&typeof data.dark==='boolean')
      return {brand:String(data.brand),ink:String(data.ink),dark:Boolean(data.dark)}
  }catch{/* keep default */}
  return {brand:'云屿',ink:'amber',dark:false}
}
const fail=(e:unknown)=>(e instanceof Error?e.message:'无法读取本机项目')
type SetState=CanvasViewProps['saveState']
function Offline(){
  const [theme,setTheme]=useState(initialTheme)
  const [list,rows]=useState<Saved[]>([])
  const [doc,render]=useState<Saved|null>(null)
  const [status,statusTo]=useState<SetState>('clean')
  const [pending,busy]=useState(false)
  const [warn,note]=useState('')
  const [live,setLive]=useState(()=>expose([],''))
  const [session,turn]=useState(0)
  const [preview,pre]=useState<Preview|null>(null)
  const [startup,start]=useState('')
  const about=useRef<HTMLDialogElement>(null)
  const lib=useRef(new ProjectVault())
  const [ledger,assign]=useState<Ledger|null>(null)
  const ref=useRef<Saved|null>(null),files=useRef<Stored[]>([])
  const dirty=useRef(0),saved=useRef(0),changedMedia=useRef(false)
  const timer=useRef(0),blocked=useRef(false),active=useRef(false)
  const inflight=useRef<Promise<void>|null>(null)
  function identity(brand:string,ink:string,dark:boolean){
    const value={brand,ink,dark}
    setTheme(value);store(style,JSON.stringify(value));document.title=brand+' · 灵感画布 ｜ 本机研究版'
  }
  function mounted(item:Entry){
    window.clearTimeout(timer.current)
    ref.current=item.doc
    files.current=item.media
    dirty.current=0;saved.current=0;changedMedia.current=false;blocked.current=false
    setLive(expose(item.media,item.doc.client,item.doc));pre(null);note('');render(item.doc);statusTo('clean');turn(n=>n+1)
    store(remember,item.doc.id)
  }
  async function refresh(){rows(await lib.current.index())}
  function markError(e:unknown){
    if(e instanceof Conflict||e instanceof Stale){blocked.current=true;statusTo('conflict')}
    else statusTo('error')
    note(fail(e))
  }
  async function flush(){
    window.clearTimeout(timer.current)
    if(inflight.current)return inflight.current
    if(blocked.current)throw new Conflict()
    if(!ref.current||dirty.current===saved.current)return
    const save=async()=>{
      statusTo('saving')
      while(dirty.current!==saved.current&&ref.current){
        const n=dirty.current, earlier=ref.current
        const media=changedMedia.current?files.current:undefined
        const got=await lib.current.write(earlier,'update',media)
        if(ref.current?.id!==earlier.id)throw new Conflict()
        if(media===files.current)changedMedia.current=false
        const merged:Saved={...ref.current,revision:got.revision,touched:got.touched}
        ref.current=merged;render(merged)
        saved.current=n
        rows(old=>[got,...old.filter(q=>q.id!==got.id)])
      }
      statusTo('clean');note('')
    }
    const action=save()
    inflight.current=action
    try{await action}catch(e){markError(e);throw e}finally{inflight.current=null}
  }
  function update(patch:Partial<BoardFields>){
    if(!ref.current||blocked.current||active.current)return
    const fresh={...ref.current,...structuredClone(patch)}
    ref.current=fresh
    dirty.current++
    pre(null);render(fresh);statusTo('dirty')
    clearTimeout(timer.current)
    timer.current=window.setTimeout(()=>{void flush().catch(()=>{})},280)
  }
  function protect(action:()=>Promise<void>){
    if(active.current)return
    active.current=true;busy(true)
    action().catch(e=>{
      if(e instanceof Conflict||e instanceof Stale)markError(e)
      else note(fail(e))
    }).finally(()=>{active.current=false;busy(false)})
  }
  function open(id:string){
    protect(async()=>{await flush();mounted(await lib.current.load(id));await refresh()})
  }
  function reload(){
    protect(async()=>{
      clearTimeout(timer.current)
      if(inflight.current)await inflight.current.catch(()=>{})
      if((blocked.current||dirty.current!==saved.current)&&!window.confirm('会放弃当前窗口未保存的修改。要载入本机最新记录吗？'))return
      const docs=await lib.current.sync()
      const found=docs.find(v=>v.id===ref.current?.id)||docs.find(x=>x.client===ref.current?.client)||docs[0]
      if(found)mounted(await lib.current.load(found.id))
      else throw Error('已没有可读取的画布')
      await refresh()
    })
  }
  async function insert(d:Saved,media:Stored[]){
    const persisted=await lib.current.write(d,'add',media)
    mounted({doc:persisted,media});await refresh()
  }
  function create(copy=false){
    protect(async()=>{
      if(!copy)await flush()
      else {
        clearTimeout(timer.current)
        if(inflight.current)await inflight.current.catch(()=>{})
      }
      const base=ref.current
      if(!base)return
      if(copy){
        const clone=await lib.current.copy(base,files.current)
        mounted({doc:clone,media:files.current});await refresh()
      }else await insert(newDoc(template(),base.client),[])
    })
  }
  async function backup(){
    await flush()
    const d=ref.current
    if(!d)return
    if((await lib.current.load(d.id)).doc.revision!==d.revision)throw new Conflict()
    if(files.current.length)throw Error('本项目仍有旧版导入原件，请改用客户加密备份')
    if(!window.confirm('此旧版画布包为明文，不含授权记录。请仅用于自己的离线项目迁移。是否继续？'))return
    const bytes=await bundle(dataOf(d),files.current)
    if((await lib.current.load(d.id)).doc.revision!==d.revision)throw new Conflict()
    const url=URL.createObjectURL(bytes)
    const a=document.createElement('a')
    a.href=url;a.download=d.title.replace(/[\\/:*?"<>|\r\n]/g,'_')+'.yycanvas'
    a.click();setTimeout(()=>URL.revokeObjectURL(url),20000)
  }
  async function restore(file:File){
    await flush()
    const item=await unpack(file)
    if(!ref.current)throw Error('请先选择客户')
    const client=ref.current.client
    const hint=item.media.length?'其中 '+item.media.length+' 个本地原件将登记为项目临时资产，仅限本机使用。版本引用需用客户备份迁移。':'原包不带资产许可。'
    if(!window.confirm('将旧版画布导入「'+lib.current.head.clients.find(v=>v.id===client)?.name+'」。'+hint+'已核对来源并确认具有本机使用权限，继续吗？'))return
    item.doc.client=client
    if(item.media.length){
      const doc=await lib.current.migrate(item)
      mounted({doc,media:[]});await refresh()
    }else await insert(item.doc,[])
  }
  async function removeDoc(){
    await flush()
    const d=ref.current
    if(!d)return
    await lib.current.write(d,'delete')
    const others=(await lib.current.index()).filter(x=>x.client===d.client)
    if(others.length)mounted(await lib.current.load(others[0].id));else await insert(newDoc(template(),d.client),[])
    await refresh()
  }
  async function importFiles(arr:File[]){
    if(!ref.current)throw Error('请先打开项目')
    await flush()
    const old=ref.current.id
    const added=await ingest(arr,files.current)
    if(ref.current.id!==old)throw Error('项目已变化，已取消导入')
    files.current=[...files.current,...added]
    changedMedia.current=true
    const served=expose(files.current,ref.current.client,ref.current)
    setLive(served)
    return served.assets.filter(a=>added.some(m=>m.id===a.id))
  }
  function prepare(){
    protect(async()=>{
      await flush()
      const d=ref.current
      if(!d||!takeOf(d).text.trim())throw Error('请填写选中的开场')
      if((await lib.current.load(d.id)).doc.revision!==d.revision)throw new Conflict()
      const bad=violations(lib.current.head,d,takeOf(d).refs||[],'local')
      if(bad.length)throw Error('当前开场的来源受限。'+bad[0])
      const rawScript=[takeOf(d).text.trim(),d.body.trim()].filter(Boolean).join('\n')
      const script=rawScript.split(/\r?\n/).map(s=>s.trim()).filter(Boolean).join('\n')
      pre({title:d.title,rawScript,script,estimatedSec:Math.ceil(Array.from(script.replace(/\s/g,'')).length/4),
        hookTooLong:takeOf(d).text.length>30,bannedCount:0,oldDraft:false,revision:d.revision})
    })
  }
  function download(){
    protect(async()=>{
      const d=ref.current
      if(!d||!preview||d.revision!==preview.revision||dirty.current!==saved.current)throw Error('请重新核对文稿')
      if((await lib.current.load(d.id)).doc.revision!==d.revision){pre(null);throw new Conflict()}
      const bad=violations(lib.current.head,d,takeOf(d).refs||[],'local')
      if(bad.length){pre(null);throw Error('当前开场的来源受限。'+bad[0])}
      saveText(preview.title+'-口播稿.txt',preview.title+'\n\n'+preview.script+'\n')
      pre(null)
    })
  }
  useEffect(()=>{
    let here=true
    const handle=lib.current
    handle.subscribe=assign
    ;(async()=>{
      const all=await handle.init()
      if(!here)return
      const selected=all.find(d=>d.id===read(remember))||all[0]
      const item=await handle.load(selected.id)
      if(!here)return
      rows(all);mounted(item)
      document.title=theme.brand+' · 灵感画布 ｜ 本机研究版'
    })().catch(e=>start(fail(e)))
    const before=(e:BeforeUnloadEvent)=>{if(dirty.current!==saved.current){e.preventDefault();e.returnValue=''}}
    const hidden=()=>{if(document.visibilityState==='hidden')void flush().catch(()=>{})}
    const drop=(e:DragEvent)=>{if(e.dataTransfer?.types.includes('Files'))e.preventDefault()}
    window.addEventListener('beforeunload',before)
    window.addEventListener('drop',drop);window.addEventListener('dragover',drop)
    document.addEventListener('visibilitychange',hidden)
    return()=>{here=false;clearTimeout(timer.current);handle.subscribe=undefined;handle.close();window.removeEventListener('beforeunload',before)
      window.removeEventListener('drop',drop);window.removeEventListener('dragover',drop);document.removeEventListener('visibilitychange',hidden)}
  },[])
  useEffect(()=>()=>live.release(),[live])
  return <div className="yy-shell" data-theme={theme.dark?'darkroom':'gallery-light'} data-color={theme.ink}>
    {doc&&ledger?<Studio current={()=>ref.current} doc={doc} docs={list} media={files.current} session={session} db={lib.current} l={ledger} flush={flush} refresh={refresh} change={open}
      about={()=>about.current?.showModal()} canvas={{
        document:doc,workspaceId:doc.client,assets:live.assets,saveState:status,update,reload,onSaveAs:()=>create(true),onSave:()=>void flush().catch(()=>{}),
        preview,onPreview:prepare,onHandoff:download,onClosePreview:()=>pre(null),conflict:status==='conflict',busy:pending,
        message:warn,onSelectBoard:open,onCreateBoard:()=>create(false),offline:{...theme,persistent:lib.current.durable,setIdentity:identity,importFiles,backup,restore,removeDoc}
      }}/>:
      <div className="yy-boot">{startup||'正在打开本机画布…'}{startup&&<button onClick={()=>location.reload()}>重新打开</button>}</div>}
    <dialog ref={about} className="yy-info" aria-label="关于与授权">
      <button aria-label="关闭关于" onClick={()=>about.current?.close()}><X/></button>
      <h2>云屿资产中心与画布 · 第三版</h2>
      <p><Check/>此页可以在本机编辑和导入素材，试写使用预置句子，不发出业务请求。</p>
      <p>通过顶部客户名切换茶馆与婚礼样例。从资产中心可创建八类资产，画布支持拖放和另存。画布右上角「更多操作」可以更换品牌。</p>
      <p>导入的原件副本保存在当前浏览器，浏览器清理、无痕窗口、换设备或文件位置变化均可能导致记录不可用。请用 .yyvault 备份当前客户并记住独立口令。仅不含资产引用和本地原件的画布能单独导出旧版 .yycanvas，旧包未加密。两种文件都不宜直接交给客户。</p>
      <p>示例使用合成画面和音频。仅用于研究，不授予样张、字体、人物或第三方模型的商用权。本机页面不具备账号隔离，不要放入真实敏感材料。此研究版不连接正式工作台，也不直接向混剪台写入文件。正式集成测试在独立副本中完成。</p>
      <details><summary>第三方开源组件与许可原文</summary><pre>{document.getElementById('notices')?.textContent}</pre></details>
    </dialog>
  </div>
}
createRoot(document.getElementById('root')!).render(<Offline/>)
