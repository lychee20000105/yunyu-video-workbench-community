import { createPortal } from "react-dom";
import { X } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect, useId, useRef, type ReactNode } from "react";

export function Modal({ title, children, onClose, footer, dismissible = true }: { title: string; children: ReactNode; onClose: () => void; footer?: ReactNode; dismissible?: boolean }) {
  const dialogRef = useRef<HTMLElement>(null);
  const onCloseRef = useRef(onClose);
  const dismissibleRef = useRef(dismissible);
  const titleId = useId();
  onCloseRef.current = onClose;
  dismissibleRef.current = dismissible;
  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    const focusable = () => Array.from(dialog?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ) || []).filter((item) => !item.hidden && item.getAttribute("aria-hidden") !== "true");
    // React may commit an autoFocus input before this effect runs. Keep that
    // focus instead of moving every parent rerender back to the close button.
    const focusTimer = window.setTimeout(() => {
      if (!dialog?.contains(document.activeElement)) (focusable()[0] || dialog)?.focus();
    }, 0);
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && dismissibleRef.current) { event.preventDefault(); onCloseRef.current(); return; }
      if (event.key !== "Tab") return;
      const items = focusable();
      if (!items.length) { event.preventDefault(); dialog?.focus(); return; }
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", handleKey);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", handleKey);
      previousFocus?.focus?.();
    };
  }, []);
  return createPortal(
    <motion.div className="modal-backdrop" role="presentation" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: .14 }} onMouseDown={(event) => dismissible && event.target === event.currentTarget && onClose()}>
      <motion.section ref={dialogRef} className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} initial={{ opacity: 0, y: 12, scale: .985 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: .18, ease: [0.16, 1, 0.3, 1] }}>
        <header className="modal-head"><h2 id={titleId}>{title}</h2>{dismissible && <button className="icon-button" onClick={onClose} aria-label="关闭"><X /></button>}</header>
        <div className="modal-body">{children}</div>
        {footer && <footer className="modal-foot">{footer}</footer>}
      </motion.section>
    </motion.div>, document.body
  );
}
