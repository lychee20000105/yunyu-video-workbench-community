import {useRef,useState} from 'react'
import {ArrowUp,Check,CloudSlash,FileArrowUp,FloppyDisk,LockSimple,Plus,ShieldCheck,X} from '@phosphor-icons/react'
import {type App,type OpenEdit,Overlay,Reason,message,icons} from './hubControls'
import {type Edition,type Kind,type Purpose,type RecordFile,type Scope,type Thing,labels,limits,actions,purposes,details,makeAsset,keyOf,tagList,checkEdition,putFiles,fitScope,resolve,uniq,visible,accept,ensure,fkind,labelSize,readBinary,violations,kinds,compatible,last} from './hubModel'
import {gallery} from './host-view/board'
import {Picture} from './host-view/Stage'
import {maxVersions} from './hubStore'

export function Edit({app,c}:{app:App;c:OpenEdit}){
  const {l,d}=app,cap=c.capture
  const original=c.asset?resolve(l,c.asset):undefined
  const src=original?.v
  const [kind,choose]=useState<Kind>(original?.a.kind||c.kind)
  const [inputs,setInputs]=useState(cap?.parents||src?.parents||[])
  const [scope,setScope]=useState<Scope>(original?.a.scope||(c.boardDrop||cap?.projectOnly||!fitScope('client',d,l,inputs)?'project':'client'))
  const [title,name]=useState(src?.title||cap?.title.slice(0,72)||c.batch?.[0]?.name.replace(/\.[^./]+$/,'').slice(0,72)||'')
  const [text,write]=useState(src?.text??cap?.text??'')
  const [tags,tag]=useState(src?.tags.join(' ')||'')
  const [extra,setExtra]=useState<Record<string,string>>(src?.extra||cap?.extra||{})
  const [memo,note]=useState(original&&original.n!==original.a.editions.length?'从第 '+original.n+' 版另存':'' )
  const [files,put]=useState<File[]>(c.batch||[])
  const [refs,keep]=useState<string[]>(src?.files||cap?.clip&&app.display.direct.has(cap.clip)?[...(src?.files||[cap!.clip!])]:[])
  const [localHold,hold]=useState(!!cap?.clip&&!!app.media.find(x=>x.id===cap.clip))
  const [prefer,promote]=useState(false)
  const [mode,how]=useState<'each'|'single'>('each')
  const [grant,allow]=useState<Purpose[]>([])
  const [until,expiry]=useState('')
  const [proof,sign]=useState('')
  const [checked,check]=useState(false)
  const [working,busy]=useState(false),[err,error]=useState('')
  const [dirty,mark]=useState(!!cap||!!c.batch?.length)
  const [attach,link]=useState(false)
  const field=useRef<HTMLInputElement>(null)
  const editing=!!original
  const [tick]=useState(l.tick)
  const temp=localHold?app.media.find(x=>x.id===cap?.clip):undefined
  const split=!original&&!cap&&kind==='media'&&files.length>1&&mode==='each'
  const wantsLocal=grant.includes('local')
  const wide=scope==='studio'
  const lockPublic=!!cap||!!c.boardDrop||!fitScope('studio',d,l,inputs)
  const onlyProject=!!cap?.projectOnly||!fitScope('client',d,l,inputs)
  const pending=!!(working||app.busy)
  const titleLine=c.boardDrop?'登记画布素材':original?'新建版本 v'+(original.a.editions.length+1):cap?'从画布存入资产中心':c.batch?'导入媒体':'新建资产'
  const selected=inputs.map(k=>resolve(l,k)).filter(Boolean)
  const block=violations(l,d,inputs,'local')
  function fileSelection(add:File[]){
    if(!add.length)return
    if(add.length+files.length+refs.length+(temp?1:0)>6){error('单次最多选择六份原件。');return}
    if(!title)name(add[0].name.replace(/\.[^./]+$/,'').slice(0,72))
    error('');put([...files,...add]);mark(true)
  }
  function changeKind(k:Kind){
    if(editing)return
    choose(k)
    if(k==='template'&&!text)write('')
  }
  function structure(){
    const seq=gallery(d)
    if(seq.length>12){error('当前分镜超过 12 镜，请拆开建立模板。');return}
    const copy=seq.map((_,i)=>'镜头 '+(i+1)+' · 待填画面与对白').join('\n')
    write(copy);if(!title)name('分镜结构 · '+seq.length+' 镜')
    mark(true);error('')
  }
  async function commit(){
    if(pending)return
    busy(true);error('')
    try{
      ensure(!c.asset||original,'当前版本已变化')
      ensure(split||title.trim(),'请填写资产名称')
      ensure(!wide||checked,'请先确认工作室共享范围')
      ensure(!wantsLocal||proof.trim(),'请填写来源与授权凭证简记')
      ensure(!grant.length||wantsLocal,'请先确认本机使用')
      ensure(text.length<=1000,'内容不可超过 1000 字')
      ensure(!original||original.a.editions.length<maxVersions,'版本已经超过本机上限')
      ensure(!wide||!cap,'从画布收存的资产不可直接成为公共资产')
      ensure(!original||original.a.state==='active','此资产已停用')
      ensure(!original||visible(original.a,d),'当前范围不可编辑')
      ensure(!block.length,block[0])
      const incoming:RecordFile[]=[]
      if(temp)incoming.push(await readBinary(temp.source,temp.label))
      for(const f of files)incoming.push(await readBinary(f,f.name))
      const made:string[]=[]
      await app.mutate((next)=>{
        const existing=original&&next.things.find(q=>q.id===original.a.id)
        ensure(!original||!!existing&&existing.editions.length===original.a.editions.length,'资产已更新，请重新打开')
        const groups=split?incoming.map(f=>[f]):[incoming]
        for(const part of groups){
          const a:Thing=existing||makeAsset(d,kind,scope)
          const add=putFiles(next,a,part)
          const values:Record<string,string>={}
          for(const [k]of details[kind])if(extra[k]?.trim())values[k]=extra[k].trim()
          const titleVal=split?part[0].label.replace(/\.[^./]+$/,'').slice(0,72).trim()||'媒体':title.trim()
          const v:Edition={title:titleVal,text:text.trim(),files:uniq(prefer?[...add,...refs]:[...refs,...add]),tags:tagList(tags),extra:values,parents:uniq(inputs),
            grant:[...grant],evidence:proof.trim(),until,at:Date.now(),memo:memo.trim()||cap?.origin||(!existing?'新建':'从 v'+original!.n+' 编辑')}
          checkEdition(next,a,v)
          a.editions.push(v)
          if(!existing)next.things.unshift(a)
          made.push(keyOf(a))
        }
      },tick)
      app.close()
      if(c.boardDrop&&wantsLocal&&!violations(app.db.head,d,made).length){
        app.insert(made[0],c.boardDrop.point,made.slice(1))
        return
      }
      app.jumpAfterSave(made[0],true)
      if(c.boardDrop){app.notice('已登记，因本机用途尚未核准，暂不放入画布。');return}
      app.notice((split?'已登记 '+made.length+' 份媒体':existingNote(original?.a))+(grant.length?'，旧引用不变':'，待核本机授权'))
    }catch(e){error(message(e))}finally{busy(false)}
  }
  const max=6-refs.length-files.length-(temp?1:0)
  const nb=files.reduce((n,f)=>n+f.size,0)
  const from=c.boardDrop?'先登记为资产，再按版本放回画布。默认项目临时。未确认本机权限时只登记，暂不插入。':original?original.v.title+' · 旧引用仍停在原版本，新增版本需单独核对授权。':cap?'只保存所选内容和关联来源，不会发送模型请求。':'文件保留在本机浏览器。标签和类型用于查找与复用。'
  return <Overlay close={app.close} title={titleLine} hint={from} dirty={dirty} working={pending} wide submit={()=>void commit()}>
    <div className="hh-scroll" onChange={()=>mark(true)}>
      {!editing?<div className="hh-choices" aria-label="选择类型">{kinds.map(k=>{const Icon=icons[k];return <button type="button" key={k} aria-pressed={kind===k} onClick={()=>{changeKind(k);mark(true)}}><Icon/>{labels[k]}</button>})}</div>:<p className="hh-meta">资产类型　{labels[kind]}　 ·　{limits[scope]}　 ·　基于 v{original?.n}</p>}
      <div className="hh-two">
        {!split?<label className="hh-field">资产名称<input aria-label="资产名称" maxLength={72} placeholder={'例如 '+examples[kind]} value={title} onChange={e=>name(e.target.value)}/></label>:<p>按文件名分别建立 {files.length} 份媒体。</p>}
        <label className="hh-field">保存范围<select value={scope} aria-label="保存范围" disabled={editing} onChange={e=>{setScope(e.target.value as Scope);check(false)}}>
          <option value="project">项目临时 · {d.title}</option><option value="client" disabled={onlyProject}>客户专属 · {app.clientName}</option>
          <option value="studio" disabled={lockPublic}>工作室公共 · 所有客户可见</option>
        </select></label>
      </div>
      {wide&&<label className="hh-check"><input type="checkbox" checked={checked} onChange={e=>check(e.target.checked)}/>我确认内容可在工作室的所有客户间复用，不含客户私有资料。</label>}
      {cap&&<p className="hh-help">画布来源不可直接发布到公共库。{onlyProject?'来源含项目临时内容，仅能留在本项目。':''}</p>}
      <div className="hh-row hh-mb"><b>参考原件</b><small>第一份放在卡面，另可登记侧面、服装、音频等。单份不超过 48 MB。</small></div>
      <div className="hh-filelist" onDrop={e=>{e.preventDefault();fileSelection([...e.dataTransfer.files])}} onDragOver={e=>e.preventDefault()}>
        {refs.map((id,i)=><div key={id}><span className="hh-mini"><Picture asset={app.display.direct.get(id)} fill/></span><span>{app.display.direct.get(id)?.label||fkind(l,id)}</span>
          {i>0&&<button className="hh-icon" aria-label="设为主文件" onClick={()=>{keep([id,...refs.filter(k=>id!==k)]);mark(true)}}><ArrowUp/></button>}
          <button className="hh-icon" title="仅从这一版移除" aria-label="本版移除原件" onClick={()=>{keep(refs.filter(k=>id!==k));mark(true)}}><X/></button></div>)}
        {temp&&<div><span>随卡保存 · {temp.label}</span><button className="hh-icon" aria-label="取消随卡保存原件" onClick={()=>hold(false)}><X/></button></div>}
        {files.map((f,i)=><div key={i}><span>{f.name}　{labelSize(f.size)}</span>
          {i>0&&<button className="hh-icon" aria-label="设为首个新增文件" onClick={()=>put([f,...files.filter((_,q)=>q!==i)])}><ArrowUp/></button>}
          <button className="hh-icon" aria-label="移除新增文件" onClick={()=>put(files.filter((_,q)=>q!==i))}><X/></button></div>)}
        <input ref={field} type="file" aria-label="添加原件" hidden multiple accept={accept} onChange={e=>{fileSelection(Array.from(e.currentTarget.files||[]));e.currentTarget.value=''}}/>
        {max>0&&<button className="hh-filepick" onClick={()=>field.current?.click()}><FileArrowUp/>选择或拖入图像、音频、视频　{6-max}/6{nb?' · '+labelSize(nb):''}</button>}
      </div>
      {!!refs.length&&!!files.length&&<label className="hh-check"><input type="checkbox" checked={prefer} onChange={e=>promote(e.target.checked)}/>用首个新增原件作为本版封面，旧版不变</label>}
      {!editing&&!cap&&kind==='media'&&files.length>1&&<label className="hh-field">多文件存法<select value={mode} onChange={e=>how(e.target.value as 'each'|'single')}><option value="each">每个文件独立入库</option><option value="single">作为一份资产的多个附件</option></select></label>}
      <label className="hh-field">{kind==='template'?'分镜行，每行一镜，最多 12 镜':kind==='prompt'?'提示词正文':kind==='generation'?'结果与说明':'内容说明'}<textarea aria-label="资产正文" value={text} rows={kind==='template'?5:3} maxLength={1000} onChange={e=>write(e.target.value)}
        placeholder={kind==='template'?'特写，打开茶罐\n中景，倒茶\n空镜，窗外雨声':'写下希望下次沿用的内容。可留空的项目不会自动补发给模型。'}/></label>
      {kind==='template'&&gallery(d).length>0&&<button className="hh-link" disabled={!!text} onClick={structure}><Plus/>取当前分镜数量做空白模板，不复制原稿和画面</button>}
      <div className="hh-two">{details[kind].map(([id,label])=><label key={id} className="hh-field">{label}<input aria-label={label} value={extra[id]||''} maxLength={id==='request'?1200:500} onChange={e=>setExtra({...extra,[id]:e.target.value})}/></label>)}</div>
      <div className="hh-two">
        <label className="hh-field">标签<input maxLength={160} placeholder="用空格分隔，最多 10 个" value={tags} onChange={e=>tag(e.target.value)}/></label>
        <label className="hh-field">版本备注<input maxLength={200} placeholder="例如 更换服装，保留原色调" value={memo} onChange={e=>note(e.target.value)}/></label>
      </div>
      <section className="hh-section">
        <div className="hh-row"><b><LockSimple/> 来源与依赖</b><button className="hh-link" onClick={()=>link(!attach)}>{attach?'收起':'关联库内资产'}</button></div>
        <p>来源版本会一同参与权限检查。由画布带入的引用不能在这里移除。</p>
        {selected.map(r=>r&&<div key={r.k} className="hh-row"><span>{r.v.title} · v{r.n}</span>{!(cap?.parents||src?.parents||[]).includes(r.k)&&<button className="hh-icon" aria-label="解除新增来源" onClick={()=>setInputs(inputs.filter(t=>t!==r.k))}><X/></button>}</div>)}
        {attach&&<select aria-label="选择来源版本" value="" onChange={e=>{if(e.target.value){setInputs([...inputs,e.target.value]);mark(true);link(false)}}}>
          <option value="">选择一份本机可用的当前版本</option>
          {app.all.filter(x=>x.id!==original?.a.id&&!inputs.includes(keyOf(x))&&compatible(makeAsset(d,kind,scope),x)&&!violations(l,d,[keyOf(x)]).length).map(x=><option value={keyOf(x)} key={x.id}>{last(x).title} · v{x.editions.length}</option>)}
        </select>}
        {!!block.length&&<Reason>{block[0]}，请先核对来源。</Reason>}
      </section>
      <section className="hh-section hh-grants"><b><ShieldCheck/> 本版用途核对</b>
        <p>未勾选可先登记，暂不能放入画布。勾选仅记录你的核对结论，外部使用还要按合同核验。</p>
        <div className="hh-checkboxes">{actions.map(k=><label key={k} className="hh-check"><input type="checkbox" disabled={k!=='local'&&!wantsLocal} checked={grant.includes(k)}
          onChange={e=>allow(e.target.checked?[...grant,k]:k==='local'?[]:grant.filter(v=>v!==k))}/>{purposes[k]}</label>)}</div>
        <div className="hh-two">
          <label className="hh-field">凭证简记<input maxLength={220} aria-label="凭证简记" placeholder="仅填来源或内部凭证编号" value={proof} onChange={e=>sign(e.target.value)}/></label>
          <label className="hh-field">有效至（含当日，上海时间）<input type="date" aria-label="有效至" value={until} onChange={e=>expiry(e.target.value)}/></label>
        </div>
        <small>不填日期仅代表本机未设置到期提醒。请勿粘贴密钥或完整合同。</small>
      </section>
    </div>
    <footer className="hh-foot">{err&&<Reason>{err}</Reason>}<div className="hh-row"><small><CloudSlash/> {wantsLocal?'按确认范围登记':'保存为待核验'} · 不联网</small>
      <button className="hh-solid" disabled={pending} onClick={()=>void commit()}>{pending?<FloppyDisk/>:<Check/>}{pending?'正在保存…':original?'保存为新版本':c.boardDrop&&wantsLocal?'保存并放入画布':split?'导入 '+files.length+' 份资产':'保存资产'}</button></div></footer>
  </Overlay>
}
function existingNote(a?:Thing){return a?'已追加 v'+(a.editions.length+1):'已存入资产中心'}
const examples:Record<Kind,string>={media:'日落前的背影',character:'林岚 · 茶馆主理人',scene:'小院 · 雨后',brand:'茶馆主标',style:'雾绿与暖灰',prompt:'写一句声音开场',template:'婚礼四镜开篇',generation:'镜头 01 · 第二次试写'}

