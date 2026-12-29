/** Offline research edition. Bundle is a versioned UTF-8 header plus unmodified local media bytes, no scripts. */
import type { BoardFields, CanvasDocument, CanvasExtra, Opening, OpeningId } from './host-view/types'
import { dataOf, graph, isOpening, letters, pin, styles, template, uid, validate } from './host-view/board'
import type { Plan } from './host-view/board'
import type { Media } from './host-view/Stage'
export type Stored={id:string;label:string;source:Blob;poster?:Blob;duration?:number}
export type Saved=CanvasDocument & { touched:number;client:string }
export type Entry={doc:Saved;media:Stored[]}
const MAX_FILE=48_000_000,MAX_TOTAL=128_000_000
const MAX_COUNT=36,MAX_HEAD=256*1024
export const types=['image/png','image/webp','image/jpeg','video/mp4','video/webm','video/quicktime']
const demo=['雨巷门帘','注水入盏','新茶舒展','窗边听雨','风过窗纱','海边回眸','十指相扣','走向日落']
const demoIds=demo.map((_,i)=>(i<4?'rain':'sea')+(i%4))
export const builtin:Media[]=demo.map((label,i)=>({id:demoIds[i],label,cover:'scene-'+(i<4?'rain':'sea')+'-'+(i%4),media_type:'image',online:true}))
export const referenced=(v:BoardFields)=>new Set([...v.cards,...graph(v).nodes].map(x=>x.clip_id).filter(Boolean))
export function newDoc(b:BoardFields,client='tea'):Saved{return {client,...dataOf(b),id:uid('doc'),revision:1,touched:Date.now(),schema_version:1}}
export function seed(sea=false):Saved{
  let b=template(sea?'海风来的时候':'雨停之前，先喝杯茶')
  const key=sea?'sea':'rain'
  b.pick='B'
  b.brief=sea?'写给彼此的一封信。日落以前，不用急着说话。':'巷子里的小茶馆。让倒茶声和雨声带着镜头往前走。'
  b.body=sea?'她说，走慢一点吧。\n于是他们沿着海岸，一直走到日落。':'门口只挂了一盏小灯。推开门，才发现里面还有一整座小院。\n我坐到窗边，听了半盏茶的雨。'
  const captions=sea?['婚礼那天，最先到场的是风。','我们把誓言留在了这片海边。','怕镜头的他们，只顾着牵手。']:['我在巷子里，找到了一家不挂招牌的店。','这杯茶，让我错过了两班车。','下雨天，想找个能发呆的地方吗？']
  const idx=sea?[0,1,2]:[0,1,3]
  b.cards=b.cards.map((c,i)=>({...c,text:captions[i],clip_id:key+idx[i]}))
  ;[1,0,2,3].forEach((q,i)=>{
    const text=sea?[captions[1],'她说，走慢一点吧。','','于是他们沿着海岸，一直走到日落。'][i]:[captions[1],'门口只挂了一盏小灯。','','我坐到窗边，听了半盏茶的雨。'][i]
    const sample:Plan={id:'start'+q,label:'样本',kind:'shot',text,clip_id:key+q,frozen:false}
    b=pin(b,sample)
  })
  return newDoc(b,sea?'sea':'tea')
}
function requireState(condition:unknown,why='项目结构无效'):asserts condition{if(!condition)throw Error(why)}
function dict(v:unknown):v is Record<string,unknown>{return !!v&&typeof v==='object'&&!Array.isArray(v)}
function sentence(v:unknown,max:number){
  requireState(typeof v==='string'&&v.length<=max&&!/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(v),'文字或长度无效')
  return v
}
function key(v:unknown){
  requireState(typeof v==='string'&&/^[A-Za-z][A-Za-z0-9_-]{0,47}$/.test(v)&&!['constructor','prototype'].includes(v),'节点编号无效')
  return v
}
function finite(n:unknown,min=-1e6,max=1e6){requireState(typeof n==='number'&&Number.isFinite(n)&&n>=min&&n<=max,'坐标无效');return n}
function clip(v:unknown){if(v===null||v===undefined)return null;const id=key(v);requireState(demoIds.includes(id)||/^local_[a-f0-9]{20}$/.test(id),'不识别的素材编号');return id}
export function parseBoard(v:unknown,vault=false):BoardFields{
  requireState(dict(v)&&typeof v.pick==='string'&&isOpening(v.pick)&&Array.isArray(v.cards)&&v.cards.length===3)
  function ref(z:unknown){
    if(!vault || z===undefined)return {}
    requireState(Array.isArray(z)&&z.length<=40&&z.every(k=>typeof k==='string'&&/^[A-Za-z][A-Za-z0-9_]{0,33}@[1-9][0-9]{0,4}$/.test(k)),'资产引用无效')
    return {refs:z as string[]}
  }
  function media(z:unknown){
    if(vault&&typeof z==='string'&&/^use_[A-Za-z0-9_]{1,34}_[1-9][0-9]{0,4}$/.test(z))return z
    return clip(z)
  }
  const cards:Opening[]=v.cards.map((d,i)=>{
    requireState(dict(d)&&d.id===letters[i]&&d.style===styles[i])
    return {id:d.id as OpeningId,style:styles[i],text:sentence(d.text,500),clip_id:media(d.clip_id),...ref(d.refs)}
  })
  const extra:CanvasExtra={}
  if(v.extra!==null&&v.extra!==undefined){
    const e=v.extra
    requireState(dict(e))
    const raw=e.nodes??[]
    requireState(Array.isArray(raw)&&raw.length<=80)
    extra.nodes=raw.map(n=>{
      requireState(dict(n))
      const kind=n.kind
      requireState(kind==='shot'||kind==='note'||kind==='asset'||kind==='text'||kind==='group')
      return {id:key(n.id),kind,text:sentence(n.text,1000),clip_id:media(n.clip_id),...ref(n.refs)}
    })
    const links=e.links??[]
    requireState(Array.isArray(links)&&links.length<=150)
    extra.links=links.map(l=>{
      requireState(dict(l))
      const role=l.role
      requireState(role==='annotation'||role==='input'||role==='reference')
      return {source:key(l.source),target:key(l.target),role}
    })
    const seq=e.sequence??[]
    requireState(Array.isArray(seq)&&seq.length<=85)
    extra.sequence=seq.map(key)
    const positions=e.positions??{}
    requireState(dict(positions)&&Object.keys(positions).length<=85)
    extra.positions={}
    for(const [id,val]of Object.entries(positions)){
      requireState(Array.isArray(val)&&val.length===2)
      extra.positions[key(id)]=[finite(val[0]),finite(val[1])]
    }
    if(e.viewport!==null&&e.viewport!==undefined){
      const vp=e.viewport;requireState(dict(vp));extra.viewport={x:finite(vp.x),y:finite(vp.y),zoom:finite(vp.zoom,.05,8)}
    }
  }
  const result={title:sentence(v.title,100),brief:sentence(v.brief,3000),body:sentence(v.body,6500),pick:v.pick,cards,extra}
  validate(result)
  return result
}
export function verifySizes(files:Blob[]){
  requireState(files.length<=MAX_COUNT,'每个项目最多导入 36 份本地副本。可改用资产中心的引用。')
  requireState(files.every(f=>f.size>0&&f.size<=MAX_FILE&&types.includes(f.type)),'请使用 48 MB 以内的 PNG、JPEG、WebP、MP4、MOV 或 WebM')
  requireState(files.reduce((s,f)=>s+f.size,0)<=MAX_TOTAL,'本机演示每个项目最多保存 128 MB 素材副本')
}
export async function inspectFile(blob:Blob,id:string,label:string):Promise<Stored>{
  const link=URL.createObjectURL(blob)
  try{
    if(blob.type.startsWith('image/')){
      const img=new Image();img.src=link
      await img.decode()
      requireState(img.naturalWidth>0&&img.naturalWidth*img.naturalHeight<=40_000_000,'图片不能超过 4000 万像素')
      if(img.naturalWidth<1024&&img.naturalHeight<1024)return {id,label,source:blob}
      return {id,label,source:blob,poster:await thumbnail(img,img.naturalWidth,img.naturalHeight)}
    }
    const v=document.createElement('video')
    v.preload='auto';v.muted=true;v.playsInline=true
    try{
      await new Promise<void>((ok,bad)=>{
        const timer=window.setTimeout(()=>bad(Error('视频预览超时，请换一段较短的本机素材')),14000)
        v.onerror=()=>{clearTimeout(timer);bad(Error('浏览器不支持这段视频，请先在本机转为兼容格式'))}
        v.onloadeddata=()=>{clearTimeout(timer);ok()}
        v.src=link
      })
      requireState(Number.isFinite(v.duration)&&v.duration>0&&v.videoWidth>0&&v.videoHeight>0,'无法读取视频尺寸和时长')
      return {id,label,source:blob,poster:await thumbnail(v,v.videoWidth,v.videoHeight),duration:v.duration}
    }finally{v.onerror=null;v.onloadeddata=null;v.removeAttribute('src');v.load()}
  }finally{URL.revokeObjectURL(link)}
}
async function thumbnail(source:CanvasImageSource,width:number,height:number){
  const canvas=document.createElement('canvas')
  const k=Math.min(1,840/Math.max(width,height))
  canvas.width=Math.max(1,Math.round(width*k));canvas.height=Math.max(1,Math.round(height*k))
  const cx=canvas.getContext('2d')
  requireState(cx,'无法创建封面')
  cx.drawImage(source,0,0,canvas.width,canvas.height)
  return await new Promise<Blob>((ok,bad)=>canvas.toBlob(b=>b?ok(b):bad(Error('无法生成封面')),'image/webp',.9))
}
export async function ingest(files:File[],previous:Stored[]){
  requireState(files.length>0&&files.length<=6,'每次可加入 1 至 6 份素材')
  verifySizes([...previous.map(m=>m.source),...files])
  const result:Stored[]=[]
  for(const f of files){
    try{result.push(await inspectFile(f,uid('local'),f.name.replace(/[\r\n\t<>/\\]/g,'_').slice(0,118)))}
    catch(e){throw Error('未导入「'+f.name.slice(0,40)+'」。'+(e instanceof Error?e.message:'请换一种格式'))}
  }
  return result
}
export function expose(list:Stored[],client:string,doc?:BoardFields){
  const links:string[]=[]
  function uri(blob:Blob){const url=URL.createObjectURL(blob);links.push(url);return url}
  const live:Media[]=list.map(m=>({id:m.id,label:m.label,media_type:m.source.type.startsWith('image/')?'image':'video',online:true,
    cover:uri(m.poster||m.source),original:uri(m.source),duration:m.duration}))
  const used=doc?referenced(doc):new Set<string>();const frames=builtin.filter(x=>x.id.startsWith(client==='sea'?'sea':client==='tea'?'rain':'\u0000')||used.has(x.id))
  return {assets:[...live,...frames],release:()=>{for(const url of links)URL.revokeObjectURL(url)}}
}
export async function hash(blob:Blob){
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256',await blob.arrayBuffer()))].map(v=>v.toString(16).padStart(2,'0')).join('')
}
const magic='YUNYU02\n'
export async function bundle(data:BoardFields,media:Stored[]){
  if([...data.cards,...graph(data).nodes].some(x=>x.refs?.length||x.clip_id?.startsWith('use_')))throw Error('有资产版本引用，请到资产中心备份当前客户。')
  const used=referenced(data)
  const files=media.filter(m=>used.has(m.id))
  const catalog=[]
  for(const f of files)catalog.push({id:f.id,label:f.label,size:f.source.size,type:f.source.type,sha256:await hash(f.source)})
  const header=new TextEncoder().encode(JSON.stringify({format:'yunyu-board',schema:2,document:dataOf(data),catalog}))
  requireState(header.length<MAX_HEAD,'项目描述过大')
  const prefix=new Uint8Array(12)
  prefix.set(new TextEncoder().encode(magic))
  new DataView(prefix.buffer).setUint32(8,header.length,true)
  return new Blob([prefix,header,...files.map(f=>f.source)],{type:'application/octet-stream'})
}
export async function unpack(file:Blob):Promise<Entry>{
  requireState(file.size>=14&&file.size<=MAX_TOTAL+MAX_HEAD+12,'请选择正确的 .yycanvas 项目包')
  const prefix=await file.slice(0,12).arrayBuffer()
  requireState(new TextDecoder().decode(prefix.slice(0,8))===magic,'文件并非云屿第二版项目')
  const size=new DataView(prefix).getUint32(8,true)
  requireState(size>0&&size<MAX_HEAD&&size+12<=file.size,'项目头长度无效')
  const header=JSON.parse(await file.slice(12,12+size).text())
  requireState(dict(header)&&header.format==='yunyu-board'&&header.schema===2&&Array.isArray(header.catalog)&&header.catalog.length<=MAX_COUNT)
  const b=parseBoard(header.document)
  const needs=referenced(b)
  const chosen=new Set<string>()
  let start=12+size
  const media:Stored[]=[]
  for(const m of header.catalog){
    requireState(dict(m)&&typeof m.size==='number'&&m.size>0&&Number.isSafeInteger(m.size)&&m.size<=MAX_FILE&&start+m.size<=file.size)
    requireState(typeof m.type==='string'&&types.includes(m.type))
    const id=clip(m.id)
    requireState(id&&id.startsWith('local_')&&!chosen.has(id)&&needs.has(id),'项目素材记录不一致')
    chosen.add(id)
    const bytes=file.slice(start,start+m.size,m.type)
    requireState(await hash(bytes)===m.sha256,'原素材校验失败，未写入项目')
    media.push(await inspectFile(bytes,id,sentence(m.label,120)))
    start+=m.size
  }
  requireState(start===file.size,'项目包有多余数据')
  requireState([...needs].every(id=>id&&(chosen.has(id)||demoIds.includes(id))),'缺少原素材')
  verifySizes(media.map(m=>m.source))
  b.title=(b.title.slice(0,92)+' · 导入')
  return {doc:newDoc(b),media}
}
export class Conflict extends Error{constructor(){super('另一窗口已修改或删除这份画布。请先另存本地改动。')}}
