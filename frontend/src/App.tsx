import { lazy, Suspense, useEffect, useState } from "react";
import { ChartBar, CheckCircle, DownloadSimple, FilmStrip, Gear, Layout, List, LockKey, MagicWand, Megaphone, MicrophoneStage, PaperPlaneTilt, SquaresFour, Target, X } from "@phosphor-icons/react";
import { AnimatePresence, MotionConfig } from "motion/react";
import { bootstrapAuth, bootstrapWorkbench, post } from "./api";
import { AccountCenter, DEFAULT_PREFERENCES } from "./components/AccountCenter";
import { AccountSwitcher } from "./components/AccountSwitcher";
import { Modal } from "./components/Modal";
import { AccountRequiredState, PageTransition, Skeleton } from "./components/ui";
import type { AuthUser, NavKey, OperatingAccount, TemplateItem, UserPreferences } from "./types";

import { version as APP_VERSION } from "../../package.json";

const AgentPage = lazy(() => import("./pages/AgentPage").then((module) => ({ default: module.AgentPage })));
const ProductionPage = lazy(() => import("./pages/ProductionPage").then((module) => ({ default: module.ProductionPage })));
const TemplatesPage = lazy(() => import("./pages/TemplatesPage").then((module) => ({ default: module.TemplatesPage })));
const DataPage = lazy(() => import("./pages/DataPage").then((module) => ({ default: module.DataPage })));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((module) => ({ default: module.SettingsPage })));
const PublishingPage = lazy(() => import("./pages/PublishingPage").then((module) => ({ default: module.PublishingPage })));
const ShortVideoPage = lazy(() => import("./pages/ShortVideoPage").then((module) => ({ default: module.ShortVideoPage })));

function bootStage(stage: "verify" | "workspace" | "ready", title: string, detail: string) {
  document.querySelectorAll<HTMLElement>("[data-boot-step]").forEach((item, index) => {
    const order = ["verify", "workspace", "ready"];
    const stageIndex = Math.max(0, order.indexOf(stage));
    item.classList.toggle("done", index < stageIndex);
    item.classList.toggle("active", index === stageIndex);
  });
  const titleElement = document.getElementById("boot-title");
  const detailElement = document.getElementById("boot-detail");
  if (titleElement) titleElement.textContent = title;
  if (detailElement) detailElement.textContent = detail;
  window.dispatchEvent(new CustomEvent("yunyu-boot-stage", { detail: { stage, title, detail } }));
}

function finishBoot() {
  const boot = document.getElementById("app-boot");
  window.clearTimeout(Number(boot?.dataset.slowTimer || 0));
  boot?.classList.add("is-ready");
  window.setTimeout(() => boot?.remove(), 220);
  window.dispatchEvent(new Event("yunyu-boot-ready"));
}

const NAV = [
  { key: "agent" as const, label: "智能创作", icon: MagicWand },
  { key: "production" as const, label: "生产工作台", icon: Layout },
  { key: "shortvideo" as const, label: "短视频工厂", icon: FilmStrip },
  { key: "templates" as const, label: "模板", icon: SquaresFour },
  { key: "publishing" as const, label: "账号发布", icon: PaperPlaneTilt },
  { key: "data" as const, label: "运营数据", icon: ChartBar },
  { key: "settings" as const, label: "设置", icon: Gear },
];

