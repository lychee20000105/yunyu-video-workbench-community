import { useEffect, useMemo, useRef, useState } from "react";
import {
  Archive, ArrowClockwise, ArrowCounterClockwise, ArrowRight, ChartLine, CheckCircle, Copy,
  DownloadSimple, FileText, FloppyDisk, Gauge, Lightbulb, ListMagnifyingGlass, LockKey,
  MagicWand, MagnifyingGlass, PaperPlaneRight, PaperPlaneTilt, PencilSimple, Plus,
  SidebarSimple, Sparkle, SpinnerGap, Stop, Target, UserFocus, WarningCircle,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { eventStream, get, patch, post } from "../api";
import { EmptyState, Skeleton, Tooltip, useToast } from "../components/ui";
import { Modal } from "../components/Modal";
import { AccountIntake } from "../components/AccountIntake";
import type { Artifact, Message, NavKey, OperatingAccount, TemplateItem, Thread, UserPreferences } from "../types";

type Task = {
  id: string;
  action: string;
  title: string;
  description: string;
  starter: string;
  icon: typeof MagicWand;
};

const TASKS: Task[] = [
  { id: "write", action: "write", title: "写一条文案", description: "从主题到可直接拍摄的成稿", starter: "请帮我写一条能直接拍的短视频文案。主题和已知事实是：\n", icon: MagicWand },
  { id: "reference", action: "breakdown", title: "拆解参考内容", description: "提炼结构和规律，不照抄原句", starter: "请拆解下面的参考内容，提炼能迁移的结构和方法：\n", icon: ListMagnifyingGlass },
  { id: "account", action: "account_analysis", title: "分析账号", description: "看清定位、人群和优先动作", starter: "请分析这个账号，先给结论，再给三个最优先动作。账号情况是：\n", icon: UserFocus },
  { id: "topics", action: "topic_plan", title: "做选题计划", description: "给稳妥选题和实验选题", starter: "请为这个账号做下一轮选题计划。业务、人群和目标是：\n", icon: Lightbulb },
  { id: "predict", action: "predict", title: "预测流量", description: "锁定区间、概率、依据和风险", starter: "请对下面这版最终稿做发布前预测并锁定记录：\n", icon: Gauge },
  { id: "retro", action: "retro", title: "发布复盘", description: "对照预测和真实数据找规律", starter: "请复盘这条已发布内容。预测、发布时间和真实数据如下：\n", icon: ChartLine },
];

TASKS[TASKS.length - 1] = {
  ...TASKS[TASKS.length - 1],
  description: `${TASKS[TASKS.length - 1].description}，分析运营数据后再定下一轮`,
};

type TemplateIntent = { id: string; nonce: number } | null;

export function AgentPage({
  account,
  onCreateAccount,
  onAccountUpdated,
  onSendToVoice,
  onNavigate,
  preferences,
  templateIntent,
}: {
  account: OperatingAccount | null;
  onCreateAccount: () => void;
  onAccountUpdated: (account: OperatingAccount) => void;
  onSendToVoice: (content: string) => void;
  onNavigate: (nav: NavKey) => void;
  preferences: UserPreferences;
  templateIntent?: TemplateIntent;
}) {
  const { notify } = useToast();
  const [threads, setThreads] = useState<Thread[]>([]);
  const [threadsLoading, setThreadsLoading] = useState(true);
  const [threadId, setThreadId] = useState("");
  const [threadSearch, setThreadSearch] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [taskId, setTaskId] = useState("write");
  const [input, setInput] = useState("");
  const [runId, setRunId] = useState("");
  const [runState, setRunState] = useState<"idle" | "running" | "failed" | "cancelled">("idle");
  const [runError, setRunError] = useState("");
  const [detailEvents, setDetailEvents] = useState<string[]>([]);
  const [calibration, setCalibration] = useState<any>({ calibration_samples: 0, confidence_label: "极低", pending_retros: 0 });
  const [accountObservations, setAccountObservations] = useState<any[]>([]);
  const [accountReviewBusy, setAccountReviewBusy] = useState("");
  const [editingIntake, setEditingIntake] = useState(false);
  const [showArtifacts, setShowArtifacts] = useState(() => preferences.artifact_panel_default && window.innerWidth >= 1180);
  const [showThreads, setShowThreads] = useState(false);
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [renameThread, setRenameThread] = useState<Thread | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const streamRef = useRef<EventSource | null>(null);
  const messageScroll = useRef<HTMLDivElement>(null);
  const createdInitialThread = useRef(false);
  const threadAccountId = useRef("");
  const threadLoadSequence = useRef(0);
  const activeThreadId = useRef("");
  const streamSequence = useRef(0);

  const selectedTask = useMemo(() => TASKS.find((task) => task.id === taskId) || TASKS[0], [taskId]);
  const latestArtifact = artifacts[0];
  const prediction = latestArtifact?.metadata?.prediction as any;
  const visibleThreads = useMemo(() => threads.filter((thread) => {
    const archived = Boolean(thread.archived);
    return archived === showArchived && (!threadSearch.trim() || thread.title.toLowerCase().includes(threadSearch.trim().toLowerCase()));
  }), [threads, showArchived, threadSearch]);

  const loadThreads = async () => {
    if (!account) { setThreads([]); setThreadsLoading(false); return; }
    const accountId = account.id;
    const sequence = ++threadLoadSequence.current;
    setThreadsLoading(true);
    try {
      const data = await get<{ items: Thread[] }>(`/api/agent/threads?include_archived=true&account_id=${encodeURIComponent(accountId)}`);
      if (sequence !== threadLoadSequence.current || account?.id !== accountId) return;
      if (!data.items.length && !createdInitialThread.current) {
        createdInitialThread.current = true;
        const created = await post<Thread>("/api/agent/threads", { title: "新对话", account_id: accountId });
        if (sequence !== threadLoadSequence.current || account?.id !== accountId) return;
        setThreads([created]);
        threadAccountId.current = accountId;
        activeThreadId.current = created.id;
        setThreadId(created.id);
      } else {
        setThreads(data.items);
        const currentThreadIsForAccount = threadAccountId.current === accountId && data.items.some((item) => item.id === threadId);
        if (!currentThreadIsForAccount) {
          threadAccountId.current = accountId;
          const nextThreadId = data.items.find((item) => !item.archived)?.id || data.items[0]?.id || "";
          activeThreadId.current = nextThreadId;
          setThreadId(nextThreadId);
        }
      }
    } finally {
      if (sequence === threadLoadSequence.current) setThreadsLoading(false);
    }
  };

  const loadCalibration = async () => {
    if (!account || account.intake?.status !== "completed") {
      setCalibration({ calibration_samples: 0, confidence_label: "极低", pending_retros: 0 });
      return;
    }
    setCalibration(await get<any>(`/api/content/calibration/status?account_id=${encodeURIComponent(account.id)}`));
  };
  const loadAccountObservations = async () => {
    if (!account) { setAccountObservations([]); return; }
    const result = await get<{ items: any[] }>(`/api/accounts/${encodeURIComponent(account.id)}/observations?include_closed=true`);
    setAccountObservations(result.items || []);
  };
  useEffect(() => {
    streamSequence.current += 1;
    streamRef.current?.close();
    streamRef.current = null;
    threadLoadSequence.current += 1;
    createdInitialThread.current = false;
    threadAccountId.current = "";
    activeThreadId.current = "";
    setThreadId("");
    setThreads([]);
    setMessages([]);
    setArtifacts([]);
    setEditingIntake(false);
    setAccountObservations([]);
    loadThreads().catch(() => setThreads([]));
    loadCalibration().catch(() => undefined);
    loadAccountObservations().catch(() => undefined);
    get<TemplateItem[]>("/api/templates?type=copy").then(setTemplates).catch(() => setTemplates([]));
    setRunId("");
    setRunState("idle");
    setRunError("");
    setDetailEvents([]);
    return () => {
      streamSequence.current += 1;
      streamRef.current?.close();
      streamRef.current = null;
    };
  }, [account?.id]);
  useEffect(() => {
    if (!templateIntent?.id) return;
    setTemplateId(templateIntent.id);
    setTaskId("write");
    setInput("请按已选模板帮我写一条内容。主题和已知事实是：\n");
    window.setTimeout(() => document.getElementById("agent-composer")?.focus(), 0);
  }, [templateIntent?.nonce]);
  useEffect(() => {
    if (!threadId || !account?.id || threadAccountId.current !== account.id) { setMessages([]); setArtifacts([]); return; }
    const requestedThreadId = threadId;
    get<{ messages: Message[]; artifacts: Artifact[] }>(`/api/agent/threads/${encodeURIComponent(requestedThreadId)}?account_id=${encodeURIComponent(account?.id || "")}`)
      .then((data) => { if (activeThreadId.current !== requestedThreadId) return; setMessages(data.messages || []); setArtifacts(data.artifacts || []); })
      .catch((error) => setRunError(error.message));
  }, [threadId, account?.id]);
  useEffect(() => { messageScroll.current?.scrollTo({ top: messageScroll.current.scrollHeight, behavior: preferences.reduce_motion ? "auto" : "smooth" }); }, [messages, preferences.reduce_motion]);
  useEffect(() => () => streamRef.current?.close(), []);
  useEffect(() => { setShowArtifacts(preferences.artifact_panel_default && window.innerWidth >= 900); }, [preferences.artifact_panel_default]);

  const refreshThread = async (id = threadId) => {
    if (!id) return;
    const data = await get<{ messages: Message[]; artifacts: Artifact[] }>(`/api/agent/threads/${encodeURIComponent(id)}?account_id=${encodeURIComponent(account?.id || "")}`);
    if (activeThreadId.current !== id) return;
    setMessages(data.messages || []);
    setArtifacts(data.artifacts || []);
  };

  const createThread = async () => {
    if (!account) return;
    const created = await post<Thread>("/api/agent/threads", { title: "新对话", account_id: account.id });
    setThreads((current) => [created, ...current]);
    threadAccountId.current = account.id;
    activeThreadId.current = created.id;
    setThreadId(created.id);
    setMessages([]);
    setArtifacts([]);
    setRunState("idle");
    setShowArchived(false);
  };

  const updateThread = async (thread: Thread, updates: Record<string, unknown>) => {
    await post(`/api/agent/threads/${encodeURIComponent(thread.id)}`, updates);
    await loadThreads();
  };

  const chooseTask = (task: Task) => {
    setTaskId(task.id);
    setInput(task.starter);
    setRunError("");
    setShowThreads(false);
    if (task.id !== "write") setTemplateId("");
    window.setTimeout(() => document.getElementById("agent-composer")?.focus(), 0);
  };

  const selectThread = (id: string) => {
    if (id === threadId) { setShowThreads(false); return; }
    activeThreadId.current = id;
    streamSequence.current += 1;
    streamRef.current?.close();
    streamRef.current = null;
    setThreadId(id);
    setRunId("");
    setRunState("idle");
    setRunError("");
    setDetailEvents([]);
    setShowThreads(false);
  };

  const finishWithError = (source: EventSource, event: MessageEvent, state: "failed" | "cancelled", sequence: number) => {
    if (sequence !== streamSequence.current) return;
    source.close();
    let data: any = {};
    try { data = JSON.parse(event.data); } catch { /* Keep the user-facing fallback below. */ }
    const message = String(data.payload?.message || (state === "cancelled" ? "已停止生成。" : "生成失败，请重试。"));
    setRunState(state);
    setRunError(message);
    setMessages((current) => current.map((item, index) => index === current.length - 1 && item.pending ? { ...item, pending: false, error: state === "failed", content: item.content || message } : item));
  };

  const attachStream = (run: any) => {
    const sequence = ++streamSequence.current;
    const streamThreadId = String(run.thread_id || "");
    streamRef.current?.close();
    setRunId(run.id);
    const source = eventStream(run.id, 0, account?.id || "");
    streamRef.current = source;
    const isCurrentStream = () => sequence === streamSequence.current && activeThreadId.current === streamThreadId;
    source.addEventListener("message.delta", (event) => {
      if (!isCurrentStream()) return;
      let data: any = {};
      try { data = JSON.parse((event as MessageEvent).data); } catch { return; }
      const delta = String(data.payload?.text || "");
      setMessages((current) => current.map((item, index) => index === current.length - 1 ? { ...item, pending: false, content: item.content + delta } : item));
    });
    source.addEventListener("tool.started", (event) => {
      if (!isCurrentStream()) return;
      let data: any = {};
      try { data = JSON.parse((event as MessageEvent).data); } catch { return; }
      setDetailEvents((current) => [...current, `正在处理：${toolLabel(data.payload?.tool)}`]);
    });
    source.addEventListener("tool.completed", (event) => {
      if (!isCurrentStream()) return;
      let data: any = {};
      try { data = JSON.parse((event as MessageEvent).data); } catch { return; }
      setDetailEvents((current) => [...current, `已完成：${toolLabel(data.payload?.tool)}`]);
    });
    source.addEventListener("artifact.created", () => {
      if (isCurrentStream()) setDetailEvents((current) => [...current, "结果已保存"]);
    });
    source.addEventListener("run.completed", async () => {
      if (!isCurrentStream()) return;
      source.close();
      setRunState("idle");
      try {
        await refreshThread(run.thread_id);
        if (!isCurrentStream()) return;
        await Promise.all([loadThreads(), loadCalibration(), loadAccountObservations()]);
      } catch (error: any) {
        if (sequence === streamSequence.current) notify(error.message || "结果已生成，但页面刷新失败，请重新打开当前会话", "error");
      }
    });
    source.addEventListener("run.failed", (event) => finishWithError(source, event as MessageEvent, "failed", sequence));
    source.addEventListener("run.cancelled", (event) => finishWithError(source, event as MessageEvent, "cancelled", sequence));
    source.onerror = () => {
      if (isCurrentStream() && source.readyState === EventSource.CONNECTING) setDetailEvents((current) => [...current, "连接短暂中断，正在恢复已保存内容"]);
    };
  };

  const start = async (override?: string) => {
    if (!account || account.intake?.status !== "completed") return;
    const text = String(override ?? input).trim();
    if (!text || runState === "running") return;
    streamRef.current?.close();
    setRunState("running");
    setRunError("");
    setDetailEvents([`当前任务：${selectedTask.title}`]);
    setMessages((current) => [...current, { role: "user", content: text }, { role: "assistant", content: "", pending: true }]);
    setInput("");
    try {
      const run = await post<any>("/api/agent/runs", {
        thread_id: threadId,
        message: text,
        action: selectedTask.action,
        template_id: selectedTask.id === "write" ? templateId : "",
        account_id: account.id,
      });
      if (!threadId) { activeThreadId.current = run.thread_id; setThreadId(run.thread_id); }
      attachStream(run);
    } catch (error) {
      const message = error instanceof Error ? error.message : "智能创作未能开始。";
      setRunState("failed");
      setRunError(message);
      setMessages((current) => current.map((item, index) => index === current.length - 1 ? { ...item, pending: false, error: true, content: "没有完成，请按下方提示重试。" } : item));
    }
  };

  const retry = async () => {
    if (!runId) return;
    const retryRunId = runId;
    setRunState("running");
    setRunError("");
    setMessages((current) => [...current, { role: "assistant", content: "", pending: true }]);
    try {
      const next = await post<any>(`/api/agent/runs/${encodeURIComponent(retryRunId)}/retry`, { template_id: templateId, account_id: account?.id || "" });
      attachStream(next);
    } catch (error: any) {
      const message = error instanceof Error ? error.message : "重试没有开始，请稍后再试";
      setRunState("failed");
      setRunError(message);
      setMessages((current) => current.map((item, index) => index === current.length - 1 && item.pending ? { ...item, pending: false, error: true, content: message } : item));
    }
  };

  const saveTemplate = async (artifact: Artifact) => {
    await post("/api/templates", { type: "copy", name: artifact.title, description: "来自智能创作", payload: { prompt: "保持这版内容的结构和表达节奏，所有事实以本轮输入为准。", example: artifact.content } });
    notify("已保存到文案模板");
  };
  const exportText = (artifact: Artifact) => {
    const url = URL.createObjectURL(new Blob([artifact.content], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${artifact.title || "云屿内容"}.txt`;
    link.click();
    URL.revokeObjectURL(url);
  };
  const registerPublish = (artifact: Artifact) => {
    window.sessionStorage.setItem("yunyu-publish-draft", JSON.stringify({ title: artifact.title, caption: artifact.content }));
    onNavigate("publishing");
  };
  const startRetro = (artifact: Artifact) => {
    chooseTask(TASKS.find((task) => task.id === "retro")!);
    setInput(`请复盘这条内容。发布前内容如下：\n${artifact.content}\n\n真实平台数据：\n`);
  };

  const updateObservation = async (observation: any, status: "verified" | "refuted") => {
    setAccountReviewBusy(observation.id);
    try {
      await patch(`/api/accounts/${encodeURIComponent(account?.id || "")}/observations/${encodeURIComponent(observation.id)}`, {
        status,
        direction: status === "verified" ? "matched" : "lower",
      });
      await loadAccountObservations();
      notify(status === "verified" ? "判断已标记为已验证" : "判断已标记为已推翻");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setAccountReviewBusy(""); }
  };

  return <div className={`agent-layout agent-v130 ${showArtifacts ? "with-artifacts" : ""}`}>
    <aside className={`agent-rail panel ${showThreads ? "mobile-open" : ""}`}>
      <div className="section-head"><div><h2>我的会话</h2><p>{showArchived ? "已归档，可随时恢复" : "自动保存，重启可继续"}</p></div><button className="button tiny new-thread-button" onClick={account ? createThread : onCreateAccount} aria-label={account ? "新建会话" : "创建运营账号"}><Plus />{account ? "新建会话" : "新建账号"}</button></div>
      <label className="rail-search"><MagnifyingGlass /><input value={threadSearch} onChange={(event) => setThreadSearch(event.target.value)} placeholder="搜索会话" /></label>
      <div className="rail-tabs"><button className={!showArchived ? "active" : ""} onClick={() => setShowArchived(false)}>最近</button><button className={showArchived ? "active" : ""} onClick={() => setShowArchived(true)}>已归档</button></div>
      <div className="thread-list rich">
        {threadsLoading ? <Skeleton lines={5} /> : visibleThreads.length ? visibleThreads.map((thread) => <motion.article layout key={thread.id} className={threadId === thread.id ? "active" : ""}><button className="thread-main" onClick={() => selectThread(thread.id)}><span>{thread.title}</span><small>{formatDate(thread.updated_at)}</small></button><div className="thread-actions"><Tooltip label="重命名"><button onClick={() => { setRenameThread(thread); setRenameValue(thread.title); }} aria-label="重命名会话"><PencilSimple /></button></Tooltip><Tooltip label={showArchived ? "恢复" : "归档"}><button onClick={() => updateThread(thread, { archived: !showArchived })} aria-label={showArchived ? "恢复会话" : "归档会话"}>{showArchived ? <ArrowCounterClockwise /> : <Archive />}</button></Tooltip></div></motion.article>) : <EmptyState compact icon={showArchived ? <Archive /> : <Sparkle />} title={showArchived ? "没有已归档会话" : "还没有匹配会话"} description={showArchived ? "归档后的会话会出现在这里。" : "换个关键词，或新建一次创作。"} />}
      </div>
      <div className="agent-calibration-summary"><span>内容方法正在校准</span><div><strong>{calibration.calibration_samples || 0}</strong><small>复盘样本</small><strong>{calibration.pending_retros || 0}</strong><small>待复盘</small></div><p>当前置信度：{calibration.confidence_label || "极低"}</p></div>
      {account && account.intake?.status === "completed" && <AccountReviewPanel account={account} observations={accountObservations} busy={accountReviewBusy} onEdit={() => setEditingIntake(true)} onUpdate={updateObservation} />}
    </aside>
    {showThreads && <button className="agent-rail-shade" onClick={() => setShowThreads(false)} aria-label="关闭会话列表" />}

    <section className="conversation panel">
      <header className="conversation-head"><button className="task-drawer-trigger icon-button" onClick={() => setShowThreads(true)} aria-label="打开会话列表"><ListMagnifyingGlass /></button><div><span className="workflow-method"><Sparkle />内容运营助手</span><h2>{selectedTask.title}</h2></div><button className="button subtle" onClick={() => setShowArtifacts((value) => !value)}><SidebarSimple />{showArtifacts ? "收起结果" : "查看结果"}</button></header>
      <div className="messages" ref={messageScroll}>
        {!account && <EmptyState icon={<UserFocus />} title="先创建一个运营账号" description="给品牌、商家或栏目起一个名称，再添加抖音、小红书、快手、视频号账号；内容和复盘统一保存在这里。" action={<button className="button primary" onClick={onCreateAccount}><Plus />创建运营账号</button>} />}
        {account && (account.intake?.status !== "completed" || editingIntake) && <AccountIntake account={account} onComplete={(updated) => { onAccountUpdated(updated); setEditingIntake(false); loadAccountObservations().catch(() => undefined); }} onCancel={account.intake?.status === "completed" ? () => setEditingIntake(false) : undefined} />}
        {account && account.intake?.status === "completed" && !editingIntake && !messages.length && <div className="agent-welcome beginner-welcome"><div><span>今天想先做什么？</span><h2>从一个明确结果开始</h2><p>当前使用：{account.name}。选一个任务，把已有内容直接发给我。</p></div><div className="beginner-task-grid">{TASKS.map((task) => <motion.button key={task.id} whileHover={{ y: -2 }} whileTap={{ scale: .985 }} onClick={() => chooseTask(task)}><task.icon /><span><strong>{task.title}</strong><small>{task.description}</small></span><ArrowRight /></motion.button>)}</div><div className="welcome-foot"><span><CheckCircle />会话自动保存</span><span><LockKey />预测保存后不可覆盖</span></div></div>}
        <AnimatePresence initial={false}>{messages.map((message, index) => <motion.article initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .18 }} key={`${message.id || "local"}-${index}`} className={`message ${message.role} ${message.error ? "error" : ""}`}><div className="message-avatar">{message.role === "user" ? "我" : <Sparkle weight="fill" />}</div><div className="message-body">{message.pending && !message.content ? <span className="thinking"><SpinnerGap className="spin" />正在处理，请稍候</span> : <p>{message.content}</p>}{message.role === "assistant" && message.content && <div className="message-tools"><button onClick={() => navigator.clipboard.writeText(message.content).then(() => notify("已复制"))}><Copy />复制</button><button onClick={() => setInput(`请基于上一版继续修改：\n${message.content.slice(0, 1200)}`)}><ArrowClockwise />继续修改</button></div>}</div></motion.article>)}</AnimatePresence>
      </div>
      {(runState === "failed" || runState === "cancelled") && <div className={`inline-result ${runState}`}><WarningCircle /><span><strong>{runState === "cancelled" ? "已停止" : "没有完成"}</strong><small>{runError}</small></span><button onClick={retry}><ArrowClockwise />重试</button></div>}
      <details className="run-details" open={preferences.show_advanced_details || undefined}><summary>运行详情 <span>查看记忆、步骤和失败原因</span></summary><div>{detailEvents.length ? detailEvents.map((item, index) => <p key={index}><CheckCircle />{item}</p>) : <p>开始后显示处理步骤。</p>}</div></details>
      <div className="composer">
        <div className="composer-context"><select value={taskId} onChange={(event) => chooseTask(TASKS.find((task) => task.id === event.target.value) || TASKS[0])} aria-label="选择任务">{TASKS.map((task) => <option key={task.id} value={task.id}>{task.title}</option>)}</select>{selectedTask.id === "write" && <select value={templateId} onChange={(event) => setTemplateId(event.target.value)} aria-label="选择文案模板"><option value="">不使用模板</option>{templates.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}</div>
        <textarea id="agent-composer" aria-label="描述这次内容任务" value={input} onChange={(event) => setInput(event.target.value)} disabled={!account || account.intake?.status !== "completed"} placeholder={account?.intake?.status === "completed" ? `${selectedTask.title}：直接粘贴主题、文案或数据` : "填写账号资料后才能开始创作"} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); start(); } }} />
        <div className="composer-foot"><span>{account?.intake?.status === "completed" ? "Enter 发送，Shift + Enter 换行" : "填写账号资料后，这里会变成可输入的创作区"}</span>{runState === "running" ? <button className="button danger" onClick={() => runId && post(`/api/agent/runs/${encodeURIComponent(runId)}/cancel?account_id=${encodeURIComponent(account?.id || "")}`, {})}><Stop weight="fill" />停止</button> : <button className="button primary" onClick={() => start()} disabled={!input.trim() || !account || account.intake?.status !== "completed"}><PaperPlaneRight weight="fill" />发送</button>}</div>
      </div>
    </section>

    <AnimatePresence>{showArtifacts && <motion.aside className="artifact-panel panel" initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: 12 }} transition={{ duration: .18 }}><div className="section-head"><div><h2>本次结果</h2><p>{latestArtifact?.metadata?.locked ? "预测已锁定" : "结果已自动保存"}</p></div><button className="icon-button" onClick={() => setShowArtifacts(false)} aria-label="关闭结果"><SidebarSimple /></button></div>{latestArtifact ? <div className="artifact-card">{prediction && <div className="prediction-summary"><div><span><LockKey weight="fill" />发布前预测</span><strong>{prediction.traffic_range}</strong><small>中枢 {prediction.center_estimate}</small></div><div className="probability-grid">{(prediction.probabilities || []).map((item: any) => <span key={item.bucket}><small>{item.bucket}</small><b>{item.probability}%</b></span>)}</div><p>{prediction.confidence}</p></div>}<span className="artifact-kind"><FileText />{kindLabel(latestArtifact.kind)}</span><h3>{latestArtifact.title}</h3><p>{latestArtifact.content}</p><div className="artifact-actions"><button className="button" onClick={() => setInput(`请继续修改这版结果：\n${latestArtifact.content.slice(0, 1600)}`)}><ArrowClockwise />继续修改</button>{latestArtifact.kind === "copy" && <button className="button" onClick={() => saveTemplate(latestArtifact)}><FloppyDisk />保存模板</button>}{latestArtifact.kind === "copy" && <button className="button primary" onClick={() => onSendToVoice(latestArtifact.content)}><ArrowRight />进入配音</button>}<button className="button" onClick={() => exportText(latestArtifact)}><DownloadSimple />导出</button><button className="button" onClick={() => registerPublish(latestArtifact)}><PaperPlaneTilt />登记发布</button><button className="button" onClick={() => startRetro(latestArtifact)}><ChartLine />进入复盘</button></div></div> : <EmptyState icon={<FileText />} title="结果会出现在这里" description="文案、分析和预测都会自动保存。" />}</motion.aside>}</AnimatePresence>

    {renameThread && <Modal title="重命名会话" onClose={() => setRenameThread(null)} footer={<><button className="button" onClick={() => setRenameThread(null)}>取消</button><button className="button primary" disabled={!renameValue.trim()} onClick={async () => { await updateThread(renameThread, { title: renameValue.trim() }); setRenameThread(null); notify("会话名称已更新"); }}>保存</button></>}><label className="field"><span>会话名称</span><input autoFocus value={renameValue} onChange={(event) => setRenameValue(event.target.value)} maxLength={80} /></label></Modal>}
  </div>;
}

const INTAKE_SECTION_LABELS: Record<string, string> = {
  identity: "业务与产品",
  positioning: "账号定位",
  audience: "受众与转化",
  history: "历史与基线",
  benchmarks: "参考与边界",
};

const INTAKE_FIELD_LABELS: Record<string, string> = {
  business: "业务",
  offer: "产品",
  positioning: "定位",
  style: "风格",
  audience: "受众",
  conversion_path: "下一步",
  history: "历史内容",
  baseline: "当前基线",
  benchmarks: "参考案例",
  constraints: "限制",
};

function AccountReviewPanel({ account, observations, busy, onEdit, onUpdate }: { account: OperatingAccount; observations: any[]; busy: string; onEdit: () => void; onUpdate: (observation: any, status: "verified" | "refuted") => void }) {
  const payload = account.intake?.payload || {};
  const sections = Object.entries(payload).filter(([key, value]) => INTAKE_SECTION_LABELS[key] && value && typeof value === "object") as Array<[string, Record<string, unknown>]>;
  const openObservations = observations.filter((item) => item.status === "open");
  return <details className="account-review-panel">
    <summary><span><Target />账号档案</span><i className="state-tag published">账号资料已完整</i>{openObservations.length > 0 && <i className="state-tag warn">{openObservations.length} 个待确认</i>}</summary>
    <div className="account-review-body">
      <div className="account-review-head"><p>这是“{account.name}”专属的内容依据。发现判断不对，可以在这里修正，后续 Agent 会按新状态继续工作。</p><button className="button tiny" onClick={onEdit}><PencilSimple />修改账号资料</button></div>
      <div className="account-fact-grid">{sections.map(([section, values]) => <article key={section}><strong>{INTAKE_SECTION_LABELS[section]}</strong>{Object.entries(values).map(([field, value]) => <p key={field}><span>{INTAKE_FIELD_LABELS[field] || field}</span><b>{String(value || "未填写")}</b></p>)}</article>)}</div>
      <div className="account-observation-list"><div className="mini-section-title"><Target />需要确认的判断</div>{observations.length ? observations.slice(0, 6).map((observation) => <article key={observation.id}><div><p>{observation.statement}</p><small>{observation.status === "open" ? "待确认" : observation.status === "verified" ? "已验证" : observation.status === "refuted" ? "已推翻" : "已吸收"}</small></div>{observation.status === "open" && <footer><button className="button tiny" disabled={busy === observation.id} onClick={() => onUpdate(observation, "verified")}><CheckCircle />正确</button><button className="button tiny danger-ghost" disabled={busy === observation.id} onClick={() => onUpdate(observation, "refuted")}><WarningCircle />需要修正</button></footer>}</article>) : <p className="account-review-empty">完成预测和复盘后，待验证判断会出现在这里。</p>}</div>
    </div>
  </details>;
}

function toolLabel(value: string) {
  return ({ route_intent: "理解任务", select_skill: "选择内容方法", search_memory: "读取相关记忆" } as Record<string, string>)[value] || "整理内容";
}

function formatDate(value: string) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : `${date.getMonth() + 1}/${date.getDate()}`;
}

function kindLabel(value: string) {
  return ({ copy: "可拍文案", account_baseline: "账号标尺", benchmark_report: "参考拆解", topic_candidates: "选题计划", scorecard: "内容评分", prediction: "流量预测", retrospective: "发布复盘", account_report: "账号分析", data_report: "数据分析" } as Record<string, string>)[value] || "内容结果";
}
