import {useState} from 'react'
import {Check,Flask,ArrowRight,LockSimple} from '@phosphor-icons/react'
import {type App,Overlay,Cover,Reason,message} from './hubControls'
import {Picture} from './host-view/Stage'
import {type Scope,visible,resolve,ensure,keyOf,makeAsset,violations} from './hubModel'
import {uid} from './host-view/board'
/** Deterministic local example only. No image generation or provider calls occur here. */
export function Recipe({app,k}:{app:App;k:string}){
  const [include,withScene]=useState(true),[action,mark]=useState(false),[scope,set]=useState<Scope>('client')
  const [show,reveal]=useState(false),[err,error]=useState(''),[busy,lock]=useState(false)
  const [tick]=useState(app.l.tick)
  const r=resolve(app.l,k),scene=resolve(app.l,'a_room@1')
  if(!r||r.a.id!=='a_lead'||!visible(r.a,app.d)||r.n>2)return null
  const keys=include?[k,'a_room@1']:[k]
  const why=app.precheck(keys,'local')
  const deny=app.precheck(keys,'model')
  const raw=app.display.direct.get('atelier3')
  const prompt='保持人物的低发髻与米白亚麻衫。茶馆主理人揭开紫砂壶盖，一缕侧光照亮水汽。'+(include?'背景取竹窗和木质茶席。':'')
  const sample={task:'reference_image',prompt,inputs:keys.map((x,i)=>({slot:i+1,role:i===0?'character':'scene',revision:Number(x.split('@')[1])})),aspect_ratio:'1:1',n:1}
  async function register(){
    if(!r||busy||!action||!show||why.length)return
    lock(true);error('')
    try{
      let put=''
      const copy=makeAsset(app.d,'generation',scope)
      await app.mutate(l=>{
        const reasons=violations(l,app.d,keys,'local')
        ensure(!reasons.length,reasons[0])
        copy.editions.push({
          title:'开壶 · 角色图试作',text:'早晨的第一壶茶，先把窗前的雾气唤醒。',tags:['本机样张','未外发'],files:['atelier3'],parents:keys,
          grant:['local'],evidence:'预置合成图，仅供本机操作研究。',until:'',at:Date.now(),memo:'从本机演练收存',extra:{
            model:'固定样张 · 非模型实时输出',request:prompt,params:'1:1，1 张。'+keys.length+' 份参考，编号见来源版本。没有可复现的模型种子。',
            job:uid('lab'),cost:'¥0.00 · 不下单'
          }
        })
        l.things.unshift(copy);put=keyOf(copy)
      },tick)
      app.close();app.jumpAfterSave(put,true)
      app.notice('已入生成记录。可收为角色或放进画布。')
    }catch(e){error(message(e))}finally{lock(false)}
  }
  return <Overlay wide close={app.close} title="试做角色图" hint="用固定合成样张练习选参考、核用途和接收结果。不会联网或实时出图。" working={busy}>
    <div className="hh-scroll">
      <div className="hh-demo">
        <section><h3>1　选定参考版本</h3>
          <div className="hh-inputs">
            <div><span><Cover app={app} a={r.a} v={r.v}/></span><b>人物 · v{r.n}</b></div>
            {include&&scene&&<div><span><Cover app={app} a={scene.a} v={scene.v}/></span><b>场景 · v{scene.n}</b></div>}
          </div>
          <label className="hh-check"><input type="checkbox" checked={include} disabled={!scene||show} onChange={e=>withScene(e.target.checked)}/>同时参考「听雨 · 竹窗茶席」</label>
          <p className="hh-text">{prompt}</p>
          <label className="hh-field">生成记录放在哪里<select disabled={show} aria-label="记录范围" value={scope} onChange={e=>set(e.target.value as Scope)}>
            <option value="client">客户专属 · 可跨本客户画布</option><option value="project">项目临时 · 限本画布</option></select></label>
        </section>
        <section><h3>2　检查外发条件</h3>
          <Reason good={!deny.length}>{deny.length?<>真实模型请求应停下。{deny.join('。')}</>:'本地勾选齐全，正式请求还需核对模型、区域和报价。'}</Reason>
          <p>只有输入图像和提示词需要在实际提交前逐项确认。此处仅查看本地字段，不传原件、凭证、其他版本或客户资料。</p>
          <details className="hh-meta"><summary>查看拟发送字段 · 内部统一格式</summary><pre>{JSON.stringify(sample,null,2)}</pre></details>
          {!show?<button className="hh-ghost" onClick={()=>reveal(true)} disabled={!!why.length}><Flask/>查看预置回包</button>:
           <div className="hh-response"><span><Picture asset={raw} fill/></span><div><b>开壶 · 预置样张</b><p>固定结果，不随选择变化。<br/>本次 ¥0.00</p></div></div>}
        </section>
      </div>
      {!!why.length&&<Reason>{why[0]}</Reason>}
      {show&&<label className="hh-check"><input type="checkbox" checked={action} onChange={e=>mark(e.target.checked)}/>我只接收本机示例，同意在所选范围保留参考版本和参数。</label>}
      {err&&<Reason>{err}</Reason>}
    </div>
    <footer className="hh-foot hh-row"><small><LockSimple/> 仅演练，禁止联网</small>
      <div className="hh-end">{show&&<button className="hh-link" onClick={()=>{reveal(false);mark(false)}}>重新选择</button>}
      <button className="hh-solid" disabled={!show||!action||busy} onClick={()=>void register()}>{action?<Check/>:<ArrowRight/>}收进生成记录</button></div>
    </footer>
  </Overlay>
}

