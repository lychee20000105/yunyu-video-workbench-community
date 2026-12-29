import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Buildings, CaretDown, Plus, X } from '@phosphor-icons/react';
import { ApiError, api, requestJson, subscribeJob, extractJobMessage } from '../api';
import { scope } from '../store/scope';
import '../styles/v21.css';

export interface Customer {
  id: string; name: string; version: number; industry: string; persona: string;
  subtitle_theme: string; archived: boolean; pending: boolean; allow_remote: boolean;
}
interface Deletion {
  version: number; counts: Record<string,number>; retained: string[]; blocked: string[]; token: string;
}

const presets = { wedding:'婚礼摄影', retail:'零售手作', food:'餐饮门店', generic:'通用空白' };
const themes = {classic:'经典', blackgold:'黑金', warm:'暖色', cyan:'青色', pink:'粉色', green:'绿色', red:'红色', mono:'黑白'};
const blank: Customer = {id:'',version:0,name:'',industry:'generic',persona:'',subtitle_theme:'classic',archived:false,pending:false,allow_remote:false};
export const CustomerContext = createContext<Customer | null>(null);
function valid(c: unknown): c is Customer {
  return !!c && typeof c === 'object' && 'id' in c && typeof c.id === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(c.id)
    && 'name' in c && typeof c.name === 'string' && 'version' in c && Number.isSafeInteger(c.version)
    && 'archived' in c && typeof c.archived === 'boolean' && 'industry' in c && typeof c.industry === 'string'
    && 'persona' in c && typeof c.persona === 'string' && 'subtitle_theme' in c && typeof c.subtitle_theme === 'string'
    && 'allow_remote' in c && typeof c.allow_remote === 'boolean' && 'pending' in c && typeof c.pending === 'boolean';
}
export async function directory() {
  const result = await requestJson<{contract:string; items:Customer[]}>('/api/workspaces');
  if (result.contract !== '2.1' || !Array.isArray(result.items) || !result.items.every(valid))
    throw Error('空间目录与 2.1 协议不一致，请同步服务端');
  return result.items;
}

