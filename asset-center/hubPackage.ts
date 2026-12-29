/** An intentionally narrow local handoff between the demonstrator and a test-only workbench.
 * A ZIP with no directory entries and only ASCII names. The recipient validates the original
 * bytes independently. Has no general-purpose archive reader. */
import {hash} from './local'
import {type Thing,type Ledger,type Context,type RecordFile,canonicalMime,ensure,visible,keyOf,violations} from './hubModel'
const encoder=new TextEncoder()
const crcTable=Array.from({length:256},(_,i)=>{
  let n=i
  for(let j=0;j<8;j++)n=(n&1)?0xedb88320^(n>>>1):n>>>1
  return n>>>0
})
function checksum(data:Uint8Array){
  let n=0xffffffff
  for(const u of data)n=crcTable[(n^u)&255]^(n>>>8)
  return (~n)>>>0
}
async function writeArchive(entries:Map<string,Blob>){
  const chunks:BlobPart[]=[], index:BlobPart[]=[]
  let offset=0,size=0
  for(const [name,body] of entries){
    ensure(/^(role\.json|asset[0-9]+\.(?:png|wav))$/.test(name),'请核对角色试装包的内部文件名')
    const encoded=encoder.encode(name)
    const head=new ArrayBuffer(30),f=new DataView(head)
    f.setUint32(0,0x04034b50,true);f.setUint16(4,20,true)
    f.setUint16(12,33,true)
    f.setUint32(14,checksum(new Uint8Array(await body.arrayBuffer())),true)
    f.setUint32(18,body.size,true);f.setUint32(22,body.size,true)
    f.setUint16(26,encoded.length,true)
    chunks.push(head,encoded,body)
    const file=new ArrayBuffer(46),c=new DataView(file)
    c.setUint32(0,0x02014b50,true);c.setUint16(4,20,true)
    new Uint8Array(file,6,26).set(new Uint8Array(head,4))
    c.setUint32(42,offset,true)
    index.push(file,encoded)
    offset+=30+encoded.length+body.size;size+=46+encoded.length
  }
  const end=new ArrayBuffer(22),d=new DataView(end)
  d.setUint32(0,0x06054b50,true)
  d.setUint16(8,entries.size,true);d.setUint16(10,entries.size,true)
  d.setUint32(12,size,true);d.setUint32(16,offset,true)
  return new Blob([...chunks,...index,end],{type:'application/zip'})
}
function code(b:Uint8Array,i:number){return String.fromCharCode(...b.subarray(i,i+4))}
async function verify(f:RecordFile){
  ensure(await hash(f.source)===f.digest,'原件内容已变化，请重新核对')
  const bytes=new Uint8Array(await f.source.arrayBuffer()),v=new DataView(bytes.buffer)
  const at=(i:number)=>v.getUint32(i,true)
  if(f.source.type==='image/png'){
    const msg='请用静态 PNG，单张不超过 1600 万像素'
    ensure(bytes.length>=45&&v.getUint32(0)===0x89504e47&&v.getUint32(4)===0x0d0a1a0a&&code(bytes,12)==='IHDR',msg)
    ensure(v.getUint32(16)*v.getUint32(20)<=16e6,msg)
    let i=8,finished=false
    while(i+12<=bytes.length){
      const n=v.getUint32(i),type=code(bytes,i+4)
      ensure(type!=='acTL'&&n<=bytes.length-12-i,msg)
      i+=n+12
      if(type==='IEND'){finished=true;break}
    }
    ensure(finished&&i===bytes.length,msg)
  }else{
    const msg='声音试样限 15 秒内的 PCM 16 位 WAV，单声道或双声道，采样率 8 至 48 kHz'
    ensure(bytes.length>=44&&code(bytes,0)==='RIFF'&&code(bytes,8)==='WAVE'&&at(4)+8<=bytes.length,msg)
    let i=12,rate=0,channels=0,len=0
    while(i+8<=bytes.length){
      const n=at(i+4),type=code(bytes,i)
      ensure(n<=bytes.length-i-8,msg)
      if(type==='fmt '){
        ensure(!rate&&n>=16&&v.getUint16(i+8,true)===1&&v.getUint16(i+22,true)===16,msg)
        rate=at(i+12);channels=v.getUint16(i+10,true)
      }
      if(type==='data'){ensure(!len&&!!rate,msg);len=n}
      i+=8+n+(n&1)
    }
    ensure(rate>=8000&&rate<=48000&&(channels===1||channels===2)&&len>0&&len%(channels*2)===0&&len<=rate*channels*30,msg)
  }
}
export function rolePlan(l:Ledger,d:Context,a:Thing,n:number){
  ensure(visible(a,d)&&a.scope==='client'&&a.kind==='character','多版本角色试装只支持客户专属角色，不能跨项目扩大范围')
  ensure(n===a.editions.length&&n<=8,'请从最新版发起，完整角色试装包最多含 8 版')
  const keys=a.editions.map((_,i)=>keyOf(a,i+1))
  const reasons=violations(l,d,keys,'source')
  ensure(!reasons.length,reasons[0])
  const files=new Map<string,RecordFile>(),names=new Map<string,string>()
  let total=0
  const revisions=a.editions.map((v,i)=>{
    const revision=i+1
    ensure(!v.parents.length&&!v.until,'v'+revision+' 含上游依赖或到期日，试装包暂不能无损携带')
    ensure(!!v.text.trim(),'v'+revision+' 请先填写角色正文')
    const images:string[]=[],audios:string[]=[]
    const why='v'+revision+' 需要自制的 1 至 2 张 PNG 与 1 个短 WAV，每件不超过 8 MB'
    for(const id of v.files){
      const f=l.files[id]
      ensure(f&&f.source.size<=8e6,why)
      const png=f.source.type==='image/png'
      ensure(png||canonicalMime(f.source.type)==='audio/wav',why)
      let name=names.get(id)
      if(!name){
        name='asset'+(files.size+1)+(png?'.png':'.wav')
        names.set(id,name);files.set(name,f)
      }
      ;(png?images:audios).push(name)
      total+=f.source.size
    }
    ensure(images.length>=1&&images.length<=2&&audios.length===1,why)
    const description=[v.text,v.extra.costume?'外观约束｜'+v.extra.costume:'',v.extra.avoid?'不可改变｜'+v.extra.avoid:''].filter(Boolean).join('\n')
    return {revision,title:v.title,description,voice_note:v.extra.voice||'',origin:'自制合成图与测试音 · 云屿本机试装',
      rights:'仅限隔离工作台本机预览和画布引用，不授予模型、发布、交付或转授权用途',
      uses:['preview','canvas'],images,audio:audios[0]}
  })
  ensure(total<=48*1024**2,'各版本引用的原件合计不得超过 48 MiB')
  return {revisions,files,total,keys}
}
export async function roleZip(l:Ledger,d:Context,a:Thing,n:number){
  const plan=rolePlan(l,d,a,n)
  const alias=await hash(new Blob(['yy-role-1:local:',a.id]))
  const doc={schema:'yy-role-1',source_id:'test-'+alias,revisions:plan.revisions}
  const entries=new Map([['role.json',new Blob([JSON.stringify(doc,null,2)+'\n'],{type:'application/json'})]])
  for(const [name,f] of plan.files){await verify(f);entries.set(name,f.source)}
  return await writeArchive(entries)
}

