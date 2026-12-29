/** Local single-user demonstrator. Scope is a visibility rule in this browser, not an identity system. */
import type { BoardFields } from './host-view/types'
import { add,graph,uid,validate,isArchive } from './host-view/board'
import type { Item, Point } from './host-view/board'
import type { Stored,Saved } from './local'
import { builtin, inspectFile, hash, types } from './local'
import type { Media } from './host-view/Stage'

export const labels={media:'媒体',character:'角色',scene:'场景',style:'风格',brand:'品牌',prompt:'提示词',template:'模板',generation:'生成记录'}
export type Kind=keyof typeof labels
export const kinds=Object.keys(labels) as Kind[]
export const limits={studio:'工作室公共',client:'客户专属',project:'项目临时'}
export type Scope=keyof typeof limits
export const purposes={local:'本机复用',model:'发送模型',review:'发给审片人',deliver:'交付成片',publish:'公开发布',source:'分享源文件',resale:'贴牌分发'}
export type Purpose=keyof typeof purposes
export const actions=Object.keys(purposes) as Purpose[]
export const details:Record<Kind, [string,string][]> = {
 media:[['subject','素材类型或镜头说明'],['origin','来源与拍摄说明']],
 character:[['costume','服装与外观锚点'],['voice','声音说明或已授权音色编号'],['avoid','不允许改变的特征']],
 scene:[['space','机位与空间关系'],['light','时段与光线']],
 style:[['tone','色调或 LUT 标识'],['lens','镜头与运动'],['palette','色板，空格分隔的十六进制色值']],
 brand:[['font','字体名称及许可范围'],['palette','品牌色，空格分隔的十六进制色值'],['pack','片头片尾与标识规范']],
 prompt:[['task','适用任务或变量'],['negative','负面提示词'],['tuning','模型及参数']],
 template:[['format','交付规格'],['workflow','复用方式与后续工序']],
 generation:[['model','服务商与模型版本'],['request','原始提示词'],['params','参数、种子与输入说明'],['job','任务编号或本机试写号'],['cost','费用与币种']]
}
export type StageState='active'|'archive'|'revoked'
export interface Edition {
  title:string; text:string; tags:string[]; extra:Record<string,string>; files:string[]
  parents:string[]; grant:Purpose[]; evidence:string; until:string; at:number; memo:string; publicRevision?:number
}
export interface Thing {
  id:string;kind:Kind;scope:Scope;client:string;project:string;favorite:boolean
  state:StageState;editions:Edition[];family?:string;origins?:string[]
}
export interface RecordFile extends Stored{digest:string}
export interface Ledger {
  tick:number;withdrawn?:string[];publicLoaded?:string[];clients:{id:string;name:string;example?:string}[];things:Thing[];files:Record<string,RecordFile>
}
export interface Context {client:string;id:string}
export type Source={kind:Kind;title:string;text:string;clip?:string;parents:string[];extra?:Record<string,string>;projectOnly?:boolean;simulated?:boolean;origin?:string}
export type Target={key:string;point?:Point;others?:string[];node?:string}
export function ensure(z:unknown,m:string):asserts z{if(!z)throw Error(m)}
export const uniq=<T,>(a:T[])=>[...new Set(a)]
// Local deny-only lineage. No name, permission or raw file is copied into the registry.
// Restoring a historical backup must not restore a right that the originating store withdrew.
export const revokeKey=(a:Thing)=>a.family||a.id
export function wasWithdrawn(a:Thing,stops:Set<string>){
  return stops.has(revokeKey(a))||!!a.origins?.some(k=>stops.has(k))
}
export function enforceWithdrawals(l:Ledger){
  if(!l.withdrawn?.length)return
  const stops=new Set(l.withdrawn)
  for(const a of l.things)if(wasWithdrawn(a,stops))a.state='revoked'
}
export const tagList=(s:string)=>uniq(s.trim().split(/[\s,，、#]+/).filter(Boolean).map(t=>t.slice(0,22))).slice(0,10)
export const keyOf=(a:Thing,version=a.editions.length)=>a.id+'@'+version
export const mediaID=(k:string)=>'use_'+k.replace('@','_')
export const showVer=(k:string)=>'v'+k.split('@')[1]
export function visible(a:Thing,d:Context){
  return a.scope==='studio'||(a.client===d.client&&(a.scope==='client'||a.project===d.id))
}
export function compatible(container:Thing,input:Thing){
  return input.scope==='studio'||(container.client===input.client&&(container.scope!=='studio')&&(input.scope==='client'||container.scope==='project'&&container.project===input.project))
}
export function resolve(l:Ledger,k:string){
  const [id,v]=k.split('@'),a=l.things.find(x=>x.id===id)
  if(!a||!a.editions[+v-1]||k!==keyOf(a,+v))return undefined
  return {a,v:a.editions[+v-1],n:+v,k}
}
export function violations(l:Ledger,d:Context,keys:string[],purpose:Purpose='local',allowArchive=false){
  const seen=new Set<string>(),reasons:string[]=[]
  const check=(k:string)=>{
    if(seen.has(k))return
    seen.add(k)
    const r=resolve(l,k)
    if(!r||!visible(r.a,d)){reasons.push('找不到资产或不在当前范围');return}
    const {v,a,n}=r, prefix=v.title+' v'+n+' · '
    if(a.state==='revoked')reasons.push(prefix+'已撤回')
    else if(a.state==='archive'&&!allowArchive)reasons.push(prefix+'已归档，先恢复')
    if(v.until&&Date.now()>=Date.parse(v.until+'T00:00:00+08:00')+86400000)reasons.push(prefix+'授权已到期')
    if(!v.evidence.trim()||!v.grant.includes('local'))reasons.push(prefix+'待核本机授权')
    else if(!v.grant.includes(purpose))reasons.push(prefix+'未核准「'+purposes[purpose]+'」')
    if(v.files.some(x=>!isSample(x)&&!l.files[x]))reasons.push(prefix+'缺少原件')
    v.parents.forEach(check)
  }
  keys.forEach(check);return uniq(reasons)
}
export function walk(l:Ledger,root:string[]){
  const seen=new Set<string>()
  function visit(k:string){
    if(seen.has(k))return
    seen.add(k);resolve(l,k)?.v.parents.forEach(visit)
  }
  root.forEach(visit);return [...seen]
}
export function linked(d:BoardFields){
  return [...d.cards,...graph(d).nodes].filter(n=>n.refs?.length)
}
export const allKeys=(d:BoardFields)=>uniq(linked(d).flatMap(n=>n.refs||[]))
export function usage(l:Ledger,d:Context,docs:Saved[],a:Thing,n?:number){
  const is=(k:string)=>n?k===keyOf(a,n):k.startsWith(a.id+'@')
  const boards=docs.filter(q=>q.client===d.client&&walk(l,allKeys(q)).some(is)).map(q=>({
    doc:q,count:linked(q).filter(it=>walk(l,it.refs||[]).some(is)).length
  }))
  const derived=l.things.filter(q=>visible(q,d)&&q.id!==a.id&&q.editions.some(v=>v.parents.some(is)))
  return {boards,derived}
}
export const last=(a:Thing)=>a.editions[a.editions.length-1]
export const labelSize=(bytes:number)=>bytes>=1e6?(bytes/1e6).toFixed(1)+' MB':bytes>=1e3?(bytes/1e3).toFixed(1)+' kB':bytes+' B'
export function clock(t:number){
  const s=new Date(t+8*3600000).toISOString()
  return s.slice(0,10).replace(/-/g,'.')+' '+s.slice(11,16)
}
export const samples:Media[]=[...builtin,...['林岚 · 人物参考','竹影茶席','青苔色茶罐','斜光开壶'].map((label,i)=>({id:'atelier'+i,cover:'scene-atelier-'+i,media_type:'image' as const,online:true,label}))]
export function isSample(id:string){return samples.some(x=>x.id===id)}
export const audioTypes=['audio/mp3','audio/mpeg','audio/wav','audio/x-wav','audio/mp4','audio/x-m4a','audio/ogg','audio/aac','audio/webm','audio/flac']
export function canonicalMime(type:string){
  if(type==='audio/x-wav')return 'audio/wav'
  if(type==='audio/mp3')return 'audio/mpeg'
  return type
}
export const accept=[...types,...audioTypes].join(',')
export const fileMax=48_000_000, vaultMax=256_000_000
export function fkind(l:Ledger,id?:string){
  if(!id)return '文字'
  if(isSample(id))return '示例图'
  const m=l.files[id]?.source.type.split('/')[0]
  return m==='audio'?'音频':m==='video'?'视频':m==='image'?'图片':'缺失'
}
export async function readBinary(source:Blob,label:string){
  ensure(source.size>0&&source.size<=fileMax,'单份原件应为 0 到 48 MB 之间的非空媒体')
  ensure([...types,...audioTypes].includes(source.type),'请选择浏览器支持的图片、音频或短视频')
  const mime=canonicalMime(source.type)
  if(source.type!==mime)source=source.slice(0,source.size,mime)
  label=label.replace(/[\x00-\x1f<>/\\]/g,'_').slice(0,110)||'本机素材'
  const id=uid('file'),digest=await hash(source)
  if(!audioTypes.includes(source.type))return {...await inspectFile(source,id,label),digest}
  const a=new Audio(),url=URL.createObjectURL(source)
  try{
    await new Promise<void>((yes,no)=>{
      const t=setTimeout(()=>no(Error('音频读取超时')),12000)
      a.onloadedmetadata=()=>{clearTimeout(t);yes()};a.onerror=()=>{clearTimeout(t);no(Error('当前浏览器无法读取此音频'))}
      a.preload='metadata';a.src=url
    })
    ensure(Number.isFinite(a.duration)&&a.duration>0,'无法确认音频时长')
    return {id,digest,label,source,duration:a.duration} as RecordFile
  }finally{a.onerror=a.onloadedmetadata=null;a.removeAttribute('src');a.load();URL.revokeObjectURL(url)}
}
export function exposeMedia(l:Ledger,d:Context){
  const urls:string[]=[]
  const direct=new Map(samples.map(x=>[x.id,x]))
  const uri=(b:Blob)=>{const url=URL.createObjectURL(b);urls.push(url);return url}
  const refs:Media[]=[]
  function use(id:string){
    if(direct.has(id))return direct.get(id)
    const f=l.files[id]
    if(!f)return
    const original=uri(f.source), media_type=f.source.type.split('/')[0] as Media['media_type']
    const m:Media={id,label:f.label,online:true,original,media_type,duration:f.duration,
      cover:f.poster?uri(f.poster):media_type==='image'?original:''}
    direct.set(id,m);return m
  }
  for(const a of l.things)if(visible(a,d))for(const [i,v]of a.editions.entries()){
    const k=keyOf(a,i+1),file=v.files[0]
    if(file){
      const m=use(file)
      if(m)refs.push({...m,id:mediaID(k),label:v.title+' · v'+(i+1)})
    }
    v.files.forEach(use)
  }
  return {direct,refs,release:()=>{urls.forEach(u=>URL.revokeObjectURL(u))}}
}
export type Displays=ReturnType<typeof exposeMedia>
export function putFiles(draft:Ledger,a:Thing,list:RecordFile[]){
  const allowed=new Set(draft.things.filter(t=>t.client===a.client&&t.scope===a.scope&&t.project===a.project).flatMap(t=>t.editions.flatMap(e=>e.files)))
  const result:string[]=[]
  for(const f of list){
    const old=Object.values(draft.files).find(x=>allowed.has(x.id)&&x.digest===f.digest&&canonicalMime(x.source.type)===canonicalMime(f.source.type))
    if(old){result.push(old.id);continue}
    draft.files[f.id]=f;allowed.add(f.id);result.push(f.id)
  }
  return result
}
export function checkEdition(l:Ledger,a:Thing,v:Edition){
  ensure(v.title.trim()&&v.title.length<=72&&v.text.length<=1000,'请填写 72 字内的标题，正文不超过 1000 字')
  ensure(v.files.length<=6&&v.files.every(id=>isSample(id)||l.files[id]),'每版最多放 6 份不同的文件，原件必须在库')
  ensure(a.kind!=='media'||v.files.length,'媒体资产需要一份文件')
  ensure((a.kind!=='prompt'&&a.kind!=='template'&&a.kind!=='generation')||v.text.trim(),'请填写正文或结果')
  if(a.kind==='template')ensure(v.text.split('\n').filter(s=>s.trim()).length<=12,'单个模板最多 12 镜，请拆成几段')
  ensure(!v.until||(/^\d{4}-\d{2}-\d{2}$/.test(v.until)&&Number.isFinite(Date.parse(v.until))&&new Date(v.until).toISOString().slice(0,10)===v.until),'到期日期无效')
  ensure(!v.grant.length||v.evidence.trim()&&v.grant.includes('local'),'需标记本机权限并填写凭证简记')
  ensure(v.parents.length<=40&&v.parents.every(k=>{
    const p=resolve(l,k);return p&&compatible(a,p.a)
  }),'有来源未找到或范围更窄。请缩小保存范围。')
}
export function makeAsset(d:Context,kind:Kind,scope:Scope):Thing{
  return {id:uid('a'),scope,kind,client:scope==='studio'?'':d.client,project:scope==='project'?d.id:'',favorite:false,state:'active',editions:[]}
}
export function addToBoard(b:BoardFields,d:Context,l:Ledger,key:string,pt?:Point){
  const r=resolve(l,key)
  ensure(r&&visible(r.a,d),'此项目无法使用这份资产')
  const why=violations(l,d,[key])
  ensure(!why.length,why[0])
  const {a,v}=r
  const make=(text:string,kind:Item['kind'],file:boolean):Item=>({id:uid(),text,kind,refs:[key],clip_id:file?mediaID(key):null})
  let result=b,selected=''
  if(a.kind==='template'){
    const rows=v.text.split('\n').map(t=>t.trim()).filter(Boolean)
    ensure(rows.length&&rows.length<=12,'请在模板中按一行一镜填写内容')
    for(const [i,t] of rows.entries()){
      const node=make(t,'shot',false)
      result=add(result,node,undefined,pt?[pt[0]+(i%2)*470,pt[1]+Math.floor(i/2)*210]:undefined)
      const e=graph(result)
      result={...result,extra:{...e,sequence:[...e.sequence,node.id]}}
      if(!i)selected=node.id
    }
  }else{
    const text=v.text||v.title
    const node=make(text,v.files.length?'asset':a.kind==='generation'?'shot':'note',v.files.length>0)
    selected=node.id;result=add(result,node,undefined,pt)
  }
  validate(result)
  return {result,selected}
}
export function checkBindings(l:Ledger,d:Saved){
  for(const x of [...d.cards,...graph(d).nodes]){
    ensure((x.refs||[]).every(k=>{const r=resolve(l,k);return r&&visible(r.a,d)}),'存在其他范围的资产引用。请重新载入。')
    if(x.clip_id?.startsWith('use_'))ensure(x.refs?.some(k=>mediaID(k)===x.clip_id&&resolve(l,k)?.v.files.length),'画面与引用版本不一致')
  }
}
export function fitScope(scope:Scope,d:Context,l:Ledger,parents:string[]){
  const container=makeAsset(d,'media',scope)
  return parents.every(k=>{const p=resolve(l,k);return p&&compatible(container,p.a)})
}
export function statusLabel(l:Ledger,d:Context,a:Thing,k=keyOf(a)){
  const details=violations(l,d,[k])
  return a.state==='archive'?'已归档':a.state==='revoked'?'已撤回':details.length?(details.some(x=>x.includes('到期'))?'已到期':'待核验'):'本机可用'
}


/** A retained reference may move or be removed even when its origin has been archived.
 * New nodes, text/image substitutions, taking a draft, new links, and reusing it in a shot
 * all require a fresh local-use check, including ancestors. */
export function checkReuse(l:Ledger,d:Context,before:BoardFields|undefined,after:BoardFields){
  const changed=new Set<string>()
  const previous=before?[...before.cards,...graph(before).nodes]:[]
  const a=graph(after),b=before&&graph(before)
  const nodes=[...after.cards,...a.nodes]
  function mark(it?:{refs?:string[]}){it?.refs?.forEach(k=>changed.add(k))}
  // Adoption moves one obsolete opening to one read-only history record.
  // It is not a new shot, and it cannot be a new source, sequence item or link.
  const retiring=before?.cards.filter(old=>{
    const next=after.cards.find(x=>x.id===old.id)
    return old.refs?.length&&next&&(next.text!==old.text||old.clip_id!==next.clip_id||JSON.stringify(next.refs)!==JSON.stringify(old.refs))
  })||[]
  for(const row of nodes){
    if(!row.refs?.length)continue
    const old=previous.find(x=>x.id===row.id)
    if(!old&&isArchive(row.id)&&!a.sequence.includes(row.id)&&!a.links.some(e=>e.source===row.id||e.target===row.id)){
      const index=retiring.findIndex(x=>x.text===row.text&&(x.clip_id??null)===(row.clip_id??null)&&JSON.stringify(x.refs)===JSON.stringify(row.refs))
      if(index!==-1){retiring.splice(index,1);continue}
    }
    if(!old||old.text!==row.text||old.clip_id!==row.clip_id||row.refs.some(k=>!old.refs?.includes(k))||
      (row.id===after.pick&&before?.pick!==row.id)||(a.sequence.includes(row.id)&&!b?.sequence.includes(row.id)))mark(row)
  }
  for(const edge of a.links){
    if(b?.links.some(e=>e.source===edge.source&&e.target===edge.target&&e.role===edge.role))continue
    mark(nodes.find(n=>n.id===edge.source));mark(nodes.find(n=>n.id===edge.target))
  }
  const bad=violations(l,d,[...changed])
  if(bad.length)throw Error('未新增引用。'+bad[0])
}

