import {useState} from 'react'
import {ArrowRight,ArrowsLeftRight} from '@phosphor-icons/react'
import {type App,Cover,Overlay,Reason} from './hubControls'
import {type Purpose,actions,details,labels,limits,keyOf,purposes,resolve,showVer,violations,usage,visible} from './hubModel'
import {gallery,graph} from './host-view/board'

export function Compare({app,entry}:{app:App;entry:string}){
  const current=resolve(app.l,entry)
  const [left,setLeft]=useState(current?Math.max(current.n-1,1):1)
  const [right,setRight]=useState(current?current.n===1?current.a.editions.length:current.n:1)
  const [purpose,select]=useState<Purpose>('local')
  if(!current||!visible(current.a,app.d))return null
  const a=current.a,d=app.d
  function column(vn:number,set:(n:number)=>void,other:number,order:string){
    const k=keyOf(a,vn),v=a.editions[vn-1]
    const reports=violations(app.l,d,[k],purpose)
    const usageDetails=usage(app.l,d,app.docs,a,vn)
    const trial=gallery(d)
    const active=graph(d)
    const slots=[...d.cards.filter(t=>t.refs?.includes(k)).map(c=>'开场 '+c.id),...trial.flatMap((q,i)=>q.refs?.includes(k)?['镜头 '+(i+1)]:[]),
      ...active.nodes.filter(q=>q.refs?.includes(k)&&!active.sequence.includes(q.id)).map(q=>q.id.startsWith('keep_')?'旧稿':'卡片 '+q.id.slice(-4))]
    const sound=v.files.map(id=>app.display.direct.get(id)).find(m=>m?.media_type==='audio')
    const lead=app.display.direct.get(v.files[0])
    const also=a.editions[other-1]
    const changes=details[a.kind].filter(([key])=>v.extra[key]||also.extra[key])
    return <div className="hh-comparison">
      <label className="hh-field"><select value={vn} aria-label={order+'侧版本'} onChange={e=>set(+e.target.value)}>
        {a.editions.map((v,i)=><option key={i} value={i+1} disabled={i+1===other}>v{i+1}　{v.title}</option>)}
      </select></label>
      <div className="hh-comparison-img">{lead?.media_type==='image'&&lead.original?<img src={lead.original} alt={v.title}/>:<Cover app={app} a={a} v={v} big/>}</div>
      <div className="hh-row"><b>{showVer(k)}　{v.title}</b><button className="hh-link" onClick={()=>{app.close();app.go('assets',k)}}>看详情<ArrowRight/></button></div>
      <p className="hh-text">{v.text||'没有正文'}</p>
      {sound?.original&&<audio src={sound.original} controls preload="metadata"/>}
      <div className="hh-where"><b>本画布</b><span>{slots.join('、')||'无直接引用'}</span><small>{usageDetails.boards.length} 张画布直接或间接引用　·　{usageDetails.derived.length} 项衍生</small></div>
      <Reason good={!reports.length}>{reports[0]||'已登记「'+purposes[purpose]+'」'}</Reason>
      {changes.map(([field,name])=><div className="hh-fact" key={field}><small>{name}　{v.extra[field]===also.extra[field]?'相同':'有变化'}</small>
        <p>{v.extra[field]||'本版未填写'}</p></div>)}
      <div className="hh-fact"><small>版本备注</small><p>{v.memo}</p></div>
    </div>
  }
  return <Overlay wide close={app.close} title="对比两个版本" hint={labels[a.kind]+'　/　'+limits[a.scope]+'　模型、交付与发布需单独核准。'}>
    <div className="hh-scroll">
      <div className="hh-row hh-compare-select"><button className="hh-ghost" onClick={()=>{setLeft(right);setRight(left)}}><ArrowsLeftRight/>交换两侧</button>
        <label className="hh-inline">检查用途<select aria-label="同时检查两版用途" value={purpose} onChange={e=>select(e.target.value as Purpose)}>
          {actions.map(p=><option key={p} value={p}>{purposes[p]}</option>)}</select></label></div>
      <div className="hh-pair">{column(left,setLeft,right,'左')}{column(right,setRight,left,'右')}</div>
    </div>
    <footer className="hh-foot hh-end"><small>仅供核对，不会替换旧镜头。</small><button className="hh-solid" onClick={()=>{app.close();app.go('canvas')}}>回到画布<ArrowRight/></button></footer>
  </Overlay>
}
