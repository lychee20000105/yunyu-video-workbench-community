import {useState} from 'react'
import {DownloadSimple} from '@phosphor-icons/react'
import {type App,Overlay,Reason,message} from './hubControls'
import {rolePlan,roleZip} from './hubPackage'
import {type Thing,labelSize,ensure,violations} from './hubModel'
import {saveBlob} from './hubBackup'

export function RoleHandoff({app,a,n}:{app:App;a:Thing;n:number}){
  const [ok,approve]=useState(false),[busy,working]=useState(false),[error,fail]=useState('')
  let plan:ReturnType<typeof rolePlan>|undefined,why=''
  try{plan=rolePlan(app.l,app.d,a,n)}catch(e){why=message(e)}
  if(app.busy&&!busy)why='请先关闭面板，同步本机记录后重新核对。'
  async function send(){
    if(!ok||busy||!plan||why)return
    working(true);fail('')
    try{
      const same=async()=>{
        const x=await app.db.snapshot()
        ensure(x.l.tick===app.l.tick&&!violations(x.l,app.d,plan!.keys,'source').length,'原库或许可已变化，已停止下载。')
      }
      await same()
      const data=await roleZip(app.l,app.d,a,n)
      await same()
      saveBlob(data,'云屿角色试装-v'+n+'.zip');app.close()
      app.notice('已请求下载角色试装包。请勿交付给客户。')
    }catch(e){fail(message(e))}finally{working(false)}
  }
  return <Overlay close={app.close} title="带附件的角色试装" hint="独立验证用，不会安装到正式工作台。" working={busy}>
    <div className="hh-scroll">
      <p>每版均须标记本机复用与分享源文件。适用于无上游依赖、无到期日的自制测试角色，原件只接受静态 PNG 与 15 秒内的 PCM 16 位 WAV。</p>
      {why?<Reason>{why}</Reason>:plan&&<>
        <h3>{plan.revisions.length} 版　·　{plan.files.size} 份原件　·　按引用合计 {labelSize(plan.total)}</h3>
        {plan.revisions.map(r=><details open key={r.revision} className="hh-fact"><summary>v{r.revision}　{r.title}</summary>
          <p className="hh-text">{r.description}</p><p>{r.voice_note||'无声音说明'}</p>
          <div className="hh-role-stack">
            {r.images.map(name=><img key={name} src={app.display.direct.get(plan!.files.get(name)!.id)?.original} alt={name}/>)}
            <audio controls preload="metadata" src={app.display.direct.get(plan!.files.get(r.audio)!.id)?.original}/>
          </div></details>)}
        <p>明文 ZIP 包含以上全部版本与原件、试装来源声明、仅限本机的用途和角色代号。原件可能自带元数据。库内凭证、项目、原文件名、客户名及其他资产不导出。</p>
        <label className="hh-check"><input type="checkbox" checked={ok} onChange={e=>approve(e.target.checked)}/>已逐版核对，均为自制合成测试文件，无真人资料或客户内容，仅供隔离副本本机预览与画布引用。</label>
      </>}
      {error&&<Reason>{error}</Reason>}
    </div>
    <footer className="hh-foot hh-end"><button className="hh-solid" onClick={send} disabled={!!why||!plan||!ok||busy}><DownloadSimple/>下载角色试装包</button></footer>
  </Overlay>
}

