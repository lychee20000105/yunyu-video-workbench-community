import { useEffect, useMemo, useRef, useState } from 'react'
import type { BoardFields, CanvasViewProps, OpeningId } from './types'
import type { Item, Plan, Point } from './board'
import { add, adopt, clamp, connect, dataOf, destination, detach, edit, elements, gallery, graph, hasScript, isArchive, isOpening, isPin, letters, usageBytes, pin, position, remove, reorder, takeOf, uid, validate } from './board'
import { Books, UserFocus, Aperture, Archive, ArrowClockwise, ArrowCounterClockwise, ArrowLeft, ArrowRight, CaretDown, Check, CheckCircle, CloudSlash, Copy, DotsThree, DownloadSimple, FloppyDisk, Flask, FolderOpen, GitBranch, Images, ListBullets, MoonStars, NotePencil, PencilSimple, Plus, Question, ShieldCheck, Stack, Sun, Swatches, Trash, TreeStructure, UploadSimple, WarningCircle } from '@phosphor-icons/react'
import Stage,{ Picture } from './Stage'
import type { Media } from './Stage'
import { ModalFeedback, Dialog, Handoff, Inspector, Sheet, Strip, Topic, Writing } from './Panels'
import {Drawer,type Tools} from '../hubControls'
import {allKeys,addToBoard,checkReuse,uniq,violations} from '../hubModel'
import './creative.css'

