import { useEffect, useMemo, useState } from "react";
import {
  ArrowClockwise, Brain, CheckCircle, Cloud, Cpu, Database, FolderOpen, Gear,
  HardDrives, Key, Lock, Microphone, PencilSimple, Plus, SlidersHorizontal,
  SpeakerHigh, SpinnerGap, Trash, UserCircle, UsersThree, WarningCircle, Wrench,
} from "@phosphor-icons/react";
import { del, get, patch, post } from "../api";
import { AdminUsers } from "../components/AdminEmployees";
import { AdminVoices } from "../components/AdminVoices";
import { Modal } from "../components/Modal";
import { AsyncButton, ConfirmDelete, EmptyState, Skeleton, useToast } from "../components/ui";
import type { AuthUser, NavKey, UserPreferences } from "../types";

type TabId = "personal" | "employees" | "model" | "voices" | "projects" | "backups" | "knowledge" | "system";
type Props = {
  isAdmin: boolean;
  user: AuthUser | null;
  preferences: UserPreferences;
  onPreferences: (value: UserPreferences) => void;
};

const TABS = [
  { id: "personal" as const, label: "个人偏好", icon: UserCircle },
  { id: "employees" as const, label: "用户与积分", icon: UsersThree, admin: true },
  { id: "model" as const, label: "模型", icon: Brain },
  { id: "voices" as const, label: "声音", icon: Microphone },
  { id: "projects" as const, label: "素材项目", icon: FolderOpen },
  { id: "backups" as const, label: "媒体备份", icon: HardDrives, admin: true },
  { id: "knowledge" as const, label: "知识库", icon: Database },
  { id: "system" as const, label: "系统状态", icon: Gear },
];

