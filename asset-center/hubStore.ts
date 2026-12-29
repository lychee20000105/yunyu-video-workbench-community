import type { Edition, Kind, Ledger, RecordFile, Scope, Thing } from './hubModel'
import { ensure, makeAsset, readBinary, putFiles, enforceWithdrawals, checkReuse, checkBindings, checkEdition, vaultMax, labels, last, resolve, keyOf, mediaID, allKeys, walk } from './hubModel'
import type { Saved, Entry, Stored } from './local'
import { Conflict, newDoc, seed, verifySizes, hash } from './local'
import { graph, template, uid, validate } from './host-view/board'

export const dbName='yunyu-local-asset-studio-3'
export const oldName='yunyu-research-canvas-2b'
export const maxAssets=240,maxVersions=40
const err='本地资产或项目已在其他窗口变化，请重新载入'
export class Stale extends Error{constructor(){super(err)}}
function query<T>(r:IDBRequest<T>){return new Promise<T>((ok,bad)=>{r.onsuccess=()=>ok(r.result);r.onerror=()=>bad(r.error)})}
function wait(t:IDBTransaction){return new Promise<void>((ok,bad)=>{
  t.oncomplete=()=>ok();t.onabort=()=>bad(t.error||Error('未能完成事务，修改没有保存'))
})}
async function connect(){
  return new Promise<IDBDatabase>((ok,bad)=>{
    const r=indexedDB.open(dbName,1)
    r.onupgradeneeded=()=>{const db=r.result
      db.createObjectStore('docs',{keyPath:'id'});db.createObjectStore('media');db.createObjectStore('ledger')
    }
    r.onsuccess=()=>{const db=r.result;db.onversionchange=()=>db.close();ok(db)}
    r.onerror=()=>bad(r.error);r.onblocked=()=>bad(Error('需要先关闭另一个旧页面'))
  })
}
function sort(docs:Saved[]){return docs.sort((a,b)=>b.touched-a.touched||a.id.localeCompare(b.id))}
export function detachOrphans(l:Ledger){
  const live=new Set(l.things.flatMap(a=>a.editions.flatMap(v=>v.files)))
  for(const key of Object.keys(l.files))if(!live.has(key))delete l.files[key]
}
export function validateLedger(l:Ledger,docs:Saved[]){
  const clients=new Set(l.clients.map(c=>c.id))
  const ids=new Set(l.things.map(a=>a.id))
  ensure(clients.size===l.clients.length&&clients.size<=24,'离线原型最多保留 24 个不同客户')
  ensure(docs.length<=160&&new Set(docs.map(q=>q.id)).size===docs.length,'离线原型最多保留 160 张独立画布')
  ensure(l.things.length<=maxAssets&&l.things.length===ids.size,'本机演示库最多登记 240 份独立资产')
  ensure(Object.values(l.files).reduce((n,f)=>n+f.source.size,0)<=vaultMax,'本机演示库原件超过 256 MB')
  const path=new Set<string>(),passed=new Set<string>()
  function check(k:string){
    ensure(!path.has(k),'版本依赖不能成环')
    if(passed.has(k))return
    const match=resolve(l,k)
    ensure(match,'引用的版本已缺失')
    path.add(k)
    ensure(path.size<=64,'版本依赖超过 64 层，请拆分复用链')
    for(const p of match.v.parents)check(p)
    path.delete(k);passed.add(k)
  }
  const groups=new Map<string,Thing>()
  for(const a of l.things){
    if(a.family!==undefined){
      ensure(a.scope==='project'&&/^(a|family)_[A-Za-z0-9_]{1,27}$/.test(a.family),'副本关联无效')
      const first=groups.get(a.family)
      ensure(!first||(first.client===a.client&&a.kind===first.kind&&(first.state==='revoked')===(a.state==='revoked')),'同一来源的项目副本撤回记录不一致')
      groups.set(a.family,a)
    }
    ensure(a.kind in labels&&a.editions.length>0&&a.editions.length<=maxVersions,'每份资产允许保存 1 到 40 版')
    ensure(a.scope==='studio'?!a.client:clients.has(a.client),'资产客户不存在')
    ensure(a.scope==='project'?docs.some(d=>d.id===a.project&&d.client===a.client):!a.project,'资产项目不存在')
    for(let n=0;n<a.editions.length;n++){checkEdition(l,a,a.editions[n]);check(keyOf(a,n+1))}
  }
  for(const doc of docs){ensure(clients.has(doc.client),'画布客户不匹配');validate(doc);checkBindings(l,doc)}
}
/** Self-authored short diagnostic chime. No samples, tracks, external recordings or user voice. */
async function chime():Promise<RecordFile>{
  const rate=22050,frames=rate*3,b=new ArrayBuffer(44+frames*2),v=new DataView(b)
  const put=(i:number,s:string)=>{for(const c of s)v.setUint8(i++,c.charCodeAt(0))}
  put(0,'RIFF');v.setUint32(4,36+frames*2,true);put(8,'WAVEfmt ');v.setUint32(16,16,true)
  v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);v.setUint32(28,rate*2,true);v.setUint16(32,2,true);v.setUint16(34,16,true)
  put(36,'data');v.setUint32(40,frames*2,true)
  for(let i=0;i<frames;i++){
    const t=i/rate
    let x=0
    ;[523.25,659.26,783.99].forEach((hz,n)=>{
      const u=t-.31*n
      if(u>=0)x+=Math.sin(Math.PI*2*hz*u)*Math.exp(-2.6*u)*Math.min(1,u*160,(3-t)*40)
    })
    v.setInt16(44+i*2,Math.round(x*4100),true)
  }
  const source=new Blob([b],{type:'audio/wav'})
  return {id:'file_tone',label:'三声提示.wav',source,digest:await hash(source),duration:3}
}
async function fixtures():Promise<{docs:Saved[];l:Ledger}>{
  const tea=seed(),sea=seed(true),other=newDoc(template('新茶上市 · 预告篇'))
  const today=Date.now();tea.touched=today+30;other.touched=today-1;sea.touched=today-2
  const l:Ledger={tick:1,clients:[{id:'tea',name:'雨巷茶事'},{id:'sea',name:'海边试映室'}],things:[],files:{file_tone:await chime()}}
  let rank=0
  function add(id:string,kind:Kind,title:string,description:string,cover:string,tags:string,extra:Record<string,string>,scope:Scope='client',client=tea,parents:string[]=[]){
    const a=makeAsset(client,kind,scope)
    a.id='a_'+id
    const v:Edition={title,text:description,tags:tags.split(' '),extra,files:cover?[cover]:[],parents,grant:['local'],evidence:'云屿内部合成样例，仅限本机研究',until:'',at:today-++rank*60000,memo:'示例初版'}
    if(id==='lead'){
      a.editions.push({...v,text:'林岚，素色衣衫，低头照看炉火。',files:['atelier3'],at:v.at-86000000})
      v.memo='改用侧脸近景，增加服装与声音说明'
    }
    a.favorite=['lead','rain','list','voice'].includes(id)
    a.editions.push(v);l.things.push(a)
    return a
  }
  add('lead','character','林岚 · 茶馆主理人','素色亚麻衫，低发髻。双手捧起一只青瓷茶杯，目光落向窗外。','atelier0','人物 茶馆 主角',{costume:'米白斜襟亚麻，深色低发髻，细碎鬓发。',voice:'平静、偏慢，留出环境声。没有授权音色。',avoid:'保留亚麻衣纹与低发髻，不更换人物。'})
  add('room','scene','听雨 · 竹窗茶席','从门口向竹窗缓慢推进，留下窗外的雨。','atelier1','内景 雨天',{space:'靠门向窗，桌面低于视平线。',light:'午后散射光，室内保留暖灯。'})
  add('brew','media','沸水入盏','水声先入，杯口渐满。','rain1','特写 倒茶',{subject:'近景 · 转场',origin:'合成示例'})
  add('tin','brand','青苔绿 · 茶礼包装','松绿色茶罐配亚麻色衬底，画面右侧留白。','atelier2','包装 产品',{font:'样例只记录名称，不附字体文件',palette:'#34473B #CDA770 #EEE5D5',pack:'保留右上角标识空间，片尾停留两秒。'})
  add('make','generation','晨光里的开壶镜头','一束光从右侧来，照亮开壶时的水汽。','atelier3','参考图 光影',{model:'合成样张 · 流程演示',request:'茶馆主理人揭开紫砂壶盖，光束里有水汽。',params:'正方形 · 样例字段，无真实回执',job:'DEMO-004',cost:'仅演示，不是供应商账单'},'project',tea,['a_lead@2','a_room@1'])
  add('warm','style','琥珀与青黛','窗外偏青，肤色保暖。阴影保留木纹，亮部不过白。','','调色 胶片',{tone:'低反差暖调，保留暗部纹理',lens:'50 mm 视角，轻微侧移',palette:'#182C28 #465F4D #9A7550 #D2AC74 #EAE0CE'},'studio')
  add('rain','media','巷口 · 灯笼初亮','由巷子转入茶馆，门帘随风掀起。','rain0','外景 建立镜头',{origin:'合成示例',subject:'环境'})
  add('hook','prompt','用声音写一个开场','先写一种声音，再交代地点。全句不超过二十五字，不虚构价格和经历。','','开场 改写',{task:'选中一句，变量为声音、地点',negative:'避免夸张、空泛修辞',tuning:'文字模型，最多返回三句'},'studio')
  add('leaves','media','茶叶舒展','看叶子在水里慢慢打开。','rain2','微距 产品',{subject:'插入空镜'},'project')
  add('list','template','探店 · 四镜叙事','街口与门头，交代位置\n一个手部动作带出主角\n招牌细节，留一秒空镜\n回到环境，用一句话收尾','','探店 四镜',{format:'竖版 9:16',workflow:'按顺序新增四个镜头，插入后可单独编辑。'},'studio')
  add('voice','media','三声 · 段落提示','开场的小提示音，留出两秒自然衰减。','file_tone','音频 过场',{subject:'WAV · 3 秒',origin:'本机用三组正弦波合成，不含人声。'},'studio')
  add('wait','media','窗边 · 权利待核','待确认是否可以复用。','rain3','待确认 内景',{subject:'待核示例'},'project').editions[0].grant=[]
  const v=last(l.things[l.things.length-1]);v.evidence=''
  add('couple','character','新娘 · 海风回眸','保留低发髻与轻纱，捕捉自然回眸。','sea1','婚礼 人物',{costume:'白色礼服、薄纱',voice:'不克隆声音'},'client',sea)
  add('sunset','scene','海边 · 日落','逆光双人远景，保留天空与海面。','sea3','外景 日落',{space:'由岸边看向海面'},'client',sea)
  add('hand','media','十指相扣','交替牵手的动作，保留原来的节奏。','sea2','细节 牵手',{},'client',sea)
  add('veil','media','风过窗纱','傍晚的风掠过窗纱。','sea0','细节 室内',{},'project',sea)
  return {docs:[tea,sea,other],l}
}
interface Cache{docs:Saved[];media:Map<string,Stored[]>;l:Ledger}
type Tx={ds:IDBObjectStore;ms:IDBObjectStore;ls:IDBObjectStore}
export class ProjectVault{
  private session?:Cache
  private db?:IDBDatabase
  private queue:Promise<unknown>=Promise.resolve()
  head!:Ledger
  onCommit?:(tick:number)=>void
  subscribe?: (l:Ledger)=>void
  get durable(){return !!this.db}
  private async transaction<T>(write:boolean,job:(s:Tx)=>Promise<T>){
    const tx=this.db!.transaction(['docs','media','ledger'],write?'readwrite':'readonly')
    const done=wait(tx);void done.catch(()=>{})
    try{
      const v=await job({ds:tx.objectStore('docs'),ms:tx.objectStore('media'),ls:tx.objectStore('ledger')})
      await done;return v
    }catch(e){try{tx.abort()}catch{/* already aborted */}throw e}
  }
  private publish(l:Ledger){this.head=l;this.subscribe?.(l)}
  async init(){
    try{this.db=await connect()}catch{this.db=undefined}
    const sample=await fixtures()
    if(!this.db){
      this.session={...sample,media:new Map()};this.publish(sample.l);return sort(sample.docs.slice())
    }
    const data=await this.transaction(true,async({ds,ls})=>{
      const [l,docs]=await Promise.all([query<Ledger>(ls.get('hub')),query<Saved[]>(ds.getAll())])
      if(l)return {l,docs}
      ensure(!docs.length,'请使用未损坏的本机备份')
      ls.put(sample.l,'hub');sample.docs.forEach(d=>ds.add(d));return sample
    })
    this.publish(data.l);return sort(data.docs)
  }
  async snapshot(client?:string):Promise<Cache>{
    if(this.session)return structuredClone(this.session)
    return await this.transaction(false,async({ds,ms,ls})=>{
      const [docs,l]=await Promise.all([query<Saved[]>(ds.getAll()),query<Ledger>(ls.get('hub'))])
      const media=new Map<string,Stored[]>()
      if(client)await Promise.all(docs.filter(d=>d.client===client).map(async d=>{media.set(d.id,(await query(ms.get(d.id)))||[])}))
      return {docs:sort(docs),l,media}
    })
  }
  async index(){
    if(this.session)return sort(structuredClone(this.session.docs))
    return sort(await query<Saved[]>(this.db!.transaction('docs').objectStore('docs').getAll()))
  }
  async sync(){const {docs,l}=await this.snapshot();this.publish(l);return sort(docs)}
  async load(id:string):Promise<Entry>{
    if(this.session){
      const doc=this.session.docs.find(q=>q.id===id)
      if(!doc)throw new Conflict()
      return structuredClone({doc,media:this.session.media.get(id)||[]})
    }
    const res=await this.transaction(false,async({ds,ms,ls})=>{
      const [doc,media,l]=await Promise.all([query<Saved>(ds.get(id)),query<Stored[]>(ms.get(id)),query<Ledger>(ls.get('hub'))])
      if(!doc)throw new Conflict()
      return {doc,media:media||[],l}
    })
    if(res.l.tick!==this.head.tick)this.publish(res.l)
    return {doc:res.doc,media:res.media}
  }
  /** One transaction for ledger + dependent documents. Never await file decoders inside it. */
  private change<T>(tick:number,fn:(s:Cache)=>T,ledger:boolean,allowFresh=false):Promise<T>{
    const action=async()=>{
      const apply=(s:Cache)=>{
        if(!allowFresh&&s.l.tick!==tick)throw new Stale()
        const result=fn(s)
        if(ledger){s.l.tick++;enforceWithdrawals(s.l);validateLedger(s.l,s.docs)}
        return result
      }
      if(this.session){
        const copy=structuredClone(this.session)
        const result=apply(copy)
        this.session=copy
        if(ledger||copy.l.tick!==this.head.tick)this.publish(copy.l)
        return result
      }
      const r=await this.transaction(true,async({ds,ms,ls})=>{
        const [docs,l]=await Promise.all([query<Saved[]>(ds.getAll()),query<Ledger>(ls.get('hub'))])
        const before=new Map(docs.map(d=>[d.id,d]))
        const s:Cache={docs,l,media:new Map()}
        const result=apply(s)
        if(ledger)ls.put(l,'hub')
        for(const d of s.docs){
          if(d!==before.get(d.id))ds.put(d)
          before.delete(d.id)
        }
        for(const [id,media]of s.media)ms.put(media,id)
        for(const id of before.keys()){ds.delete(id);ms.delete(id)}
        return {l,result}
      })
      if(ledger||r.l.tick!==this.head.tick)this.publish(r.l)
      if(ledger){try{this.onCommit?.(r.l.tick)}catch{/* post-commit notices are advisory */}}
      return r.result
    }
    const next=this.queue.then(action,action)
    this.queue=next.catch(()=>{})
    return next
  }
  async modify<T>(tick:number,fn:(l:Ledger,docs:Saved[])=>T){
    return this.change(tick,s=>fn(s.l,s.docs),true)
  }
  async addClient(name:string){
    name=name.trim()
    return this.change(this.head.tick,s=>{
      ensure(name&&name.length<=24&&!s.l.clients.some(c=>c.name===name),'客户名称不能为空、重复或超过 24 字')
      const id=uid('c');s.l.clients.push({id,name})
      const d=newDoc(template('第一张画布'),id);s.docs.push(d);return d
    },true)
  }
  async importPublic(group:{fingerprint:string;things:Thing[];files:Record<string,RecordFile>;entries:Entry[]}){
    return this.change(this.head.tick,s=>{
      ensure(group.entries.length===0&&group.things.every(x=>x.scope==='studio'&&!x.client&&!x.project),'只接受工作室公共库备份')
      const known=s.l.publicLoaded||[]
      ensure(!known.includes(group.fingerprint),'相同的公共库快照已恢复过，取消重复导入。')
      s.l.publicLoaded=[...known,group.fingerprint]
      s.l.things.unshift(...group.things)
      for(const [id,f]of Object.entries(group.files)){ensure(!s.l.files[id],'原件编号冲突');s.l.files[id]=f}
    },true)
  }
  async importGroup(group:{client:{id:string;name:string};things:Thing[];files:Record<string,RecordFile>;entries:Entry[]}){
    return this.change(this.head.tick,s=>{
      ensure(!s.l.clients.some(q=>q.name===group.client.name||q.id===group.client.id),'客户重名，请更改恢复名称')
      s.l.clients.push(group.client)
      s.l.things.unshift(...group.things)
      for(const [id,f]of Object.entries(group.files)){ensure(!s.l.files[id],'原件编号冲突');s.l.files[id]=f}
      for(const {doc,media} of group.entries){
        validate(doc);verifySizes(media.map(m=>m.source))
        s.docs.push(doc);s.media.set(doc.id,media)
      }
      return group.entries[0].doc
    },true)
  }
  // V2 data are copied, never modified. Verification completes before the transaction.
  // New project-local media and versioned document pointers are committed as one unit.
  async migrate(input:Entry){
    const tick=this.head.tick,doc=structuredClone(input.doc)
    const records:{id:string;file:RecordFile}[]=[]
    for(const m of input.media)records.push({id:m.id,file:await readBinary(m.source,m.label)})
    return this.change(tick,s=>{
      ensure(s.l.clients.some(c=>c.id===doc.client)&&!s.docs.some(d=>d.id===doc.id),'客户或画布已变化')
      for(const {id,file}of records){
        const a=makeAsset(doc,'media','project')
        const files=putFiles(s.l,a,[file])
        const title=file.label.replace(/\.[^.]+$/,'').trim().slice(0,72)||'导入图片或视频'
        a.editions.push({title,text:'',tags:['旧版导入'],files,extra:{origin:'第二版项目包'},parents:[],
          grant:['local'],evidence:'旧版画布导入时由本人确认，仅限本机使用',until:'',at:Date.now(),memo:'从 .yycanvas 转为项目临时资产'})
        s.l.things.unshift(a)
        const k=keyOf(a)
        for(const node of [...doc.cards,...graph(doc).nodes])if(node.clip_id===id){
          node.clip_id=mediaID(k);node.refs=[k]
        }
      }
      ensure(![...doc.cards,...graph(doc).nodes].some(x=>x.clip_id?.startsWith('local_')),'旧版素材未能完整关联，未写入')
      validate(doc);checkReuse(s.l,doc,undefined,doc)
      s.docs.push(doc);s.media.set(doc.id,[]);return doc
    },true)
  }
  async write(doc:Saved,mode:'add'|'update'|'delete',media?:Stored[]){
    if(mode!=='delete'){validate(doc);if(media)verifySizes(media.map(m=>m.source))}
    const next:Saved={...doc,touched:Date.now(),revision:mode==='update'?doc.revision+1:1}
    return this.change(this.head.tick,s=>{
      const i=s.docs.findIndex(d=>d.id===doc.id),old=s.docs[i]
      if(mode==='add'?!!old:!old||old.revision!==doc.revision||old.client!==doc.client)throw new Conflict()
      if(mode==='delete'){
        ensure(!s.l.things.some(q=>q.project===doc.id),'项目仍有临时资产或历史版本。请先在资产中心核对，清理临时资产后再删画布。')
        ensure(s.docs.filter(d=>d.client===doc.client).length>1,'请先为当前客户新建一张画布，至少保留一张。')
        s.docs.splice(i,1);s.media.delete(doc.id)
      }else{
        ensure(s.l.clients.some(c=>c.id===doc.client),'客户不在本机')
        ensure(i>=0||s.docs.length<160,'本机最多保留 160 张画布')
        checkBindings(s.l,next);checkReuse(s.l,next,old,next)
        if(i<0)s.docs.push(next);else s.docs[i]=next
        if(media!==undefined)s.media.set(doc.id,media)
      }
      return next
    },false)
  }
  async copy(original:Saved,media:Stored[]){
    const doc=newDoc({...original,title:original.title.slice(0,90)+' · 副本'},original.client)
    const t=structuredClone(doc)
    return this.change(this.head.tick,s=>{
      checkReuse(s.l,original,undefined,original)
      const need=new Set(walk(s.l,allKeys(doc)).map(k=>k.split('@')[0]))
      let items=s.l.things.filter(a=>a.project===original.id&&need.has(a.id))
      // A project edition can depend on a different asset only in an older revision.
      while(items.some(a=>a.editions.some(v=>v.parents.some(p=>!need.has(p.split('@')[0]))))){
        for(const a of items)for(const v of a.editions)for(const k of v.parents)need.add(k.split('@')[0])
        items=s.l.things.filter(a=>a.project===original.id&&need.has(a.id))
      }
      const ids=new Map(items.map(a=>[a.id,uid('a')]))
      function conv(k:string){const [id,n]=k.split('@');return (ids.get(id)||id)+'@'+n}
      // Keys are local to the new project. Keep a revocation group, never grant new outbound uses.
      for(const a of items)a.family??=a.id
      for(const a of structuredClone(items)){
        a.id=ids.get(a.id)!;a.project=t.id
        for(const v of a.editions){v.parents=v.parents.map(conv);v.grant=v.grant.filter(p=>p==='local')}
        s.l.things.push(a)
      }
      for(const x of [...t.cards,...graph(t).nodes])if(x.refs){
        const file=x.refs.find(k=>mediaID(k)===x.clip_id)
        if(file)x.clip_id=mediaID(conv(file))
        x.refs=x.refs.map(conv)
      }
      validate(t);s.docs.push(t);s.media.set(t.id,media);return t
    },true)
  }
  close(){this.db?.close()}
}

