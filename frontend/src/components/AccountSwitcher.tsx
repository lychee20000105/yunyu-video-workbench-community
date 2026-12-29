import { useEffect, useState } from "react";
import { Archive, ArrowCounterClockwise, Check, CheckCircle, PencilSimple, Plus, Trash, UserSwitch, X } from "@phosphor-icons/react";
import { Modal } from "./Modal";
import { AsyncButton, useToast } from "./ui";
import { del, get, patch, post } from "../api";
import type { OperatingAccount } from "../types";

type ProjectOption = { id: string; name: string; account_count?: number; can_delete?: boolean };

export function AccountSwitcher({
  accounts,
  active,
  canManageProjects = false,
  createRequest = 0,
  onChange,
  onCreated,
  onArchived,
}: {
  accounts: OperatingAccount[];
  active: OperatingAccount | null;
  canManageProjects?: boolean;
  createRequest?: number;
  onChange: (id: string) => void;
  onCreated: (account: OperatingAccount) => void;
  onArchived: (account: OperatingAccount) => void;
}) {
  const { notify } = useToast();
  const [createOpen, setCreateOpen] = useState(false);
  useEffect(() => { if (createRequest > 0) setCreateOpen(true); }, [createRequest]);
  const [saving, setSaving] = useState(false);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [projectsLoading, setProjectsLoading] = useState(false);
  const [projectsError, setProjectsError] = useState("");
  const [projectToolsOpen, setProjectToolsOpen] = useState(false);
  const [projectAddOpen, setProjectAddOpen] = useState(false);
  const [projectAddName, setProjectAddName] = useState("");
  const [projectEditingId, setProjectEditingId] = useState("");
  const [projectEditName, setProjectEditName] = useState("");
  const [projectDeleteId, setProjectDeleteId] = useState("");
  const [projectBusy, setProjectBusy] = useState("");
  const [form, setForm] = useState({ name: "", project_id: "", platform: "douyin", visibility: "private" });
  const applyProjectResult = (result: { projects?: ProjectOption[]; active_project_id?: string }) => {
    const available = (result.projects || []).filter((project) => project.id && project.name);
    setProjects(available);
    const fallback = available.find((project) => project.id === result.active_project_id) || available[0];
    setForm((current) => ({
      ...current,
      project_id: available.some((project) => project.id === current.project_id)
        ? current.project_id
        : fallback?.id || "",
    }));
    return available;
  };
  useEffect(() => {
    if (!createOpen) return;
    let cancelled = false;
    setProjectsLoading(true);
    setProjectsError("");
    setProjectToolsOpen(false);
    setProjectAddOpen(false);
    setProjectEditingId("");
    setProjectDeleteId("");
    get<{ projects?: ProjectOption[]; active_project_id?: string }>("/api/projects")
      .then((result) => {
        if (cancelled) return;
        const available = (result.projects || []).filter((project) => project.id && project.name);
        setProjects(available);
        const defaultProject = available.find((project) => project.id === result.active_project_id) || available[0];
        setForm((current) => ({ ...current, project_id: defaultProject?.id || "" }));
      })
      .catch((error) => {
        if (cancelled) return;
        setProjects([]);
        setProjectsError(error instanceof Error ? error.message : "项目列表加载失败，请稍后重试");
      })
      .finally(() => { if (!cancelled) setProjectsLoading(false); });
    return () => { cancelled = true; };
  }, [createOpen]);
  const createProject = async () => {
    const name = projectAddName.trim();
    if (!name) return;
    setProjectBusy("create");
    try {
      const result = await post<{ projects?: ProjectOption[]; created_project?: ProjectOption }>("/api/projects", { name });
      applyProjectResult(result);
      if (result.created_project?.id) {
        setForm((current) => ({ ...current, project_id: result.created_project!.id }));
      }
      setProjectAddName("");
      setProjectAddOpen(false);
      notify("商家项目已创建并选中");
    } catch (error) {
      notify(error instanceof Error ? error.message : "项目创建失败", "error");
    } finally { setProjectBusy(""); }
  };
  const renameProject = async (project: ProjectOption) => {
    const name = projectEditName.trim();
    if (!name || name === project.name) {
      setProjectEditingId("");
      return;
    }
    setProjectBusy(`rename-${project.id}`);
    try {
      const result = await patch<{ projects?: ProjectOption[] }>(`/api/projects/${encodeURIComponent(project.id)}`, { name });
      applyProjectResult(result);
      setProjectEditingId("");
      notify("项目名称已更新");
    } catch (error) {
      notify(error instanceof Error ? error.message : "项目名称更新失败", "error");
    } finally { setProjectBusy(""); }
  };
  const removeProject = async (project: ProjectOption) => {
    setProjectBusy(`delete-${project.id}`);
    try {
      const result = await del<{ projects?: ProjectOption[] }>(`/api/projects/${encodeURIComponent(project.id)}`);
      applyProjectResult(result);
      setProjectDeleteId("");
      notify("项目已从列表移除，原有素材目录仍保留");
    } catch (error) {
      notify(error instanceof Error ? error.message : "项目删除失败", "error");
    } finally { setProjectBusy(""); }
  };
  const create = async () => {
    if (!form.name.trim() || !form.project_id) return;
    setSaving(true);
    try {
      const account = await post<OperatingAccount>("/api/accounts", form);
      onCreated(account);
      setCreateOpen(false);
      setForm({ name: "", project_id: projects[0]?.id || "", platform: "douyin", visibility: "private" });
      notify("运营账号已创建。下一步填写账号资料，再绑定抖音、小红书、快手和视频号");
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建账号失败", "error");
    } finally { setSaving(false); }
  };
  const platformName = (platform?: string) => ({ douyin: "抖音", xiaohongshu: "小红书", wechat: "视频号", shipinhao: "视频号", kuaishou: "快手" }[platform || ""] || platform || "未设平台");
  const accountLabel = (account: OperatingAccount) => {
    const project = account.merchant_name || account.merchant_project_code || "未设项目";
    const owner = account.owner_display_name ? ` · ${account.owner_display_name}` : "";
    return `${account.name} · ${project} · ${platformName(account.platform)}${owner}`;
  };
  const accountSelectLabel = (account: OperatingAccount) => {
    const duplicates = activeAccounts.filter((item) => item.name === account.name).length > 1;
    if (!duplicates) {
      const label = account.name.trim();
      return Array.from(label).length > 12 ? `${Array.from(label).slice(0, 11).join("")}…` : label;
    }
    const owner = account.owner_display_name?.split(" · ").pop();
    return owner || `${platformName(account.platform)}账号`;
  };
  const activeAccounts = accounts.filter((account) => account.status !== "archived");
  const archivedAccounts = accounts.filter((account) => account.status === "archived");
  const archive = async (account: OperatingAccount, archived: boolean) => {
    setArchiveBusy(true);
    try {
      const saved = await post<OperatingAccount>(`/api/accounts/${encodeURIComponent(account.id)}/archive`, { archived });
      onArchived(saved);
      notify(archived ? "账号已归档，历史内容仍然保留" : "账号已恢复，可以继续使用");
    } catch (error) {
      notify(error instanceof Error ? error.message : "账号状态更新失败", "error");
    } finally { setArchiveBusy(false); }
  };
  return <>
    <section className="account-switcher" aria-label="当前运营账号">
      <div className="account-switcher-label"><UserSwitch /><span>当前运营账号</span></div>
      <div className="account-switcher-row">
        <select aria-label="切换运营账号" title={active ? accountLabel(active) : undefined} value={active?.id || ""} onChange={(event) => onChange(event.target.value)}>
          {!activeAccounts.length && <option value="">还没有可用账号</option>}
          {activeAccounts.map((account) => <option key={account.id} value={account.id}>{accountSelectLabel(account)}</option>)}
        </select>
        <button className="button account-create-button" onClick={() => setCreateOpen(true)} aria-label="新建运营账号" title="新建运营账号"><Plus />新建</button>
      </div>
      {active && <p className="account-switcher-status"><CheckCircle />{active.intake?.status === "completed" ? "账号资料已完整，可以创作" : "账号资料未完整，先补齐再创作"}</p>}
      {active && <button className="account-archive-action" disabled={archiveBusy} onClick={() => archive(active, true)}><Archive />归档当前账号</button>}
      {archivedAccounts.length > 0 && <>
        <button className="account-archive-action" onClick={() => setShowArchived((value) => !value)}><Archive />{showArchived ? "收起已归档账号" : `已归档账号 ${archivedAccounts.length} 个`}</button>
        {showArchived && <div className="archived-account-list">{archivedAccounts.map((account) => <div key={account.id}><span title={accountLabel(account)}>{accountLabel(account)}</span><button className="icon-button" disabled={archiveBusy} onClick={() => archive(account, false)} aria-label={`恢复${account.name}`} title="恢复账号"><ArrowCounterClockwise /></button></div>)}</div>}
      </>}
    </section>
    {createOpen && <Modal title="新建运营账号" onClose={() => setCreateOpen(false)} footer={<><button className="button" onClick={() => setCreateOpen(false)}>取消</button><AsyncButton className="button primary" busy={saving} disabled={!form.name.trim() || !form.project_id || projectsLoading || Boolean(projectsError)} onClick={create}>创建运营账号</AsyncButton></>}>
      <p className="modal-intro">运营账号是一个内容主体，例如一个品牌、商家或个人栏目。先取一个你认得出的名字，创建后再填写账号资料，并绑定抖音、小红书、快手和视频号账号。</p>
      <label className="field"><span>账号名称</span><input autoFocus value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="例如：云屿婚礼纪实" /></label>
      <div className="field project-select-field">
        <div className="project-select-head">
          <span>所属商家项目</span>
          {canManageProjects && <button type="button" className="project-manage-toggle" aria-expanded={projectToolsOpen} onClick={() => setProjectToolsOpen((value) => !value)}>{projectToolsOpen ? "收起管理" : "管理项目"}</button>}
        </div>
        <select aria-label="所属商家项目" value={form.project_id} disabled={projectsLoading || Boolean(projectsError) || !projects.length} onChange={(event) => setForm({ ...form, project_id: event.target.value })}>
          <option value="">{projectsLoading ? "正在加载项目..." : projectsError ? "项目加载失败" : "请选择项目"}</option>
          {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
        </select>
      </div>
      {canManageProjects && projectToolsOpen && <section className="project-manager-inline" aria-label="商家项目管理">
        <header><div><strong>管理商家项目</strong><small>项目可按品牌、门店或客户拆分。</small></div><span>{projects.length} 个</span></header>
        <div className="project-manager-list">
          {projects.map((project) => <article key={project.id} className={`${form.project_id === project.id ? "selected" : ""} ${projectEditingId === project.id ? "editing" : ""}`.trim()}>
            {projectEditingId === project.id
              ? <form className="project-inline-form" onSubmit={(event) => { event.preventDefault(); void renameProject(project); }}>
                  <input autoFocus aria-label={`重命名${project.name}`} value={projectEditName} onChange={(event) => setProjectEditName(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") setProjectEditingId(""); }} />
                  <button type="submit" className="icon-button" disabled={!projectEditName.trim() || Boolean(projectBusy)} aria-label="保存项目名称"><Check /></button>
                  <button type="button" className="icon-button" onClick={() => setProjectEditingId("")} aria-label="取消重命名"><X /></button>
                </form>
              : <div className="project-manager-name"><strong>{project.name}</strong><small>{project.account_count ? `已关联 ${project.account_count} 个运营账号` : "未关联运营账号"}</small></div>}
            {projectEditingId !== project.id && <>
              <button type="button" className="icon-button" disabled={Boolean(projectBusy)} onClick={() => { setProjectEditingId(project.id); setProjectEditName(project.name); setProjectDeleteId(""); }} aria-label={`编辑${project.name}`} title="重命名项目"><PencilSimple /></button>
              <button type="button" className="icon-button danger-ghost" disabled={Boolean(projectBusy) || Boolean(project.account_count) || project.can_delete === false} onClick={() => { setProjectDeleteId(project.id); setProjectEditingId(""); }} aria-label={`删除${project.name}`} title={project.account_count ? "仍有关联运营账号，不能删除" : project.can_delete === false ? "至少保留一个项目" : "删除项目"}><Trash /></button>
            </>}
          </article>)}
        </div>
        {projectDeleteId && (() => {
          const project = projects.find((item) => item.id === projectDeleteId);
          return project ? <div className="project-delete-confirm" role="alert">
            <div><strong>从项目列表移除“{project.name}”？</strong><small>只移除项目选项，已有素材目录不会删除。</small></div>
            <div><button type="button" className="button tiny" onClick={() => setProjectDeleteId("")}>取消</button><AsyncButton type="button" className="button tiny danger" busy={projectBusy === `delete-${project.id}`} onClick={() => removeProject(project)}>确认删除</AsyncButton></div>
          </div> : null;
        })()}
        {projectAddOpen
          ? <form className="project-inline-form project-add-form" onSubmit={(event) => { event.preventDefault(); void createProject(); }}><input autoFocus aria-label="新项目名称" value={projectAddName} onChange={(event) => setProjectAddName(event.target.value)} placeholder="输入新的商家项目名称" /><button type="submit" className="button tiny primary" disabled={!projectAddName.trim() || Boolean(projectBusy)}><Plus />添加</button><button type="button" className="icon-button" onClick={() => { setProjectAddOpen(false); setProjectAddName(""); }} aria-label="取消新增项目"><X /></button></form>
          : <button type="button" className="button tiny project-add-toggle" onClick={() => { setProjectAddOpen(true); setProjectDeleteId(""); }}><Plus />新增项目</button>}
      </section>}
      {projectsError ? <p className="field-hint error-text">{projectsError}。关闭后重新打开可重试。</p> : !projectsLoading && !projects.length ? <p className="field-hint">还没有可用的商家项目，请管理员先在设置中创建项目。</p> : null}
      <div className="two-fields"><label className="field"><span>内容参考平台</span><select value={form.platform} onChange={(event) => setForm({ ...form, platform: event.target.value })}><option value="douyin">抖音</option><option value="xiaohongshu">小红书</option><option value="wechat">视频号</option><option value="kuaishou">快手</option></select></label><label className="field"><span>账号可见范围</span><select value={form.visibility} onChange={(event) => setForm({ ...form, visibility: event.target.value })}><option value="private">仅我可见</option><option value="team">团队共享</option></select></label></div>
    </Modal>}
  </>;
}
