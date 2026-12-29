import {useEffect,useRef,useState} from 'react'
import {ArrowsLeftRight,Flask, UserFocus, Archive,ArrowCounterClockwise,ArrowRight,ArrowsOut,BookOpen,CaretDown,Check,CloudSlash,Database,FileArrowUp,Fingerprint,Folders,GridFour,LinkSimple,List,MagnifyingGlass,PencilSimple,Plus,Queue,ShieldCheck,SlidersHorizontal,Star,Tag,Trash,WarningCircle,X} from '@phosphor-icons/react'
import {Picture} from './host-view/Stage'
import {type App,Badge,Cover,Reason,StarButton,Swatches,icons,match} from './hubControls'
import {type Thing,type Kind,type Scope,type Purpose,type Edition,actions,allKeys,clock,details,fkind,keyOf,kinds,labelSize,labels,last,limits,purposes,resolve,showVer,statusLabel,usage,visible,walk,violations,accept} from './hubModel'
import {graph} from './host-view/board'
type Page='all'|'favorite'|'board'|'hold'|'archive'|Kind
const specials={all:'全部资产',favorite:'我的收藏',board:'画布在用',hold:'待核验',archive:'归档与撤回'}
const names={...specials,...labels}
const specialFilters=Object.keys(specials) as (keyof typeof specials)[]
const signs={all:GridFour,favorite:Star,board:LinkSimple,hold:ShieldCheck,archive:Archive,...icons}
type Head='info'|'history'|'use'|'rights'
const headings:Record<Head,string>={info:'详情',history:'版本',use:'引用',rights:'授权'}
function Links({app,v,jump}:{app:App;v:Edition;jump:(k:string)=>void}){
  if(!v.parents.length)return null
  return <section className="hh-deps"><div className="hh-row"><b>来源版本</b><small>{v.parents.length} 份</small></div>{v.parents.map(k=>{
    const r=resolve(app.l,k)
    return r&&visible(r.a,app.d)?<button key={k} className="hh-link" onClick={()=>jump(k)}><LinkSimple/> {r.v.title} · {showVer(k)}</button>:<Reason key={k}>有来源不可用</Reason>
  })}</section>
}
const shelf=(a:Thing)=>a.scope==='project'?'项目临时':a.scope==='studio'?'工作室公共':'客户专属'
export function Detail({app,k,head,setHead,jump,hide,filterBy}:{app:App;k:string;head:Head;setHead:(x:Head)=>void;jump:(k:string,keepTab?:boolean)=>void;hide:()=>void;filterBy:(s:string)=>void}){
  const [idx,view]=useState(0),[purpose,pick]=useState<Purpose>('model')
  const area=useRef<HTMLDivElement>(null)
  useEffect(()=>{view(0);area.current?.scrollTo({top:0})},[k])
  useEffect(()=>{area.current?.scrollTo({top:0})},[head])
  const l=app.l,d=app.d,r=resolve(l,k)
  if(!r||!visible(r.a,d))return null
  const {a,v,n}=r
  const old=n!==a.editions.length,why=app.precheck([k],'local'),bad=!!why.length
  const use=usage(l,d,app.docs,a,n)
  const file=v.files[idx]||v.files[0],m=app.display.direct.get(file)
  const status=statusLabel(l,d,a,k)
  const depends=walk(l,[k]),check=app.precheck([k],purpose)
  const preview=()=>app.open({type:'preview',key:k,idx:file===v.files[idx]?idx:0})
  const active=a.state==='active'
  const write=()=>app.open({type:'edit',kind:a.kind,asset:k})
  const total=usage(l,d,app.docs,a)
  const ownInputs=graph(d).nodes.filter(q=>q.refs?.includes(k)).length+d.cards.filter(q=>q.refs?.includes(k)).length
  return <aside className="hh-detail" aria-label="资产详情">
    <div className="hh-side-top"><div><span className="hh-index">{labels[a.kind]}　/　v{n}</span></div><div className="hh-inline"><StarButton a={a} app={app}/><button className="hh-icon" aria-label="关闭详情" onClick={hide}><X/></button></div></div>
    <div className="hh-side-scroll" ref={area}>
      <div className="hh-photo">
        {m?.media_type==='video'?<video key={m.original} playsInline controls src={m.original} preload="metadata"/>:<button className="hh-big" aria-label="查看资产预览" onClick={preview}>
          {v.files.length>1&&m?.media_type!=='audio'?<Picture asset={m} fill/>:<Cover a={a} v={idx&&file===v.files[idx]?{...v,files:[file]}:v} app={app} big/>}
          <span className="hh-expand"><ArrowsOut/></span></button>}
      </div>
      {m?.media_type==='audio'&&<audio controls preload="metadata" src={m.original}/>}
      {v.files.length>1&&<div className="hh-thumbs">{v.files.map((id,i)=><button title={app.display.direct.get(id)?.label} key={id} aria-pressed={i===idx} aria-label={'附件 '+(i+1)} onClick={()=>view(i)}><Picture asset={app.display.direct.get(id)} fill/></button>)}</div>}
      <h2 className="hh-selected-title">{v.title}</h2>
      <div className="hh-lineage"><span className={status==='本机可用'?'hh-ok':'hh-hold'}><i/>{status}</span> <span> · </span> {shelf(a)} {old&&<button className="hh-link" onClick={()=>jump(keyOf(a))}>查看最新版</button>}</div>
      <div className="hh-tabs" aria-label="详情分区">{(Object.keys(headings) as Head[]).map(t=><button key={t} onClick={()=>setHead(t)} aria-pressed={head===t}>{headings[t]}{t==='history'&&<small>{a.editions.length}</small>}</button>)}</div>
      {a.editions.length>1&&(head==='history'||head==='info')&&<button className="hh-link hh-compare-action" onClick={()=>app.open({type:'compare',key:k})}><ArrowsLeftRight/>对比版本</button>}
      {head==='info'&&<div className="hh-pane">
        {active&&!bad&&a.id==='a_lead'&&n<=2&&<button className="hh-ghost" onClick={()=>app.open({type:'recipe',key:k})}><Flask/>试做角色图 · 本机演练</button>}
        {active&&!bad&&a.kind==='generation'&&v.files.length>0&&<button className="hh-ghost" onClick={()=>app.open({type:'edit',kind:'character',capture:{kind:'character',title:v.title.slice(0,56)+' · 角色',text:v.text,clip:v.files[0],parents:[k],origin:'从生成记录收存'}})}><UserFocus/>存入角色库</button>}
        {!!v.text&&<p className="hh-text">{v.text}</p>}
        {!!v.tags.length&&<div className="hh-tags">{v.tags.map(t=><button className="hh-tag" key={t} onClick={()=>filterBy(t)}>#{t}</button>)}</div>}
        {details[a.kind].map(([key,label])=>v.extra[key]&&<div key={key} className="hh-fact"><small>{label}</small>
          <p>{v.extra[key]}</p>{key==='palette'&&<Swatches raw={v.extra[key]}/>}</div>)}
        <Links app={app} v={v} jump={jump}/>
        {m&&<p className="hh-small">{fkind(l,file)}　·　{l.files[file]?m.label+' · '+labelSize(l.files[file].source.size):'内部合成参考，不能代替实拍原件'}</p>}
        {l.files[file]&&<details><summary>核对原件摘要</summary><code>{l.files[file].digest}</code></details>}
        {v.publicRevision&&<p className="hh-small">恢复自公共版 v{v.publicRevision}，目前为客户独立副本。</p>}
        <p className="hh-small">{clock(v.at)}　登记</p>
        {bad&&<Reason>{why[0]}。请查授权页。</Reason>}
      </div>}
      {head==='history'&&<div className="hh-pane">
        <p className="hh-small">选旧版可直接放入。以旧版为起点另存，不会覆盖现有卡片。</p>
        {[...a.editions].reverse().map((el,i)=>{
          const num=a.editions.length-i,ref=keyOf(a,num)
          return <button key={ref} className="hh-history" aria-pressed={k===ref} onClick={()=>jump(ref,true)}>
            <span className="hh-mini"><Cover app={app} a={a} v={el}/></span><span><b>v{num}　{el.title}</b><small>{el.memo}</small>{el.publicRevision&&<small>由公共版 v{el.publicRevision} 恢复</small>}<small>{clock(el.at)}</small></span>
            {k===ref&&<Check/>}</button>
        })}
        {old&&active&&<button className="hh-ghost" onClick={write}><ArrowCounterClockwise/>从 v{n} 另存为新版</button>}
      </div>}
      {head==='use'&&<div className="hh-pane">
        <h4>v{n} 在当前客户的使用情况</h4>
        <p>{use.boards.length} 张画布 • {ownInputs} 处当前画布直接引用</p>
        {use.boards.map(b=><button key={b.doc.id} className="hh-history" onClick={()=>{app.change(b.doc.id);app.go('canvas')}}><Folders/><span><b>{b.doc.title}</b><small>{b.count} 处直接或间接引用</small></span><ArrowRight/></button>)}
        <p className="hh-small">包含画布里的开场、分镜和存档。公共资产只显示本客户的记录。</p>
        <Links app={app} v={v} jump={jump}/>
        <h4>以本版为来源的其他资产</h4>
        {use.derived.map(t=>{
          const pos=t.editions.map(e=>e.parents.includes(k)).lastIndexOf(true)
          return <button className="hh-link" key={t.id} onClick={()=>jump(keyOf(t,pos+1))}><LinkSimple/>{t.editions[pos]?.title} · v{pos+1}</button>
        })}
        {!use.derived.length&&<p className="hh-small">没有其他可见资产直接依赖本版。</p>}
        <p className="hh-small">全部版本在本客户下关联 {total.boards.length} 张画布。已导出的文件不会在这里登记。</p>
      </div>}
      {head==='rights'&&<div className="hh-pane">
        <div className="hh-fact"><small>凭证简记</small><p>{v.evidence||'未填写'}</p></div>
        <p>有效至　{v.until||'未设置日期'}</p>
        <div className="hh-wrap">{actions.map(p=><span className={'hh-pill'+(v.grant.includes(p)?' permit':'')} key={p}>{v.grant.includes(p)&&<Check/>}{purposes[p]}</span>)}</div>
        <label className="hh-field">检查本版与 {depends.length-1} 份依赖<select aria-label="检查用途" value={purpose} onChange={e=>pick(e.target.value as Purpose)}>{actions.map(p=><option key={p} value={p}>{purposes[p]}</option>)}</select></label>
        <Reason good={!check.length}>{check.length?check.join('。'):'本机记录均已勾选。请再核对实际合同、平台和收件范围。'}</Reason>
        <p className="hh-help">这里只检查本机登记。不会上传、代为授权或自动发布。补凭证请另建版本，并明确替换旧引用。</p>
      </div>}
      {active&&<button className="hh-link hh-move" onClick={()=>app.open({type:'move',key:k})}><FileArrowUp/>转给工作台试装副本</button>}
      <div className="hh-maintain">
        {active?<button onClick={()=>app.open({type:'state',id:a.id,target:'archive'})}><Archive/>归档</button>:a.state==='archive'&&<button onClick={()=>app.open({type:'state',id:a.id,target:'active'})}><ArrowCounterClockwise/>恢复</button>}
        {a.state!=='revoked'&&<button onClick={()=>app.open({type:'state',id:a.id,target:'revoked'})}><ShieldCheck/>撤回授权</button>}
        {!active&&<button onClick={()=>app.open({type:'state',id:a.id,target:'purge'})}><Trash/>彻底移除</button>}
      </div>
    </div>
    <footer className="hh-side-foot">{active&&<button className="hh-ghost" disabled={app.busy} title="编辑并保存为新版本" onClick={write}><PencilSimple/>新版</button>}
      {active&&bad?<button className="hh-solid" disabled={app.busy} onClick={()=>setHead('rights')}><ShieldCheck/>查看限制</button>:
        active?<button className="hh-solid" disabled={app.busy} onClick={()=>app.insert(k)}><ArrowRight/>{a.kind==='template'?'追加分镜':'放入画布'} · v{n}</button>:
        <button className="hh-ghost" onClick={()=>setHead('use')}><LinkSimple/>检查引用</button>}
    </footer>
  </aside>
}
function category(a:Thing,app:App,page:Page,keys:Set<string>){
  if(page==='archive')return a.state!=='active'
  if(page==='board')return keys.has(a.id)
  if(a.state!=='active')return false
  if(page==='favorite')return a.favorite
  if(page==='hold')return !!violations(app.l,app.d,[keyOf(a)]).length
  return page==='all'||a.kind===page
}
const pageScope=['all','studio','client','project'] as const
function countTags(items:Thing[],get:(a:Thing)=>Thing['editions']){
  const count:Record<string,number>=Object.create(null)
  for(const a of items)for(const v of get(a))for(const t of v.tags)count[t]=(count[t]||0)+1
  return Object.keys(count).sort((a,b)=>count[b]-count[a]).slice(0,7)
}
export function Manager({app,target,switchProject}:{app:App;target:{k:string;ticket:number};switchProject:()=>void}){
  const [page,route]=useState<Page>('all')
  const [q,search]=useState('')
  const [scope,scopeTo]=useState<Scope|'all'>('all')
  const [focus,select]=useState(''),[head,setHead]=useState<Head>('info')
  const [rail,openRail]=useState(false),[hide,hidden]=useState(false)
  const [grid,layout]=useState(true),[isFilter,showFilters]=useState(false),[order,sort]=useState('time')
  const [drag,dropping]=useState(false)
  const query=useRef<HTMLInputElement>(null),files=useRef<HTMLInputElement>(null),main=useRef<HTMLDivElement>(null)
  const d=app.d,l=app.l
  const visibleAssets=app.all
  const selectedKeys=walk(l,allKeys(d)),linked=new Set(selectedKeys.map(k=>k.split('@')[0]))
  const inside=visibleAssets.filter(a=>category(a,app,page,linked))
  const versions=new Map<string,string>()
  for(const a of inside){
    const eligible=page==='board'?selectedKeys.filter(k=>k.split('@')[0]===a.id):[keyOf(a)]
    const matched=eligible.find(k=>match(a,q,resolve(l,k)!.v))
    if(matched)versions.set(a.id,matched)
  }
  const defaultKey=(a:Thing)=>versions.get(a.id)||keyOf(a)
  const displayEdition=(a:Thing)=>resolve(l,defaultKey(a))!.v
  const hits=inside.filter(a=>(scope==='all'||a.scope===scope)&&versions.has(a.id)).sort((a,b)=>order==='name'?displayEdition(a).title.localeCompare(displayEdition(b).title,'zh-CN'):displayEdition(b).at-displayEdition(a).at)
  const chosen=hits.find(a=>a.id===focus.split('@')[0])||hits[0]
  const pick=chosen&&(chosen.id===focus.split('@')[0]&&resolve(l,focus)?focus:defaultKey(chosen))
  function reset(x:Page='all'){route(x);select('');scopeTo('all');search('');openRail(false);setHead('info');main.current?.scrollTo({top:0});showFilters(false)}
  function jump(k:string,same=false){
    const r=resolve(l,k)
    if(!r||!visible(r.a,d))return
    if(!hits.some(a=>a.id===r.a.id))reset(r.a.state==='active'?'all':'archive')
    select(k);hidden(false);if(!same)setHead('info')
    setTimeout(()=>main.current?.querySelector('[data-record="'+r.a.id+'"]')?.scrollIntoView({block:'nearest'}),50)
  }
  useEffect(()=>{if(target.k)jump(target.k)},[target.ticket])
  useEffect(()=>{
    function listen(e:KeyboardEvent){
      if(document.querySelector('dialog[open]')||e.isComposing)return
      if(e.key==='Escape'){if(rail)openRail(false);else{hidden(true);select('')}}
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();query.current?.focus()}
    }
    window.addEventListener('keydown',listen);return()=>window.removeEventListener('keydown',listen)
  },[rail])
  function menu(t:Page){
    const Icon=signs[t],num=visibleAssets.filter(a=>category(a,app,t,linked)).length
    return <button key={t} data-page={t} aria-pressed={page===t} aria-label={names[t]} onClick={()=>reset(t)}>
      <Icon/><span>{names[t]}</span><small>{num}</small></button>
  }
  function intake(items:File[]){
    if(!items.length)return
    if(items.length>6){app.notice('请每次选择 1 至 6 份素材');return}
    app.open({type:'edit',kind:'media',batch:items})
  }
  function filters(){
    return <div className="hh-more-filter">
      <div className="hh-inline"><Tag/>{countTags(inside,a=>page==='board'?a.editions.filter((_,i)=>selectedKeys.includes(keyOf(a,i+1))):[last(a)]).map(t=><button key={t} aria-pressed={q===t} onClick={()=>search(q===t?'':t)}>#{t}</button>)}</div>
      <select aria-label="排序" value={order} onChange={e=>sort(e.target.value)}><option value="time">最近更新</option><option value="name">按名称</option></select>
    </div>
  }
  const filled=pick&&!hide
  return <main className={'hh hh-layout'+(rail?' open-rail':'')+(filled?' has-detail':'')+(filled&&focus?' show-detail':'')}>
    <input ref={files} type="file" hidden multiple accept={accept} aria-label="批量导入媒体" onChange={e=>{intake(Array.from(e.target.files||[]));e.target.value=''}}/>
    {(rail||filled&&focus)&&<button className="hh-shade" aria-label="收起面板" onClick={()=>{if(rail)openRail(false);else{hidden(true);select('')}}}/>}
    <aside className="hh-rail" aria-label="资产目录">
      <div className="hh-clips"><div className="hh-rail-title"><span>当前画布</span><button className="hh-icon hh-mobile" aria-label="关闭目录" onClick={()=>openRail(false)}><X/></button></div>
      <button className="hh-context" onClick={switchProject}><Folders/><span>{d.title}</span><CaretDown/></button>
      <nav aria-label="快速访问">{filtersTop()}</nav>
      <div className="hh-rail-title">分类</div><nav aria-label="八类资产">{kinds.map(menu)}</nav></div>
      <div className="hh-rail-foot">
        <button onClick={()=>app.open({type:'backup'})}><Database/><span>备份与恢复</span></button>
        <button onClick={()=>app.open({type:'tips'})}><BookOpen/><span>快速了解资产中心</span></button>
      </div>
    </aside>
    <section className="hh-grid-zone" aria-label="资产列表" onDragOver={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();dropping(true)}}}
      onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))dropping(false)}} onDrop={e=>{if(e.dataTransfer.files?.length){e.preventDefault();dropping(false);intake([...e.dataTransfer.files])}}}>
      <div className="hh-intro">
        <div className="hh-row hh-headline"><div className="hh-inline"><button className="hh-icon hh-mobile" onClick={()=>openRail(true)} aria-label="打开资产目录"><List/></button><h1>{names[page]}</h1><span>{hits.length}</span></div>
          <div className="hh-inline">
            <button className="hh-ghost" disabled={app.busy} onClick={()=>files.current?.click()} aria-label="导入媒体"><FileArrowUp/><span>导入媒体</span></button>
            <button className="hh-solid" disabled={app.busy} onClick={()=>app.open({type:'edit',kind:(kinds as string[]).includes(page)?page as Kind:'character'})}><Plus/>新建资产</button>
          </div>
        </div>
        <div className="hh-mobile-row"><button className="hh-link" onClick={switchProject}><Folders/>{d.title}<CaretDown/></button></div>
        <div className="hh-row hh-toolbar">
          <div className="hh-segments" aria-label="资产范围">{pageScope.map(s=><button aria-pressed={scope===s} key={s} onClick={()=>{scopeTo(s);select('');setHead('info')}}>{s==='all'?'不限范围':limits[s]}</button>)}</div>
          <div className="hh-tools">
            <label className="hh-search"><MagnifyingGlass/><input ref={query} type="search" value={q} aria-label="搜索资产" onChange={e=>{search(e.target.value);select('');setHead('info')}} placeholder="搜索名称、标签或内容"/>{!q&&<kbd>⌘ K</kbd>}</label>
            <button className="hh-icon" title="标签与排序" aria-label="标签与排序" aria-pressed={isFilter} onClick={()=>showFilters(!isFilter)}><SlidersHorizontal/></button>
            <button className="hh-icon" aria-label={grid?'切换列表':'切换网格'} title={grid?'切换列表':'切换网格'} onClick={()=>layout(!grid)}>{grid?<Queue/>:<GridFour/>}</button>
          </div>
        </div>
        {isFilter&&filters()}
        {page==='board'&&<p className="hh-small">显示本画布使用的资产及依赖。多版并用时，搜索并定位第一处匹配的引用。内置合成示例图不单列。</p>}
        {page==='archive'&&<p className="hh-small">归档停止新增引用。撤回另外阻断已有关联的用途检查。两者均保留历史记录供核对。</p>}
      </div>
      <div className="hh-scroll-grid" ref={main}>
        {!!hits.length?<div className={grid?'hh-grid':'hh-grid hh-list'}>
          {hits.map(a=>{
            const k=a===chosen&&pick?pick:defaultKey(a)
            const v=resolve(l,k)!.v,selected=chosen===a&&!!filled
            const state=statusLabel(l,d,a,k)
            return <article key={a.id} className={'hh-card'+(selected?' is-selected':'')} data-record={a.id}>
              <button className="hh-open" title={v.title} aria-label={'查看 '+v.title} aria-pressed={selected} onClick={()=>jump(k)}>
                <div className="hh-cover"><Cover a={a} app={app} v={v}/>
                  {state!=='本机可用'&&<span className="hh-state"><WarningCircle/>{state}</span>}
                  {selected&&<span className="hh-chosen"><Check weight="bold"/></span>}
                </div>
                <div className="hh-label"><b>{v.title}</b><div><Badge kind={a.kind}/><span>·</span><span>{shelf(a)}</span><small>{showVer(k)}</small></div></div>
              </button>
              <StarButton app={app} a={a}/>
            </article>
          })}
        </div>:<div className="hh-empty"><Fingerprint/><h2>{q?'没有找到匹配资产':page==='board'?'这张画布还没有资产引用':'这里还没有内容'}</h2>
          <p>{q?'换个关键词或移除范围筛选。':page==='board'?'从资产中心放入卡片，就能在这里查看它对应的版本。':'选择其他分类，或把新素材放入本库。'}</p>
          <button className="hh-ghost" onClick={()=>reset()}>全部资产</button>
        </div>}
        {hits.length>0&&<p className="hh-tail"><CloudSlash/>{app.db.durable?'本机保存':'临时会话'} · 当前仅显示本客户、本项目和工作室公共内容</p>}
      </div>
      {drag&&<div className="hh-drop"><FileArrowUp/>松开后查看入库范围</div>}
    </section>
    {filled&&pick&&<Detail app={app} k={pick} head={head} setHead={setHead} jump={jump} hide={()=>{hidden(true);select('')}} filterBy={s=>{reset();search(s)}}/>}
  </main>
  function filtersTop(){return specialFilters.map(menu)}
}

