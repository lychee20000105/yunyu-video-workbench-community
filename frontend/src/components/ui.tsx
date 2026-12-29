import { ArrowRight, CheckCircle, Info, SpinnerGap, UserSwitch, WarningCircle, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Modal } from "./Modal";

type ToastTone = "success" | "error" | "info";
type ToastItem = { id: number; message: string; tone: ToastTone };
type ToastApi = { notify: (message: string, tone?: ToastTone) => void };

const ToastContext = createContext<ToastApi | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const notify = useCallback((message: string, tone: ToastTone = "success") => {
    const id = Date.now() + Math.floor(Math.random() * 1000);
    setItems((current) => [...current.slice(-2), { id, message, tone }]);
    window.setTimeout(() => setItems((current) => current.filter((item) => item.id !== id)), 2600);
  }, []);
  const value = useMemo(() => ({ notify }), [notify]);
  return <ToastContext.Provider value={value}>{children}<div className="toast-viewport" aria-live="polite" aria-atomic="true"><AnimatePresence initial={false}>{items.map((item) => <motion.div key={item.id} className={`app-toast ${item.tone}`} initial={{ opacity: 0, y: 8, scale: .98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 6, scale: .98 }} transition={{ duration: .18 }}><span>{item.tone === "success" ? <CheckCircle weight="fill" /> : item.tone === "error" ? <WarningCircle weight="fill" /> : <Info weight="fill" />}</span><p>{item.message}</p><button onClick={() => setItems((current) => current.filter((row) => row.id !== item.id))} aria-label="关闭提示"><X /></button></motion.div>)}</AnimatePresence></div></ToastContext.Provider>;
}

export function useToast() {
  const value = useContext(ToastContext);
  if (!value) throw new Error("useToast must be used inside ToastProvider");
  return value;
}

export function Skeleton({ lines = 3, className = "" }: { lines?: number; className?: string }) {
  return <div className={`skeleton-block ${className}`} aria-label="正在加载">{Array.from({ length: lines }, (_, index) => <span key={index} style={{ width: `${92 - index * 13}%` }} />)}</div>;
}

export function AsyncButton({ busy, busyLabel = "处理中", children, disabled, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { busy?: boolean; busyLabel?: string }) {
  return <button {...props} disabled={disabled || busy} aria-busy={busy || undefined}>{busy ? <><SpinnerGap className="spin" />{busyLabel}</> : children}</button>;
}

export function EmptyState({ icon, title, description, action, compact = false }: { icon: ReactNode; title: string; description: string; action?: ReactNode; compact?: boolean }) {
  return <motion.div className={`empty-state ${compact ? "compact" : ""}`} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .18 }}><span>{icon}</span><h3>{title}</h3><p>{description}</p>{action}</motion.div>;
}

export function AccountRequiredState({ hasAccount, onOpen }: { hasAccount: boolean; onOpen: () => void }) {
  return <motion.div className="account-gate panel" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .18 }}>
    <span className="account-gate-icon"><UserSwitch /></span>
    <div><span className="eyebrow">当前账号还没准备好</span><h2>{hasAccount ? "先介绍这个账号" : "先创建一个运营账号"}</h2><p>{hasAccount ? "把账号定位、受众、表达方式和历史经验补齐后，这里的内容会自动使用对应账号的上下文。" : "每个账号可以有自己的风格、商家和历史数据。创建后花几分钟填写一次账号资料即可。"}</p></div>
    <button className="button primary" onClick={onOpen}>{hasAccount ? "去填写账号资料" : "去创建运营账号"}<ArrowRight /></button>
  </motion.div>;
}

export function Tooltip({ label, children }: { label: string; children: ReactNode }) {
  return <span className="tooltip-wrap" data-tooltip={label}>{children}</span>;
}

export function PageTransition({ children, pageKey }: { children: ReactNode; pageKey: string }) {
  return <motion.div key={pageKey} className="page-transition" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: .18, ease: [0.16, 1, 0.3, 1] }}>{children}</motion.div>;
}

export function ConfirmDelete({ open, itemName, subject = "内容", onClose, onConfirm, busy = false }: { open: boolean; itemName: string; subject?: string; onClose: () => void; onConfirm: () => Promise<void> | void; busy?: boolean }) {
  const [stage, setStage] = useState<1 | 2>(1);
  const [text, setText] = useState("");
  useEffect(() => { if (!open) { setStage(1); setText(""); } }, [open]);
  if (!open) return null;
  const close = () => { setStage(1); setText(""); onClose(); };
  return <Modal title={stage === 1 ? `确认删除${subject}` : "永久删除确认"} onClose={close} footer={stage === 1 ? <><button className="button" onClick={close}>取消</button><button className="button danger" onClick={() => setStage(2)}>继续删除</button></> : <><button className="button" onClick={() => setStage(1)}>返回</button><AsyncButton className="button danger" busy={busy} busyLabel="正在删除" disabled={text !== "永久删除"} onClick={onConfirm}>永久删除</AsyncButton></>}><div className="danger-copy"><WarningCircle /><div><strong>{itemName}</strong><p>删除后无法从工作台恢复，取消不会修改数据。</p></div></div>{stage === 2 && <label className="field"><span>第二次确认：输入“永久删除”</span><input autoFocus value={text} onChange={(event) => setText(event.target.value)} /></label>}</Modal>;
}
export function ConfirmAction({ open, itemName, title = "确认操作", actionLabel = "确认操作", confirmationText = "确认操作", description = "此操作会立即生效。", onClose, onConfirm, busy = false }: { open: boolean; itemName: string; title?: string; actionLabel?: string; confirmationText?: string; description?: string; onClose: () => void; onConfirm: () => Promise<void> | void; busy?: boolean }) {
  const [stage, setStage] = useState<1 | 2>(1);
  const [text, setText] = useState("");
  useEffect(() => { if (!open) { setStage(1); setText(""); } }, [open]);
  if (!open) return null;
  const close = () => { setStage(1); setText(""); onClose(); };
  return <Modal title={stage === 1 ? title : "请再次确认"} onClose={close} footer={stage === 1 ? <><button className="button" onClick={close}>取消</button><button className="button danger" onClick={() => setStage(2)}>{actionLabel}</button></> : <><button className="button" onClick={() => setStage(1)}>返回</button><AsyncButton className="button danger" busy={busy} disabled={text !== confirmationText} onClick={onConfirm}>{actionLabel}</AsyncButton></>}><div className="danger-copy"><WarningCircle /><div><strong>{itemName}</strong><p>{description}</p></div></div>{stage === 2 && <label className="field"><span>第二次确认：输入“{confirmationText}”</span><input autoFocus value={text} onChange={(event) => setText(event.target.value)} /></label>}</Modal>;
}
