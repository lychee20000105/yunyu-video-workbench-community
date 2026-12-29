import { useEffect, useMemo, useState } from "react";
import {
  Archive, ArrowCounterClockwise, ArrowRight, Browser, Check, CheckCircle, ClipboardText,
  Clock, Copy, Funnel, Globe, ListBullets, LockKey, MagnifyingGlass, Pause, PencilSimple,
  Play, Plus, Pulse, ShieldCheck, Trash, UserCircle, Warning, XCircle,
} from "@phosphor-icons/react";
import { motion } from "motion/react";
import { get, post } from "../api";
import { ConfirmDelete, EmptyState, Skeleton, useToast } from "../components/ui";
import { Modal } from "../components/Modal";

const emptyAccount = { platform: "douyin", name: "", homepage: "", notes: "", scope: "personal" };
const emptyPost = {
  title: "", caption: "", video_file: "", platforms: ["douyin"], account_ids: [] as string[],
  scheduled_at: "", status: "draft",
};
const emptyBrowserProfile = {
  proxyProtocol: "direct", proxyHost: "", proxyPort: "", proxyBypassRules: "<-loopback>",
  proxyUsername: "", proxyPassword: "", proxyRules: "", environmentProfile: "strict",
};

const platformLabels: Record<string, string> = {
  douyin: "抖音", shipinhao: "视频号", xiaohongshu: "小红书", kuaishou: "快手",
};

const jobLabels: Record<string, string> = {
  draft: "草稿", ready: "待确认", queued: "已排期", running: "执行中",
  needs_manual: "待人工发布", partially_succeeded: "部分完成", succeeded: "已完成",
  paused: "已暂停", failed: "失败", cancelled: "已取消", archived: "已归档",
};

const targetLabels: Record<string, string> = {
  pending: "等待中", preflight: "预检查", waiting_schedule: "等待排期",
  ready_manual: "待人工发布", uploading: "上传中", publishing: "发布中",
  verifying: "核验中", published: "已发布", retry_wait: "等待重试",
  failed: "失败", cancelled: "已取消",
};

function browserProfileInputs(profile: any = {}) {
  if (profile.proxyProtocol && profile.proxyProtocol !== "direct") {
    return { ...emptyBrowserProfile, ...profile, proxyPassword: "" };
  }
  if (!profile.proxyRules) return { ...emptyBrowserProfile, ...profile, proxyPassword: "" };
  try {
    const url = new URL(profile.proxyRules);
    return {
      ...emptyBrowserProfile, ...profile, proxyProtocol: url.protocol.replace(":", ""),
      proxyHost: url.hostname, proxyPort: url.port, proxyPassword: "",
    };
  } catch {
    return { ...emptyBrowserProfile, ...profile, proxyRules: profile.proxyRules, proxyPassword: "" };
  }
}

function formatTime(value: string) {
  if (!value) return "未设置";
  return value.replace("T", " ").replace(/\.\d+([+-]\d\d:\d\d|Z)?$/, "").slice(0, 19);
}

function accountRisk(account: any) {
  if (account.environment_risk_level === "high" || account.ip_health === "mismatch") return "high";
  if (account.environment_risk_level === "medium" || account.ip_binding_mode === "none") return "medium";
  return "low";
}

function accountLogin(account: any, profile: any) {
  if (account.login_status && account.login_status !== "unknown") return account.login_status;
  return profile?.lastOpenedAt ? "needs_confirm" : "unknown";
}

function tagClass(value: string) {
  if (["published", "succeeded", "logged_in", "healthy", "low"].includes(value)) return "published";
  if (["failed", "high", "logged_out", "expired", "mismatch"].includes(value)) return "failed";
  if (["needs_manual", "queued", "ready_manual", "medium", "needs_confirm"].includes(value)) return "warn";
  return "draft";
}