export default function App() {
  const [nav, setNav] = useState<NavKey>("agent");
  const [drawer, setDrawer] = useState(false);
  const [createAccountRequest, setCreateAccountRequest] = useState(0);
  const desktopClient = Boolean(window.YunyuClient);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [accounts, setAccounts] = useState<OperatingAccount[]>([]);
  const [activeAccountId, setActiveAccountId] = useState(() => window.localStorage.getItem("yunyu-active-account") || "");
  const [script, setScript] = useState("");
  const [productionTarget, setProductionTarget] = useState<"script" | "voice">("script");
  const [preferences, setPreferences] = useState<UserPreferences>(DEFAULT_PREFERENCES);
  const [announcementOpen, setAnnouncementOpen] = useState(false);
  const [agentTemplateIntent, setAgentTemplateIntent] = useState<{ id: string; nonce: number } | null>(null);
  const [productionTemplateIntent, setProductionTemplateIntent] = useState<{ type: string; id: string; nonce: number } | null>(null);

  useEffect(() => {
    const load = async () => {
      bootStage("verify", "正在验证登录状态", "正在连接云屿服务并读取账号权限");
      const status = await bootstrapAuth();
      if (!status.authenticated) {
        window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
        return;
      }
      const authenticatedUser = status.user || null;
      setUser(authenticatedUser);
      if (authenticatedUser && window.YunyuClient) {
        try { window.localStorage.setItem("yunyu-login-username", authenticatedUser.username); } catch {}
      }
      // The workbench bootstrap route is deliberately blocked while a
      // temporary password is pending. Render the change-password screen from
      // the status response instead of turning the first login into a 403.
      if (authenticatedUser?.must_change_password) return;
      const bootstrap = await bootstrapWorkbench();
      const auth = bootstrap.auth;
      const resolvedUser = auth.user || authenticatedUser;
      setUser(resolvedUser);
      if (resolvedUser && window.YunyuClient) {
        try { window.localStorage.setItem("yunyu-login-username", resolvedUser.username); } catch {}
      }
      bootStage("workspace", "正在恢复工作区", "加载界面偏好、运营账号和上次使用位置");
      const saved = bootstrap.preferences;
      const accountResult = bootstrap.accounts as { items?: OperatingAccount[] };
      const available = accountResult.items || [];
      setAccounts(available);
      const active = available.filter((item) => item.status !== "archived");
      const stored = window.localStorage.getItem("yunyu-active-account") || "";
      const selected = active.find((item) => item.id === stored) || active[0];
      if (selected) {
        setActiveAccountId(selected.id);
        window.localStorage.setItem("yunyu-active-account", selected.id);
      }
      const next = { ...DEFAULT_PREFERENCES, ...(saved.preferences || {}) } as UserPreferences;
      setPreferences(next);
      if (NAV.some((item) => item.key === next.default_page)) setNav(next.default_page);
      if (window.localStorage.getItem(`yunyu-announcement-${APP_VERSION}`) !== "seen") {
        setAnnouncementOpen(true);
      }
      bootStage("ready", "工作区已就绪", "正在打开上次使用的页面");
    };
    load().catch(() => setUser(null)).finally(() => setAuthReady(true));
  }, []);
  useEffect(() => {
    if (!authReady) return;
    const timer = window.setTimeout(finishBoot, 40);
    return () => window.clearTimeout(timer);
  }, [authReady]);

  const activeAccount = accounts.find((item) => item.id === activeAccountId && item.status !== "archived")
    || accounts.find((item) => item.status !== "archived")
    || null;
  const changeAccount = (id: string) => {
    setActiveAccountId(id);
    window.localStorage.setItem("yunyu-active-account", id);
  };

  useEffect(() => {
    document.documentElement.dataset.density = preferences.layout_density;
    document.documentElement.dataset.sidebar = preferences.sidebar_mode;
    document.documentElement.dataset.motion = preferences.reduce_motion ? "reduced" : "full";
    document.documentElement.dataset.theme = preferences.theme;
  }, [preferences]);

  const navigate = (next: NavKey) => {
    setNav(next);
    setDrawer(false);
    if (window.innerWidth <= 960) window.requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: "auto" }));
  };
  const sendToVoice = (content: string) => {
    setScript(content);
    setProductionTarget("voice");
    navigate("production");
  };
  const closeAnnouncement = () => {
    window.localStorage.setItem(`yunyu-announcement-${APP_VERSION}`, "seen");
    setAnnouncementOpen(false);
  };
  const applyTemplate = (item: TemplateItem) => {
    const nonce = Date.now();
    if (item.type === "copy") {
      setAgentTemplateIntent({ id: item.id, nonce });
      navigate("agent");
      return;
    }
    setProductionTarget(item.type === "voice" ? "voice" : "script");
    setProductionTemplateIntent({ type: item.type, id: item.id, nonce });
    navigate("production");
  };

  const accountReady = Boolean(activeAccount?.intake?.status === "completed");
  const openAccountCreate = () => { setDrawer(false); setCreateAccountRequest((value) => value + 1); };
  const accountGate = <AccountRequiredState hasAccount={Boolean(activeAccount)} onOpen={activeAccount ? () => navigate("agent") : openAccountCreate} />;
  const admin = authReady && user?.role === "admin";

  if (!authReady) return null;
  if (authReady && user?.must_change_password) {
    return <MandatoryPasswordChange username={user.username} />;
  }

  const page = nav === "agent"
    ? <AgentPage account={activeAccount} onCreateAccount={openAccountCreate} onAccountUpdated={(account) => { setAccounts((items) => items.map((item) => item.id === account.id ? account : item)); setActiveAccountId(account.id); }} onSendToVoice={sendToVoice} onNavigate={navigate} preferences={preferences} templateIntent={agentTemplateIntent} />
    : nav === "production"
      ? accountReady ? <ProductionPage accountId={activeAccount!.id} script={script} setScript={setScript} target={productionTarget} templateIntent={productionTemplateIntent} isAdmin={admin} onNavigatePublishing={() => navigate("publishing")} /> : accountGate
      : nav === "shortvideo"
        ? accountReady ? <ShortVideoPage accountId={activeAccount!.id} isAdmin={admin} /> : accountGate
        : nav === "templates"
        ? <TemplatesPage isAdmin={admin} onApply={applyTemplate} />
          : nav === "publishing"
          ? activeAccount ? <PublishingPage key={activeAccount.id} accountId={activeAccount.id} accountName={activeAccount.name} intakeReady={accountReady} onCompleteIntake={() => navigate("agent")} isAdmin={admin} /> : accountGate
          : nav === "data"
            ? accountReady ? <DataPage accountId={activeAccount!.id} /> : accountGate
            : <SettingsPage isAdmin={admin} user={user} preferences={preferences} onPreferences={setPreferences} />;

  return (
    <MotionConfig reducedMotion={preferences.reduce_motion ? "always" : "user"} transition={{ duration: .18 }}>
    <div className="app-shell">
      <aside className={`app-sidebar ${drawer ? "open" : ""}`}>
        <div className="brand"><span className="brand-mark"><MicrophoneStage weight="fill" /></span><div><strong>云屿工作台</strong><small>内容运营与生产 · v{APP_VERSION}</small></div></div>
        <nav aria-label="主导航">
          {NAV.map(({ key, label, icon: Icon }) => <button key={key} className={nav === key ? "active" : ""} onClick={() => navigate(key)} aria-label={label} title={preferences.sidebar_mode === "compact" ? label : undefined}><Icon /><span>{label}</span></button>)}
        </nav>
        <AccountSwitcher
          accounts={accounts}
          active={activeAccount}
          canManageProjects={admin}
          createRequest={createAccountRequest}
          onChange={changeAccount}
          onCreated={(account) => { setAccounts((items) => [account, ...items]); changeAccount(account.id); navigate("publishing"); }}
          onArchived={(account) => {
            setAccounts((items) => items.map((item) => item.id === account.id ? account : item));
            if (account.status !== "archived") changeAccount(account.id);
            else {
              const fallback = accounts.find((item) => item.id !== account.id && item.status !== "archived");
              setActiveAccountId(fallback?.id || "");
              if (fallback) window.localStorage.setItem("yunyu-active-account", fallback.id);
              else window.localStorage.removeItem("yunyu-active-account");
            }
          }}
        />
        {!desktopClient && <a className="button primary sidebar-download" href="/download" aria-label="下载桌面客户端" title="下载桌面客户端"><DownloadSimple weight="bold" /><span>下载桌面客户端</span></a>}
        <div className="sidebar-result"><span className="status-dot" />服务已连接<small>用户只显示结果</small></div>
        <AccountCenter user={user} preferences={preferences} onPreferences={setPreferences} onNavigate={navigate} />
        <button className="mobile-close icon-button" onClick={() => setDrawer(false)} aria-label="关闭导航"><X /></button>
      </aside>
      {drawer && <button className="drawer-shade" aria-label="关闭导航" onClick={() => setDrawer(false)} />}
      <main className="app-main">
        <header className="topbar"><button className="mobile-menu icon-button" onClick={() => setDrawer(true)} aria-label="打开导航"><List /></button><div><h1>{NAV.find((item) => item.key === nav)?.label}</h1><p>{nav === "agent" ? `当前账号：${activeAccount?.name || "尚未选择"}` : "按结果推进，不需要理解底层配置"}</p></div><span className="top-status"><span className="status-dot" />可用</span></header>
        <div className="page-stage">
          <AnimatePresence mode="wait" initial={false}><PageTransition pageKey={nav}><Suspense fallback={<PageLoading />}>{page}</Suspense></PageTransition></AnimatePresence>
        </div>
      </main>
      {announcementOpen && <Modal title="公告" onClose={closeAnnouncement} footer={<button className="button primary" onClick={closeAnnouncement}>知道了</button>}>
        <div className="release-notice">
          <span className="release-notice-icon"><Megaphone weight="fill" /></span>
          <div><h3>常用流程已经连起来</h3><p>模板、创作、配音、成片、发布登记和复盘可以按结果连续推进。</p></div>
          <ul>
            <li><Target /><span><strong>六个常用任务直接开工</strong><small>写文案、拆参考、账号分析、选题、预测和复盘。</small></span></li>
            <li><LockKey /><span><strong>模板会进入正确步骤</strong><small>文案进入创作，声音和剪辑模板进入生产工作台。</small></span></li>
            <li><CheckCircle /><span><strong>草稿和任务自动保留</strong><small>切换页面或重启客户端后，可以继续上次工作。</small></span></li>
          </ul>
        </div>
      </Modal>}
    </div>
    </MotionConfig>
  );
}