export function SettingsPage({ isAdmin, user, preferences, onPreferences }: Props) {
  const { notify } = useToast();
  const [tab, setTab] = useState<TabId>("personal");
  const [loading, setLoading] = useState(true);
  const [settings, setSettings] = useState<any>({});
  const [knowledge, setKnowledge] = useState<any>(null);
  const [memories, setMemories] = useState<any[]>([]);
  const [skills, setSkills] = useState<any[]>([]);
  const [voiceEngines, setVoiceEngines] = useState<any>({ local: null, doubao: null });
  const [projects, setProjects] = useState<any>({ projects: [] });
  const [mediaBackups, setMediaBackups] = useState<any>({ items: [] });
  const [startup, setStartup] = useState<any>({ checks: [] });
  const [keyInput, setKeyInput] = useState("");
  const [pexelsInput, setPexelsInput] = useState("");
  const [newMemory, setNewMemory] = useState("");
  const [memoryEditor, setMemoryEditor] = useState<any>(null);
  const [deleteMemory, setDeleteMemory] = useState<any>(null);
  const [projectEditor, setProjectEditor] = useState(false);
  const [projectRename, setProjectRename] = useState<any>(null);
  const [projectDelete, setProjectDelete] = useState<any>(null);
  const [projectForm, setProjectForm] = useState({ name: "", library_root: "" });
  const [busy, setBusy] = useState("");

  const loadMemories = async () => setMemories((await get<any>("/api/agent/memories")).items || []);
  const loadProjects = async () => setProjects(await get<any>("/api/projects"));
  const loadMediaBackups = async () => setMediaBackups(await get<any>("/api/media-backups"));
  const loadVoiceStatus = async () => {
    const [local, doubao] = await Promise.allSettled([
      get<any>("/api/voice-clone/status"),
      get<any>("/api/doubao/voice-clone/status"),
    ]);
    setVoiceEngines({
      local: local.status === "fulfilled" ? local.value : null,
      doubao: doubao.status === "fulfilled" ? doubao.value : null,
    });
  };

  const load = async () => {
    setLoading(true);
    try {
      const [config, memoryData, projectData, startupData] = await Promise.all([
        get<any>("/api/settings"),
        get<any>("/api/agent/memories"),
        get<any>("/api/projects"),
        get<any>("/api/startup-check"),
      ]);
      setSettings(config);
      setMemories(memoryData.items || []);
      setProjects(projectData);
      setStartup(startupData);
      if (isAdmin) {
        const [knowledgeResult, skillsResult] = await Promise.allSettled([
          get<any>("/api/agent/knowledge"),
          get<any>("/api/agent/skills"),
        ]);
        setKnowledge(knowledgeResult.status === "fulfilled" ? knowledgeResult.value : null);
        setSkills(skillsResult.status === "fulfilled" ? skillsResult.value.items || [] : []);
        await loadVoiceStatus();
        await loadMediaBackups();
      }
    } finally { setLoading(false); }
  };
  useEffect(() => { load().catch((error) => notify(error.message, "error")); }, [isAdmin]);

  const updatePreference = async <K extends keyof UserPreferences>(key: K, value: UserPreferences[K]) => {
    const previous = preferences;
    const next = { ...preferences, [key]: value };
    onPreferences(next);
    setBusy(`preference-${key}`);
    try {
      const result = await post<any>("/api/preferences", { preferences: { [key]: value } });
      onPreferences({ ...next, ...(result.preferences || {}) });
      notify("偏好已保存");
    } catch (error: any) {
      onPreferences(previous);
      notify(error.message, "error");
    } finally { setBusy(""); }
  };

  const saveModel = async () => {
    setBusy("model");
    try {
      const payload: any = { llm_api_base: settings.llm_api_base, llm_model: settings.llm_model };
      if (keyInput.trim()) payload.llm_api_key = keyInput.trim();
      setSettings(await post("/api/settings", payload));
      setKeyInput("");
      notify("模型设置已保存");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const syncKnowledge = async () => {
    setBusy("knowledge");
    try { setKnowledge(await post("/api/agent/knowledge/sync", {})); notify("知识库已增量同步"); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const saveMemory = async () => {
    const content = String(memoryEditor?.content || newMemory).trim();
    if (!content) return;
    setBusy("memory");
    try {
      if (memoryEditor) await post(`/api/agent/memories/${encodeURIComponent(memoryEditor.id)}`, { content });
      else await post("/api/agent/memories", { content, scope: "personal", pinned: true });
      setMemoryEditor(null);
      setNewMemory("");
      await loadMemories();
      notify(memoryEditor ? "记忆已更新" : "个人记忆已保存");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const togglePin = async (memory: any) => {
    try { await post(`/api/agent/memories/${encodeURIComponent(memory.id)}`, { pinned: !memory.pinned }); await loadMemories(); }
    catch (error: any) { notify(error.message, "error"); }
  };

  const removeMemory = async () => {
    if (!deleteMemory) return;
    setBusy("delete-memory");
    try {
      await post(`/api/agent/memories/${encodeURIComponent(deleteMemory.id)}/delete`, { confirm_text: "永久删除" });
      setDeleteMemory(null);
      await loadMemories();
      notify("记忆已删除");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const createProject = async () => {
    if (!projectForm.name.trim()) return;
    setBusy("project-create");
    try {
      const result = await post<any>("/api/projects", projectForm);
      setProjects(result);
      setProjectEditor(false);
      setProjectForm({ name: "", library_root: "" });
      notify("素材项目已创建");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const switchProject = async (id: string) => {
    setBusy(`project-${id}`);
    try { setProjects(await post("/api/projects/active", { project_id: id })); notify("当前项目已切换"); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const renameProject = async () => {
    if (!projectRename || !projectForm.name.trim()) return;
    setBusy("project-rename");
    try {
      const result = await patch<any>(`/api/projects/${encodeURIComponent(projectRename.id)}`, { name: projectForm.name.trim() });
      setProjects(result);
      setProjectRename(null);
      setProjectForm({ name: "", library_root: "" });
      notify("项目名称已更新");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const removeProject = async () => {
    if (!projectDelete) return;
    setBusy("project-delete");
    try {
      const result = await del<any>(`/api/projects/${encodeURIComponent(projectDelete.id)}`);
      setProjects(result);
      setProjectDelete(null);
      notify("项目已从列表移除，原有素材目录仍保留");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const createMediaBackup = async () => {
    setBusy("media-backup");
    try {
      const result = await post<any>("/api/media-backups", { label: "manual", keep: 3 });
      await loadMediaBackups();
      notify(`媒体备份完成：${result.file_count || 0} 个文件`);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const verifyMediaBackup = async (name: string) => {
    setBusy(`verify-${name}`);
    try {
      const result = await post<any>(`/api/media-backups/${encodeURIComponent(name)}/verify`, {});
      notify(result.ok ? "备份包校验通过" : "备份包存在无效文件", result.ok ? "success" : "error");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const restoreMediaBackup = async (name: string) => {
    const typed = window.prompt("恢复会用备份包覆盖同名素材。请输入“恢复”确认。", "");
    if (typed !== "恢复") { notify("已取消恢复", "info"); return; }
    setBusy(`restore-${name}`);
    try {
      const result = await post<any>(`/api/media-backups/${encodeURIComponent(name)}/restore`, { confirm_text: typed });
      await loadMediaBackups();
      notify(`已恢复 ${result.restored || 0} 个素材`);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const openProject = async () => {
    try { await post("/api/projects/open", {}); }
    catch (error: any) { notify(error.message, "error"); }
  };

  const passedChecks = useMemo(() => (startup.checks || []).filter((item: any) => item.status === "pass").length, [startup]);
  const visibleTabs = TABS.filter((item) => !item.admin || isAdmin);

  return <div className="settings-page-v130">
    <header className="settings-header"><div><h2>设置</h2><p>{isAdmin ? "按职责配置，技术细节默认收起。" : "调整自己的使用方式，系统配置由管理员维护。"}</p></div><span className={`result-badge ${startup.required_ok === false ? "warn" : "ok"}`}>{startup.required_ok === false ? <WarningCircle /> : <CheckCircle />}{startup.required_ok === false ? "需要处理" : "基础服务可用"}</span></header>
    <div className="settings-workbench panel">
      <nav className="settings-tabs" aria-label="设置分类">{visibleTabs.map(({ id, label, icon: Icon }) => <button key={id} className={tab === id ? "active" : ""} onClick={() => setTab(id)}><Icon /><span>{label}</span></button>)}</nav>
      <section className="settings-stage">
        {loading ? <Skeleton lines={10} /> : <>
          {tab === "personal" && <div className="settings-view personal-settings">
            <div className="settings-view-head"><div><h2>个人偏好</h2><p>只影响当前账号，不会改动其他用户的界面。</p></div><span className="account-avatar small">{(user?.display_name || user?.username || "云").slice(0, 1)}</span></div>
            <div className="preference-grid-v130">
              <section><div className="setting-group-title"><SlidersHorizontal /><span><strong>界面布局</strong><small>立即生效并自动保存</small></span></div><label><span>信息密度</span><select value={preferences.layout_density} onChange={(event) => updatePreference("layout_density", event.target.value as UserPreferences["layout_density"])}><option value="comfortable">舒适</option><option value="compact">紧凑</option></select></label><label><span>侧边栏</span><select value={preferences.sidebar_mode} onChange={(event) => updatePreference("sidebar_mode", event.target.value as UserPreferences["sidebar_mode"])}><option value="expanded">完整显示</option><option value="compact">仅图标</option></select></label><label><span>主题</span><select value={preferences.theme} onChange={(event) => updatePreference("theme", event.target.value as UserPreferences["theme"])}><option value="light">浅色</option><option value="dark">深色</option><option value="system">跟随系统</option></select></label><label><span>默认首页</span><select value={preferences.default_page} onChange={(event) => updatePreference("default_page", event.target.value as NavKey)}><option value="agent">智能创作</option><option value="production">生产工作台</option><option value="templates">模板</option><option value="publishing">账号发布</option><option value="data">运营数据</option></select></label><label className="toggle-setting"><span><strong>减少动态效果</strong><small>关闭页面切换和结果出现动效</small></span><input type="checkbox" checked={preferences.reduce_motion} onChange={(event) => updatePreference("reduce_motion", event.target.checked)} /></label></section>
              <section><div className="setting-group-title"><Brain /><span><strong>智能创作</strong><small>决定默认输出方式</small></span></div><label><span>回复详细程度</span><select value={preferences.agent_response_style} onChange={(event) => updatePreference("agent_response_style", event.target.value as UserPreferences["agent_response_style"])}><option value="concise">简洁结论</option><option value="balanced">平衡</option><option value="detailed">详细分析</option></select></label><label><span>默认平台</span><select value={preferences.default_platform} onChange={(event) => updatePreference("default_platform", event.target.value as UserPreferences["default_platform"])}><option value="douyin">抖音</option><option value="xiaohongshu">小红书</option><option value="wechat">视频号</option></select></label><label className="toggle-setting"><span><strong>自动提取长期记忆</strong><small>仅保存稳定偏好和明确要求</small></span><input type="checkbox" checked={preferences.auto_memory} onChange={(event) => updatePreference("auto_memory", event.target.checked)} /></label><label className="toggle-setting"><span><strong>默认打开结果区</strong><small>宽屏时在右侧显示创作产物</small></span><input type="checkbox" checked={preferences.artifact_panel_default} onChange={(event) => updatePreference("artifact_panel_default", event.target.checked)} /></label><label className="toggle-setting"><span><strong>显示高级详情</strong><small>普通情况建议保持关闭</small></span><input type="checkbox" checked={preferences.show_advanced_details} onChange={(event) => updatePreference("show_advanced_details", event.target.checked)} /></label></section>
            </div>
            <section className="settings-subsection memory-section-v130"><div className="section-head"><div><h2>我的长期记忆</h2><p>可纠正、置顶或删除；个人记忆按账号隔离。</p></div><span className="result-badge">{memories.length} 条</span></div><div className="memory-create"><input value={newMemory} onChange={(event) => setNewMemory(event.target.value)} placeholder="例如：文案先给可直接拍的成稿" onKeyDown={(event) => event.key === "Enter" && saveMemory()} /><AsyncButton className="button primary" busy={busy === "memory"} disabled={!newMemory.trim()} onClick={saveMemory}><Plus />记住</AsyncButton></div>{memories.length ? <div className="memory-list-v130">{memories.map((memory) => <article key={memory.id}><span><Brain /></span><div><p>{memory.content}</p><small>{memory.scope === "project" ? "项目共享" : "仅当前账号"}{memory.pinned ? "，已置顶" : ""}</small></div><button className={`button tiny ${memory.pinned ? "subtle" : ""}`} onClick={() => togglePin(memory)}>{memory.pinned ? "取消置顶" : "置顶"}</button><button className="icon-button" onClick={() => setMemoryEditor({ ...memory })} aria-label="纠正记忆"><PencilSimple /></button>{memory.scope !== "project" || isAdmin ? <button className="icon-button danger-ghost" onClick={() => setDeleteMemory(memory)} aria-label="删除记忆"><Trash /></button> : null}</article>)}</div> : <EmptyState compact icon={<Brain />} title="还没有长期记忆" description="在这里添加，或在对话中明确说“请记住”。" />}</section>
          </div>}

          {tab === "employees" && isAdmin && <div className="settings-view"><AdminUsers /></div>}

          {tab === "model" && <div className="settings-view"><div className="settings-view-head"><div><h2>智能创作模型</h2><p>用户只需要知道当前是否可用。</p></div><i className={`state-tag ${settings.llm_api_key_set && settings.llm_model ? "published" : "draft"}`}>{settings.llm_api_key_set && settings.llm_model ? "可用" : "未配置"}</i></div>{isAdmin ? <section className="settings-form-card"><div className="two-fields"><label className="field"><span>兼容接口地址</span><input value={settings.llm_api_base || ""} onChange={(event) => setSettings((current: any) => ({ ...current, llm_api_base: event.target.value }))} placeholder="https://.../v1" /></label><label className="field"><span>模型名称</span><input value={settings.llm_model || ""} onChange={(event) => setSettings((current: any) => ({ ...current, llm_model: event.target.value }))} placeholder="模型 ID" /></label></div><label className="field"><span>新密钥，留空不修改</span><div className="input-with-icon"><Key /><input type="password" value={keyInput} onChange={(event) => setKeyInput(event.target.value)} autoComplete="new-password" /></div></label><label className="field"><span>Pexels API Key（可选，用于在线竖屏素材）</span><div className="input-with-icon"><Key /><input type="password" value={pexelsInput} onChange={(event) => setPexelsInput(event.target.value)} placeholder={settings.pexels_api_key_set ? "已配置，留空不修改" : "粘贴 Pexels API Key"} autoComplete="new-password" /></div></label><AsyncButton className="button primary" busy={busy === "model"} busyLabel="正在保存" onClick={saveModel}>保存模型设置</AsyncButton><details><summary>查看技术说明</summary><p>系统使用 OpenAI 兼容接口。上游不支持真实流式输出时，系统状态会明确提示，不会模拟逐字输出。</p></details></section> : <div className="notice neutral"><Lock />模型由管理员维护。当前状态：{settings.llm_api_key_set && settings.llm_model ? "可直接使用" : "暂不可用，请联系管理员"}。</div>}</div>}

          {tab === "voices" && <div className="settings-view"><div className="settings-view-head"><div><h2>声音</h2><p>只把真实可用的声音提供给生产工作台。</p></div>{isAdmin && <button className="button" onClick={() => loadVoiceStatus().then(() => notify("声音状态已刷新"))}><ArrowClockwise />重新检测</button>}</div><div className="voice-engine-grid-v130"><EngineCard icon={<SpeakerHigh />} name="系统可靠声音" message="本机开箱可用，适合预览和批量配音。" state="可用" ok /><EngineCard icon={<Cpu />} name="VoxCPM2 本地克隆" message={isAdmin ? voiceEngines.local?.message || "尚未完成检测" : "管理员配置后会自动出现在声音列表"} state={voiceEngines.local?.ok ? "可用" : isAdmin ? "待检查" : "按需配置"} ok={Boolean(voiceEngines.local?.ok)} /><EngineCard icon={<Cloud />} name="豆包云端声音复刻" message={isAdmin ? voiceEngines.doubao?.message || "需要配置云端权限" : "配置后无需高性能本机硬件"} state={voiceEngines.doubao?.configured || voiceEngines.doubao?.ok ? "已配置" : isAdmin ? "未配置" : "按需配置"} ok={Boolean(voiceEngines.doubao?.configured || voiceEngines.doubao?.ok)} /></div>{isAdmin ? <section className="settings-subsection"><AdminVoices /></section> : <div className="notice neutral"><Lock />上传、训练和故障详情由管理员处理。</div>}</div>}

          {tab === "projects" && <div className="settings-view"><div className="settings-view-head"><div><h2>素材项目</h2><p>项目可按品牌、门店或客户拆分；切换后素材、音乐、成片和草稿会使用对应空间。</p></div>{isAdmin && <button className="button primary" onClick={() => { setProjectForm({ name: "", library_root: "" }); setProjectEditor(true); }}><Plus />新建项目</button>}</div><div className="project-grid-v130">{(projects.projects || []).map((project: any) => <article className={projects.active_project_id === project.id ? "active" : ""} key={project.id}><span><HardDrives /></span><div><strong>{project.name}</strong><small>{project.account_count ? `已关联 ${project.account_count} 个运营账号` : projects.active_project_id === project.id ? "当前项目" : "独立素材空间"}</small></div><div className="project-card-actions">{projects.active_project_id === project.id ? <i className="state-tag published"><CheckCircle />使用中</i> : <button className="button tiny" disabled={busy === `project-${project.id}`} onClick={() => switchProject(project.id)}>切换</button>}{isAdmin && <><button className="icon-button" onClick={() => { setProjectForm({ name: project.name, library_root: project.library_root || "" }); setProjectRename(project); }} disabled={Boolean(busy)} aria-label={`编辑${project.name}`} title="重命名项目"><PencilSimple /></button><button className="icon-button danger-ghost" disabled={Boolean(busy) || Boolean(project.account_count) || project.can_delete === false} onClick={() => setProjectDelete(project)} aria-label={`删除${project.name}`} title={project.account_count ? "仍有关联运营账号，不能删除" : project.can_delete === false ? "至少保留一个项目" : "删除项目"}><Trash /></button></>}</div>{isAdmin && project.library_root && <details><summary>查看目录</summary><p>{project.library_root}</p></details>}</article>)}</div><div className="project-actions"><button className="button" onClick={openProject}><FolderOpen />打开当前素材目录</button><button className="button" onClick={loadProjects}><ArrowClockwise />刷新项目</button></div></div>}

          {tab === "backups" && <div className="settings-view"><div className="settings-view-head"><div><h2>媒体库备份</h2><p>备份素材文件和大小，并校验内容是否完整；恢复时合并文件，并先自动保留当前版本。</p></div><AsyncButton className="button primary" busy={busy === "media-backup"} busyLabel="正在打包" onClick={createMediaBackup}><HardDrives />创建备份</AsyncButton></div><div className="media-backup-summary"><div><strong>{mediaBackups.items?.length || 0} 个备份包</strong><small>{mediaBackups.root || "备份目录由服务器维护"}</small></div><button className="button" onClick={loadMediaBackups}><ArrowClockwise />刷新</button></div><div className="media-backup-list">{!mediaBackups.items?.length ? <EmptyState icon={<HardDrives />} title="还没有媒体备份" description="点击创建备份，系统会为每个文件生成完整性校验清单。" compact /> : mediaBackups.items.map((item: any) => <article key={item.name}><div><strong>{item.name}</strong><small>{item.created_at || ""} · {item.file_count || 0} 个文件 · {Math.round((item.bytes || 0) / 1024 / 1024 * 10) / 10}MB</small></div><div className="sv-actions"><AsyncButton className="button tiny" busy={busy === `verify-${item.name}`} onClick={() => verifyMediaBackup(item.name)}>校验</AsyncButton><a className="button tiny" href={`/api/media-backups/${encodeURIComponent(item.name)}/download`}><Cloud />下载</a><AsyncButton className="button tiny primary" busy={busy === `restore-${item.name}`} onClick={() => restoreMediaBackup(item.name)}>恢复</AsyncButton></div></article>)}</div><p className="field-hint">恢复不会删除素材库中新增加的素材；会先把当前素材库备份一份。只保留最近 3 份自动备份。</p></div>}

          {tab === "knowledge" && <div className="settings-view"><div className="settings-view-head"><div><h2>业务知识库</h2><p>从允许范围只读同步，不修改 Obsidian 原文件。</p></div><i className="state-tag published">只读</i></div>{isAdmin ? <><div className="knowledge-summary-v130"><Database /><div><strong>{knowledge?.document_count || 0} 篇已索引</strong><p>{knowledge?.last_sync_at ? `最近同步：${new Date(knowledge.last_sync_at).toLocaleString("zh-CN")}` : "尚未完成同步"}</p></div><AsyncButton className="button primary" busy={busy === "knowledge"} busyLabel="正在同步" onClick={syncKnowledge}><ArrowClockwise />增量同步</AsyncButton></div><details className="settings-details"><summary>查看包含与排除范围</summary><div className="scope-list"><div><strong>包含</strong>{(knowledge?.included || []).map((item: string) => <span key={item}>{item}</span>)}</div><div><strong>排除</strong>{(knowledge?.excluded || []).map((item: string) => <span key={item}>{item}</span>)}</div></div></details></> : <div className="notice neutral"><Lock />知识来源和同步范围由管理员维护。智能创作会自动使用已授权内容。</div>}</div>}

          {tab === "system" && <div className="settings-view"><div className="settings-view-head"><div><h2>系统状态</h2><p>先看结论，逐项检测和内部能力按需展开。</p></div><button className="button" onClick={() => get<any>("/api/startup-check").then((value) => { setStartup(value); notify("系统状态已刷新"); })}><ArrowClockwise />重新检测</button></div><div className="system-result-v130"><span className={startup.required_ok === false ? "warn" : "ok"}>{startup.required_ok === false ? <WarningCircle /> : <CheckCircle />}</span><div><strong>{startup.required_ok === false ? "有必要项目需要处理" : "工作台可以正常使用"}</strong><p>{passedChecks}/{(startup.checks || []).length} 项通过，其余为可选能力或管理员提醒。</p></div></div><details className="settings-details"><summary>查看检测详情</summary><div className="system-check-list">{(startup.checks || []).map((item: any) => <article key={item.key}><span className={item.status}>{item.status === "pass" ? <CheckCircle /> : <WarningCircle />}</span><div><strong>{item.label}</strong><small>{item.message}</small></div><i className={`state-tag ${item.status === "pass" ? "published" : "draft"}`}>{item.status === "pass" ? "可用" : item.required ? "需处理" : "可选"}</i></article>)}</div></details>{isAdmin && <details className="settings-details"><summary>内部能力注册表</summary><div className="registry-grid">{skills.map((skill) => <article key={skill.key}><div><strong>{skill.name}</strong><i className={`state-tag ${skill.enabled ? "published" : "draft"}`}>{skill.enabled ? "启用" : "仅参考"}</i></div><p>{skill.description}</p><small>{skill.license} · {String(skill.source_ref || "").slice(0, 12)}</small></article>)}</div></details>}</div>}
        </>}
      </section>
    </div>

    {memoryEditor && <Modal title="纠正长期记忆" onClose={() => setMemoryEditor(null)} footer={<><button className="button" onClick={() => setMemoryEditor(null)}>取消</button><AsyncButton className="button primary" busy={busy === "memory"} disabled={!String(memoryEditor.content || "").trim()} onClick={saveMemory}>保存修改</AsyncButton></>}><label className="field"><span>记忆内容</span><textarea autoFocus value={memoryEditor.content || ""} onChange={(event) => setMemoryEditor({ ...memoryEditor, content: event.target.value })} /></label></Modal>}
    {projectEditor && <Modal title="新建素材项目" onClose={() => setProjectEditor(false)} footer={<><button className="button" onClick={() => setProjectEditor(false)}>取消</button><AsyncButton className="button primary" busy={busy === "project-create"} disabled={!projectForm.name.trim()} onClick={createProject}>创建项目</AsyncButton></>}><label className="field"><span>项目名称</span><input autoFocus value={projectForm.name} onChange={(event) => setProjectForm((current) => ({ ...current, name: event.target.value }))} placeholder="例如：比巴客夏季内容" /></label><label className="field"><span>素材根目录，可留空</span><input value={projectForm.library_root} onChange={(event) => setProjectForm((current) => ({ ...current, library_root: event.target.value }))} placeholder="留空则使用系统默认目录" /></label></Modal>}
    {projectRename && <Modal title="重命名素材项目" onClose={() => setProjectRename(null)} footer={<><button className="button" onClick={() => setProjectRename(null)}>取消</button><AsyncButton className="button primary" busy={busy === "project-rename"} disabled={!projectForm.name.trim() || projectForm.name.trim() === projectRename.name} onClick={renameProject}>保存名称</AsyncButton></>}><label className="field"><span>项目名称</span><input autoFocus value={projectForm.name} onChange={(event) => setProjectForm((current) => ({ ...current, name: event.target.value }))} /></label><p className="field-hint">只修改显示名称，现有素材目录和运营账号关联不会改变。</p></Modal>}
    <ConfirmDelete open={Boolean(deleteMemory)} itemName={String(deleteMemory?.content || "").slice(0, 28)} subject="记忆" onClose={() => setDeleteMemory(null)} onConfirm={removeMemory} busy={busy === "delete-memory"} />
    <ConfirmDelete open={Boolean(projectDelete)} itemName={String(projectDelete?.name || "")} subject="素材项目" onClose={() => setProjectDelete(null)} onConfirm={removeProject} busy={busy === "project-delete"} />
  </div>;
}

function EngineCard({ icon, name, message, state, ok }: { icon: React.ReactNode; name: string; message: string; state: string; ok: boolean }) {
  return <article><span>{icon}</span><div><strong>{name}</strong><p>{message}</p></div><i className={`state-tag ${ok ? "published" : "draft"}`}>{state}</i></article>;
}
