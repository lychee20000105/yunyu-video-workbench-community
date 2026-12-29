import {useState} from 'react'
import {ArrowRight,Folders} from '@phosphor-icons/react'
import {newDoc} from './local'
import {template,uid,pin} from './host-view/board'
import {type App,Overlay,Reason,message} from './hubControls'
import {type RecordFile,type Edition,type Thing,readBinary,makeAsset,mediaID,keyOf,ensure} from './hubModel'
function image(id:string){
  const src=document.getElementById('art-'+id)?.textContent
  ensure(src,'缺少配套合成插图。')
  return 'data:image/png;base64,'+src
}
function photo(id:string){
  const value=image(id).split(',')[1]
  const bytes=Uint8Array.from(atob(value),c=>c.charCodeAt(0))
  return new Blob([bytes],{type:'image/png'})
}
// Two synthetic notification sounds, never an imitation of a voice.
function bell(pitch:number){
  const rate=24000,frames=rate*2,a=new ArrayBuffer(44+2*frames),view=new DataView(a)
  const str=(i:number,t:string)=>[...t].forEach(c=>view.setUint8(i++,c.charCodeAt(0)))
  str(0,'RIFF');view.setUint32(4,36+2*frames,true);str(8,'WAVEfmt ');view.setUint32(16,16,true)
  view.setUint16(20,1,true);view.setUint16(22,1,true);view.setUint32(24,rate,true)
  view.setUint32(28,2*rate,true);view.setUint16(32,2,true);view.setUint16(34,16,true)
  str(36,'data');view.setUint32(40,frames*2,true)
  for(let i=0;i<frames;i++){
    const t=i/rate
    const note=(n:number,f:number)=>n>0?(1-Math.exp(-70*n))*Math.exp(-4.4*n)*Math.sin(2*Math.PI*f*n):0
    const mix=note(t,pitch)+.26*note(t,pitch*2)+.58*note(t-.35,pitch*1.5)
    view.setInt16(44+2*i,Math.round(4400*mix*Math.min(1,10*(2-t))),true)
  }
  return new Blob([a],{type:'audio/wav'})
}
async function createCat(app:App){
  const client={id:uid('c'),name:'青釉茶铺 · 瓷猫',example:'porcelain-1'}
  if(app.l.clients.some(c=>c.name===client.name))client.name+=' '+client.id.slice(-4)
  const group=await Promise.all([
    readBinary(photo('tea'),'春日围巾 · 合成图.png'),readBinary(photo('blue'),'秋日围巾 · 合成图.png'),
    readBinary(bell(440),'开门铃 · 低音.wav'),readBinary(bell(660),'开门铃 · 高音.wav')
  ])
  const [green,blue,ding,chime]=group
  const files:Record<string,RecordFile>=Object.fromEntries(group.map(f=>[f.id,f]))
  const doc=newDoc(template('瓷猫店长的两件围巾'),client.id)
  const things:Thing[]=[]
  const created=Date.now()
  const character=makeAsset(doc,'character','client')
  character.favorite=true
  for(let i=0;i<2;i++){
    const edition:Edition={
      title:'青釉店长 · '+(i?'蓝围巾':'绿围巾'),text:i?'天凉了，店长换了一条蓝围巾。旧图仅供核对耳朵和尾巴。':'春茶开卖，白瓷猫在木柜台边等第一位客人。',
      tags:['瓷猫','主角',i?'秋季':'春季'],extra:{costume:i?'群青色亚麻三角巾，转向窗边。':'青绿色亚麻三角巾，正对镜头。',voice:i?'660 Hz 高音开门铃，无人声':'440 Hz 低音开门铃，无人声',avoid:'右耳棕斑、左耳留白，尾巴内卷。'},
      files:i?[blue.id,green.id,chime.id]:[green.id,ding.id],parents:[],
      at:created-(i?0:86400000),memo:i?'换围巾、机位和提示音。旧图放在附件二。':'春季正面照与低音提示铃。',
      grant:['local','source'],until:'',evidence:'内置合成测试图与数学生成铃声。仅用于本机和隔离试装移交。'
    }
    character.editions.push(edition)
  }
  things.push(character)
  function item(kind:Thing['kind'],title:string,text:string,extra:Record<string,string>,file='',parents:string[]=[]){
    const a=makeAsset(doc,kind,kind==='generation'?'project':'client')
    a.editions.push({title,text,files:file?[file]:[],extra,tags:['瓷猫','青釉'],at:created-things.length*3000,memo:'示例初版',
      parents,grant:['local'],evidence:'内置自制示例，只用于本机演练。',until:''})
    things.push(a);return a
  }
  const scene=item('scene','雨天 · 窗下茶席','窗外微雨，橙色灯光从左上方照进来。',{space:'镜头从窗外沿着桌面推进。',light:'阴天散射光。'},'atelier1')
  const media=item('media','茶汤的颜色','泉水冲入白瓷杯，听水声。',{subject:'动作衔接镜头'},'rain1')
  const style=item('style','温润的釉色','柔和反光，暗部留细节。',{tone:'茶褐、乳白、松绿与群青。',palette:'#3B281C #EADEC6 #716F3A #304583 #9A6E48',lens:'近景，匀速轻推。'})
  const copy=item('prompt','开场改写 · 两季','用围巾的颜色写季节变化，保留店长的称呼。',{task:'一句开场，少于 22 字。',negative:'不新增价格和功效承诺。'})
  item('brand','青釉 · 茶铺视觉','主色只用于包装和落版，给字幕留边。',{font:'沿用系统字体，发行前复核许可。',pack:'左上放店名，禁止覆盖瓷猫面部。',palette:'#1F4945 #B47247 #FAF5EB #947857'})
  item('template','换季预告 · 四镜','开门铃响，拍店长的春装\n窗上落雨，转到木桌面\n瓷猫换上新围巾\n水落杯底，留出店名位置',{format:'竖屏 9∶16 · 四镜',workflow:'替换当季的两张造型图。'})
  item('generation','秋季开场 · 预写','店长换上蓝围巾，天气就凉下来了。',{model:'预写候选，无在线模型',request:'写一条从春到秋的开场。',params:'角色 v2 与开场提示词 v1',job:'offline-tea-02',cost:'¥0.00 · 预写示例'},blue.id,[keyOf(character),keyOf(copy)])
  doc.pick='B';doc.brief='用两条围巾拍换季。一个角色，两套开场，结尾留给茶汤。'
  doc.body='三月，它戴着绿色。到了秋天，它又换上了蓝色。\n门铃响了，今天想喝什么茶？'
  const refs=[[keyOf(character,1)],[keyOf(character),keyOf(style)],[keyOf(media)]]
  const lines=['这家店的店长，整个春天都没眨过眼。','一条蓝围巾，替茶铺报了秋。','你听，茶铺开门了。']
  doc.cards=doc.cards.map((r,i)=>({...r,text:lines[i],refs:refs[i],clip_id:mediaID(refs[i][0])}))
  const shots=[keyOf(character,1),keyOf(scene),keyOf(character),keyOf(media)]
  const script=['春茶季，绿围巾。','窗外响起一阵雨。','蓝围巾一系，秋天到了。','门铃响了，想喝什么茶？']
  for(let i=0;i<4;i++)doc.extra=pin(doc,{id:uid(),kind:'shot',frozen:false,label:'示例',refs:[shots[i]],text:script[i],clip_id:mediaID(shots[i])}).extra
  return await app.db.importGroup({client,things,files,entries:[{doc,media:[]}]})
}
export function Cat({app}:{app:App}){
  const [pending,busy]=useState(false),[error,fail]=useState('')
  const sample=app.l.clients.find(c=>c.example==='porcelain-1'),saved=app.docs.find(d=>d.client===sample?.id)
  async function go(){
    busy(true)
    try{
      await app.flush()
      const d=saved||await createCat(app)
      await app.refresh();app.close();app.go('assets');app.change(d.id)
      app.notice('打开「青釉店长」，点「对比版本」查看春秋两套造型。')
    }catch(e){fail(message(e))}finally{busy(false)}
  }
  return <Overlay title="瓷猫店长的两件围巾" hint="一个角色，两个版本，四个分镜。体验一次换季内容改版。" wide working={pending} close={app.close}>
    <div className="hh-scroll">
      <div className="hh-pair"><div><img src={image('tea')} alt="正面绿围巾"/><b>v1　春茶季 · 绿围巾</b></div>
        <div><img src={image('blue')} alt="侧面蓝围巾"/><b>v2　秋茶季 · 蓝围巾</b></div></div>
      <p>在资产中心对比两版，再到画布查看 A 和 B 的引用。两张图由 AI 合成，两段提示音由程序生成，不含人声。</p>
      <p>{saved?'会回到之前的示例工作区，保留你的修改。':'会新增一个独立示例客户，写入两张图和两段提示铃。你原有的画布和资产保持不变。'}</p>
      {error&&<Reason>{error}</Reason>}</div>
    <footer className="hh-foot hh-end"><button className="hh-ghost" onClick={app.close} disabled={pending}>稍后再看</button>
      <button className="hh-solid" disabled={pending||app.busy} onClick={go}>{saved?<Folders/>:<ArrowRight/>}{pending?'正在打开…':saved?'继续体验瓷猫':'创建瓷猫示例'}</button></footer>
  </Overlay>
}

