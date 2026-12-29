import { useEffect, useMemo, useState } from "react";
import { CheckCircle, Coins, Key, LinkSimple, Plus, UserGear, UsersThree, XCircle } from "@phosphor-icons/react";
import { del, get, post } from "../api";
import { Modal } from "./Modal";
import { AsyncButton, ConfirmAction, useToast } from "./ui";

type AccountMember = {
  account_id: string;
  owner_id: string;
  role: string;
  created_at?: string;
  user?: any;
};

export function AdminUsers() {
  const { notify } = useToast();
  const [users, setUsers] = useState<any[]>([]);
  const [accounts, setAccounts] = useState<any[]>([]);
  const [members, setMembers] = useState<AccountMember[]>([]);
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [memberUserId, setMemberUserId] = useState("");
  const [revokeMember, setRevokeMember] = useState<AccountMember | null>(null);
  const [editor, setEditor] = useState<any>(null);
  const [temporaryCredential, setTemporaryCredential] = useState<{ username: string; password: string } | null>(null);
  const [mode, setMode] = useState<"create" | "credits" | "password">("create");
  const [form, setForm] = useState<any>({ display_name: "", phone: "", role: "user", initial_credits: 500, amount: 500, password: "" });
  const [saving, setSaving] = useState(false);
  const [memberBusy, setMemberBusy] = useState(false);

  const load = async () => {
    const [userResult, accountResult] = await Promise.all([
      get<any>("/api/admin/users-overview"),
      get<any>("/api/accounts"),
    ]);
    const nextAccounts = accountResult.items || [];
    setUsers(userResult.users || []);
    setAccounts(nextAccounts);
    setSelectedAccountId((current) => nextAccounts.some((item: any) => item.id === current) ? current : String(nextAccounts[0]?.id || ""));
  };

  const loadMembers = async (accountId: string) => {
    if (!accountId) { setMembers([]); return; }
    setMemberBusy(true);
    try { setMembers((await get<any>(`/api/accounts/${encodeURIComponent(accountId)}/members`)).items || []); }
    catch (error: any) { notify(error.message, "error"); }
    finally { setMemberBusy(false); }
  };

  useEffect(() => { load().catch((error) => notify(error.message, "error")); }, []);
  useEffect(() => { loadMembers(selectedAccountId); }, [selectedAccountId]);

  const openCreate = () => { setMode("create"); setEditor({}); setForm({ display_name: "", phone: "", role: "user", initial_credits: 500 }); };
  const submit = async () => {
    setSaving(true);
    try {
      if (mode === "create") {
        const created = await post<any>("/api/users", form);
        if (created.temporary_password) {
          setTemporaryCredential({ username: String(created.user?.username || form.phone), password: String(created.temporary_password) });
        }
        notify("用户账号已创建，已展示一次性临时密码");
      } else if (mode === "credits") {
        await post("/api/credits/top-up", { account_id: editor.credit_account_id, amount: Number(form.amount || 0), reason: form.reason || "管理员补充积分" });
        notify("积分已到账");
      } else {
        const reset = await post<any>("/api/users/reset-password", { username: editor.username, password: form.password || "" });
        if (reset.temporary_password) {
          setTemporaryCredential({ username: String(reset.user?.username || editor.username), password: String(reset.temporary_password) });
        }
        notify(form.password ? "密码已重置" : "已生成一次性临时密码");
      }
      setEditor(null); await load();
    } catch (error: any) { notify(error.message, "error"); } finally { setSaving(false); }
  };

  const toggleStatus = async (user: any) => {
    setSaving(true);
    try { await post("/api/users/disable", { username: user.username, disabled: user.status !== "disabled" }); await load(); notify(user.status === "disabled" ? "账号已恢复" : "账号已停用"); }
    catch (error: any) { notify(error.message, "error"); } finally { setSaving(false); }
  };

  const toggleRole = async (user: any) => {
    setSaving(true);
    try { await post("/api/users/update", { username: user.username, role: user.role === "admin" ? "user" : "admin" }); await load(); notify("账号权限已更新"); }
    catch (error: any) { notify(error.message, "error"); } finally { setSaving(false); }
  };

  const grantMember = async () => {
    if (!selectedAccountId || !memberUserId) return;
    setMemberBusy(true);
    try {
      await post(`/api/accounts/${encodeURIComponent(selectedAccountId)}/members`, { user_id: memberUserId, role: "operator" });
      setMemberUserId("");
      await loadMembers(selectedAccountId);
      notify("用户已获运营账号授权");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setMemberBusy(false); }
  };

  const removeMember = async () => {
    if (!revokeMember || !selectedAccountId) return;
    setMemberBusy(true);
    try {
      await del(`/api/accounts/${encodeURIComponent(selectedAccountId)}/members/${encodeURIComponent(revokeMember.owner_id)}`);
      setRevokeMember(null);
      await loadMembers(selectedAccountId);
      notify("运营账号授权已撤销");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setMemberBusy(false); }
  };

  const availableUsers = useMemo(() => {
    const assigned = new Set(members.map((item) => item.owner_id));
    return users.filter((user) => user.status !== "disabled" && !assigned.has(String(user.id || user.username)));
  }, [members, users]);
  const selectedAccount = accounts.find((item) => item.id === selectedAccountId);

  return <section className="admin-users">
    <div className="section-head"><div><h2>用户与积分中心</h2><p>创建用户、调整权限、停用账号、补充积分，并管理每个运营账号的使用成员。</p></div><button className="button primary" onClick={openCreate}><Plus />添加用户</button></div>
    <div className="employee-summary"><article><UsersThree /><div><strong>{users.length}</strong><small>账号总数</small></div></article><article><CheckCircle /><div><strong>{users.filter((item) => item.status !== "disabled").length}</strong><small>正常使用</small></div></article><article><Coins /><div><strong>{users.reduce((sum, item) => sum + Number(item.credit_balance || 0), 0)}</strong><small>团队剩余积分</small></div></article></div>
    <div className="employee-table"><div className="employee-head"><span>用户</span><span>权限</span><span>积分</span><span>状态</span><span>操作</span></div>{users.length ? users.map((user) => <article key={user.id}><div><strong>{user.display_name || user.username}</strong><small>{user.phone || user.username}</small></div><button className="state-button" onClick={() => toggleRole(user)} disabled={saving}>{user.role === "admin" ? "管理员" : "用户"}</button><div><strong>{user.credit_balance}</strong><small>近期消费 {user.recent_spend}</small></div><i className={`state-tag ${user.status === "disabled" ? "failed" : "published"}`}>{user.status === "disabled" ? "已停用" : "正常"}</i><div className="employee-actions"><button className="button tiny" onClick={() => { setMode("credits"); setEditor(user); setForm({ amount: 500, reason: "管理员补充积分" }); }}><Coins />补积分</button><button className="button tiny" onClick={() => { setMode("password"); setEditor(user); setForm({ password: "" }); }}><Key />重置密码</button><button className={`button tiny ${user.status === "disabled" ? "subtle" : "danger-ghost"}`} onClick={() => toggleStatus(user)}>{user.status === "disabled" ? "恢复" : "停用"}</button></div></article>) : <div className="mini-empty">当前没有可管理的用户账号。</div>}</div>

    <section className="account-access-panel">
      <div className="section-head"><div><h3>运营账号授权</h3><p>一个用户可以同时负责多个商家或不同风格账号。授权只影响当前选中的运营账号，不会共享个人记忆。</p></div><LinkSimple /></div>
      {accounts.length ? <>
        <label className="field account-access-select"><span>选择运营账号</span><select value={selectedAccountId} onChange={(event) => setSelectedAccountId(event.target.value)}>{accounts.map((account) => <option value={account.id} key={account.id}>{account.name} · {account.platform === "xiaohongshu" ? "小红书" : account.platform === "wechat" ? "视频号" : "抖音"}</option>)}</select></label>
        {selectedAccount && <div className="account-access-meta"><strong>{selectedAccount.name}</strong><span>{selectedAccount.visibility === "team" ? "团队共享，按授权使用" : "私有账号，按授权使用"}</span><span>{members.length} 位成员</span></div>}
        <div className="account-access-add"><select aria-label="选择用户" value={memberUserId} onChange={(event) => setMemberUserId(event.target.value)}><option value="">选择要授权的用户</option>{availableUsers.map((user) => <option key={user.id} value={user.id}>{user.display_name || user.username} · {user.username}</option>)}</select><AsyncButton className="button primary" busy={memberBusy} disabled={!memberUserId} onClick={grantMember}><Plus />授权</AsyncButton></div>
        <div className="account-member-list">{memberBusy && !members.length ? <p className="mini-empty">正在读取成员...</p> : members.length ? members.map((member) => <article key={member.owner_id}><span className="member-avatar">{String(member.user?.display_name || member.user?.username || member.owner_id).slice(0, 1)}</span><div><strong>{member.user?.display_name || member.user?.username || member.owner_id}</strong><small>{member.user?.username || member.owner_id} · {member.role === "owner" ? "账号所有者" : "运营成员"}</small></div>{member.role === "owner" ? <i className="state-tag published">所有者</i> : <button className="button tiny danger-ghost" onClick={() => setRevokeMember(member)} disabled={memberBusy}><XCircle />撤销授权</button>}</article>) : <p className="mini-empty">还没有成员授权。所有者始终保留访问权。</p>}</div>
      </> : <p className="mini-empty">还没有运营账号，请先在账号切换器中创建。</p>}
    </section>

    {editor && <Modal title={mode === "create" ? "添加用户账号" : mode === "credits" ? `给 ${editor.display_name || editor.username} 补积分` : `重置 ${editor.display_name || editor.username} 的密码`} onClose={() => setEditor(null)} footer={<><button className="button" onClick={() => setEditor(null)}>取消</button><AsyncButton className="button primary" busy={saving} onClick={submit} disabled={(mode === "create" && (!form.display_name || !/^1[3-9]\d{9}$/.test(form.phone))) || (mode === "credits" && Number(form.amount) <= 0) || (mode === "password" && form.password && form.password.length < 12)}><UserGear />确认</AsyncButton></>}>
      {mode === "create" && <><label className="field"><span>姓名</span><input autoFocus value={form.display_name} onChange={(event) => setForm((value: any) => ({ ...value, display_name: event.target.value }))} /></label><label className="field"><span>手机号（登录账号）</span><input value={form.phone} onChange={(event) => setForm((value: any) => ({ ...value, phone: event.target.value.replace(/\D/g, "").slice(0, 11) }))} /></label><label className="field"><span>权限</span><select value={form.role} onChange={(event) => setForm((value: any) => ({ ...value, role: event.target.value }))}><option value="user">用户</option><option value="admin">管理员</option></select></label><label className="field"><span>初始积分</span><input type="number" min="0" value={form.initial_credits} onChange={(event) => setForm((value: any) => ({ ...value, initial_credits: Number(event.target.value) }))} /></label><p className="modal-copy">未填写独立密码时，系统会生成一次性临时密码并仅展示这一次；用户首次登录后必须修改。</p></>}
      {mode === "credits" && <><label className="field"><span>增加积分</span><input autoFocus type="number" min="1" value={form.amount} onChange={(event) => setForm((value: any) => ({ ...value, amount: Number(event.target.value) }))} /></label><label className="field"><span>原因</span><input value={form.reason} onChange={(event) => setForm((value: any) => ({ ...value, reason: event.target.value }))} /></label></>}
      {mode === "password" && <><label className="field"><span>新密码（留空则生成一次性临时密码）</span><input autoFocus type="password" value={form.password} onChange={(event) => setForm({ password: event.target.value })} /></label><p className="modal-copy">自定义密码至少 12 位；留空只适用于用户账号。</p></>}
      </Modal>}
    {temporaryCredential && <Modal title="交付一次性临时密码" onClose={() => setTemporaryCredential(null)} footer={<button className="button primary" onClick={() => setTemporaryCredential(null)}>已记录</button>}>
      <p className="modal-copy">请安全地交给账号所有人。关闭后不再显示，首次登录后必须修改。</p>
      <label className="field"><span>登录账号</span><input readOnly value={temporaryCredential.username} onFocus={(event) => event.currentTarget.select()} /></label>
      <label className="field"><span>一次性临时密码</span><input autoFocus readOnly value={temporaryCredential.password} onFocus={(event) => event.currentTarget.select()} /></label>
    </Modal>}
    <ConfirmAction open={Boolean(revokeMember)} itemName={String(revokeMember?.user?.display_name || revokeMember?.owner_id || "用户")} title="确认撤销运营账号授权" actionLabel="继续撤销" confirmationText="撤销授权" description="撤销后该用户将立即无法进入当前运营账号，但不会删除用户、内容或历史数据。" onClose={() => setRevokeMember(null)} onConfirm={removeMember} busy={memberBusy} />
  </section>;
}