export function PublishingPage({ accountId, accountName, intakeReady, onCompleteIntake, isAdmin }: { accountId: string; accountName: string; intakeReady: boolean; onCompleteIntake: () => void; isAdmin: boolean }) {
  const { notify } = useToast();
  const [data, setData] = useState<any>({ platforms: [], accounts: [], posts: [], video_options: [] });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [workerHealth, setWorkerHealth] = useState<any>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [accountForm, setAccountForm] = useState<any>(emptyAccount);
  const [postForm, setPostForm] = useState<any>(emptyPost);
  const [composeStep, setComposeStep] = useState<1 | 2 | 3>(1);
  const [accountModal, setAccountModal] = useState(false);
  const [browserAccount, setBrowserAccount] = useState<any>(null);
  const [browserProfile, setBrowserProfile] = useState<any>(emptyBrowserProfile);
  const [browserProfiles, setBrowserProfiles] = useState<Record<string, any>>({});
  const [deleteAccount, setDeleteAccount] = useState<any>(null);
  const [clearBrowserAccount, setClearBrowserAccount] = useState<any>(null);
  const [auditReport, setAuditReport] = useState<any>(null);
  const [detailAccount, setDetailAccount] = useState<any>(null);
  const [selectedJob, setSelectedJob] = useState<any>(null);
  const [jobEvents, setJobEvents] = useState<any[]>([]);
  const [busy, setBusy] = useState("");
  const [accountPlatform, setAccountPlatform] = useState("all");
  const [accountSearch, setAccountSearch] = useState("");
  const [accountRiskFilter, setAccountRiskFilter] = useState("all");
  const [accountLoginFilter, setAccountLoginFilter] = useState("all");
  const [jobFilter, setJobFilter] = useState("all");
  const accountQuery = accountId ? `?account_id=${encodeURIComponent(accountId)}` : "";

  const platformMap = useMemo(
    () => Object.fromEntries((data.platforms || []).map((item: any) => [item.id, item])),
    [data.platforms],
  );
  const publishingRole = data.publishing_role || (isAdmin ? "admin" : "operator");
  const canManageAccounts = ["admin", "operator"].includes(publishingRole);
  const canPrepareContent = ["admin", "operator", "editor"].includes(publishingRole);
  const canOperateQueue = ["admin", "operator"].includes(publishingRole);
  const desktopSupported = Boolean(window.YunyuClient?.openAccountBrowser);
  const matchingAccounts = useMemo(
    () => (data.accounts || []).filter((account: any) => postForm.platforms.includes(account.platform)),
    [data.accounts, postForm.platforms],
  );
  const filteredAccounts = useMemo(() => (data.accounts || []).filter((account: any) => {
    const profile = browserProfiles[account.id];
    const search = accountSearch.trim().toLowerCase();
    const matchesPlatform = accountPlatform === "all" || account.platform === accountPlatform;
    const matchesSearch = !search || `${account.name} ${account.notes} ${account.egress_ip}`.toLowerCase().includes(search);
    const matchesRisk = accountRiskFilter === "all" || accountRisk(account) === accountRiskFilter;
    const login = accountLogin(account, profile);
    const matchesLogin = accountLoginFilter === "all" || login === accountLoginFilter;
    return matchesPlatform && matchesSearch && matchesRisk && matchesLogin;
  }), [accountPlatform, accountLoginFilter, accountRiskFilter, accountSearch, browserProfiles, data.accounts]);
  const filteredPosts = useMemo(
    () => (data.posts || []).filter((item: any) => jobFilter === "all" || (item.job_status || item.status) === jobFilter),
    [data.posts, jobFilter],
  );
  const accountById = useMemo(
    () => Object.fromEntries((data.accounts || []).map((item: any) => [item.id, item])),
    [data.accounts],
  );

  const load = async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const value = await get<any>(`${showArchived ? "/api/publishing/archived" : "/api/publishing"}${accountQuery}`);
      setData(value);
      setLoadError("");
      if (window.YunyuClient?.accountBrowserStatus && !showArchived) {
        const status = await window.YunyuClient.accountBrowserStatus((value.accounts || []).map((item: any) => item.id), accountId);
        const profiles = Array.isArray(status.profiles) ? status.profiles : [];
        setBrowserProfiles(Object.fromEntries(profiles.map((item: any) => [item.accountId, item])));
      }
    } catch (error: any) {
      setLoadError(error?.message || "发布数据加载失败");
      throw error;
    } finally {
      if (!quiet) setLoading(false);
    }
  };

  useEffect(() => {
    load().catch((error) => notify(error.message, "error"));
  }, [showArchived, accountId]);

  useEffect(() => {
    if (showArchived) return undefined;
    const timer = window.setInterval(() => load(true).catch(() => undefined), 5000);
    return () => window.clearInterval(timer);
  }, [showArchived, accountId]);

  useEffect(() => {
    if (!isAdmin || showArchived) return undefined;
    let disposed = false;
    const refresh = async () => {
      try {
        const health = await get<any>("/api/publishing/health");
        if (!disposed) setWorkerHealth(health);
      } catch {
        if (!disposed) setWorkerHealth(null);
      }
    };
    refresh();
    const timer = window.setInterval(refresh, 10000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [isAdmin, showArchived, accountId]);

  useEffect(() => {
    const saved = window.sessionStorage.getItem("yunyu-publish-draft");
    if (!saved) return;
    try {
      setPostForm((current: any) => ({ ...current, ...JSON.parse(saved) }));
      setComposeStep(1);
    } catch {
      // Ignore malformed local handoff.
    }
    window.sessionStorage.removeItem("yunyu-publish-draft");
  }, []);

  useEffect(() => {
    if (!selectedJob) return undefined;
    let disposed = false;
    const refresh = async () => {
      try {
        const query = accountId ? `?account_id=${encodeURIComponent(accountId)}` : "";
        const [detail, events] = await Promise.all([
          get<any>(`/api/publishing/jobs/${selectedJob.id}${query}`),
          get<any>(`/api/publishing/jobs/${selectedJob.id}/events${query}`),
        ]);
        if (!disposed) {
          setSelectedJob(detail.job);
          setJobEvents(events.events || []);
        }
      } catch {
        // Polling remains the fallback when the SSE endpoint is unavailable.
      }
    };
    refresh();
    const timer = window.setInterval(refresh, 2500);
    const stream = new EventSource(
      `/api/publishing/events?job_id=${encodeURIComponent(selectedJob.id)}${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ""}`,
    );
    ["worker.claimed", "worker.recovered", "job.needs_manual", "job.paused", "job.failed",
      "job.succeeded", "job.retry", "target.ready_manual", "target.published", "target.failed"]
      .forEach((eventName) => stream.addEventListener(eventName, refresh));
    stream.onerror = () => stream.close();
    return () => {
      disposed = true;
      window.clearInterval(timer);
      stream.close();
    };
  }, [selectedJob?.id, accountId]);

  const saveAccount = async () => {
    if (!accountForm.name.trim()) return;
    setBusy("account");
    try {
      await post("/api/publishing/accounts", { ...accountForm, operating_account_id: accountId });
      setAccountModal(false);
      setAccountForm(emptyAccount);
      await load();
      notify("发布账号已保存");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const accountAction = async (endpoint: string, account: any, message: string) => {
    setBusy(account.id);
    try {
      await post(`/api/publishing/accounts/${endpoint}`, {
        id: account.id, operating_account_id: accountId, archived: !showArchived,
      });
      await load();
      notify(message);
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const setLoginStatus = async (account: any, status: string) => {
    setBusy(`login-${account.id}`);
    try {
      await post(`/api/publishing/accounts/${account.id}/login-check`, {
        operating_account_id: accountId, status,
      });
      await load();
      setDetailAccount((current: any) => current?.id === account.id ? { ...current, login_status: status } : current);
      notify(status === "logged_in" ? "已记录为登录状态" : "已记录为未登录状态");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const syncProbe = async (account: any, egressIp: string, ok: boolean, error = "") => {
    await post(`/api/publishing/accounts/${account.id}/probe`, {
      operating_account_id: accountId, egress_ip: egressIp, ok, error,
    });
    await load();
  };

  const testAccountProxy = async (account: any, profile: any) => {
    if (!window.YunyuClient?.testAccountBrowserProxy) return;
    setBusy(`probe-${account.id}`);
    try {
      const result = await window.YunyuClient.testAccountBrowserProxy({
        accountId: account.id, operatingAccountId: accountId, platform: account.platform, ...profile,
      });
      if (result.profile) setBrowserProfiles((current) => ({ ...current, [account.id]: result.profile }));
      await syncProbe(account, result.egressIp || "", Boolean(result.ok), result.message || "");
      if (!result.ok) throw new Error(result.message || "代理测试失败");
      notify(`出口 IP：${result.egressIp}`);
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const bindIp = async (account: any, mode: "unique" | "none") => {
    setBusy(`bind-${account.id}`);
    try {
      await post(`/api/publishing/accounts/${account.id}/bind-ip`, {
        operating_account_id: accountId, mode, ip: account.egress_ip || "",
      });
      await load();
      notify(mode === "unique" ? "已绑定当前出口 IP" : "已取消严格 IP 绑定");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const removeAccount = async () => {
    if (!deleteAccount) return;
    setBusy("delete");
    try {
      await post("/api/publishing/accounts/delete", {
        id: deleteAccount.id, operating_account_id: accountId, confirm_text: "永久删除",
      });
      setDeleteAccount(null);
      await load();
      notify("账号记录已删除，桌面登录资料仍保留在本机");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const openBrowser = async () => {
    if (!browserAccount || !window.YunyuClient?.openAccountBrowser) return;
    setBusy("browser");
    try {
      const result = await window.YunyuClient.openAccountBrowser({
        accountId: browserAccount.id, operatingAccountId: accountId, platform: browserAccount.platform, ...browserProfile,
      });
      if (!result.ok) throw new Error(result.message || "账号浏览器打开失败");
      if (result.profile) setBrowserProfiles((current) => ({ ...current, [browserAccount.id]: result.profile }));
      setBrowserAccount(null);
      await load();
      notify("独立账号浏览器已打开，登录状态保存在本机");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const clearBrowser = async () => {
    if (!clearBrowserAccount || !window.YunyuClient?.clearAccountBrowserData) return;
    setBusy("clear-browser");
    try {
      const result = await window.YunyuClient.clearAccountBrowserData({ accountId: clearBrowserAccount.id, operatingAccountId: accountId });
      if (!result.ok) throw new Error(result.message || "登录状态清理失败");
      setClearBrowserAccount(null);
      await load();
      notify("已清除该账号的本机登录状态");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const closeBrowserModal = () => {
    setBrowserAccount(null);
    setAuditReport(null);
  };

  const runEnvironmentAudit = async () => {
    if (!browserAccount || !window.YunyuClient?.auditAccountEnvironment) return;
    setBusy("audit");
    try {
      const result = await window.YunyuClient.auditAccountEnvironment({ accountId: browserAccount.id, operatingAccountId: accountId });
      if (!result.ok) throw new Error(result.message || "环境自检未完成");
      setAuditReport(result.report || null);
      if (result.profile) {
        setBrowserProfiles((current) => ({ ...current, [browserAccount.id]: result.profile }));
        await syncProbe(
          browserAccount,
          result.report?.egress?.ip || result.profile.egressIp || "",
          Boolean(result.report?.egress?.ip || result.profile.egressIp),
        );
      }
      const warnings = (result.report?.findings || []).filter((item: any) => item.level === "warn").length;
      notify(warnings ? `自检完成，${warnings} 项需要留意` : "自检完成，没有发现明显泄漏");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const exportEnvironmentAudit = () => {
    if (!auditReport) return;
    const blob = new Blob([JSON.stringify(auditReport, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `yunyu-environment-audit-${String(auditReport.collectedAt || "").slice(0, 10) || "report"}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 4000);
    notify("自检报告已导出到本机下载目录");
  };

  const savePost = async () => {
    if (!postForm.title.trim() && !postForm.caption.trim()) return;
    setBusy("post");
    try {
      await post("/api/publishing/posts", { ...postForm, operating_account_id: accountId });
      setPostForm(emptyPost);
      setComposeStep(1);
      await load();
      notify("发布任务已保存，发布前仍需人工确认");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const postAction = async (endpoint: string, item: any, message: string, extra: Record<string, unknown> = {}) => {
    setBusy(item.id);
    try {
      await post(`/api/publishing/posts/${endpoint}`, { id: item.id, operating_account_id: accountId, ...extra });
      await load();
      notify(message);
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const markTargetResult = async (target: any, status: "published" | "failed") => {
    if (!selectedJob) return;
    setBusy(`target-${target.id}`);
    try {
      const result = await post<{ job: any }>(`/api/publishing/targets/${target.id}/status`, {
        operating_account_id: accountId,
        status,
        error: status === "failed" ? (window.prompt("可填写失败原因", target.error_text || "") || "") : "",
      });
      setSelectedJob(result.job);
      await load(true);
      notify(status === "published" ? "已登记该账号发布成功" : "已登记该账号发布失败");
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const jobAction = async (action: string, item: any, message: string) => {
    setBusy(`job-${item.id}`);
    try {
      const result = await post<{ job?: any }>(`/api/publishing/jobs/${item.id}/${action}`, { account_id: accountId });
      await load();
      if (result.job) setSelectedJob(result.job);
      notify(message);
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const openJob = async (item: any) => {
    setBusy(`detail-${item.id}`);
    try {
      const query = accountId ? `?account_id=${encodeURIComponent(accountId)}` : "";
      const [detail, events] = await Promise.all([
        get<any>(`/api/publishing/jobs/${item.id}${query}`),
        get<any>(`/api/publishing/jobs/${item.id}/events${query}`),
      ]);
      setSelectedJob(detail.job);
      setJobEvents(events.events || []);
    } catch (error: any) {
      notify(error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const editPost = (item: any) => {
    setPostForm({
      ...emptyPost, ...item, platforms: item.platforms || ["douyin"],
      account_ids: item.account_ids || [],
    });
    setComposeStep(1);
    window.requestAnimationFrame(() => document.querySelector(".publishing-wizard")?.scrollIntoView({
      behavior: "smooth", block: "start",
    }));
  };

  const statusCounts = useMemo(() => (data.posts || []).reduce((result: Record<string, number>, item: any) => {
    const status = item.job_status || item.status || "draft";
    result[status] = (result[status] || 0) + 1;
    return result;
  }, {}), [data.posts]);

  return <div className="publishing-page publishing-v130 scroll-page">
    <header className="publishing-header">
      <div>
        <h2>账号发布</h2>
        <p>当前运营账号：<strong>{accountName}</strong>。同一份内容可选择多个平台账号分发。</p>
      </div>
      <div>
        <button className={`button ${showArchived ? "subtle" : ""}`} onClick={() => setShowArchived((value) => !value)}>
          {showArchived ? <ArrowCounterClockwise /> : <Archive />}{showArchived ? "返回进行中" : "查看归档"}
        </button>
        {canManageAccounts && <button className="button primary" onClick={() => { setAccountForm(emptyAccount); setAccountModal(true); }}>
          <Plus />添加平台账号
        </button>}
      </div>
    </header>

    {!showArchived && <section className="panel platform-bindings" aria-label="平台账号绑定">
      <div className="section-head"><div><h2>一个运营账号，连接多个平台</h2><p>共用内容档案，每个平台单独登录、保存会话。添加账号后打开登录窗口完成认证。</p></div></div>
      <div className="platform-binding-grid">{Object.entries(platformLabels).map(([platform, label]) => {
        const linked = data.accounts.filter((item: any) => item.platform === platform && !item.archived);
        return <article key={platform}><span className="binding-platform-mark">{label.slice(0, 1)}</span><div><h3>{label}</h3><p>{linked.length ? `已添加 ${linked.length} 个 · 登录状态见下方` : "尚未添加平台账号"}</p></div>{canManageAccounts && <button className="button tiny" onClick={() => { setAccountForm({ ...emptyAccount, platform, name: `${accountName} · ${label}` }); setAccountModal(true); }} aria-label={`绑定${label}`}><Plus />{linked.length ? "再添加" : "添加账号"}</button>}</article>;
      })}</div>
      {!intakeReady && <div className="account-next-step"><span>平台可以先绑定；完成内容档案后即可创作、分析和复盘。</span><button className="button tiny" onClick={onCompleteIntake}>填写内容档案<ArrowRight /></button></div>}
    </section>}

    {!desktopSupported && !showArchived && <details className="notice neutral browser-notice">
      <summary><Browser />账号环境浏览器在桌面客户端中可用</summary>
      <p>浏览器版可管理任务。独立登录环境、代理和 Cookie 保留需要打开桌面客户端。</p>
    </details>}

    {loadError && <div className="notice warning"><Warning /><span>发布数据加载失败：{loadError}</span><button className="button tiny" onClick={() => load().catch(() => undefined)}>重新加载</button></div>}
    {isAdmin && !showArchived && <div className={`notice ${workerHealth?.workers?.some((worker: any) => worker.online) ? "neutral" : "warning"}`}>
      <Pulse />
      <span>{workerHealth === null ? "发布 Worker 状态暂不可用" : workerHealth.workers?.some((worker: any) => worker.online) ? `发布 Worker 在线：${workerHealth.workers.filter((worker: any) => worker.online).length} 个` : `没有在线发布 Worker · 排队 ${workerHealth.queued_jobs || 0} 项`}</span>
    </div>}

    <section className="panel publishing-accounts-v130">
      <div className="section-head">
        <div><h2>{showArchived ? "已归档账号" : "账号中心"}</h2><p>每个账号使用独立持久会话；风险状态来自实际出口、登录记录和环境自检。</p></div>
        <span className="result-badge">{filteredAccounts.length} / {data.accounts.length} 个</span>
      </div>
      {!showArchived && <div className="publishing-filter-bar">
        <label className="filter-search"><MagnifyingGlass /><input value={accountSearch} onChange={(event) => setAccountSearch(event.target.value)} placeholder="搜索账号、备注或出口 IP" /></label>
        <label><Funnel /><select value={accountPlatform} onChange={(event) => setAccountPlatform(event.target.value)}><option value="all">全部平台</option>{(data.platforms || []).map((item: any) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label><ShieldCheck /><select value={accountRiskFilter} onChange={(event) => setAccountRiskFilter(event.target.value)}><option value="all">全部风险</option><option value="low">低风险</option><option value="medium">需确认</option><option value="high">高风险</option></select></label>
        <label><UserCircle /><select value={accountLoginFilter} onChange={(event) => setAccountLoginFilter(event.target.value)}><option value="all">全部登录状态</option><option value="logged_in">已确认登录</option><option value="needs_confirm">打开过待确认</option><option value="logged_out">未登录</option><option value="unknown">未知</option></select></label>
      </div>}
      {loading ? <Skeleton lines={4} /> : loadError ? null : filteredAccounts.length ? <div className="account-strip">
        {filteredAccounts.map((account: any) => {
          const profile = browserProfiles[account.id];
          const risk = accountRisk(account);
          const login = accountLogin(account, profile);
          return <motion.article layout key={account.id} className={`publishing-account-card risk-${risk}`}>
            <span className="platform-mark">{(platformMap[account.platform]?.name || platformLabels[account.platform] || account.platform).slice(0, 1)}</span>
            <div className="account-card-info">
              <strong>{account.name}</strong>
              <small>{platformMap[account.platform]?.name || platformLabels[account.platform] || account.platform}，{account.scope === "team" ? "团队共享" : "仅自己"}</small>
              <p>{account.notes || "未填写账号备注"}</p>
            </div>
            <div className="session-state">
              <i className={`state-tag ${tagClass(login)}`}>{login === "logged_in" ? "已确认登录" : login === "needs_confirm" ? "待确认登录" : login === "logged_out" ? "未登录" : "登录未知"}</i>
              <i className={`state-tag ${tagClass(risk)}`}>{risk === "low" ? "低风险" : risk === "medium" ? "需确认" : "高风险"}</i>
              {account.ip_binding_mode === "unique" ? <small className="browser-egress">绑定 {account.bound_ip || "待检测"}</small> : <small className="browser-audit-tag warn">未绑定严格 IP</small>}
              {account.egress_ip && <small className="browser-egress">出口 {account.egress_ip}</small>}
            </div>
            <footer>
              <button className="button tiny" onClick={() => setDetailAccount(account)}><ListBullets />详情</button>
              {canManageAccounts && !showArchived && <button className="button tiny primary" disabled={!desktopSupported} onClick={() => { setBrowserAccount(account); setBrowserProfile(browserProfileInputs(profile)); setAuditReport(null); }}><Browser />打开环境</button>}
              {canManageAccounts && <button className="icon-button" onClick={() => { setAccountForm({ ...account }); setAccountModal(true); }} aria-label="编辑账号"><PencilSimple /></button>}
              {canManageAccounts && <button className="icon-button" disabled={busy === account.id} onClick={() => accountAction("clone", account, "账号已复制")} aria-label="复制账号"><Copy /></button>}
              {canManageAccounts && <button className="icon-button" disabled={busy === account.id} onClick={() => accountAction("archive", account, showArchived ? "账号已恢复" : "账号已归档")} aria-label={showArchived ? "恢复账号" : "归档账号"}>{showArchived ? <ArrowCounterClockwise /> : <Archive />}</button>}
              {canManageAccounts && <button className="icon-button danger-ghost" onClick={() => setDeleteAccount(account)} aria-label="删除账号"><Trash /></button>}
            </footer>
          </motion.article>;
        })}
      </div> : <EmptyState compact icon={<Globe />} title={showArchived ? "没有已归档账号" : "没有匹配账号"} description={showArchived ? "归档后的账号会出现在这里。" : "点击上方平台卡片添加账号，再打开独立窗口登录。"} />}
    </section>

    {!showArchived && canPrepareContent && <section className="panel publishing-wizard">
      <div className="wizard-head">
        <div><h2>{postForm.id ? "编辑发布任务" : "新建发布任务"}</h2><p>按内容、平台账号、时间确认三步完成。</p></div>
        <div className="wizard-progress">{[1, 2, 3].map((step) => <button key={step} className={`${composeStep === step ? "active" : ""} ${composeStep > step ? "done" : ""}`} onClick={() => setComposeStep(step as 1 | 2 | 3)}><span>{composeStep > step ? <CheckCircle /> : step}</span>{step === 1 ? "内容" : step === 2 ? "平台账号" : "时间确认"}</button>)}</div>
      </div>
      <motion.div key={composeStep} className="publishing-step" initial={{ opacity: 0, x: 8 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: .18 }}>
        {composeStep === 1 && <><div className="two-fields"><label className="field"><span>任务标题</span><input autoFocus value={postForm.title} onChange={(event) => setPostForm((current: any) => ({ ...current, title: event.target.value }))} placeholder="例如：比巴客周末新品口播" /></label><label className="field"><span>成片</span><select value={postForm.video_file} onChange={(event) => setPostForm((current: any) => ({ ...current, video_file: event.target.value }))}><option value="">稍后选择</option>{(data.video_options || []).map((item: any) => <option key={item.value || item.name || item.file} value={item.value || item.name || item.file}>{item.label || item.name || item.file}</option>)}</select></label></div><label className="field"><span>发布文案</span><textarea value={postForm.caption} onChange={(event) => setPostForm((current: any) => ({ ...current, caption: event.target.value }))} placeholder="粘贴或从智能创作带入" /></label></>}
        {composeStep === 2 && <><fieldset className="choice-field platform-choice"><legend>发布平台</legend>{(data.platforms || []).map((platform: any) => <label key={platform.id}><input type="checkbox" checked={postForm.platforms.includes(platform.id)} onChange={(event) => setPostForm((current: any) => { const platforms = event.target.checked ? [...new Set([...current.platforms, platform.id])] : current.platforms.filter((id: string) => id !== platform.id); const validAccounts = current.account_ids.filter((id: string) => data.accounts.some((account: any) => account.id === id && platforms.includes(account.platform))); return { ...current, platforms, account_ids: validAccounts }; })} />{platform.name}</label>)}</fieldset><fieldset className="choice-field account-choice"><legend>目标账号，同一份内容分发到所选账号</legend><button type="button" className="button tiny select-bound-accounts" disabled={!data.accounts.length} onClick={() => setPostForm((current: any) => ({ ...current, platforms: [...new Set(data.accounts.map((item: any) => item.platform))], account_ids: data.accounts.map((item: any) => item.id) }))}>选择全部已添加账号</button>{matchingAccounts.length ? matchingAccounts.map((account: any) => <label key={account.id}><input type="checkbox" checked={postForm.account_ids.includes(account.id)} onChange={(event) => setPostForm((current: any) => ({ ...current, account_ids: event.target.checked ? [...new Set([...current.account_ids, account.id])] : current.account_ids.filter((id: string) => id !== account.id) }))} /><span>{account.name}</span><small>{platformMap[account.platform]?.name}</small></label>) : <EmptyState compact icon={<Globe />} title="没有匹配账号" description="先选择平台，或在上方添加该平台账号。" />}</fieldset></>}
        {composeStep === 3 && <><div className="publish-confirm-summary"><article><span>内容</span><strong>{postForm.title || "未命名任务"}</strong><small>{postForm.video_file || "稍后选择成片"}</small></article><article><span>平台与账号</span><strong>{postForm.platforms.map((id: string) => platformMap[id]?.name || id).join("、") || "未选择"}</strong><small>{postForm.account_ids.length} 个账号</small></article></div><label className="field"><span>计划时间</span><input type="datetime-local" value={postForm.scheduled_at} onChange={(event) => setPostForm((current: any) => ({ ...current, scheduled_at: event.target.value }))} /></label><div className="safe-publish-note"><LockKey /><p>系统不会自动点击平台发布，也不保存平台密码。排期后由 Worker 做预检查，最终发布仍由员工确认。</p></div></>}
      </motion.div>
      <footer className="wizard-actions"><button className="button" disabled={composeStep === 1} onClick={() => setComposeStep((Math.max(1, composeStep - 1)) as 1 | 2 | 3)}>上一步</button>{composeStep < 3 ? <button className="button primary" disabled={composeStep === 1 ? !postForm.title.trim() && !postForm.caption.trim() : !postForm.platforms.length} onClick={() => setComposeStep((composeStep + 1) as 2 | 3)}>下一步<ArrowRight /></button> : <button className="button primary" disabled={busy === "post" || !postForm.platforms.length} onClick={savePost}>{busy === "post" ? "正在保存" : postForm.id ? "保存修改" : "保存为待发布"}</button>}</footer>
    </section>}

    <section className="panel publishing-queue-v130">
      <div className="section-head">
        <div><h2>{showArchived ? "已归档任务" : "发布任务中心"}</h2><p>排期、预检查、人工发布和结果登记都保留在任务事件里。</p></div>
        <span className="result-badge">{filteredPosts.length} / {data.posts.length} 条</span>
      </div>
      {!showArchived && <div className="job-toolbar"><div className="job-summary-strip"><span>排期 {statusCounts.queued || 0}</span><span>待人工 {statusCounts.needs_manual || 0}</span><span>已完成 {statusCounts.succeeded || 0}</span><span>失败 {statusCounts.failed || 0}</span></div><label><Clock /><select value={jobFilter} onChange={(event) => setJobFilter(event.target.value)}><option value="all">全部任务状态</option>{Object.entries(jobLabels).filter(([key]) => key !== "archived").map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label></div>}
      {loading ? <Skeleton lines={5} /> : loadError ? null : filteredPosts.length ? <div className="post-list-v130">
        {filteredPosts.map((item: any) => {
          const jobStatus = item.job_status || item.status;
          const summary = item.target_summary || {};
          return <motion.article layout key={item.id} className={`job-row job-${jobStatus}`}>
            <div className="job-row-main"><strong>{item.title || "未命名发布任务"}</strong><small>{item.platforms.map((id: string) => platformMap[id]?.name || platformLabels[id] || id).join(" / ")} · {formatTime(item.scheduled_at || item.created_at)}</small><p>{item.caption || "未填写发布文案"}</p></div>
            <div className="job-row-stats"><span>{summary.total || item.account_ids?.length || 0} 个账号</span><span className="ok">{summary.published || 0} 成功</span><span className="warn">{summary.manual || 0} 待人工</span><span className="bad">{summary.failed || 0} 失败</span></div>
            <i className={`state-tag ${tagClass(jobStatus)}`}>{jobLabels[jobStatus] || item.status}</i>
            <footer>
              <button className="button tiny" onClick={() => openJob(item)}><ListBullets />详情</button>
              {!showArchived && canOperateQueue && jobStatus === "draft" && <button className="button tiny primary" disabled={busy === `job-${item.id}`} onClick={() => jobAction("queue", item, "任务已进入排期队列")}><Play />排期</button>}
              {!showArchived && canOperateQueue && ["queued", "running", "needs_manual"].includes(jobStatus) && <button className="button tiny" disabled={busy === `job-${item.id}`} onClick={() => jobAction("pause", item, "任务已暂停")}><Pause />暂停</button>}
              {!showArchived && canOperateQueue && ["failed", "paused", "cancelled"].includes(jobStatus) && <button className="button tiny primary" disabled={busy === `job-${item.id}`} onClick={() => jobAction("retry", item, "任务已重新排队")}><ArrowCounterClockwise />重试</button>}
              {!showArchived && canPrepareContent && <button className="icon-button" onClick={() => editPost(item)} aria-label="编辑发布任务"><PencilSimple /></button>}
              {canPrepareContent && <button className="icon-button" disabled={busy === item.id} onClick={() => postAction("clone", item, "发布任务已复制")} aria-label="复制发布任务"><Copy /></button>}
              {canOperateQueue && <button className="icon-button" disabled={busy === item.id} onClick={() => postAction("archive", item, showArchived ? "发布任务已恢复" : "发布任务已归档", { archived: !showArchived })} aria-label={showArchived ? "恢复发布任务" : "归档发布任务"}>{showArchived ? <ArrowCounterClockwise /> : <Archive />}</button>}
              <button className="button tiny" onClick={() => navigator.clipboard.writeText(item.caption || "").then(() => notify("文案已复制"))}><ClipboardText />文案</button>
            </footer>
          </motion.article>;
        })}
      </div> : <EmptyState icon={<ClipboardText />} title={showArchived ? "没有已归档任务" : "还没有发布任务"} description={showArchived ? "归档任务会显示在这里。" : "完成上方三步后，任务会出现在这里。"} />}
    </section>

    {detailAccount && <Modal title={`账号详情：${detailAccount.name}`} onClose={() => setDetailAccount(null)} footer={<><button className="button" onClick={() => setDetailAccount(null)}>关闭</button><button className="button primary" onClick={() => { setBrowserAccount(detailAccount); setBrowserProfile(browserProfileInputs(browserProfiles[detailAccount.id])); setAuditReport(null); setDetailAccount(null); }} disabled={!desktopSupported}><Browser />打开环境</button></>}>
      <div className="publishing-detail-grid">
        <article><span>平台</span><strong>{platformMap[detailAccount.platform]?.name || platformLabels[detailAccount.platform] || detailAccount.platform}</strong></article>
        <article><span>登录状态</span><strong className={`detail-${tagClass(detailAccount.login_status)}`}>{detailAccount.login_status === "logged_in" ? "已确认登录" : detailAccount.login_status === "logged_out" ? "未登录" : "待人工确认"}</strong></article>
        <article><span>出口 IP</span><strong>{detailAccount.egress_ip || "未检测"}</strong></article>
        <article><span>IP 策略</span><strong>{detailAccount.ip_binding_mode === "unique" ? `严格绑定 ${detailAccount.bound_ip || "待检测"}` : "未绑定严格 IP"}</strong></article>
        <article><span>风险评分</span><strong>{detailAccount.environment_risk_score ?? 0} · {detailAccount.environment_risk_level || "unknown"}</strong></article>
        <article><span>最近检测</span><strong>{formatTime(detailAccount.last_probe_at)}</strong></article>
      </div>
      <p className="modal-copy">{detailAccount.notes || "没有账号备注。"}</p>
      <div className="detail-action-row">
        <button className="button tiny" onClick={() => setLoginStatus(detailAccount, "logged_in")} disabled={busy === `login-${detailAccount.id}`}><Check />标记已登录</button>
        <button className="button tiny" onClick={() => setLoginStatus(detailAccount, "logged_out")} disabled={busy === `login-${detailAccount.id}`}>标记未登录</button>
        <button className="button tiny" onClick={() => bindIp(detailAccount, "unique")} disabled={!detailAccount.egress_ip || busy === `bind-${detailAccount.id}`}><ShieldCheck />绑定当前 IP</button>
        {detailAccount.ip_binding_mode === "unique" && <button className="button tiny" onClick={() => bindIp(detailAccount, "none")} disabled={busy === `bind-${detailAccount.id}`}>取消严格绑定</button>}
      </div>
      <div className="safe-browser-note"><Pulse /><div><strong>当前边界</strong><p>平台密码和 Cookie 只保存在本机账号分区。Canvas、WebGL、字体、时区和语言保持原生信号，不做伪造或自动化隐身。</p></div></div>
    </Modal>}

    {selectedJob && <Modal title={`任务详情：${selectedJob.title || "未命名任务"}`} onClose={() => setSelectedJob(null)} footer={<button className="button" onClick={() => setSelectedJob(null)}>关闭</button>}>
      <div className="job-detail-head"><div><span className={`state-tag ${tagClass(selectedJob.status)}`}>{jobLabels[selectedJob.status] || selectedJob.status}</span><p>{formatTime(selectedJob.scheduled_at)} · 重试 {selectedJob.retry_count || 0}/{selectedJob.max_retries || 3}</p></div><strong>{selectedJob.target_summary?.published || 0}/{selectedJob.target_summary?.total || selectedJob.targets?.length || 0} 已完成</strong></div>
      {selectedJob.last_error && <div className="notice warning"><Warning />{selectedJob.last_error}</div>}
      <div className="job-target-list"><h3>平台子任务</h3>{(selectedJob.targets || []).map((target: any) => <article key={target.id}><div><strong>{accountById[target.publishing_account_id]?.name || target.publishing_account_id || "未绑定账号"}</strong><small>{platformMap[target.platform]?.name || platformLabels[target.platform] || target.platform}</small></div><span className={`state-tag ${tagClass(target.status)}`}>{targetLabels[target.status] || target.status}</span>{target.error_text && <p>{target.error_text}</p>}{canOperateQueue && !["published", "cancelled"].includes(target.status) && <div className="detail-action-row"><button className="button tiny primary" disabled={busy === `target-${target.id}`} onClick={() => markTargetResult(target, "published")}><CheckCircle />登记成功</button><button className="button tiny" disabled={busy === `target-${target.id}`} onClick={() => markTargetResult(target, "failed")}>登记失败</button></div>}</article>)}</div>
      <div className="job-event-list"><h3>实时事件</h3>{jobEvents.length ? jobEvents.slice().reverse().map((event: any) => <article key={event.sequence}><span>{formatTime(event.created_at)}</span><strong>{event.event_type}</strong><small>{event.payload?.reason || event.payload?.note || event.payload?.status || "已记录"}</small></article>) : <p className="modal-copy">暂无事件。</p>}</div>
    </Modal>}

    {accountModal && <Modal title={accountForm.id ? "编辑平台账号" : "添加平台账号"} onClose={() => setAccountModal(false)} footer={<><button className="button" onClick={() => setAccountModal(false)}>取消</button><button className="button primary" disabled={!accountForm.name.trim() || busy === "account"} onClick={saveAccount}>保存平台账号</button></>}>
      <p className="modal-intro">所属运营账号：{accountName}。保存后可在账号卡片打开独立窗口登录；平台密码只在平台官方页面输入。</p>
      <label className="field"><span>平台</span><select value={accountForm.platform} onChange={(event) => setAccountForm((current: any) => ({ ...current, platform: event.target.value }))}>{(data.platforms || []).map((item: any) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label className="field"><span>账号名称</span><input autoFocus value={accountForm.name} onChange={(event) => setAccountForm((current: any) => ({ ...current, name: event.target.value }))} placeholder="例如：云屿摄影抖音主号" /></label>
      <label className="field"><span>主页地址，可选</span><input value={accountForm.homepage} onChange={(event) => setAccountForm((current: any) => ({ ...current, homepage: event.target.value }))} /></label>
      {isAdmin && <label className="field"><span>使用范围</span><select value={accountForm.scope} onChange={(event) => setAccountForm((current: any) => ({ ...current, scope: event.target.value }))}><option value="personal">仅自己</option><option value="team">团队共享</option></select></label>}
      <label className="field"><span>账号风格与注意事项</span><textarea value={accountForm.notes} onChange={(event) => setAccountForm((current: any) => ({ ...current, notes: event.target.value }))} /></label>
    </Modal>}

    {browserAccount && <Modal title={`账号环境：${browserAccount.name}`} onClose={closeBrowserModal} footer={<><button className="button" onClick={closeBrowserModal}>取消</button>{window.YunyuClient?.testAccountBrowserProxy && <button className="button" onClick={() => testAccountProxy(browserAccount, browserProfile)} disabled={busy === `probe-${browserAccount.id}`}>{busy === `probe-${browserAccount.id}` ? "测试中" : "测试出口"}</button>}<button className="button primary" onClick={openBrowser} disabled={busy === "browser"}>{busy === "browser" ? "正在打开" : "保存并打开"}</button></>}>
      <div className="safe-browser-note"><LockKey /><div><strong>独立持久会话</strong><p>Cookie、缓存和登录状态只保存在这个账号的本机资料夹。每个账号还会独立应用代理、WebRTC 防泄漏和权限拒绝策略。</p></div></div>
      <label className="field"><span>环境隐私策略</span><select value={browserProfile.environmentProfile} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, environmentProfile: event.target.value, webRtcPolicy: "" }))}><option value="strict">严格隔离：阻断非代理 WebRTC UDP</option><option value="balanced">兼容模式：仅暴露默认公网接口</option></select></label>
      <p className="privacy-policy-note">使用浏览器原生 Canvas、WebGL、字体、时区和语言信号，不做伪造或注入；平台需要不同环境时，使用不同账号资料夹和真实网络出口。</p>
      <label className="field"><span>网络出口</span><select value={browserProfile.proxyProtocol} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, proxyProtocol: event.target.value, proxyRules: "" }))}><option value="direct">直连</option><option value="http">HTTP 代理</option><option value="https">HTTPS 代理</option><option value="socks4">SOCKS4 代理</option><option value="socks5">SOCKS5 代理</option></select></label>
      {browserProfile.proxyProtocol !== "direct" && <div className="two-fields"><label className="field"><span>代理主机/IP</span><input value={browserProfile.proxyHost} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, proxyHost: event.target.value }))} placeholder="例如 127.0.0.1" /></label><label className="field"><span>端口</span><input inputMode="numeric" value={browserProfile.proxyPort} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, proxyPort: event.target.value }))} placeholder="7890" /></label></div>}
      <label className="field"><span>代理绕过规则</span><input value={browserProfile.proxyBypassRules} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, proxyBypassRules: event.target.value }))} /></label>
      <div className="two-fields"><label className="field"><span>代理用户名</span><input value={browserProfile.proxyUsername} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, proxyUsername: event.target.value }))} /></label><label className="field"><span>代理密码</span><input type="password" value={browserProfile.proxyPassword} onChange={(event) => setBrowserProfile((current: any) => ({ ...current, proxyPassword: event.target.value }))} placeholder={browserProfiles[browserAccount.id]?.hasProxyPassword ? "已保存，留空不修改" : "选填"} /></label></div>
      {browserProfiles[browserAccount.id]?.egressIp && <p className="browser-ip-status">上次出口 IP：{browserProfiles[browserAccount.id].egressIp}</p>}
      <section className="env-audit"><div className="env-audit-head"><div><strong>环境自检</strong><p>只读取浏览器对外暴露的公开信号，用来排查隐私泄漏面，不修改任何环境参数。</p></div><button className="button tiny" onClick={runEnvironmentAudit} disabled={busy === "audit" || !window.YunyuClient?.auditAccountEnvironment}>{busy === "audit" ? "检测中" : auditReport ? "重新自检" : "开始自检"}</button></div>{auditReport ? <><div className="env-audit-chips">{(auditReport.capabilities || []).map((item: any) => <span key={item.key} className={item.readable ? "readable" : "blocked"}>{item.label}{item.extra ? ` · ${item.extra}` : ""}</span>)}</div>{(auditReport.findings || []).some((item: any) => item.level === "warn") ? <ul className="env-audit-findings">{(auditReport.findings || []).filter((item: any) => item.level === "warn").map((item: any) => <li key={item.code} className="warn"><strong>{item.title}</strong><p>{item.detail}</p></li>)}</ul> : <p className="env-audit-clear">没有发现明显的泄漏项。</p>}<details className="env-audit-detail"><summary>全部 {auditReport.findings?.length || 0} 项结论与原始信号</summary><ul className="env-audit-findings">{(auditReport.findings || []).map((item: any) => <li key={item.code} className={item.code}><strong>{item.title}</strong><p>{item.detail}</p></li>)}</ul><dl className="env-audit-raw"><div><dt>出口 IP</dt><dd>{auditReport.egress?.ip || "未取到"}</dd></div><div><dt>系统时区</dt><dd>{auditReport.surface?.intl?.timeZone || "未知"}</dd></div><div><dt>浏览器语言</dt><dd>{(auditReport.surface?.navigator?.languages || []).join(" / ") || "未知"}</dd></div><div><dt>屏幕与缩放</dt><dd>{auditReport.surface?.screen?.width || 0}×{auditReport.surface?.screen?.height || 0} · {auditReport.surface?.screen?.devicePixelRatio || 1}×</dd></div><div><dt>CPU 线程</dt><dd>{auditReport.surface?.navigator?.hardwareConcurrency || "未暴露"}</dd></div><div><dt>设备内存</dt><dd>{auditReport.surface?.navigator?.deviceMemory ? `${auditReport.surface.navigator.deviceMemory} GB` : "未暴露"}</dd></div><div><dt>显卡</dt><dd>{auditReport.surface?.graphics?.webgl?.renderer || "未读取"}</dd></div><div><dt>Canvas 指纹</dt><dd>{auditReport.surface?.graphics?.canvas?.hash || "未读取"}</dd></div><div><dt>音频指纹</dt><dd>{auditReport.surface?.media?.audio?.hash || "未读取"}</dd></div><div><dt>系统字体</dt><dd>{auditReport.surface?.fonts?.count || 0} 种</dd></div><div><dt>WebRTC 候选</dt><dd>{auditReport.webrtc?.count ? `${auditReport.webrtc.count} 条 · ${(auditReport.webrtc.types || []).join(" / ")}` : "无候选"}</dd></div><div><dt>自检耗时</dt><dd>{Math.max(1, Math.round((auditReport.durationMs || 0) / 1000))} 秒</dd></div></dl><ul className="env-audit-notes">{(auditReport.notes || []).map((item: string) => <li key={item}>{item}</li>)}</ul><button className="button tiny" onClick={exportEnvironmentAudit}>导出 JSON</button></details></> : <p className="env-audit-idle">{window.YunyuClient?.auditAccountEnvironment ? "还没有自检记录。自检时会临时打开一个隐藏窗口，读取完成后立即关闭。" : "环境自检需要在桌面客户端中进行。"}</p>}</section>
      <details><summary>运行边界</summary><p className="modal-copy">参考了浏览器资料夹隔离和代理管理思路；本项目不引入 Canvas/WebGL/字体伪造、自动登录、自动发布或绕过平台检测。</p></details>
      <button className="button subtle" onClick={() => { closeBrowserModal(); setClearBrowserAccount(browserAccount); }} disabled={!window.YunyuClient?.clearAccountBrowserData}><XCircle />清除这个账号的本机登录状态</button>
    </Modal>}

    {clearBrowserAccount && <Modal title="清除本机登录状态" onClose={() => setClearBrowserAccount(null)} footer={<><button className="button" onClick={() => setClearBrowserAccount(null)}>取消</button><button className="button danger" onClick={clearBrowser} disabled={busy === "clear-browser"}>{busy === "clear-browser" ? "清理中" : "确认清除"}</button></>}><p className="modal-copy">将清除「{clearBrowserAccount.name}」的 Cookie、缓存和登录状态，不会删除发布账号记录，也不会修改代理配置。</p></Modal>}
    <ConfirmDelete open={Boolean(deleteAccount)} itemName={deleteAccount?.name || ""} subject="发布账号" onClose={() => setDeleteAccount(null)} onConfirm={removeAccount} busy={busy === "delete"} />
  </div>;
}