export function WorkspaceMenu({onUpdate}: {onUpdate:(row:Customer)=>void}) {
  const current = useContext(CustomerContext);
  const modal = useRef<HTMLDialogElement>(null);
  const [rows, setRows] = useState<Customer[]>([]);
  const [draft, setDraft] = useState(current ?? blank);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  type Legacy={roots:{id:string;label:string;subtrees:string[];projects:number;files:number}[];conflicts:string[]};
  const [legacy,setLegacy]=useState<Legacy>();
  const [primary,setPrimary]=useState('');
  const [tree,setTree]=useState('');
  const [destination,setDestination]=useState('');
  const [preview, setPreview] = useState<Deletion>();
  const [name, setName] = useState('');
  const [job, setJob] = useState('');
  const [notice, setNotice] = useState('');
  if (!current) return null;
  const endpoint = '/api/workspaces/' + draft.id;
  const same = current.id === draft.id;
  const last = rows.filter(r => !r.archived).length < 2;
  const run = async (task:()=>Promise<void>) => {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try { await task(); }
    catch (err) {
      if (err instanceof ApiError && err.status === 409) setPreview(undefined);
      setError(err instanceof Error ? err.message : String(err));
    } finally { setBusy(false); }
  };
  const choose = (row: Customer) => {
    setDraft(row); setPreview(undefined); setName('');
    setPrimary(''); setTree(''); setDestination('');
  };
  const load = async () => {
    const list = await directory();
    setRows(list);
    const selected = list.find(r => r.id === scope.id);
    if (selected) {
      choose(selected); onUpdate(selected);
      if (selected.pending) setLegacy(await requestJson<Legacy>('/api/workspaces/'+selected.id+'/legacy'));
    }
  };
  const assign=async()=>{
    await scope.flush();
    const fields=primary?{root_id:primary,rel_dir:tree,target_id:destination}:{};
    const saved=await requestJson<Customer>(endpoint+'/assign','POST',{version:draft.version,confirm_name:name,...fields});
    if(!valid(saved))throw Error('分配结果无效，请刷新目录');
    location.reload();
  };
  const save = async (archive = false) => {
    const {name,industry,subtitle_theme,persona,version,allow_remote} = draft;
    const fields = {name:name.trim(),industry,persona,subtitle_theme,allow_remote};
    const saved = draft.id ? await requestJson<Customer>(endpoint, 'PATCH',
      archive ? {version, archived:!draft.archived} : {version,...fields}) :
      await requestJson<Customer>('/api/workspaces', 'POST', fields);
    if (!valid(saved)) throw Error('未收到有效的工作空间');
    setRows(await directory()); choose(saved);
    if (same) onUpdate(saved);
    setNotice('客户资料已保存');
  };
  const check = async (id:string) => {
    setJob(id);
    const snapshot = await api.getJob(id);
    if (snapshot.status !== 'succeeded') await subscribeJob(id, row => setNotice(extractJobMessage(row)));
    setJob(''); setNotice('清理完成，原片与交付文件保留'); await load();
  };
  return <>
    <button className="btn btn-sm btn-soft-amber customer-button" data-testid="workspace-menu"
      title={'当前客户 · ' + current.name} onClick={() => { modal.current?.showModal(); void run(load); }}>
      <Buildings size={15}/><span>{current.name}</span><CaretDown size={11}/>
    </button>
    <dialog ref={modal} className="studio-dialog app-no-drag" onKeyDown={e=>e.stopPropagation()}
      aria-label="管理客户" onCancel={e=>{ if (busy) e.preventDefault(); }}>
      <div className="modal-header"><h2>客户空间</h2>
        <button className="btn btn-icon" disabled={busy} onClick={()=>modal.current?.close()} aria-label="关闭"><X/></button>
      </div>
      <div className="customer-pane">
        <aside>
          <input className="input" placeholder="搜索客户" value={query} onChange={e=>setQuery(e.target.value)}/>
          <div className="customer-list">
            {rows.filter(r=>r.name.includes(query.trim())).map(r=><button key={r.id}
              className="btn" disabled={busy} title={r.name} aria-pressed={draft.id===r.id} onClick={()=>choose(r)}>
              <span>{r.name}</span><small>{r.archived?'已归档':r.id===current.id?'当前客户':r.pending?'待归类':''}</small>
            </button>)}
          </div>
          <button className="btn" disabled={busy} onClick={()=>choose(blank)}><Plus/>新建客户</button>
        </aside>
        <fieldset disabled={busy}>
          {same&&draft.pending&&legacy&&<div className="legacy-assignment">
            <strong>历史待归类 · 先核对目录和工程依赖</strong>
            {legacy.roots.map(r=><p key={r.id}>{r.label} · {r.files} 个文件 · {r.projects} 个引用工程</p>)}
            {legacy.conflicts.map((v,i)=><p key={i} role="alert">{v}</p>)}
            <label>待分配目录<select className="select" aria-label="待分配目录" value={primary} onChange={e=>{setPrimary(e.target.value);setTree('');setDestination('');setName('');}}>
              <option value="">确认整库归属当前客户</option>
              {legacy.roots.map(r=><option key={r.id} value={r.id}>{r.label}</option>)}
            </select></label>
            {primary&&<>
              <label>子目录<select className="select" aria-label="子目录" value={tree} onChange={e=>{setTree(e.target.value);setName('');}}>
                <option value="">整个根目录</option>
                {legacy.roots.find(r=>r.id===primary)?.subtrees.map(path=><option key={path}>{path}</option>)}
              </select></label>
              <label>分配到客户<select className="select" aria-label="分配到客户" value={destination} onChange={e=>{setDestination(e.target.value);setName('');}}>
                <option value="">选择归属客户</option>
                {rows.filter(c=>!c.archived&&!c.pending&&c.id!==scope.id).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
              </select></label>
              {destination&&<p>将「{tree||'整个根目录'}」分配给「{rows.find(c=>c.id===destination)?.name}」</p>}
            </>}
            <input className="input" value={name} onChange={e=>setName(e.target.value)} placeholder="核对后输入当前完整名称"/>
            <button className="btn" disabled={name!==current.name||Boolean(primary&&!destination)} onClick={()=>void run(assign)}>确认归属</button>
            <button className="btn" onClick={()=>void run(load)}>刷新依赖与冲突</button>
          </div>}
          <label>客户名称<input className="input" maxLength={100} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>
          <div className="studio-row">
            <label>行业预设<select className="select" value={draft.industry} onChange={e=>setDraft({...draft,industry:e.target.value})}>
              {Object.entries(presets).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
            <label>字幕主题<select className="select" value={draft.subtitle_theme} onChange={e=>setDraft({...draft,subtitle_theme:e.target.value})}>
              {Object.entries(themes).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
          </div>
          <label>客户人设<textarea className="textarea" rows={3} value={draft.persona} onChange={e=>setDraft({...draft,persona:e.target.value})}/></label>
          <label><input type="checkbox" checked={draft.allow_remote} disabled={draft.pending} onChange={e=>setDraft({...draft,allow_remote:e.target.checked})}/>允许本客户使用远程增强</label>
          <small>仅在客户同意外发时启用。适用于分享链接解析、远程模型和外部音色。关闭后仍可使用本机功能。</small>
          <div className="studio-row">
            <button className="btn" disabled={!draft.name.trim()||draft.archived||!!preview} onClick={()=>void run(()=>save())}>
              {draft.id?'保存资料':'创建客户'}</button>
            {draft.id && <button className="btn" disabled={same || (last&&!draft.archived)} title={same?'请先切换到其他客户':''}
              onClick={()=>void run(()=>save(true))}>{draft.archived?'恢复':'归档'}</button>}
            {draft.id && !draft.archived && !same && <button className="btn btn-primary" data-testid="workspace-switch"
              onClick={()=>void run(()=>scope.switchTo(draft.id))}>切换客户</button>}
            {draft.archived && <button className="btn" onClick={()=>void run(async()=>{
              setPreview(await requestJson<Deletion>(endpoint+'/delete-preview','POST',{version:draft.version}));
            })}>删除预检</button>}
          </div>
          {preview && <div>
            <p>影响范围 · {Object.entries(preview.counts).map(([k,v])=>k+' '+v).join('，')}</p>
            <p>保留 {preview.retained.join('、')}</p>
            {preview.blocked.length ? <p role="alert">占用 {preview.blocked.join('、')}</p> :
            <div className="studio-row">
              <input className="input" value={name} placeholder="输入完整客户名称" onChange={e=>setName(e.target.value)}/>
              <button className="btn" disabled={name!==draft.name||draft.version!==preview.version} onClick={()=>void run(async()=>{
                const result=await requestJson<{job_id:string}>(endpoint,'DELETE',{version:preview.version,token:preview.token,confirm_name:name});
                setPreview(undefined); await check(result.job_id);
              })}>确认清理</button>
            </div>}
          </div>}
          {job && !busy && <button className="btn" onClick={()=>void run(()=>check(job))}>续查清理任务</button>}
          <div role="status">{busy?'处理中… ':''}{notice}</div>
          {error&&<div role="alert">{error} <button className="btn btn-sm" onClick={()=>void run(load)}>刷新目录</button></div>}
        </fieldset>
      </div>
    </dialog>
  </>;
}

export function useDirectory() {
  const [current, setCurrent] = useState<Customer|null>();
  const [error, setError] = useState('');
  useEffect(() => {
    let closed = false;
    let timer = 0;
    async function start() {
      try {
        if (window.yunyuDesktop && !(await window.yunyuDesktop.getBackendStatus()).ready)
          throw Error('正在连接本机引擎');
        const rows = await directory();
        if (closed) return;
        const selected = rows.find(c=>!c.archived && c.id===sessionStorage.getItem('yunyu-current')) ?? rows.find(c=>!c.archived);
        if (!selected) throw Error('没有可用的客户空间');
        scope.bind(selected.id);
        setCurrent(selected);
      } catch (e) {
        if (closed) return;
        if (e instanceof ApiError && e.status === 404) { setCurrent(null); return; }
        setError(String(e)); timer=window.setTimeout(start,700);
      }
    }
    void start();
    return ()=>{ closed=true; clearTimeout(timer); };
  }, []);
  return {current,setCurrent,error};
}