function PageLoading() {
  return <div className="page-loading-panel" role="status" aria-live="polite">
    <div className="page-loading-head"><span className="brand-mark"><MagicWand weight="fill" /></span><div><strong>正在打开页面</strong><small>常用操作马上可用</small></div></div>
    <div className="page-loading-grid"><Skeleton lines={5} /><Skeleton lines={5} /><Skeleton lines={5} /></div>
  </div>;
}

function MandatoryPasswordChange({ username }: { username: string }) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState("");
  const submit = async () => {
    setSaving(true);
    setFeedback("");
    try {
      await post("/api/auth/change-password", { current_password: currentPassword, new_password: newPassword });
      setFeedback("密码已更新，请使用新密码重新登录。");
      window.setTimeout(() => window.location.assign("/login"), 500);
    } catch (error: any) {
      setFeedback(error.message || "密码修改失败，请检查后重试。");
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="app-shell password-change-shell">
      <Modal title="先更新临时密码" onClose={() => undefined} dismissible={false} footer={<button className="button primary" onClick={submit} disabled={saving || !currentPassword || newPassword.length < 12}>保存并重新登录</button>}>
        <p className="modal-copy">账号 {username} 正在使用临时密码。为保护运营账号、素材和发布记录，请先设置一个至少 12 位的新密码。</p>
        <label className="field"><span>当前临时密码</span><input autoFocus type="password" autoComplete="current-password" value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} /></label>
        <label className="field"><span>新密码</span><input type="password" autoComplete="new-password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} /></label>
        {feedback && <p className="form-feedback" aria-live="polite">{feedback}</p>}
      </Modal>
    </div>
  );
}
