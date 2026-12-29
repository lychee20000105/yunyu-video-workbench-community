/** 云屿画布研究版。只保留工作区内的引用，画布不发请求，不操作速写板。 */
import type { BoardFields, CanvasExtra, OpeningId } from './types'
export type Item = NonNullable<CanvasExtra['nodes']>[number]
export type Route = NonNullable<CanvasExtra['links']>[number]
export type Point = [number,number]
export type Plan = Pick<Item,'text'|'clip_id'|'refs'> & { id:string; label:string; kind:Item['kind']|'brief'|'opening'; frozen:boolean }
export const letters:OpeningId[]=['A','B','C']
export const styles = ['反差悬念','结果前置','痛点共鸣'] as const
export const defaults:Record<string,Point>={source:[0,76],A:[398,0],B:[398,180],C:[398,360]}
export const isOpening=(id:string):id is OpeningId=>letters.some(k=>k===id)
export const isPin=(id:string)=>id.startsWith('pin_')
export const isArchive=(id:string)=>id.startsWith('keep_')
export function uid(prefix='n'){return prefix+'_'+crypto.randomUUID().replaceAll('-','').slice(0,20)}
export const clamp=(v:number,lo:number,hi:number)=>Math.max(lo,Math.min(hi,v))
export const trimCoord=(v:number)=>clamp(Math.round(v*10)/10,-999999,999999)
export const payload=(v:unknown)=>new TextEncoder().encode(JSON.stringify(v)).byteLength
export function dataOf(doc:BoardFields):BoardFields{
  return {title:doc.title,brief:doc.brief,body:doc.body,cards:doc.cards,pick:doc.pick,extra:doc.extra||null}
}
export function template(title='未命名画布'):BoardFields{
  return {title,brief:'',body:'',cards:letters.map((id,i)=>({id,text:'',style:styles[i],clip_id:null})),pick:'A'}
}
export function graph(b:BoardFields){
  const e=b.extra
  return {nodes:e?.nodes??[],links:e?.links??[],positions:e?.positions??{},sequence:e?.sequence??[],...(e?.viewport?{viewport:e.viewport}:{})}
}
export function hasScript(b:BoardFields){return !!(b.brief||b.body||b.cards.some(c=>c.text||c.clip_id))}
export function takeOf(b:BoardFields){return b.cards.find(c=>c.id===b.pick)!}
export function lockOf(b:BoardFields){const choice=takeOf(b);return Boolean(choice.text.trim())}
export function elements(b:BoardFields):Plan[]{
  const intro:Plan[]=hasScript(b)?[{id:'source',kind:'brief',text:b.brief,label:'选题',frozen:false},
    ...b.cards.map(c=>({id:c.id,kind:'opening' as const,text:c.text,label:c.style,clip_id:c.clip_id,refs:c.refs,frozen:b.pick===c.id&&lockOf(b)}))]:[]
  let n=0,m=0
  const rest:Plan[]=graph(b).nodes.filter(r=>!isArchive(r.id)&&!isPin(r.id)).map(x=>({...x,
    label:x.kind==='note'?'便签 '+(++m):x.kind==='asset'?'参考素材':x.kind==='group'?'分组':'分支 '+String(++n).padStart(2,'0'),frozen:false}))
  return [...intro,...rest]
}
export function gallery(b:BoardFields):Plan[]{
  const e=graph(b)
  return e.sequence.map((id,i)=>{
    const n=e.nodes.find(el=>el.id===id)
    if(n)return {...n,label:'镜头 '+String(i+1).padStart(2,'0'),frozen:isPin(id)}
    const typed=elements(b).find(item=>item.id===id)
    return typed||{id,kind:'note' as const,label:'未定位',text:'',frozen:true}
  })
}
export function position(b:BoardFields,id:string):Point{
  const e=graph(b)
  const saved=e.positions[id]||defaults[id]
  if(Array.isArray(saved))return saved
  const n=Math.max(0,e.nodes.findIndex(it=>it.id===id))
  return [(hasScript(b)?910:0)+(n%3)*390,Math.floor(n/3)*190]
}
export function rect(p:Plan){return p.kind==='brief'?[284,353]:p.kind==='note'?[274,146]:[412,150]}
export function place(b:BoardFields,want:Point):Point{
  const boxes=elements(b).map(el=>[...position(b,el.id),...rect(el)])
  let [x,y]=want
  for(let i=0;i<=boxes.length*3;i++){
    const overlap=boxes.filter(([l,t,w,h])=>x<l+w+22&&x+412+22>l&&y<t+h+22&&y+150+22>t)
    if(!overlap.length)break
    y=Math.max(...overlap.map(([,t,,h])=>t+h+32))
  }
  return [trimCoord(x),trimCoord(y)]
}
export function edit(b:BoardFields,id:string,patch:{text?:string;clip_id?:string|null}):BoardFields{
  if(id==='source')return {...b,brief:patch.text??b.brief}
  if(isOpening(id)){
    if(b.pick===id&&lockOf(b))throw Error('已采用的开场锁定，请先新建分支')
    return {...b,cards:b.cards.map(c=>c.id===id?{...c,...patch}:c)}
  }
  if(isPin(id)||isArchive(id))throw Error('快照保留原样，请从它另建分支')
  const e=graph(b)
  if(!e.nodes.some(n=>n.id===id))throw Error('这张卡已被移除')
  return {...b,extra:{...e,nodes:e.nodes.map(n=>n.id===id?{...n,...patch}:n)}}
}
export function add(b:BoardFields,node:Item,from?:string,pt?:Point):BoardFields{
  const e=graph(b)
  const visible=from&&elements(b).some(el=>el.id===from)
  const [x,y]=visible?position(b,from):[0,0]
  const next=place(b,pt||(visible?[x+(from==='source'?398:508),y]:[0,0]))
  const links=visible?[...e.links,{source:from,target:node.id,role:node.kind==='note'?'annotation' as const:'input' as const}]:e.links
  return {...b,extra:{...e,nodes:[...e.nodes,node],positions:{...e.positions,[node.id]:next},links}}
}
export function connect(b:BoardFields,source:string,target:string):BoardFields{
  const e=graph(b)
  if(source===target||[source,target].some(id=>!elements(b).some(el=>el.id===id)))throw Error('请连接两张不同的卡')
  if(source==='source'&&isOpening(target)||e.links.some(t=>t.source===source&&t.target===target))throw Error('已有这条关联')
  const role=elements(b).find(el=>el.id===target)?.kind==='note'?'annotation':'reference'
  return {...b,extra:{...e,links:[...e.links,{source,target,role}]}}
}
export function detach(b:BoardFields,source:string,target:string):BoardFields{
  const e=graph(b)
  return {...b,extra:{...e,links:e.links.filter(t=>t.source!==source||t.target!==target)}}
}
export function remove(b:BoardFields,id:string):BoardFields{
  const e=graph(b)
  if(!e.nodes.some(x=>x.id===id))throw Error('选题和三个开场固定保留')
  const pos={...e.positions};delete pos[id]
  return {...b,extra:{...e,nodes:e.nodes.filter(x=>x.id!==id),positions:pos,sequence:e.sequence.filter(x=>x!==id),links:e.links.filter(x=>x.source!==id&&x.target!==id)}}
}
export function adopt(b:BoardFields,item:Plan,to:OpeningId):BoardFields{
  if(!item.text.trim())throw Error('先写一句开场文案')
  if(item.text.length>500)throw Error('开场最长 500 字，请先精简')
  if(item.id===to)return {...b,pick:to}
  const old=b.cards.find(c=>c.id===to)!
  const e=graph(b)
  if((old.text||old.clip_id)&&(old.text!==item.text||old.clip_id!==item.clip_id||JSON.stringify(old.refs)!==JSON.stringify(item.refs))){
    e.nodes=[...e.nodes,{id:uid('keep'),kind:'shot',text:old.text,clip_id:old.clip_id,refs:old.refs}]
  }
  const cards=b.cards.map(c=>c.id===to?{...c,text:item.text.trim(),clip_id:item.clip_id??null,refs:item.refs}:c)
  return {...b,cards,extra:e,pick:to}
}
export function pin(b:BoardFields,item:Plan):BoardFields{
  if(!item.text.trim()&&!item.clip_id)throw Error('请至少保留一张画面或一句话')
  if(item.text.length>1000)throw Error('镜头说明上限为 1000 字')
  const e=graph(b),id=uid('pin')
  const copy:Item={id,kind:'shot',text:item.text,clip_id:item.clip_id??null,refs:item.refs}
  return {...b,extra:{...e,nodes:[...e.nodes,copy],sequence:[...e.sequence,id]}}
}
export function reorder(b:BoardFields,from:number,to:number):BoardFields{
  const e=graph(b),order=e.sequence.slice()
  if(from===to||from<0||from>=order.length||to<0||to>=order.length)return b
  order.splice(to,0,...order.splice(from,1))
  return {...b,extra:{...e,sequence:order}}
}
export function destination(b:BoardFields,id:string):OpeningId{
  const e=graph(b)
  const seen=new Set<string>()
  while(!seen.has(id)){
    if(isOpening(id))return id
    seen.add(id)
    const prev=e.links.find(l=>l.target===id&&l.role==='input')
    if(!prev)break
    id=prev.source
  }
  return b.pick
}
// The external host has its own wire limit. In this local demonstrator file and
// asset IDs can be regenerated on restore, including short built-in sample IDs.
// Budget each reference as one fixed token. Bound the actual serialization separately.
export function usageBytes(b:BoardFields){
  const project=(row:Item|BoardFields['cards'][number])=>({
    ...row,clip_id:row.clip_id?.startsWith('use_')?'use_a_1':row.clip_id??null,
    refs:row.refs?.map(()=>'a@1')
  })
  const e=graph(b)
  const extra={...e,nodes:e.nodes.map(project)}
  const whole={...dataOf(b),cards:b.cards.map(project),extra}
  return {extra:payload(extra),whole:payload(whole)}
}
export function validate(b:BoardFields){
  const e=graph(b)
  if(!b.title.trim())throw Error('请输入画布名称')
  if(b.title.length>100||b.body.length>6500||b.brief.length>3000||b.cards.some(c=>c.text.length>500)||e.nodes.some(c=>c.text.length>1000))throw Error('文字超过工作台的保存范围')
  const budget=usageBytes(b)
  if(budget.extra>32128||budget.whole>64800||e.nodes.length>80||e.links.length>150||
    [...b.cards,...e.nodes].some(x=>(x.refs?.length||0)>40)||payload(b)>256000)throw Error('研究版画布已满。请删除多余快照或另开画布')
  const ids=new Set(['source',...letters,'body',...e.nodes.map(it=>it.id)])
  if(ids.size!==e.nodes.length+5||Array.from(ids).some(id=>!/^[a-zA-Z][a-zA-Z0-9_-]{0,47}$/.test(id)||['constructor','prototype'].includes(id)))throw Error('编号重复或无效')
  if(new Set(e.sequence).size!==e.sequence.length||e.sequence.some(id=>!ids.has(id))||e.links.some(l=>l.source===l.target||!ids.has(l.source)||!ids.has(l.target)))throw Error('请检查顺序和连线')
  if(Object.entries(e.positions).some(([id,pt])=>!ids.has(id)||pt.length!==2||pt.some(x=>!Number.isFinite(x)||Math.abs(x)>1000000)))throw Error('位置超出工作台的保存范围')
}
export function saveText(name:string,value:string,mime='text/plain;charset=utf-8'){
  const url=URL.createObjectURL(new Blob([value],{type:mime}))
  const a=window.document.createElement('a')
  a.href=url;a.download=name.replace(/[\\/:*?"<>|\r\n]/g,'_').slice(0,150);a.click()
  setTimeout(()=>URL.revokeObjectURL(url),6000)
}
