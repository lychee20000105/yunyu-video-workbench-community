import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Background, Handle, Position, ReactFlow, ReactFlowProvider, useNodesState, useReactFlow } from '@xyflow/react'
import type { Node, NodeProps, Edge, OnNodesChange } from '@xyflow/react'
import { MusicNotes, ArrowsOut, ArrowSquareOut, Check, FilmStrip, ImageSquare, LockSimple, Minus, NotePencil, Plus, GitBranch, Play, Aperture, CaretRight } from '@phosphor-icons/react'
import { elements, graph, isOpening, position, rect, trimCoord } from './board'
import type { Plan, Point } from './board'
import type { BoardFields, CanvasAsset } from './types'
import '@xyflow/react/dist/style.css'

export type Media=CanvasAsset & { original?:string; duration?:number }
export type StageProps={
  value:BoardFields
  assets:Media[]
  selected:string
  choose:(id:string)=>void
  branch:(id:string)=>void
  inspect:(id:string)=>void
  relocate:(moves:Record<string,Point>)=>void
  addLink:(source:string,target:string)=>void
  removeLink:(source:string,target:string)=>void
  onLibraryDrop?:(key:string,point:Point)=>void
  onMenu?:(key:string,x:number,y:number)=>void
  onOpenAssets:()=>void
  onAddNote:()=>void
  onStart:()=>void
  onDrop?:(files:File[],point:Point)=>void
  fitRequest:number
  centerRequest:{id:string;n:number}|null
  locked:boolean
}
export function Picture({asset,alt='',className='',fill=false}:{asset?:Media;alt?:string;className?:string;fill?:boolean}){
  const [failed,bad]=useState('')
  const scene=asset?.cover?.match(/^scene-(rain|sea|atelier)-([0123])$/)
  const caption=alt||asset?.label||'待选画面'
  return <div className={'yy-pic '+className+(fill?' yy-full':'')} role="img" aria-label={caption}>
    {asset?.media_type==='audio'?<span className="yy-noposter"><MusicNotes size={30}/>音频</span>:scene?<i className={'yy-sheet yy-'+scene[1]+' yy-q'+scene[2]} />:asset?.online&&asset.cover&&failed!==asset.cover?
      <img draggable={false} alt="" decoding="async" src={asset.cover} onError={()=>bad(asset.cover)}/>:
      <span className="yy-noposter"><ImageSquare size={24}/>{asset?'封面不可用':alt||'选择画面'}</span>}
    {asset?.media_type==='video'&&<span className="yy-movie"><Play weight="fill" size={12}/>{asset.duration?asset.duration.toFixed(1)+'s':'视频'}</span>}
  </div>
}
type D={item:Plan;active:boolean;asset?:Media;refs:Media[];title:string;branch:(id:string)=>void;inspect:(id:string)=>void}
type Card=Node<D,'creative'>
function caption(value:string){
  if(value.includes('\n')||value.length<=11)return value
  return value.replace(/^([^，。！？]{3,10}[，。！？])([^，。！？]{4,11}[。！？]?)$/,'$1\n$2')
}
const Tile=memo(function Tile({data:d}:NodeProps<Card>){
  const {item:p}=d
  const branch=<button type="button" className="yy-node-action nodrag nopan" title="从这里另起一个分支" aria-label={'从'+(isOpening(p.id)?p.id:p.label)+'新建分支'} onClick={e=>{e.stopPropagation();d.branch(p.id)}}><GitBranch size={17}/></button>
  return <div data-yy-id={p.id} className={'yy-tile yy-tile-'+p.kind+(d.active?' yy-selected':'')+(p.frozen?' yy-locked':'')}>
    {p.kind!=='brief'&&<Handle type="target" position={Position.Left} title="从另一张卡连到这里"/>}
    {p.kind==='brief'?<>
      <Picture asset={d.refs[0]} alt={d.refs[0]?.label||'给开场选一张图'} className="yy-key"/>
      <div className="yy-story-top"><span><Aperture size={16}/>创作意图</span><span>{d.refs.length} 张参考</span></div>
      <div className="yy-story-title">{d.title}</div>
      <div className="yy-story-text">{p.text||'点这里写下你的想法'}</div>
      <button type="button" aria-label="编辑选题与共用正文" className="yy-source-edit nodrag nopan" onClick={e=>{e.stopPropagation();d.inspect(p.id)}}><NotePencil/>选题和正文<CaretRight size={13}/></button>
    </>:p.kind==='note'?<>
      <div className="yy-note-top"><span><NotePencil/>{p.label}</span>{branch}</div>
      <div className="yy-note-copy">{p.text||'双击写下想法'}</div>
    </>:<>
      <Picture asset={d.asset} alt={p.clip_id&&!d.asset?'素材离线':d.asset?.label}/>
      <div className="yy-tile-body">
        <div className="yy-line">
          <span className="yy-kicker">{isOpening(p.id)?<b>{p.id}</b>:<GitBranch size={16}/>} {p.label}</span>
          {p.frozen?<span className="yy-label"><Check size={13} weight="bold"/> 已采用</span>:branch}
        </div>
        <div className={'yy-caption'+(p.text?'':' yy-muted')}>{caption(p.text)||'双击写一句文案'}</div>
        <div className="yy-line yy-node-foot"><small>{d.asset?.label||(p.clip_id?'素材离线':'未配镜头')}</small>{p.frozen?<LockSimple size={14}/>:<button type="button" className="yy-mini-edit nodrag" aria-label={'编辑'+(isOpening(p.id)?p.id:p.label)} onClick={e=>{e.stopPropagation();d.inspect(p.id)}}><ArrowSquareOut size={15}/></button>}</div>
      </div>
    </>}
    <Handle type="source" position={Position.Right} title="拖到另一张卡的左侧，建立关联" />
  </div>
})
const nodeTypes={creative:Tile}
const aria={
  'node.a11yDescription.default':'按回车或空格选择。用方向键移动，按 Escape 取消选择。',
  'edge.a11yDescription.default':'关联线只标记关系。',
  'handle.ariaLabel':'连接点'
}
function Surface(p:StageProps){
  const flow=useReactFlow<Card>()
  const area=useRef<HTMLDivElement>(null)
  const [zoom,setZoom]=useState(1)
  const fresh=useRef(p);fresh.current=p
  const branch=useCallback((id:string)=>fresh.current.branch(id),[])
  const inspect=useCallback((id:string)=>fresh.current.inspect(id),[])
  const derived=useMemo(()=>{
    const a=new Map(p.assets.map(v=>[v.id,v]))
    const ids=[...new Set([...p.value.cards,...graph(p.value).nodes].map(c=>c.clip_id).filter((v):v is string=>!!v))]
    const refs=ids.map(v=>a.get(v)).filter((v):v is Media=>!!v).slice(0,4)
    const base=elements(p.value)
    const nodes:Card[]=base.map(item=>{
      const [x,y]=position(p.value,item.id)
      const [width,height]=rect(item)
      return {
        id:item.id,position:{x,y},type:'creative',width,height,deletable:false,
        data:{item,active:item.id===p.selected,asset:a.get(item.clip_id||''),refs,title:p.value.title,branch,inspect},
        ariaLabel:item.label+' '+item.text.slice(0,48)
      }
    })
    const lanes:Edge[]=p.value.cards.map(({id})=>({
      id:'lane-'+id,source:'source',target:id,selectable:false,deletable:false,focusable:false,
      style:{stroke:id===p.value.pick?'var(--yy-gold)':'var(--yy-link)',strokeWidth:id===p.value.pick?2.2:1.8}
    }))
    const links=graph(p.value).links.map((l,i)=>({
      id:'link-'+i,source:l.source,target:l.target,selectable:false,deletable:false,
      style:{stroke:'var(--yy-gold)',strokeWidth:1.7,strokeDasharray:l.role==='input'?'none':'5,4'},
      ariaLabel:'双击解除关联'
    }))
    const visible=new Set(base.map(v=>v.id))
    const edges=[...lanes,...links].filter(l=>visible.has(l.source)&&visible.has(l.target))
    return {nodes,edges}
  },[p.assets,p.value,p.selected,branch,inspect])
  const [nodes,setNodes,change]=useNodesState<Card>(derived.nodes)
  useLayoutEffect(()=>{
    setNodes(previous=>derived.nodes.map(n=>{
      const current=previous.find(x=>x.id===n.id)
      if(!current)return n
      return {...current,...n,position:current.dragging?current.position:n.position}
    }))
  },[derived,setNodes])
  const onChanges:OnNodesChange<Card>=useCallback(changes=>{
    change(changes)
    const final=changes.getByType('position').filter(c=>c.position&&!c.dragging)
    if(final.length&&!fresh.current.locked){
      const moves:Record<string,Point>={}
      for(const c of final)moves[c.id]=[trimCoord(c.position!.x),trimCoord(c.position!.y)]
      fresh.current.relocate(moves)
    }
    const sel=changes.getByType('select').reverse().find(c=>c.selected)
    if(sel)fresh.current.choose(sel.id)
  },[change])
  const fit=useCallback((duration=190)=>{
    if(!area.current?.offsetWidth||!flow.getNodes().length)return
    void flow.fitView({padding:{x:'38px',y:'26px'},maxZoom:1.22,duration})
  },[flow])
  const arrange=useCallback((duration:number)=>{
    const el=area.current, state=fresh.current
    if(window.innerWidth<=720&&el&&el.offsetWidth>0){
      const node=flow.getNode(state.selected)
      if(node){
        const zoom=Math.min(1.02,(el.offsetWidth-102)/(node.width||412),(el.offsetHeight-58)/510)
        void flow.setCenter(node.position.x+(node.width||412)/2,node.position.y+(node.height||150)/2,{zoom:Math.max(.5,zoom),duration})
        return
      }
    }
    fit(duration)
  },[flow,fit])
  useEffect(()=>{
    let timer=0
    const obs=new ResizeObserver(()=>{
      clearTimeout(timer)
      timer=window.setTimeout(()=>arrange(0),110)
    })
    if(area.current)obs.observe(area.current)
    return ()=>{obs.disconnect();clearTimeout(timer)}
  },[arrange])
  useEffect(()=>{
    const timer=window.setTimeout(()=>arrange(p.fitRequest?150:0),90)
    return ()=>clearTimeout(timer)
  },[p.fitRequest,arrange])
  useEffect(()=>{
    if(!p.centerRequest)return
    const timer=window.setTimeout(()=>{
      const node=flow.getNode(p.centerRequest!.id)
      if(!node||!area.current?.offsetWidth)return
      const bounds=area.current.getBoundingClientRect(),lim=flow.getViewport()
      const l=node.position.x*lim.zoom+lim.x+parseFloat(getComputedStyle(area.current).paddingLeft||"0"),t=node.position.y*lim.zoom+lim.y
      if(l<12||t<14||l+(node.width||412)*lim.zoom>bounds.width-12||t+(node.height||150)*lim.zoom>bounds.height-14||lim.zoom<.6)
        void flow.setCenter(node.position.x+(node.width||412)/2,node.position.y+(node.height||150)/2,{zoom:Math.min(1,Math.max(.8,lim.zoom)),duration:175})
    },75)
    return ()=>clearTimeout(timer)
  },[p.centerRequest,flow])
  const [drag,setDrag]=useState(false)
  return <div className={'yy-surface'+(drag?' yy-over':'')} ref={area}
    onDragOver={ev=>{if((p.onDrop&&ev.dataTransfer.types.includes('Files'))||(p.onLibraryDrop&&ev.dataTransfer.types.includes('application/x-yy-ref'))){ev.preventDefault();ev.dataTransfer.dropEffect='copy';setDrag(true)}}}
    onDragLeave={ev=>{if(!ev.currentTarget.contains(ev.relatedTarget as globalThis.Node|null))setDrag(false)}}
    onDrop={ev=>{setDrag(false);const id=ev.dataTransfer.getData('application/x-yy-ref')
      if(id&&p.onLibraryDrop){ev.preventDefault();const q=flow.screenToFlowPosition({x:ev.clientX,y:ev.clientY});p.onLibraryDrop(id,[q.x-110,q.y-72]);return}
      if(!p.onDrop||!ev.dataTransfer.files.length)return;ev.preventDefault();const point=flow.screenToFlowPosition({x:ev.clientX,y:ev.clientY});p.onDrop([...ev.dataTransfer.files],[point.x,point.y])}}>
    <ReactFlow<Card,Edge> id="yycreative" nodes={nodes} edges={derived.edges} nodeTypes={nodeTypes} onNodesChange={onChanges}
      onConnect={({source,target})=>{if(source&&target)p.addLink(source,target)}}
      onNodeContextMenu={(e,n)=>{if(p.onMenu&&!p.locked){e.preventDefault();p.choose(n.id);p.onMenu(n.id,e.clientX,e.clientY)}}}
      onNodeClick={(_,n)=>p.choose(n.id)} onNodeDoubleClick={(_,n)=>p.inspect(n.id)}
      onEdgeDoubleClick={(_,edge)=>{if(edge.id.startsWith('link-'))p.removeLink(edge.source,edge.target)}}
      onMove={(_,v)=>setZoom(v.zoom)} deleteKeyCode={null}
      nodesDraggable={!p.locked} nodesConnectable={!p.locked} elementsSelectable={!p.locked}
      minZoom={.05} maxZoom={2.5} zoomOnDoubleClick={false} panOnScroll={false}
      ariaLabelConfig={aria} proOptions={{hideAttribution:true}} elevateNodesOnSelect>
      <Background gap={22} size={1.15} color="var(--yy-dot)"/>
    </ReactFlow>
    {!nodes.length&&<div className="yy-empty"><div className="yy-emblem"><FilmStrip size={35}/></div>
      <h2>先放一张喜欢的画面</h2><p>{p.onDrop?'可以拖入本机图片和短视频，也可以从一行字开始。':'从本客户的素材库开始，也可以先写一行字。'}</p>
      <div className="yy-actions"><button onClick={p.onOpenAssets} className="yy-primary"><Plus/>选素材</button><button onClick={p.onAddNote}>写便签</button><button onClick={p.onStart}>比较三个开场</button></div></div>}
    {nodes.some(n=>n.id==='source')&&<div className="yy-choice-jump">
      {(['A','B','C']).map(c=><button key={c} aria-pressed={c===p.selected} onClick={()=>{
        p.choose(c)
        const n=flow.getNode(c)
        if(n)void flow.setCenter(n.position.x+206,n.position.y+75,{zoom:Math.max(.56,Math.min(.96,((area.current?.offsetWidth||390)-95)/412)),duration:160})
      }}>{c}</button>)}
    </div>}
    {nodes.length>0&&<div className="yy-zoom">
      <button title="缩小" aria-label="缩小" onClick={()=>void flow.zoomOut({duration:110})}><Minus/></button>
      <button title="还原到 100%" aria-label="原大" onClick={()=>void flow.zoomTo(1,{duration:120})}>{Math.round(zoom*100)}%</button>
      <button title="放大" aria-label="放大" onClick={()=>void flow.zoomIn({duration:110})}><Plus/></button>
      <button title="适合窗口" aria-label="显示全部" onClick={()=>fit()}><ArrowsOut/></button>
    </div>}
    {drag&&<div className="yy-drag-message">松开放入画布</div>}
  </div>
}
export default function Stage(p:StageProps){return <ReactFlowProvider><Surface {...p}/></ReactFlowProvider>}