export type LocalExtras={
  brand:string; ink:string; dark:boolean; persistent:boolean
  setIdentity:(brand:string,ink:string,dark:boolean)=>void
  importFiles:(files:File[])=>Promise<Media[]>
  backup:()=>Promise<void>
  restore:(file:File)=>Promise<void>
  removeDoc:()=>Promise<void>
}
type Props=CanvasViewProps & { offline?:LocalExtras;hub?:Tools }
type Pane='menu'|'docs'|'topic'|'history'|'media'|'replace'|'write'|'adopt'|'shot'|'large'|'preflight'|'support'|'brand'|'purge'
const stateWords={clean:'已保存',dirty:'待保存',saving:'保存中',error:'未保存',conflict:'有新版本'}
function clickedInput(t:EventTarget|null){return t instanceof HTMLElement&&(t.isContentEditable||/INPUT|TEXTAREA|SELECT/.test(t.tagName))}
function freeNode(it?:Plan|null,kind:Item['kind']='shot'):Item{
  return {id:uid(),kind,text:(it?.text||'').slice(0,1000),clip_id:it?.clip_id||null,refs:it?.refs}
}
function Branding({o,close}:{o:LocalExtras;close:()=>void}){
  const [name,n]=useState(o.brand),[ink,set]=useState(o.ink)
  return <Dialog title="试换工作室品牌" sub="只调整本机预览。开源声明和示例说明始终保留。" close={close} dirty={name!==o.brand||ink!==o.ink} saveQuick={()=>{if(name.trim()){o.setIdentity(name.trim(),ink,o.dark);close()}}}>
    <label className="yy-field">工作室名称<input maxLength={12} value={name} onChange={e=>n(e.target.value)} aria-label="工作室名称"/></label>
    <div className="yy-swatches">{[['amber','琥珀'],['pine','松绿'],['azure','海蓝'],['brick','陶红']].map(([id,label])=><button key={id} data-color={id} aria-pressed={ink===id} onClick={()=>set(id)}><i/>{label}</button>)}</div>
    <div className="yy-end"><button onClick={()=>{n('云屿');set('amber')}}>恢复云屿配色</button><button className="yy-primary" disabled={!name.trim()} onClick={()=>{o.setIdentity(name.trim(),ink,o.dark);close()}}>应用</button></div>
  </Dialog>
}
export default function CanvasView(p:Props){
  const {document:doc,assets,offline:o,hub:h}=p
  const [menu,context]=useState<{key:string;x:number;y:number}|null>(null)
  const handled=useRef(0)
  const selectMenu=useRef<HTMLDivElement>(null)
  useEffect(()=>{
    if(!menu)return
    const dismiss=(e:Event)=>{if(!selectMenu.current?.contains(e.target as Node))context(null)}
    const key=(e:KeyboardEvent)=>{if(e.key==='Escape')context(null)}
    window.addEventListener('pointerdown',dismiss);window.addEventListener('keydown',key)
    return()=>{window.removeEventListener('pointerdown',dismiss);window.removeEventListener('keydown',key)}
  },[menu])
  const board=useMemo(()=>dataOf(doc),[doc])
  const [id,select]=useState<string>(doc.pick)
  const [notice,say]=useState(''), [modal,show]=useState<Pane|null>(null),[view,switchView]=useState<'map'|'list'>('map')
  const [sendBrief,chooseBrief]=useState(false)
  useEffect(()=>{if(modal!=='preflight')chooseBrief(false)},[modal])
  const [index,at]=useState(0),[slot,take]=useState<OpeningId>(doc.pick)
  const [focus,fit]=useState(0),[center,centerOn]=useState<{id:string;n:number}|null>(null)
  const [waiting,wait]=useState(false)
  const [speed,change]=useState(0)
  const prev=useRef<BoardFields[]>([]),next=useRef<BoardFields[]>([])
  const last=useRef(board);last.current=board
  const currentProps=useRef(p);currentProps.current=p
  const file=useRef<HTMLInputElement>(null),backup=useRef<HTMLInputElement>(null)
  const locked=p.busy||p.conflict||waiting||!!h?.blocked||!!h?.app.busy
  const now=useMemo(()=>elements(board),[board])
  const current=now.find(n=>n.id===id)??now.find(n=>n.id===board.pick)??now[0]
  const getAsset=(cid:string|null|undefined)=>assets.find(a=>a.id===cid) as Media|undefined
  const asset=getAsset(current?.clip_id)
  const seq=gallery(board)
  const shot=seq[index],shotAsset=getAsset(shot?.clip_id)
  const archives=graph(board).nodes.filter(n=>isArchive(n.id))
  const active=takeOf(board)
  const close=()=>show(null)
  useEffect(()=>{if(modal)say('')},[modal])
  const sayError=(e:unknown)=>say(e instanceof Error?e.message:'请检查画布内容')
  useEffect(()=>{if(!notice)return;const t=setTimeout(()=>say(''),3700);return()=>clearTimeout(t)},[notice])
  function resetHistory(){
    prev.current=[];next.current=[];change(k=>k+1)
  }
  function commit(make:(b:BoardFields)=>BoardFields,word='',remember=true){
    if(locked){say(p.conflict?'请先保留副本或重新载入':'有操作正在处理，请稍候');return false}
    try{
      const before=last.current
      const result=make(before)
      validate(result)
      if(h)checkReuse(h.app.db.head,h.app.d,before,result)
      if(JSON.stringify(result)===JSON.stringify(before))return true
      if(remember){
        prev.current=[...prev.current.slice(-39),before]
        next.current=[]
      }
      last.current=result
      currentProps.current.update(result)
      change(k=>k+1)
      if(word)say(word)
      return true
    }catch(err){sayError(err);return false}
  }
  function travel(redo=false){
    if(locked)return
    const from=redo?next:prev,to=redo?prev:next
    const target=from.current.at(-1)
    if(!target)return
    const before=last.current
    if(commit(()=>target,redo?'已重做':'已撤销',false)){
      from.current.pop()
      to.current.push(before)
      change(k=>k+1)
    }
  }
  const selectCard=(key:string)=>{
    select(key)
    centerOn(v=>({id:key,n:(v?.n||0)+1}))
  }
  function newly(key:string){
    close();switchView('map');selectCard(key);fit(t=>t+1)
  }
  function insertAsset(key:string,at?:Point,others:string[]=[]){
    if(!h||locked||!h.active)return
    try{
      let {result,selected}=addToBoard(last.current,h.app.d,h.app.l,key,at)
      for(const [i,k]of others.entries()){
        const next:Point|undefined=at?[at[0]+((i+1)%3)*478,at[1]+Math.floor((i+1)/3)*186]:undefined
        result=addToBoard(result,h.app.d,h.app.l,k,next).result
      }
      if(commit(()=>result,'已放入所选版本，原卡与分镜保持不变')){
        newly(selected)
        if(h.tray&&window.innerWidth<=840)h.toggleTray()
      }
    }catch(err){sayError(err)}
  }
  useEffect(()=>{
    const todo=h?.request
    if(!h||!todo||!h.active||todo.ticket===handled.current||locked)return
    handled.current=todo.ticket
    if(todo.doc!==doc.id){h.ack(todo.ticket,'画布已变化，未添加');return}
    insertAsset(todo.key,todo.point,todo.others);h.ack(todo.ticket)
  },[h?.request,h?.active,locked,doc.id])
  function setMedia(card:Media){
    if(modal==='replace'&&current&&!current.frozen){
      if(commit(b=>edit(b,current.id,{clip_id:card.id}),'已更新当前卡。已有分镜保留原图。'))close()
      return
    }
    const replace=modal==='replace'&&current?.frozen
    const it={...freeNode(replace?current:undefined,replace?'shot':'asset'),clip_id:card.id}
    if(commit(b=>add(b,it,replace?current?.id:undefined),replace?'已换图另建分支，采用版保持不变':'素材已放入画布'))newly(it.id)
  }
  function appendNote(kind:Item['kind']='note'){
    const it=freeNode(undefined,kind)
    if(commit(b=>add(b,it,current?.id))){
      newly(it.id);show('write')
    }
  }
  function branch(item?:Plan,text?:string,record?:string){
    if(!item)return appendNote('shot')
    const it=freeNode(item)
    if(text!==undefined)it.text=text
    if(record)it.refs=uniq([...(item.refs||[]),record])
    if(commit(b=>add(b,it,item.id),text===undefined?'新分支可单独编辑':'已放入预写分支，没有发送请求'))newly(it.id)
  }
  function inspect(key:string){
    const c=now.find(x=>x.id===key)
    if(!c)return
    select(key)
    show(c.kind==='brief'?'topic':c.frozen?'large':'write')
  }
  function adoptHere(){
    if(!current)return
    if(isOpening(current.id)){
      const target=current.id
      if(commit(b=>adopt(b,current,target),'已采用 '+target+'，后续可从它另建分支'))close()
    }else{
      take(destination(board,current.id))
      show('adopt')
    }
  }
  function pinOne(){
    if(!current||['brief','note'].includes(current.kind)){say('先选择一张开场或素材卡');return}
    if(commit(b=>pin(b,current),'已加入分镜。保留此刻的画面和文案。')){
      requestAnimationFrame(()=>rail.current?.querySelector('.yy-strip-rail')?.scrollTo({left:100000,behavior:'smooth'}))
    }
  }
  function start(){
    if(commit(b=>({...b,brief:b.brief||'写下这次想让观众看到的瞬间。'})))newly('source')
  }
  function reorderShots(a:number,b:number){
    if(commit(x=>reorder(x,a,b),'镜头顺序已更新'))at(b)
  }
  function dropShot(i:number){
    const item=seq[i]
    if(!item)return
    if(commit(b=>{
      if(isPin(item.id))return remove(b,item.id)
      const e=graph(b)
      return {...b,extra:{...e,sequence:e.sequence.filter(id=>id!==item.id)}}
    },'已移出分镜，可撤销'))close()
  }
  function relocate(moves:Record<string,Point>){
    if(!Object.entries(moves).some(([k,pt])=>pt.some((v,i)=>position(last.current,k)[i]!==v)))return
    commit(b=>{
      const e=graph(b)
      return {...b,extra:{...e,positions:{...e.positions,...moves}}}
    })
  }
  function erase(){
    if(current&&commit(b=>remove(b,current.id),'已移除卡片，分镜快照保留'))select(board.pick)
  }
  async function importLocal(files:File[],point?:Point){
    if(!o||locked||!files.length)return
    if(h){
      if(files.length>6){say('一次最多选 6 份原件');return}
      close()
      h.app.open({type:'edit',kind:'media',batch:files,boardDrop:{point}})
      return
    }
    const from=doc.id
    wait(true)
    try{
      const imported=await o.importFiles(files)
      if(currentProps.current.document.id!==from||!imported.length)return
      const list=imported.map(m=>({...freeNode(undefined,'asset'),clip_id:m.id}))
      if(commit(b=>list.reduce((base,it,i)=>add(base,it,undefined,point?[point[0]+Math.floor(i/3)*478,point[1]+i%3*186]:undefined),b),'已在本机存入 '+imported.length+' 份素材'))newly(list[0].id)
    }catch(err){sayError(err)}finally{wait(false)}
  }
  async function run(action:()=>Promise<void>){
    if(locked)return
    wait(true)
    try{await action();close()}catch(err){sayError(err)}finally{wait(false)}
  }
  const rail=useRef<HTMLDivElement>(null)
  const openShot=(i:number)=>{at(i);show('shot')}
  const full=()=>switchView(view==='map'?'list':'map')
  const strip={value:board,assets,open:openShot,move:reorderShots,full,add:pinOne,busy:locked}
  const keyOps=useRef<(e:KeyboardEvent)=>void>(()=>{})
  keyOps.current=(e:KeyboardEvent)=>{
    if((h&&(!h.active||h.blocked))||menu||e.defaultPrevented||e.isComposing||modal||p.preview||clickedInput(e.target)||p.busy||waiting)return
    if(e.metaKey||e.ctrlKey){
      if(e.key.toLowerCase()==='z'){e.preventDefault();travel(e.shiftKey)}
      if(e.key.toLowerCase()==='s'){e.preventDefault();p.onSave()}
      return
    }
    if(e.key==='?'&&!p.conflict){e.preventDefault();show('support')}
    if(e.key===' '&&current&&current.kind!=='brief'&&!(e.target instanceof HTMLElement&&e.target.closest('button,.react-flow__node'))){e.preventDefault();show('large')}
  }
  const root=useRef<HTMLElement>(null)
  useEffect(()=>{
    const listen=(e:KeyboardEvent)=>{if(root.current?.getClientRects().length)keyOps.current(e)}
    window.addEventListener('keydown',listen)
    return ()=>window.removeEventListener('keydown',listen)
  },[])
  const snippet=current?.kind==='brief'?'':(current?.text||'').trim()
  const selectedBrief=sendBrief?board.brief.trim():''
  const exampleMessage='把下面的开头改写为一句可朗读的中文，保留原意，不新增事实。只输出含 opening 字段的 JSON 对象。\n开头｜'+snippet+(selectedBrief?'\n选题｜'+selectedBrief:'')
  const exampleBody=JSON.stringify({enable_thinking:false,max_tokens:256,messages:[{content:exampleMessage,role:'user'}],model:'qwen-plus-2025-12-01',response_format:{type:'json_object'},stream:false})
  const exampleBytes=new TextEncoder().encode(exampleBody).byteLength
  const invalid=!snippet||Array.from(snippet).length>280||Array.from(selectedBrief).length>400
  const outbound={目的:'改写一条开场',参考文字:snippet,创作意图:selectedBrief||'不包含',图像:[] as string[],视频:[] as string[]}
  const prewritten=current?.clip_id?.startsWith('sea')?'说好只看一眼，他们却一起走到了日落。':current?.clip_id?.startsWith('rain')?'本来只想躲场雨，却在窗边坐了一下午。':'我剪掉了开场白，留下那段安静的声音。'
  async function simulate(){
    if(!current||locked||invalid)return
    if(!h){branch(current,prewritten);return}
    try{
      const sample=freeNode(current);sample.text=prewritten
      sample.refs=uniq([...(sample.refs||[]),'a_00000000000000000000@1'])
      validate(add(last.current,sample,current.id))
      wait(true)
      const k=await h.gen(current,prewritten,exampleMessage+'',sendBrief)
      branch(current,prewritten,k)
    }catch(err){sayError(err)}finally{wait(false)}
  }
  const simulatedWarnings=h&&current?.refs?.length?h.app.precheck(current.refs,'model'):[]
  const menuCard=menu&&now.find(x=>x.id===menu.key)
  const ratio=clamp(Math.round(usageBytes(board).extra/32128*100),0,100)
  const detailItem=modal==='shot'?shot:current,large=modal==='shot'?shotAsset:asset
  return <section className="yy-creative" data-testid="canvas-view" aria-label="灵感画布" ref={root}>
    <header className="yy-topbar">
      <div className="yy-start">
        <button className="yy-name" disabled={p.busy||waiting} onClick={()=>show('docs')} title={board.title}><FolderOpen size={18}/><b>{board.title}</b><CaretDown size={14}/></button>
        <button title="编辑选题与正文" aria-label="编辑选题" className="yy-icon yy-rename" onClick={()=>show('topic')} disabled={locked}><PencilSimple/></button>
        <output className="yy-state" data-testid="canvas-status" data-state={p.saveState}>
          {o&&!o.persistent?<><WarningCircle/>仅本次</>:p.saveState==='clean'?<><CheckCircle/>已存本机</>:stateWords[p.saveState]}
        </output>
      </div>
      <div className="yy-tabs" aria-label="切换视图">
        <button aria-pressed={view==='map'} onClick={()=>switchView('map')}><TreeStructure/>画布</button>
        <button aria-pressed={view==='list'} onClick={()=>switchView('list')}><ListBullets/>分镜单</button>
      </div>
      <div className="yy-tools">
        <button className="yy-icon" aria-label="撤销" title="撤销 ⌘Z" disabled={!prev.current.length||locked} onClick={()=>travel()}><ArrowCounterClockwise/></button>
        <button className="yy-icon" aria-label="重做" title="重做 ⇧⌘Z" disabled={!next.current.length||locked} onClick={()=>travel(true)}><ArrowClockwise/></button>
        <i/>
        <button className="yy-icon" aria-label="版本存档" title="被替换的开场" disabled={locked} onClick={()=>show('history')}><Archive/></button>
        <button className="yy-add-media" onClick={()=>show('media')} disabled={locked}><Images/>素材</button>
        <button aria-label="更多操作" title="更多操作" className="yy-icon" disabled={p.busy||waiting} onClick={()=>show('menu')}><DotsThree weight="bold" size={22}/></button>
      </div>
    </header>
    {(p.conflict||p.message||(o&&!o.persistent))&&<div data-testid="canvas-message" className="yy-issue" role="alert">
      <span><WarningCircle/>{p.message||(p.conflict?'另一窗口有更新，请保留本地副本。':'浏览器没有可用的本地数据库，请及时导出项目。')}</span>
      {p.saveState==='error'&&p.onDiscardLocal&&<button onClick={p.onDiscardLocal}>放弃本机改动</button>}
      {p.conflict&&<div className="yy-actions"><button onClick={()=>{resetHistory();p.reload()}}>重新载入</button><button onClick={p.onSaveAs}>另存副本</button></div>}
    </div>}
    {h&&menuCard&&menu&&<div className="hh hh-context-menu" ref={selectMenu} style={{left:menu.x,top:menu.y}} role="menu">
      <button onClick={()=>{context(null);h.capture(menuCard,'character')}}><UserFocus/>存入角色库</button>
      <button onClick={()=>{context(null);h.capture(menuCard)}}><Books/>存入资产中心</button>
      <button onClick={()=>{context(null);branch(menuCard)}}><GitBranch/>新建分支</button>
    </div>}
    <div className="yy-work">
      {h?.tray&&view==='map'&&<Drawer hub={h} addLocal={insertAsset}/>}
      <div className="yy-stage-side">
        {view==='map'?<>
          <div className="yy-layout">
            <div className="yy-left" aria-label="卡片工具">
              {h&&<button title="调取入库资产" aria-label="画布资产抽屉" aria-pressed={h.tray} disabled={locked} onClick={h.toggleTray}><Books/></button>}
              <button title="新建素材卡" aria-label="放入素材" disabled={locked} onClick={()=>show('media')}><Images/></button>
              <button title="新建文字分支" aria-label="新建文字分支" disabled={locked} onClick={()=>appendNote('shot')}><Plus/></button>
              <button title="添加便签" aria-label="添加便签" disabled={locked} onClick={()=>appendNote()}><NotePencil/></button>
              <button title="从选中卡分支" aria-label="从当前卡分支" disabled={locked||!current} onClick={()=>branch(current)}><GitBranch/></button>
              <i/>
              <button title="本地试写预演" aria-label="试写预演入口" disabled={locked} onClick={()=>show('preflight')}><Flask/></button>
              <button title="使用帮助" aria-label="使用帮助" onClick={()=>show('support')}><Question/></button>
            </div>
            <Stage onMenu={h?((key,x,y)=>context({key,x:Math.max(8,Math.min(innerWidth-216,x)),y:Math.max(10,Math.min(innerHeight-157,y))})):undefined}
              onLibraryDrop={h?insertAsset:undefined} value={board} assets={assets} selected={current?.id||''} choose={select} inspect={inspect}
              branch={key=>branch(now.find(n=>n.id===key))} relocate={relocate} centerRequest={center} fitRequest={focus}
              addLink={(a,b)=>commit(x=>connect(x,a,b),'已关联。连线不会发送请求。')}
              removeLink={(a,b)=>commit(x=>detach(x,a,b),'已移除关联')}
              onOpenAssets={()=>show('media')} onStart={start} onAddNote={()=>appendNote()} onDrop={o?importLocal:undefined} locked={locked}/>
            {!hasScript(board)&&now.length>0&&<button className="yy-launch" onClick={start}><Aperture/>添加开场比较</button>}
          </div>
          <div ref={rail}><Strip {...strip}/></div>
        </>:<Sheet {...strip} verify={h?async()=>{
          try{
            await h.app.flush()
            const snap=await h.app.db.snapshot()
            const local=h.app.current(),stored=snap.docs.find(x=>x.id===doc.id)
            if(!local||!stored||local.id!==doc.id||local.revision!==stored.revision||
              JSON.stringify(board)!==JSON.stringify(dataOf(stored))||JSON.stringify(board)!==JSON.stringify(dataOf(local))){
              say('画布已变化，未导出。请重新载入后核对分镜。');return false
            }
            const why=violations(snap.l,stored,seq.flatMap(i=>i.refs||[]),'local')
            if(why.length){say(why[0]);return false}
            return true
          }catch(e){sayError(e);return false}
        }:undefined} prepend={()=>{
          const opening=elements(board).find(x=>x.id===board.pick)
          if(opening&&commit(v=>reorder(pin(v,opening),gallery(v).length,0),'已把采用版加到最前，原镜保留，可撤销'))at(0)
        }} discard={dropShot} branch={item=>branch(item)}/>}
      </div>
      {view==='map'&&<Inspector hub={h} current={current} asset={asset} value={board} busy={locked} offline={!!o}
        inspect={()=>current&&inspect(current.id)} reframe={()=>show('replace')} adopt={adoptHere} branch={()=>branch(current)} pin={pinOne} discard={erase}
        topic={()=>show('topic')} play={()=>show('large')} preview={p.onPreview} simulate={()=>show('preflight')} openAssets={()=>show('media')}/>}
    </div>
    {o&&<>
      <input hidden ref={file} type="file" multiple accept="image/png,image/jpeg,image/webp,video/mp4,video/quicktime,video/webm" onChange={e=>{void importLocal([...(e.target.files||[])]);e.target.value=''}}/>
      <input hidden ref={backup} type="file" accept=".yycanvas,.json" onChange={e=>{const item=e.target.files?.[0];if(item)void run(()=>o.restore(item));e.target.value=''}}/>
    </>}
    <ModalFeedback.Provider value={notice}>
    {p.preview&&<Handoff p={p} offline={!!o}/>}
    {modal==='topic'&&<Topic value={board} close={close} save={b=>{if(commit(()=>b)){close();if(!hasScript(board))newly(takeOf(b).text.trim()?b.pick:'source')}}}/>}
    {modal==='write'&&current&&<Writing item={current} close={close} apply={text=>{if(commit(b=>edit(b,current.id,{text}),'文案已更新'))close()}}/>}
    {modal==='adopt'&&current&&<Dialog title="采用这条分支" sub="将文案和画面复制到开场。原分支可以继续改，原开场保存在版本存档。" close={close}>
      <div className="yy-candidate"><Picture asset={asset}/><p>{current.text}</p></div>
      <h4>替换到哪个位置</h4>
      <div className="yy-slots">{letters.map(k=><button key={k} aria-pressed={slot===k} onClick={()=>take(k)}><b>{k}</b><span>{board.cards.find(c=>c.id===k)?.text||'尚未填写'}</span>{slot===k&&<Check weight="bold"/>}</button>)}</div>
      <div className="yy-end"><button onClick={close}>取消</button><button className="yy-primary" onClick={()=>{if(commit(b=>adopt(b,current,slot),'已锁定开场 '+slot+'，原稿见版本存档'))newly(slot)}}>确认采用到 {slot}</button></div>
    </Dialog>}
    {modal==='history'&&<Dialog title="版本存档" sub="当分支替换开场时，原来的画面和文字会保存在这里。" close={close}>
      {!archives.length&&<p className="yy-empty-text">暂时没有被替换的开场。</p>}
      {[...archives].reverse().map(n=><div className="yy-candidate" key={n.id}><Picture asset={getAsset(n.clip_id)}/><p>{n.text||'仅画面'}</p>
        <button onClick={()=>branch({...n,label:'存档',frozen:true})}><GitBranch/>另建分支</button>
        <button className="yy-icon" aria-label="丢弃存档" onClick={()=>commit(b=>remove(b,n.id),'已删除存档，可撤销')}><Trash/></button></div>)}
    </Dialog>}
    {(modal==='media'||modal==='replace')&&<Dialog wide title={modal==='media'?'放入素材':current?.frozen?'换图并另建分支':'替换镜头'}
      sub={h?'导入时先登记本机用途，再按版本引用。内置合成图只用于演示。':o?'示例插图为合成画面。导入后原文件副本只存于当前浏览器，可在项目菜单清理。':'只显示本客户工作区的可用素材。画布仅保存素材编号。'} close={close} blocked={waiting}>
      {modal==='media'&&o&&<div className="yy-line yy-import"><button className="yy-primary" disabled={locked} onClick={()=>file.current?.click()}><UploadSimple/>导入图片或短视频</button><small>单次 6 份 · 每份最多 48 MB</small></div>}
      {h&&modal==='media'&&<button className="yy-fill-button" onClick={()=>{close();h.back()}}><Books/>从资产中心加入已登记的版本</button>}
      {!!assets.filter(a=>!a.id.startsWith('use_')).length?<div className="yy-grid-media">{assets.filter(a=>!a.id.startsWith('use_')).map(c=><button key={c.id} title={c.label} disabled={!c.online||locked} data-clip={c.id} onClick={()=>setMedia(c)}><Picture asset={c}/><span>{c.label}</span></button>)}</div>:<p>暂无可用素材。请先添加一份素材。</p>}
      {waiting&&<p role="status">正在本机读取素材…</p>}
    </Dialog>}
    {(modal==='large'||modal==='shot')&&detailItem&&<Dialog wide title={modal==='shot'?'分镜 '+(index+1)+' / '+seq.length:detailItem.label}
      sub={modal==='shot'?'这是加入分镜时的快照，拖动画布不会更改顺序。':large?.label||'仅文字'} close={close}>
      <div className="yy-enlarged">{large?.original&&large.media_type==='audio'?<audio controls src={large.original}/>:large?.original&&large.media_type==='video'?<video key={large.id} controls playsInline preload="metadata" src={large.original}/>:<Picture asset={large} fill/>}</div>
      <p className="yy-read-copy">{detailItem.text||'空镜 · 无对白'}</p>
      <div className="yy-line"><div className="yy-actions">{modal==='shot'&&<>
        <button disabled={index===0} onClick={()=>at(index-1)} aria-label="上一镜"><ArrowLeft/></button>
        <button disabled={index===seq.length-1} onClick={()=>at(index+1)} aria-label="下一镜"><ArrowRight/></button>
        <button onClick={()=>dropShot(index)} aria-label="移出分镜"><Trash/></button>
      </>}</div>
      <div className="yy-actions"><button onClick={close}>返回</button>
        <button className="yy-primary" onClick={()=>branch(detailItem)}><GitBranch/>从这里分支</button></div></div>
    </Dialog>}
    {modal==='preflight'&&<Dialog title="试写一个新开场" blocked={waiting} sub="仅演示核对步骤与预写结果。此页面不联网，不计费。" close={close}>
      <label className="yy-opt-in"><input type="checkbox" disabled={!board.brief.trim()} checked={sendBrief} onChange={e=>chooseBrief(e.target.checked)}/> 附上创作意图</label>
      <div className="yy-outbound"><strong><ShieldCheck/>发出前核对</strong>
        {Object.entries(outbound).map(([key,val])=><div className="yy-pair" key={key}><span>{key}</span><span>{Array.isArray(val)?val.length+' 份':val||'空'}</span></div>)}</div>
      <details className="yy-bytes"><summary>查看示例请求正文 · {exampleBytes} 字节</summary><pre>{exampleBody}</pre></details>
      {invalid?<div role="alert" className="yy-caution">请选择 1 到 280 字的开场。附带的创作意图最多 400 字。</div>:<p>示例使用千问文字接口的请求格式，不包含素材、客户档案、其他开场、共用正文或凭据。插入的是预写示例，采用前请核对事实。</p>}
      {h&&<p className="yy-hint">插入时会在本项目的「生成记录」中登记本次试写，包含预演用的文字。{simulatedWarnings.length?'若接真实服务会被拦截。'+simulatedWarnings[0]:''}</p>}
      <div className="yy-end"><button disabled={locked} onClick={close}>取消</button><button className="yy-primary" disabled={invalid||locked} onClick={()=>void simulate()}><Flask/>插入预写分支</button></div>
    </Dialog>}
    {modal==='docs'&&<Dialog title="我的画布" sub={h?'当前客户 · '+h.app.clientName:o?'当前浏览器的本机项目':'当前客户的画布'} close={close}>
      <div className="yy-slots">{p.boards?.map(row=><button key={row.id} disabled={locked} aria-pressed={row.id===doc.id} onClick={()=>{close();if(row.id!==doc.id)p.onSelectBoard?.(row.id)}}>
        <Stack/><span>{row.id===doc.id?doc.title:row.title}</span><small>修订 {row.revision}</small></button>)}</div>
      <div className="yy-end">{o&&<button onClick={()=>backup.current?.click()} disabled={locked}><UploadSimple/>导入项目</button>}
        <button className="yy-primary" disabled={locked||!p.onCreateBoard} onClick={()=>{close();p.onCreateBoard?.()}}><Plus/>新建空白画布</button></div>
    </Dialog>}
    {modal==='menu'&&<Dialog title="画布操作" sub={'本机修订 '+doc.revision+' · 本机画布内容已用约 '+ratio+'%'} close={close}>
      <div className="yy-menu-items">
        <button disabled={locked} onClick={()=>{close();p.onSave()}}><FloppyDisk/>保存画布</button>
        <button title="项目临时资产在副本中仅保留本机用途，同源撤回同步生效" onClick={()=>{if(h){try{checkReuse(h.app.l,h.app.d,undefined,board)}catch(e){sayError(e);return}}close();p.onSaveAs()}}><Copy/>另存副本</button>
        <button onClick={()=>{close();resetHistory();p.reload()}}><ArrowClockwise/>重新载入</button>
        <button onClick={()=>show('topic')} disabled={locked}><PencilSimple/>选题和正文</button>
        {o&&<>
          {h&&<button onClick={()=>{close();h.app.open({type:'backup'})}} disabled={locked}><Books/>客户备份与恢复</button>}
          {(!h||!allKeys(board).length&&!h.app.media.length)&&<button onClick={()=>void run(o.backup)} disabled={locked}><DownloadSimple/>导出项目和原素材</button>}
          <button onClick={()=>backup.current?.click()} disabled={locked}><UploadSimple/>导入项目</button>
          <button onClick={()=>show('brand')} disabled={locked}><Swatches/>更换品牌</button>
          <button onClick={()=>o.setIdentity(o.brand,o.ink,!o.dark)}>{o.dark?<Sun/>:<MoonStars/>}{o.dark?'切换日间':'切换暗房'}</button>
          <button onClick={()=>show('purge')} disabled={locked}><Trash/>删除当前项目</button>
        </>}
        <button onClick={()=>show('history')} className="yy-archive-link"><Archive/>版本存档</button>
        <button onClick={()=>show('support')}><Question/>使用帮助</button>
      </div>
      {h&&<p className="yy-hint">{allKeys(board).length?'本项目引用了资产版本，请用客户备份保留依赖。':'旧版项目包未加密，包含引用的原件和旧稿。切勿直接外发。'}</p>}
      {waiting&&<p role="status">正在本机处理…</p>}
    </Dialog>}
    {modal==='purge'&&o&&<Dialog title="删除本机项目" close={close} blocked={waiting}>
      <p>将删除「{board.title}」的画布、分镜和存于当前浏览器的导入素材副本。磁盘上原始文件和已导出的项目包不会受到影响。此操作不可撤销。</p>
      <div className="yy-end"><button onClick={close} disabled={waiting}>返回</button><button disabled={waiting} className="yy-danger" onClick={()=>void run(o.removeDoc)}>确认删除此项目</button></div>
    </Dialog>}
    {modal==='brand'&&o&&<Branding o={o} close={close}/>}
    {modal==='support'&&<Dialog title="把一个想法做成几个版本" close={close}>
      <ol className="yy-help">
        {h&&<li><b>复用资产。</b>用左侧书本图标打开资产抽屉，拖一份资产到画布。右键卡片可存入角色库。</li>}
        <li><b>放一张画面。</b>点「素材」添加。拖空白处平移，滚轮缩放，双击卡片编辑。</li>
        <li><b>从这里分支。</b>选一张卡，点「新建分支」。从右侧圆点拖到另一张卡的左侧可添加关联，双击手动连线可移除。</li>
        <li><b>选开场。</b>点「采用为开场」锁定文案和画面。再创作会另起一张卡。被替换的开场保存在版本存档。</li>
        <li><b>定顺序。</b>点「加入分镜」，拖动底部快照排序。切到分镜单检查空镜、文字和镜头编号。</li>
        <li><b>交付。</b>{o?'右侧预览后下载文稿。菜单可导出含原素材的本机项目，注意保管。':'送入速写板前会检查开场和正文。旧稿先备份，分镜单另行导出。'}</li>
      </ol>
      <p className="yy-hint"><CloudSlash/>已采用的图文锁定，位置仍可拖动。试写用预写示例。⌘Z 撤销，⌘S 保存。Windows 可用 Ctrl 替代 ⌘。</p>
    </Dialog>}
    </ModalFeedback.Provider>
    {(notice||waiting)&&!modal&&<output className="yy-toast" role="status">{waiting?'正在本机处理…':notice}</output>}
    <span hidden data-history={speed} data-active-key={active.id}/>
  </section>
}
