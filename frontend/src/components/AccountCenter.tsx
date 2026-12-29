import { useEffect, useRef, useState } from "react";
import { CaretUpDown, CheckCircle, Gauge, GearSix, Lock, SignOut, SlidersHorizontal, UserCircle } from "@phosphor-icons/react";
import { get, post } from "../api";
import type { AuthUser, NavKey, UserPreferences } from "../types";
import { Modal } from "./Modal";

export const DEFAULT_PREFERENCES: UserPreferences = {
  layout_density: "comfortable",
  sidebar_mode: "expanded",
  default_page: "agent",
  artifact_panel_default: true,
  reduce_motion: false,
  theme: "light",
  agent_response_style: "balanced",
  default_platform: "douyin",
  auto_memory: true,
  show_advanced_details: false,
};

type Props = {
  user: AuthUser | null;
  preferences: UserPreferences;
  onPreferences: (value: UserPreferences) => void;
  onNavigate: (key: NavKey) => void;
};

export function AccountCenter({ user, preferences, onPreferences, onNavigate }: Props) {
  const [open, setOpen] = useState(false);
  const [credits, setCredits] = useState<any>(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [passwords, setPasswords] = useState({ current_password: "", new_password: "" });
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    get<any>("/api/credits").then(setCredits).catch((error) => setFeedback(error.message));
    const close = (event: MouseEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", escape); };
  }, [open]);

  const update = async <K extends keyof UserPreferences>(key: K, value: UserPreferences[K]) => {
    const next = { ...preferences, [key]: value };
    onPreferences(next);
    setSaving(true);
    try {
      const result = await post<any>("/api/preferences", { preferences: { [key]: value } });
      onPreferences({ ...DEFAULT_PREFERENCES, ...(result.preferences || next) });
      setFeedback("偏好已保存");
    } catch (error: any) {
      onPreferences(preferences);
      setFeedback(error.message);
    } finally { setSaving(false); }
  };

  const changePassword = async () => {
    setSaving(true);
    try {
      await post("/api/auth/change-password", passwords);
      setPasswordOpen(false);
      setFeedback("密码已修改，请重新登录");
      window.setTimeout(() => window.location.reload(), 700);
    } catch (error: any) { setFeedback(error.message); } finally { setSaving(false); }
  };

  const logout = async () => {
    setSaving(true);
    try { await post("/api/auth/logout", {}); window.location.reload(); } catch (error: any) { setFeedback(error.message); setSaving(false); }
  };

  const transactions = (credits?.transactions || []).slice(0, 4);
  return (
    <div className="account-center" ref={root}>
      {open && <section className="account-popover" role="dialog" aria-label="个人中心" style={{ position: "fixed", left: 8, right: 8, top: 8, bottom: 8, width: "auto", maxWidth: 390, maxHeight: "calc(100dvh - 16px)", overflowY: "auto", margin: "0 auto" }}>
        <header className="account-head">
          <span className="account-avatar">{(user?.display_name || user?.username || "云").slice(0, 1)}</span>
          <div><strong>{user?.display_name || user?.username || "正在加载"}</strong><small>{user?.username || "未登录"} · {user?.role === "admin" ? "管理员" : "用户账号"}</small></div>
          <i className="state-tag published"><CheckCircle />已登录</i>
        </header>

        <div className="account-metrics">
          <article><span>可用积分</span><strong>{credits?.account?.balance ?? "—"}</strong><small>当前账号余额</small></article>
          <article><span>近期消耗</span><strong>{transactions.filter((item: any) => item.type === "debit").reduce((sum: number, item: any) => sum + Math.abs(Number(item.amount || 0)), 0)}</strong><small>最近 {transactions.length} 笔</small></article>
        </div>

        <details className="usage-details">
          <summary><Gauge />积分与近期用量</summary>
          <div>{transactions.length ? transactions.map((item: any) => <p key={item.id}><span>{item.reason || item.operation}</span><b className={Number(item.amount) < 0 ? "debit" : ""}>{Number(item.amount) > 0 ? "+" : ""}{item.amount}</b></p>) : <small>暂无积分记录</small>}</div>
        </details>

        <section className="preference-block">
          <div className="mini-section-title"><SlidersHorizontal />界面布局</div>
          <label><span>信息密度</span><select value={preferences.layout_density} onChange={(event) => update("layout_density", event.target.value as any)}><option value="comfortable">舒适</option><option value="compact">紧凑</option></select></label>
          <label><span>侧边栏</span><select value={preferences.sidebar_mode} onChange={(event) => update("sidebar_mode", event.target.value as any)}><option value="expanded">完整显示</option><option value="compact">仅图标</option></select></label>
          <label><span>界面主题</span><select value={preferences.theme} onChange={(event) => update("theme", event.target.value as any)}><option value="light">浅色</option><option value="dark">深色</option><option value="system">跟随系统</option></select></label>
          <label><span>默认首页</span><select value={preferences.default_page} onChange={(event) => update("default_page", event.target.value as NavKey)}><option value="agent">智能创作</option><option value="production">生产工作台</option><option value="shortvideo">短视频工厂</option><option value="templates">模板</option><option value="publishing">账号发布</option><option value="data">运营数据</option></select></label>
          <label className="toggle-line"><span>减少动态效果</span><input type="checkbox" checked={preferences.reduce_motion} onChange={(event) => update("reduce_motion", event.target.checked)} /></label>
        </section>

        <section className="preference-block">
          <div className="mini-section-title"><GearSix />Agent 偏好</div>
          <label><span>回复详细程度</span><select value={preferences.agent_response_style} onChange={(event) => update("agent_response_style", event.target.value as any)}><option value="concise">简洁结论</option><option value="balanced">平衡</option><option value="detailed">详细分析</option></select></label>
          <label><span>默认平台</span><select value={preferences.default_platform} onChange={(event) => update("default_platform", event.target.value as any)}><option value="douyin">抖音</option><option value="xiaohongshu">小红书</option><option value="wechat">视频号</option></select></label>
          <label className="toggle-line"><span>自动提取长期记忆</span><input type="checkbox" checked={preferences.auto_memory} onChange={(event) => update("auto_memory", event.target.checked)} /></label>
        </section>

        <footer className="account-actions">
          <button onClick={() => { setOpen(false); onNavigate("settings"); }}><UserCircle />完整设置</button>
          {user && <button onClick={() => setPasswordOpen(true)}><Lock />修改密码</button>}
          <button onClick={logout} disabled={saving}><SignOut />退出</button>
        </footer>
        {feedback && <p className="account-feedback">{feedback}</p>}
      </section>}
      <button className="user-card" onClick={() => setOpen((value) => !value)} aria-expanded={open} aria-haspopup="dialog">
        <span className="avatar">{(user?.display_name || user?.username || "云").slice(0, 1)}</span><div><strong>{user?.display_name || user?.username || "正在加载"}</strong><small>{user?.role === "admin" ? "管理员" : "用户账号"}</small></div><CaretUpDown />
      </button>
      {passwordOpen && <Modal title="修改登录密码" onClose={() => setPasswordOpen(false)} footer={<><button className="button" onClick={() => setPasswordOpen(false)}>取消</button><button className="button primary" onClick={changePassword} disabled={saving || passwords.new_password.length < 12}>保存并重新登录</button></>}><label className="field"><span>当前密码</span><input type="password" value={passwords.current_password} onChange={(event) => setPasswords((value) => ({ ...value, current_password: event.target.value }))} /></label><label className="field"><span>新密码（至少 12 位）</span><input type="password" value={passwords.new_password} onChange={(event) => setPasswords((value) => ({ ...value, new_password: event.target.value }))} /></label></Modal>}
    </div>
  );
}
