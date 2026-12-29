import {useState} from 'react'
import {Archive,ArrowRight,Check,DownloadSimple,FileArrowUp,FolderOpen,Plus,UploadSimple} from '@phosphor-icons/react'
import {type App,type Command,Overlay,Reason,message,Preview} from './hubControls'
import {RoleHandoff} from './hubHandoff'
import {Cat} from './hubCat'
import {Compare} from './hubCompare'
import {Recipe} from './hubRecipe'
import {Edit} from './hubEdit'
import {detachOrphans} from './hubStore'
import {docStamp,scopeOf,studioID,packClient,unpackClient,saveBlob} from './hubBackup'
import {ensure,usage,last,revokeKey,wasWithdrawn,resolve,labels,limits,violations,visible,labelSize} from './hubModel'
import {hash} from './local'
type Act=Extract<Command,{type:'state'}>
export function HubOverlay({app,cmd,empty}:{app:App;cmd:Command;empty:()=>void}){
  if(cmd.type==='compare')return <Compare app={app} entry={cmd.key}/>
  if(cmd.type==='cat')return <Cat app={app}/>
  if(cmd.type==='recipe')return <Recipe app={app} k={cmd.key}/>
  if(cmd.type==='edit')return <Edit app={app} c={cmd}/>
  if(cmd.type==='preview')return <Preview app={app} cmd={cmd}/>
  if(cmd.type==='state')return <Change app={app} cmd={cmd}/>
  if(cmd.type==='backup'||cmd.type==='recovery')return <Backup app={app} restoring={cmd.type==='recovery'}/>
  if(cmd.type==='addClient')return <Client app={app}/>
  if(cmd.type==='move')return <Port app={app} k={cmd.key}/>
  if(cmd.type==='project')return <Overlay title="选择当前画布" hint={'当前客户 · '+app.clientName+'。项目临时资产随画布切换。'} close={app.close}>
    <div className="hh-scroll">{app.docs.filter(d=>d.client===app.d.client).map(d=>
      <button key={d.id} aria-pressed={app.d.id===d.id} className="hh-history" onClick={()=>{app.close();if(d.id!==app.d.id)app.change(d.id)}}><FolderOpen/>
        <span><b>{d.title}</b><small>修订 {d.revision}　·　{app.l.things.filter(a=>a.project===d.id).length} 份项目资产</small></span>
        {d.id===app.d.id&&<Check/>}</button>)}</div>
    <footer className="hh-foot"><button className="hh-solid" disabled={app.busy} onClick={()=>{app.close();empty()}}><Plus/>新建空白画布</button></footer></Overlay>
  return <Overlay title="用过一次，下次接着用" hint="资产中心与灵感画布 · 本机体验" close={app.close}>
    <div className="hh-scroll hh-instructions">
      <h3>01　挑一份角色</h3><p>切换到「雨巷茶事」，点「林岚 · 茶馆主理人」。在版本页选择 v1，放入画布。右侧会显示所用版本。回库换用 v2，再放一张，两张卡会保留各自的画面。</p>
      <h3>02　走一遍角色图生成</h3><p>在林岚的详情点击「试做角色图」，核对用途后查看预置回包。收进生成记录，再收存为角色。示例图片为预先生成的固定画面，页面没有真实模型连接。已有自己的生成图时，可新建生成记录，加入原件和来源版本。</p>
      <h3>03　把卡片留下来</h3><p>在画布上右键卡片，或点右侧「存入资产中心」。选择角色、提示词等类型。填写来源、可用范围，未确认可先保存为待核验。侧边资产抽屉支持拖入。</p>
      <h3>04　同客户换一张画布</h3><p>从左上角切换到「新茶上市 · 预告篇」。客户专属资产仍在，之前的项目临时内容不再列出。换到「海边试映室」，只共享工作室公共资产。两个案例都是合成样本。</p>
      <h3>05　模板和试写</h3><p>模板按行把新镜头追加到分镜单，可一次撤销。「试写预演」先显示本地示例请求，插入预写回答时记录一份项目生成记录。不会访问收费模型。</p>
      <h3>06　备份与授权</h3><p>客户备份用于本机恢复，含授权及历史原件。先在新环境验证，不要当作客户交付物。本机原型由单人在浏览器操作，用户选择器只模拟数据范围。请勿存入真实敏感资料。</p>
    </div><footer className="hh-foot"><button className="hh-solid" onClick={app.close}>开始体验 <ArrowRight/></button></footer></Overlay>
}
function Client({app}:{app:App}){
  const [name,input]=useState(''),[err,error]=useState(''),[busy,lock]=useState(false)
  async function create(){
    if(busy)return
    lock(true)
    try{
      const d=await app.db.addClient(name);await app.refresh();app.close();app.change(d.id)
    }catch(e){error(message(e))}finally{lock(false)}
  }
  return <Overlay title="新建本机客户" hint="会同时建立一张空白画布。" close={app.close} dirty={!!name} working={busy} submit={create}>
    <div className="hh-scroll"><label className="hh-field">客户简称<input aria-label="客户简称" maxLength={24} autoFocus value={name} onChange={e=>input(e.target.value)} placeholder="建议用演示别名" onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing)void create()}}/></label>
      <p>所有本地客户共享工作室公共内容。本机客户切换不提供独立登录，请勿放入敏感资料。</p>{err&&<Reason>{err}</Reason>}</div>
    <footer className="hh-foot"><button className="hh-solid" onClick={create} disabled={busy||!name.trim()}><Plus/>创建客户</button></footer>
  </Overlay>
}
function Change({app,cmd}:{app:App;cmd:Act}){
  const [err,error]=useState(''),[busy,lock]=useState(false),[ok,agree]=useState(false)
  const a=app.all.find(q=>q.id===cmd.id)
  if(!a)return null
  const action=cmd.target
  const siblings=a.family?app.l.things.filter(q=>q.client===a.client&&q.family===a.family&&q.id!==a.id).length:0
  const names={archive:'归档资产',active:'恢复资产',revoked:'撤回授权',purge:'彻底移除'}
  const text={archive:'将停止新增引用，保留历史画布和旧版本。可以恢复。',active:'恢复显示后仍按每一版的授权和有效期判断。',revoked:'本资产所有版本与其衍生内容都会停止通过用途检查。历史画面仍供本机核对，已经交出或导出的文件不会被追回。同一浏览器内从本来源恢复的副本会一并停用，反向不影响原库。仅保留撤回编号用于拦截旧备份。本次撤回不可撤销。',purge:'所有版本将从本机资产库移除。其他资产仍在用的原件保留。这个动作不可撤销。'}
  const u=usage(app.l,app.d,app.docs,a),danger=action==='revoked'||action==='purge'
  const blocked=action==='purge'&&(u.boards.length>0||u.derived.length>0)
  async function apply(){
    if(!a||busy)return
    lock(true)
    try{
      await app.mutate((l,docs)=>{
        const item=l.things.find(q=>q.id===a.id)
        ensure(item&&visible(item,app.d)&&item.state===a.state,'状态已更新，请重新打开。')
        if(action==='purge'){
          ensure(item.state!=='active','请先归档')
          const used=l.clients.some(c=>{
            const boards=docs.filter(x=>x.client===c.id)
            return boards.some(d=>{const check=usage(l,d,docs,item);return check.boards.length||check.derived.length})
          })
          ensure(!used,'仍有画布或其他资产版本依赖此项。请保留归档。')
          l.things=l.things.filter(q=>q.id!==item.id);detachOrphans(l)
        }else{
          ensure(item.state!=='revoked','撤回后不能重新启用原资产')
          item.state=action
          if(action==='revoked')l.withdrawn=[...new Set([...(l.withdrawn||[]),revokeKey(item)])]
        }
      })
      app.close();app.notice(names[action]+'完成')
    }catch(e){error(message(e))}finally{lock(false)}
  }
  return <Overlay title={names[action]} hint={last(a).title+'　/　'+a.editions.length+' 个版本'} close={app.close} working={busy}>
    <div className="hh-scroll"><p>{text[action]}</p>{action==='revoked'&&siblings>0&&<Reason>同一客户另有 {siblings} 份同源项目资产。确认后将一起撤回。</Reason>}<p>本客户关联 {u.boards.length} 张画布，当前范围有 {u.derived.length} 份衍生资产。{a.scope==='studio'?'此操作影响所有客户，其他客户明细不在此显示。':''}</p>
      {blocked?<Reason>仍有引用，请先核对引用和存档。可保留归档代替删除。</Reason>:danger&&<label className="hh-check"><input type="checkbox" checked={ok} onChange={e=>agree(e.target.checked)}/>已核对范围，了解操作不可撤销</label>}
      {err&&<Reason>{err}</Reason>}</div><footer className="hh-foot hh-end"><button className="hh-ghost" onClick={app.close} disabled={busy}>返回</button>
        <button className={danger?'hh-neg':'hh-solid'} onClick={()=>void apply()} disabled={busy||blocked||danger&&!ok}><Archive/>确认{names[action]}</button></footer>
  </Overlay>
}
type Restored=Awaited<ReturnType<typeof unpackClient>>
function Backup({app,restoring}:{app:App;restoring:boolean}){
  const [shared,toShared]=useState(false)
  const [mode,restore]=useState(restoring)
  const [pass,set]=useState(''),[again,repeat]=useState(''),[file,choose]=useState<File>()
  const [err,error]=useState(''),[busy,lock]=useState(false),[group,stage]=useState<Restored>()
  const [name,input]=useState(''),[checked,agree]=useState(false)
  const {l,d,docs}=app
  const cid=shared?studioID:d.client
  const scope=scopeOf(l,docs,cid)
  const stops=new Set(l.withdrawn||[])
  const denied=group?.things.filter(a=>a.state!=='revoked'&&wasWithdrawn(a,stops)).length||0
  function reset(){error('');set('');repeat('');agree(false);stage(undefined);choose(undefined)}
  async function run(){
    if(busy)return
    lock(true);error('')
    try{
      if(!mode){
        ensure(pass===again,'两次口令不一致')
        const data=await packClient(app.db,cid,l.tick,docStamp(app.docs,cid),pass)
        saveBlob(data,(shared?'云屿公共备份-':'云屿客户备份-')+new Date().toISOString().slice(0,10)+'.yyvault')
        app.notice('已请求保存 '+labelSize(data.size)+'，请核对下载并妥善保存口令')
        app.close()
      }else if(!group){
        ensure(file,'先选择 .yyvault 文件')
        const g=await unpackClient(file,pass);set('');stage(g);input(g.client.name);agree(false)
      }else if(group.studio){
        await app.db.importPublic(group);await app.refresh();app.close();app.go('assets')
        app.notice('已还原为独立的工作室公共资产。原画布仍然引用原版本。')
      }else{
        ensure(name.trim().length>=1&&name.trim().length<=24,'请填入新名称')
        const created=await app.db.importGroup({...group,client:{...group.client,name:name.trim()}})
        await app.refresh();app.close();app.change(created.id);app.go('assets');app.notice('已恢复为独立客户，原库保持不变')
      }
    }catch(e){error(message(e))}finally{lock(false)}
  }
  return <Overlay close={app.close} title="客户备份与恢复" hint="本机浏览器只保存工作副本。备份用于换机或恢复，不能直接交给客户。" working={busy}>
    <div className="hh-scroll"><div className="hh-segments"><button disabled={busy} aria-pressed={!mode&&!shared} onClick={()=>{reset();restore(false);toShared(false)}}>备份当前客户</button><button disabled={busy} aria-pressed={shared&&!mode} onClick={()=>{reset();restore(false);toShared(true)}}>只备份公共库</button><button disabled={busy} aria-pressed={mode} onClick={()=>{reset();restore(true)}}>从备份恢复</button></div>
      {!mode?<>{shared?<><h3>工作室公共库</h3><p>包含 {scope.publicCount} 份公共资产，不论是否被画布使用。所有版本、授权简记与原件一并备份，不含任何客户画布或客户专属资产。</p></>:<><h3>{app.clientName}</h3><div className="hh-totals"><span>{scope.docs.length} 张画布</span><span>{scope.ownCount} 份客户与项目资产</span><span>{scope.publicCount} 份必要公共资产</span></div>
        <p>包含旧版、存档、未采用稿、待核验内容、原件、凭证简记及该客户项目中的直接导入副本。公共资产只备份用到的版本，不包含其他客户。未引用的公共资产需另备公共库。内置合成图依赖本版程序。</p></>}
        <Reason>使用独立口令加密备份文件。本机工作副本没有这层加密。口令不保存，丢失后此文件无法恢复。</Reason></>:!group?
        <label className="hh-field">选择备份文件<input type="file" aria-label="选择客户备份" accept=".yyvault" onChange={e=>{choose(e.target.files?.[0]);error('')}}/></label>:<>
        <div className="hh-totals"><span>{group.entries.length} 张画布</span><span>{group.things.length} 份资产</span><span>{group.things.reduce((n,t)=>n+t.editions.length,0)} 个版本</span></div>
        {group.studio?<><h3>工作室公共库</h3><p>将作为独立副本加入公共库。现有同名项不会合并。外发用途需重新勾选核验；所有本机客户都能看到。不会自动替换客户原来的私有引用。</p>
          <details><summary>逐项核对这批公共资产</summary><ul>{group.things.map(t=><li key={t.id}>{last(t).title}　{t.editions.length} 版</li>)}</ul></details></>:<>
        <label className="hh-field">恢复后的新客户名<input aria-label="恢复后的新客户名" value={name} maxLength={24} onChange={e=>input(e.target.value)}/></label>
        <Reason good>文件校验通过。将分配全新编号并重连引用，已有客户不覆盖。公共引用变成本客户副本。模型与其他外部用途勾选需重新核对。</Reason></>}</>}
      {group&&<><p>本机记录已撤回的来源，即使来自旧备份也会被停用。其他设备或已清理浏览器的撤回无法自动获知。确认前请逐项核对备份之后的本机许可变更。</p>
        {!!denied&&<Reason>本机记录命中 {denied} 份已撤回来源。将以已撤回状态保留，不能新增使用。</Reason>}</>}
      {!group&&<label className="hh-field">备份口令<input type="password" autoComplete="new-password" value={pass} onChange={e=>set(e.target.value)} aria-label="备份口令" maxLength={160} placeholder={mode?'输入制作备份时的口令':'至少 10 位，勿用账号密码'}/></label>}
      {!mode&&<label className="hh-field">再次输入口令<input aria-label="再次输入口令" type="password" autoComplete="new-password" value={again} maxLength={160} onChange={e=>repeat(e.target.value)}/></label>}
      {(!mode||!!group)&&<label className="hh-check"><input type="checkbox" checked={checked} onChange={e=>agree(e.target.checked)}/>{mode?group?.studio?'我已核对全部条目和本机权限，确认工作室所有客户都可见':'我确认此备份来自本人，已复核本机权限，恢复到新的客户范围':'我已核对备份范围，将自行保管文件和口令'}</label>}
      {err&&<Reason>{err}</Reason>}
    </div><footer className="hh-foot hh-end"><button className="hh-solid" disabled={busy||(!mode||!!group)&&!checked||mode&&!group&&!file} onClick={run}>
      {mode?<UploadSimple/>:<DownloadSimple/>}{busy?'请稍候…':mode?group?group.studio?'确认还原到公共库':'确认恢复到新客户':'解密并预览':'下载加密备份'}</button></footer>
  </Overlay>
}
function Port({app,k}:{app:App;k:string}){
  const [ok,check]=useState(false),[busy,lock]=useState(false),[err,error]=useState('')
  const r=resolve(app.l,k)
  if(!r||!visible(r.a,app.d))return null
  const {a,v}=r
  if(a.kind==='character'&&v.files.some(id=>app.l.files[id]))return <RoleHandoff app={app} a={a} n={r.n}/>
  const reasons=violations(app.l,app.d,[k],'source')
  if(app.busy&&!busy)reasons.push('请先关闭面板，同步本机记录后重新核对。')
  if(a.scope==='studio'||v.parents.length)reasons.push('试装仅接受客户或项目内没有依赖的单项。')
  const raw=app.l.files[v.files[0]]
  if(a.kind==='media'?(v.files.length!==1||raw?.source.type!=='image/png'||raw.source.size>4_000_000):!!v.files.length||!v.text.trim())reasons.push('非媒体类需填正文且不能带文件。媒体仅支持单张 4 MB 内的本地 PNG。')
  async function send(){
    if(!r||busy||!ok||reasons.length)return
    lock(true)
    try{
      const db=await app.db.snapshot()
      ensure(db.l.tick===app.l.tick&&!violations(db.l,app.d,[k],'source').length,'已变化，请重新核对。')
      const fields={type:a.kind,scope:a.scope,title:v.title,text:v.text,edition:r.n,bytes:raw?.source.size||0,sha256:raw?.digest||''}
      if(raw)ensure(await hash(raw.source)===raw.digest,'原件摘要有变化。')
      const h=new TextEncoder().encode(JSON.stringify(fields)),pre=new Uint8Array(12)
      pre.set(new TextEncoder().encode('YYENTRY1'));new DataView(pre.buffer).setUint32(8,h.length,true)
      ensure((await app.db.snapshot()).l.tick===app.l.tick,'授权已变化，请重新核对')
      saveBlob(new Blob([pre,h,...(raw?[raw.source]:[])]),'云屿-'+labels[a.kind]+'-v'+r.n+'.yyentry')
      app.notice('仅供隔离试装，已请求下载单项文件');app.close()
    }catch(e){error(message(e))}finally{lock(false)}
  }
  return <Overlay close={app.close} title="转给工作台试装副本" hint="只供开发者验证导入，不会写入正式工作台。" working={busy}>
    <div className="hh-scroll"><h3>{v.title}　v{r.n}</h3><p>{limits[a.scope]} / {labels[a.kind]} {raw?' · '+labelSize(raw.source.size):''}</p><p className="hh-text">{v.text}</p>
    <p>仅导出名称、正文、范围、类型、源版本序号和可选 PNG 原件及摘要。不会带入授权、附加参数、其他版本、客户编号或历史。由接收端重新选择客户、项目并确认授权。</p>
    {reasons.length?<Reason>{reasons.join('。')}</Reason>:<label className="hh-check"><input type="checkbox" checked={ok} onChange={e=>check(e.target.checked)}/>确认仅导出合成试验数据，单项文件未加密，不对外发放</label>}{err&&<Reason>{err}</Reason>}</div>
    <footer className="hh-foot hh-end"><button className="hh-solid" onClick={send} disabled={!!reasons.length||!ok||busy}><FileArrowUp/>导出试装单项</button></footer>
  </Overlay>
}

