/** Versioned, client-scoped, encrypted recovery copy. Not an interchange or grant. */
import {type Entry, type Saved, type Stored, hash,parseBoard,types,referenced,verifySizes,builtin} from './local'
import {graph,uid} from './host-view/board'
import {type Kind,type Edition,type Ledger,type Thing,type RecordFile,type Purpose,canonicalMime,revokeKey,allKeys,mediaID,ensure,readBinary,actions,details,kinds,keyOf,isSample,uniq} from './hubModel'
import {validateLedger,type ProjectVault} from './hubStore'
const utf8=new TextEncoder(),magic=utf8.encode('YYVAULT1')
const limit=256_000_000, headerMax=8_000_000
type Packet={stamp:string;owner:{name:string;id:string};things:Thing[];files:{id:string;label:string;digest:string}[];entries:{doc:Saved;media:{id:string;label:string;digest:string}[]}[];bank:{digest:string;size:number;type:string}[]}
type Group={studio:boolean;fingerprint:string;client:{name:string;id:string};things:Thing[];files:Record<string,RecordFile>;entries:Entry[]}
export const studioID='publicLibrary'
export const scopeOf=(l:Ledger,docs:Saved[],client:string)=>{
  if(client===studioID){
    const things=structuredClone(l.things.filter(a=>a.scope==='studio'))
    const files=uniq(things.flatMap(t=>t.editions.flatMap(v=>v.files))).filter(id=>!isSample(id))
    return {things,files,docs:[] as Saved[],publicCount:things.length,ownCount:0}
  }
  const own=l.things.filter(a=>a.client===client)
  const entries=docs.filter(d=>d.client===client)
  const needed=new Set<string>()
  function mark(k:string){
    if(needed.has(k))return
    const [id,r]=k.split('@')
    needed.add(k);l.things.find(a=>a.id===id)?.editions[+r-1]?.parents.forEach(mark)
  }
  own.forEach(a=>a.editions.forEach((_,i)=>mark(keyOf(a,i+1))))
  entries.forEach(q=>allKeys(q).forEach(mark))
  const shared=l.things.filter(a=>a.scope==='studio'&&a.editions.some((_,i)=>needed.has(keyOf(a,i+1))))
  const rewrite=new Map<string,string>()
  const things=structuredClone([...own,...shared])
  for(const a of things)if(a.scope==='studio'){
    a.scope='client';a.client=client
    const used:Edition[]=[]
    for(const [i,v] of a.editions.entries()){
      const k=keyOf(a,i+1)
      if(needed.has(k)){
        used.push(v);rewrite.set(k,keyOf(a,used.length))
        v.publicRevision=i+1
      }
    }
    a.editions=used
  }
  const copy=structuredClone(entries)
  replaceRefs(things,copy,k=>rewrite.get(k)||k)
  const files=uniq(things.flatMap(t=>t.editions.flatMap(v=>v.files))).filter(id=>!isSample(id))
  return {things,docs:copy,files,publicCount:shared.length,ownCount:own.length}
}
function replaceRefs(things:Thing[],docs:Saved[],conv:(k:string)=>string){
  for(const a of things)for(const v of a.editions)v.parents=v.parents.map(conv)
  for(const doc of docs)for(const x of [...doc.cards,...graph(doc).nodes]){
    if(!x.refs)continue
    const k=x.refs.find(k=>mediaID(k)===x.clip_id)
    if(k)x.clip_id=mediaID(conv(k))
    x.refs=x.refs.map(conv)
  }
}
async function derive(pass:string,salt:Uint8Array<ArrayBuffer>){
  const raw=await crypto.subtle.importKey('raw',utf8.encode(pass),'PBKDF2',false,['deriveKey'])
  return crypto.subtle.deriveKey({name:'PBKDF2',salt,iterations:600000,hash:'SHA-256'},raw,{name:'AES-GCM',length:256},false,['encrypt','decrypt'])
}
export async function packClient(db:ProjectVault,client:string,tick:number,stamp:string,pass:string){
  ensure(pass.trim().length>=10&&pass.length<=160,'请使用 10 至 160 位专用备份口令')
  const {l,docs,media}=await db.snapshot(client)
  ensure(l.tick===tick&&stamp===docStamp(docs,client),'项目已变化，请关闭面板后重新确认备份范围')
  const studio=client===studioID
  const owner=studio?{id:studioID,name:'工作室公共'}:l.clients.find(c=>c.id===client)
  ensure(owner,'找不到要备份的客户')
  const {things,docs:copy,files:used}=scopeOf(l,docs,client)
  const raw:Blob[]=[],bank:Packet['bank']=[],files:Packet['files']=[],entries:Packet['entries']=[]
  let total=0
  async function append(f:Stored,expected?:string){
    const digest=await hash(f.source)
    ensure(!expected||digest===expected,'原件校验未通过，已停止备份')
    if(!bank.some(x=>x.digest===digest)){
      total+=f.source.size;ensure(total<=limit,'单次客户备份原件上限 256 MB，先保留现有浏览器配置。')
      bank.push({digest,size:f.source.size,type:canonicalMime(f.source.type)});raw.push(f.source)
    }else ensure(bank.find(x=>x.digest===digest)?.type===canonicalMime(f.source.type),'同一原件的格式记录不一致')
    return {digest,id:f.id,label:f.label}
  }
  for(const id of used){const f=l.files[id];ensure(f,'缺少原件，备份取消');files.push(await append(f,f.digest))}
  for(const doc of copy){
    const r:Packet['entries'][number]={doc,media:[]}
    for(const f of media.get(doc.id)||[])r.media.push(await append(f))
    entries.push(r)
  }
  ensure(files.length<=1600&&bank.length<=7300,'资产原件数超过演示版单包上限')
  ensure(!studio||things.length,'公共库为空')
  const manifest:Packet={stamp:'yunyu-local-3.1',owner,things,files,entries,bank}
  const json=utf8.encode(JSON.stringify(manifest))
  ensure(json.byteLength<=headerMax,'本次备份的说明数据过大')
  const size=new Uint8Array(4);new DataView(size.buffer).setUint32(0,json.length,true)
  const salt=crypto.getRandomValues(new Uint8Array(16)),iv=crypto.getRandomValues(new Uint8Array(12))
  const key=await derive(pass,salt)
  const bytes=await new Blob([size,json,...raw]).arrayBuffer()
  const ciphertext=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:magic},key,bytes)
  return new Blob([magic,salt,iv,ciphertext],{type:'application/octet-stream'})
}
export function docStamp(docs:Saved[],client:string){return docs.filter(d=>d.client===client).map(d=>d.id+'='+d.revision).sort().join('|')}
const broken='备份内容、版本或引用不符合要求，未写入。'
function clean(x:unknown,max=100,required=false):string{
  ensure(typeof x==='string'&&x.length<=max&&(!required||x.trim().length>0)&&!/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(x),broken)
  return x
}
function list<T>(xs:T[],max:number,pred:(x:T)=>boolean=()=>true){ensure(Array.isArray(xs)&&xs.length<=max&&xs.every(pred),broken);return xs}
function distinct<T>(xs:T[]){ensure(new Set(xs).size===xs.length,broken);return xs}
function goodId(x:string){ensure(/^[A-Za-z][a-zA-Z_0-9]{0,33}$/.test(clean(x,34,true))&&x!=='constructor'&&x!=='prototype',broken);return x}
function stampNum(n:number){ensure(Number.isSafeInteger(n)&&n>=0&&n<1e14,broken);return n}
function key(k:string){ensure(/^[a-zA-Z][a-zA-Z0-9_]{0,33}@[1-9][0-9]{0,4}$/.test(clean(k,40)),broken);return k}
function edition(v:Edition,kind:Kind):Edition{
  const extra:Record<string,string>={}
  ensure(v.extra&&typeof v.extra==='object'&&!Array.isArray(v.extra),broken)
  for(const [f]of details[kind])if(Object.hasOwn(v.extra,f))extra[f]=clean(v.extra[f],f==='request'?1200:500)
  const grant:Purpose[]=distinct(list(v.grant,7,p=>actions.includes(p)))
  return {title:clean(v.title,72,true),tags:distinct(list(v.tags,10).map(t=>clean(t,22,true))),extra,
    files:distinct(list(v.files,6).map(goodId)),parents:distinct(list(v.parents,40).map(key)),text:clean(v.text,1000),
    grant:grant.includes('local')?['local']:[],evidence:clean(v.evidence,220),until:clean(v.until,10),
    at:stampNum(v.at),memo:clean(v.memo,200),...(v.publicRevision?{publicRevision:stampNum(v.publicRevision)}:{})}
}
export async function unpackClient(file:Blob,pass:string):Promise<Group>{
  ensure(file.size>58&&file.size<=limit+headerMax+56,'文件大小超出范围')
  const prefix=new Uint8Array(await file.slice(0,36).arrayBuffer())
  ensure(magic.every((c,i)=>c===prefix[i]),'请选择 .yyvault 恢复文件')
  const secret=await derive(pass,prefix.slice(8,24))
  let plain:ArrayBuffer
  try{plain=await crypto.subtle.decrypt({name:'AES-GCM',iv:prefix.slice(24),additionalData:magic},secret,await file.slice(36).arrayBuffer())}
  catch{throw Error('口令不符或文件不完整，原库未变化。')}
  const size=new DataView(plain).getUint32(0,true)
  ensure(size<=headerMax&&size+4<=plain.byteLength,broken)
  const payload=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(new Uint8Array(plain,4,size))) as Packet
  ensure(payload.stamp==='yunyu-local-3.1',broken)
  const who=goodId(payload.owner.id)
  const studio=who===studioID
  const fingerprint=await hash(new Blob([new Uint8Array(plain,4,size)]))
  const client={id:uid('c'),name:(clean(payload.owner.name,24,true).slice(0,16)+' · 恢复')}
  const bank=new Map<string,RecordFile>()
  const binary=new Blob([plain]);let pos=4+size
  for(const f of list(payload.bank,7300)){
    ensure(Number.isSafeInteger(f.size)&&f.size>0&&f.size<=48_000_000&&pos+f.size<=binary.size&&/^[0-9a-f]{64}$/.test(f.digest)&&!bank.has(f.digest),broken)
    const b=binary.slice(pos,pos+f.size,clean(f.type,60,true))
    const r=await readBinary(b,'原件')
    ensure(r.digest===f.digest,'原件摘要不一致，未写入')
    bank.set(f.digest,r);pos+=f.size
  }
  ensure(pos===plain.byteLength&&pos-size-4<=limit,broken)
  const used=new Set<string>()
  const files:Record<string,RecordFile>={}
  const fileIDs=new Map<string,string>()
  for(const f of list(payload.files,1600)){
    const original=bank.get(f.digest)
    ensure(original&&/^file_/.test(goodId(f.id))&&!fileIDs.has(f.id),broken)
    const id=uid('file');fileIDs.set(f.id,id);used.add(f.digest)
    files[id]={...original,id,label:clean(f.label,120,true)}
  }
  const boards=new Map<string,string>(),assets=new Map<string,string>()
  const entries:Entry[]=[]
  for(const e of list(payload.entries,160)){
    ensure(e.doc.client===who&&!boards.has(goodId(e.doc.id)),broken)
    const doc:Saved={...parseBoard(e.doc,true),id:uid('doc'),client:client.id,revision:1,touched:stampNum(e.doc.touched),schema_version:1}
    boards.set(e.doc.id,doc.id)
    const media:Stored[]=[]
    for(const f of list(e.media,36)){
      const r=bank.get(f.digest)
      ensure(r&&types.includes(r.source.type)&&/^local_[a-f0-9]{20}$/.test(f.id)&&!media.find(m=>m.id===f.id),broken)
      used.add(f.digest)
      media.push({...r,id:f.id,label:clean(f.label,120,true)})
    }
    verifySizes(media.map(f=>f.source))
    for(const id of referenced(doc))if(id&&!id.startsWith('use_'))ensure(builtin.some(x=>x.id===id)||media.some(x=>x.id===id),broken)
    entries.push({doc,media})
  }
  ensure((studio?entries.length===0:!!entries.length)&&used.size===bank.size,broken)
  const groups=new Map<string,string>()
  const things:Thing[]=list(payload.things,240).map(a=>{
    ensure(studio?a.scope==='studio'&&a.client===''&&a.project==='':a.client===who&&(a.scope==='client'&&!a.project||a.scope==='project'&&boards.has(a.project)),broken)
    ensure(kinds.includes(a.kind)&&['active','archive','revoked'].includes(a.state)&&!assets.has(goodId(a.id)),broken)
    const id=uid('a');assets.set(a.id,id)
    const editions=list(a.editions,40).map(v=>{
      const r=edition(v,a.kind)
      r.files=r.files.map(f=>{if(isSample(f))return f;const x=fileIDs.get(f);ensure(x,broken);return x})
      return r
    })
    let family:string|undefined
    if(a.family!==undefined){
      ensure(a.scope==='project'&&/^(a|family)_[A-Za-z0-9_]{1,27}$/.test(goodId(a.family)),broken)
      if(!groups.has(a.family))groups.set(a.family,uid('family'))
      family=groups.get(a.family)
    }
    // Re-key the local revocation group, while keeping deny-only predecessor references.
    const origins=uniq([goodId(revokeKey(a)),...list(a.origins||[],headerMax).map(goodId)])
    return {id,kind:a.kind,family,origins,client:studio?'':client.id,project:boards.get(a.project)||'',scope:a.scope,state:a.state,favorite:a.favorite===true,editions}
  })
  const usedIDs=new Set(things.flatMap(a=>a.editions.flatMap(v=>v.files)).filter(x=>!isSample(x)))
  ensure(usedIDs.size===fileIDs.size,broken)
  replaceRefs(things,entries.map(e=>e.doc),k=>{const [id,n]=k.split('@');ensure(assets.has(id),broken);return assets.get(id)+'@'+n})
  validateLedger({tick:1,clients:[client],things,files},entries.map(e=>e.doc))
  ensure(!studio||!!things.length,broken)
  return {studio,fingerprint,client,entries,things,files}
}
export function saveBlob(data:Blob,name:string){
  const url=URL.createObjectURL(data),a=document.createElement('a')
  a.href=url;a.download=name.replace(/[/\\:*?"<>|\x00-\x1f]/g,'_');a.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}

